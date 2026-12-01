


"""Point d'entrée FastAPI.

Lancement :  uvicorn app.main:app --reload
Interface :  http://localhost:8000
"""

from __future__ import annotations

# Utilise le magasin de certificats du système (indispensable derrière
# certains proxys d'entreprise). Sans effet si truststore n'est pas installé.
try:
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import cv as cvgen
from . import config, db, notifier
from .aggregator import PROVIDERS, search_all
from .watcher import run_all_watches, watch_loop

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")
# httpx journalise chaque URL appelée, clés d'API comprises (Adzuna les passe
# en paramètres d'URL) : on ne garde que ses avertissements.
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if config.ENABLE_INTERNAL_WATCH:
        # En local : la boucle tourne dans le serveur. Sur hébergeur gratuit,
        # on la désactive et c'est un cron externe qui appelle /api/cron/run.
        task = asyncio.create_task(watch_loop())
    yield
    if task:
        task.cancel()


app = FastAPI(title="JobWatch", version="0.2.0", lifespan=lifespan)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/sources")
async def sources() -> dict:
    return {key: provider.name for key, provider in PROVIDERS.items()}


@app.get("/api/search")
async def search(
    q: str = Query(..., min_length=2, description="Mots-clés"),
    location: str = Query("", description="Ville, code postal ou département"),
    sources: str = Query("", description="Sources séparées par des virgules"),
    experience: str = Query("", description="'' | junior | confirme | senior"),
    contract: str = Query("", description="'' | cdi | cdd | alternance | stage | interim"),
    page: int = Query(1, ge=1, le=200, description="Numéro de page"),
) -> dict:
    selected = [s for s in sources.split(",") if s] or None
    return await search_all(q, location, selected, experience, contract, page)


# --------- Alertes (recherches sauvegardées) ---------

class WatchIn(BaseModel):
    keywords: str
    location: str = ""
    experience: str = ""
    sources: str = ""
    contract: str = ""


@app.get("/api/watches")
async def list_watches() -> dict:
    return {"watches": db.list_saved_searches()}


@app.post("/api/watches")
async def create_watch(payload: WatchIn) -> dict:
    if len(payload.keywords.strip()) < 2:
        raise HTTPException(422, "Mots-clés trop courts.")
    watch = db.add_saved_search(
        payload.keywords.strip(), payload.location.strip(),
        payload.experience, payload.sources, payload.contract,
    )
    # Passage initial : mémorise les offres actuelles comme "déjà vues"
    # pour ne notifier ensuite que les vraies nouveautés.
    selected = [s for s in payload.sources.split(",") if s] or None
    baseline = await search_all(
        payload.keywords, payload.location, selected,
        payload.experience, payload.contract,
    )
    db.mark_watch_seen(
        watch["id"], [o["fingerprint"] for o in baseline["offers"]], baseline=True
    )
    return {"watch": watch, "baseline_count": baseline["count"]}


@app.delete("/api/watches/{watch_id}")
async def delete_watch(watch_id: int) -> dict:
    if not db.delete_saved_search(watch_id):
        raise HTTPException(404, "Alerte introuvable.")
    return {"deleted": watch_id}


# --------- Candidatures ---------

class ApplicationIn(BaseModel):
    fingerprint: str
    title: str
    company: str = ""
    location: str = ""
    url: str = ""
    source: str = ""
    contract_type: str = ""
    salary: str = ""
    published_at: str = ""


class StatusIn(BaseModel):
    status: str


@app.get("/api/applications")
async def list_applications() -> dict:
    return {"applications": db.list_applications(),
            "statuses": list(db.APPLICATION_STATUSES)}


@app.post("/api/applications")
async def create_application(payload: ApplicationIn) -> dict:
    return db.add_application(payload.model_dump())


@app.patch("/api/applications/{fingerprint}")
async def update_application(fingerprint: str, payload: StatusIn) -> dict:
    if not db.update_application_status(fingerprint, payload.status):
        raise HTTPException(400, "Candidature introuvable ou statut invalide.")
    return {"fingerprint": fingerprint, "status": payload.status}


@app.delete("/api/applications/{fingerprint}")
async def delete_application(fingerprint: str) -> dict:
    if not db.delete_application(fingerprint):
        raise HTTPException(404, "Candidature introuvable.")
    return {"deleted": fingerprint}


# --------- CV adapté à une offre ---------

class CvIn(BaseModel):
    title: str
    company: str = ""
    location: str = ""
    description: str


@app.post("/api/cv/generate")
async def generate_cv(payload: CvIn):
    from fastapi.responses import PlainTextResponse
    try:
        tex = await cvgen.generate_cv(
            payload.title, payload.company, payload.location, payload.description
        )
    except cvgen.CvError as exc:
        raise HTTPException(400, str(exc))
    filename = cvgen.safe_filename(payload.company, payload.title)
    return PlainTextResponse(
        tex,
        media_type="application/x-tex",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/letter/generate")
async def generate_letter(payload: CvIn):
    from fastapi.responses import Response
    try:
        text = await cvgen.generate_letter(
            payload.title, payload.company, payload.location, payload.description
        )
        docx_bytes = cvgen.letter_to_docx(text, payload.title, payload.company)
    except cvgen.CvError as exc:
        raise HTTPException(400, str(exc))
    filename = cvgen.letter_filename(payload.company, payload.title)
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --------- Déclenchement externe des alertes (cron gratuit) ---------

@app.get("/api/cron/run")
@app.post("/api/cron/run")
async def cron_run(token: str = Query("", description="Jeton secret CRON_TOKEN")):
    """Appelé par un service cron externe (ex. cron-job.org) toutes les N minutes
    quand la boucle interne est désactivée (hébergement gratuit).

    Protégé par CRON_TOKEN : sans le bon jeton, l'appel est refusé."""
    if not config.CRON_TOKEN:
        raise HTTPException(503, "CRON_TOKEN non configuré côté serveur.")
    if token != config.CRON_TOKEN:
        raise HTTPException(403, "Jeton invalide.")
    await run_all_watches()
    return {"ok": True, "ran": True}


# --------- Aide à la configuration des notifications ---------

@app.get("/api/notify/test")
async def notify_test() -> dict:
    """Envoie un message de test sur le canal configuré (NOTIFY_CHANNEL)."""
    from . import config
    try:
        await notifier.send_notification(
            "\N{WHITE HEAVY CHECK MARK} JobWatch est connecté ! "
            "Tu recevras ici les nouvelles offres."
        )
        return {"ok": True, "channel": config.NOTIFY_CHANNEL}
    except notifier.NotifierError as exc:
        return {"ok": False, "channel": config.NOTIFY_CHANNEL, "error": str(exc)}

@app.get("/api/telegram/detect")
async def telegram_detect() -> dict:
    """Après avoir envoyé un message à ton bot, ouvre cette URL pour
    récupérer ton chat_id à mettre dans le .env."""
    try:
        updates = await notifier.telegram_call("getUpdates")
    except notifier.NotifierError as exc:
        return {"ok": False, "error": str(exc)}
    chats = {}
    for update in updates:
        chat = (update.get("message") or {}).get("chat") or {}
        if chat.get("id"):
            chats[str(chat["id"])] = chat.get("first_name") or chat.get("title") or "?"
    if not chats:
        return {"ok": False,
                "error": "Aucun message reçu : envoie d'abord un message à ton bot."}
    return {"ok": True, "chats": chats,
            "hint": "Copie l'un de ces identifiants dans TELEGRAM_CHAT_ID."}