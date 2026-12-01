"""Veille en arrière-plan : tant que le serveur tourne, relance
périodiquement chaque alerte sauvegardée et envoie une notification
(WhatsApp ou Telegram) pour toute offre jamais vue correspondant aux critères.

Pagination : à chaque passage, la veille lit la page 1 de chaque source,
puis les pages suivantes UNIQUEMENT pour les sources dont toute la page a été
publiée depuis le dernier passage (signe qu'il peut en rester d'autres plus
loin). Ainsi on ne rate rien en cas d'afflux d'offres, sans gaspiller de
requêtes le reste du temps. Plafond : WATCH_MAX_PAGES pages par source.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from . import config, db
from .aggregator import search_all
from .notifier import NotifierError, notify_new_offers

log = logging.getLogger("jobwatch.watcher")

# Marge de sécurité : une offre peut apparaître dans l'API un peu après sa
# date de publication officielle. On remonte donc un peu avant le dernier
# passage pour décider s'il faut lire la page suivante.
DATE_MARGIN = timedelta(hours=1)


def _parse_date(value: str) -> datetime | None:
    """ISO 8601 → datetime UTC ('2026-11-30T10:00:00.000Z', '...Z', '+01:00')."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _fetch_watch_offers(watch: dict) -> list[dict]:
    """Toutes les offres filtrées de l'alerte, en lisant autant de pages que
    nécessaire pour remonter jusqu'au dernier passage (dans la limite du plafond)."""
    sources = [s for s in watch["sources"].split(",") if s] or None
    last_checked = _parse_date(watch.get("last_checked_at", ""))
    cutoff = last_checked - DATE_MARGIN if last_checked else None

    offers: list[dict] = []
    seen: set[str] = set()
    for page in range(1, config.WATCH_MAX_PAGES + 1):
        result = await search_all(
            watch["keywords"], watch["location"], sources,
            watch["experience"], watch.get("contract", ""), page,
        )
        for name, err in result["errors"].items():
            log.warning("[%s] page %d : %s", name, page, err)
        for offer in result["offers"]:
            if offer["fingerprint"] not in seen:  # doublon d'une page à l'autre
                seen.add(offer["fingerprint"])
                offers.append(offer)

        if cutoff is None:  # pas de passage précédent connu : page 1 seulement
            break
        # Sources dont la page entière est plus récente que le dernier passage :
        # il reste peut-être des nouveautés à la page suivante.
        sources = [
            key for key, oldest in result["provider_oldest"].items()
            if (d := _parse_date(oldest)) and d >= cutoff
        ]
        if not sources:
            break
        if page == config.WATCH_MAX_PAGES:
            log.warning(
                "Alerte « %s » : plafond de %d pages atteint (%s), des offres "
                "ont pu être manquées — augmente WATCH_MAX_PAGES si ça se répète.",
                watch["keywords"], page, ", ".join(sources),
            )
        else:
            log.info("Alerte « %s » : afflux d'offres, lecture de la page %d (%s).",
                     watch["keywords"], page + 1, ", ".join(sources))
    return offers


async def run_watch(watch: dict) -> None:
    started_at = datetime.now(timezone.utc).isoformat()
    offers = await _fetch_watch_offers(watch)
    fingerprints = [o["fingerprint"] for o in offers]

    if not watch["baseline_done"]:
        # Alerte jamais initialisée (créée avant cette version) : on
        # mémorise l'existant sans notifier, comme à la création.
        db.mark_watch_seen(watch["id"], fingerprints, baseline=True)
        log.info("Alerte « %s » initialisée (%d offres).",
                 watch["keywords"], len(fingerprints))
        return

    # Nouveautés propres à CETTE alerte (indépendant du badge « NOUVEAU »
    # de l'interface, qu'une recherche manuelle peut avoir déjà consommé).
    unseen = db.watch_unseen(watch["id"], fingerprints)
    new_offers = [o for o in offers if o["fingerprint"] in unseen]
    if new_offers:
        try:
            await notify_new_offers(watch, new_offers)
        except NotifierError as exc:
            # Rien n'est mémorisé, et l'heure du dernier passage n'avance pas :
            # au prochain passage on relira aussi loin et on renverra tout.
            log.error("Notification impossible (nouvel essai au prochain passage) : %s", exc)
            return
        db.mark_watch_seen(watch["id"], [o["fingerprint"] for o in new_offers])
        log.info(
            "Alerte « %s » : %d nouvelle(s) offre(s) notifiée(s).",
            watch["keywords"], len(new_offers),
        )
    db.set_watch_checked(watch["id"], started_at)


async def run_all_watches() -> None:
    watches = db.list_saved_searches()
    if not watches:
        return
    log.info("Vérification de %d alerte(s)…", len(watches))
    for watch in watches:
        try:
            await run_watch(watch)
        except Exception:  # une alerte en erreur ne bloque pas les autres
            log.exception("Erreur sur l'alerte « %s »", watch["keywords"])


async def watch_loop() -> None:
    """Boucle infinie lancée au démarrage du serveur."""
    await asyncio.sleep(10)  # laisse le serveur finir de démarrer
    while True:
        try:
            await run_all_watches()
        except Exception:  # la veille ne doit jamais tuer le serveur
            log.exception("Erreur pendant la vérification des alertes")
        await asyncio.sleep(config.WATCH_INTERVAL_MINUTES * 60)
