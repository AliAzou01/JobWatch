"""Génération de CV adaptés à une offre, via l'API Gemini (gratuite).

Principe : ton CV LaTeX de base (cv_base.tex à la racine du projet) est
envoyé au modèle avec la description de l'offre. Le modèle réorganise et
reformule ton contenu pour coller à l'offre — avec interdiction stricte
d'inventer des expériences, diplômes ou compétences. Il renvoie un .tex
complet, prêt à compiler (Overleaf, pdflatex...).

Clé API gratuite : https://aistudio.google.com → "Get API key".
"""

from __future__ import annotations

import asyncio
import logging
import re

import httpx

from . import config

log = logging.getLogger("jobwatch.cv")

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

# Nombre de tentatives par modèle avant de passer au suivant, et délai (s)
# d'attente entre deux tentatives (backoff progressif).
RETRIES_PER_MODEL = 2
RETRY_DELAYS = [3, 8]


class CvError(Exception):
    pass


PROMPT_TEMPLATE = """Tu es un expert en rédaction de CV. Voici mon CV actuel au format LaTeX, \
et une offre d'emploi. Adapte mon CV à cette offre.

RÈGLES ABSOLUES :
1. NE SUPPRIME AUCUN CONTENU. Toutes mes expériences professionnelles, tous mes \
projets, toutes mes formations, tous mes diplômes et toutes mes compétences qui \
figurent dans le CV d'origine DOIVENT se retrouver dans ta version. Tu n'as pas \
le droit d'enlever une expérience, un projet ou une ligne parce que tu la juges \
moins pertinente : tu la gardes. Le nombre d'expériences, de projets et de \
formations doit être identique à l'original.
2. N'invente JAMAIS non plus : aucune expérience, projet, diplôme, compétence ou \
mission qui ne figure pas déjà dans mon CV. Le contenu factuel reste STRICTEMENT \
le même — ni retrait, ni ajout. Tu ne fais que réorganiser et reformuler.
3. Ce que tu as le droit de faire, et seulement cela :
   - réécrire le titre/l'accroche pour refléter l'intitulé du poste ;
   - changer l'ORDRE des expériences, projets et compétences pour placer en \
premier les plus pertinents pour l'offre (sans en retirer aucun) ;
   - reformuler les descriptions existantes en reprenant le vocabulaire de \
l'offre quand il correspond réellement à ce que j'ai fait ;
   - mettre en avant, dans une expérience ou un projet existant, les aspects qui \
résonnent avec l'offre.
4. Conserve intégralement le préambule LaTeX (documentclass, packages, marges, \
tailles de police, commandes personnalisées, espacements) et la structure du \
document. Ne modifie AUCUN réglage de mise en page : le fichier doit compiler \
exactement comme l'original, et garder la même longueur (une page).
5. Reste dans la langue du CV d'origine.
6. Réponds UNIQUEMENT avec le code LaTeX complet du CV adapté. Aucun commentaire, \
aucune explication, aucune balise Markdown.

CONTRÔLE avant de répondre : vérifie que ta version contient le MÊME nombre \
d'expériences, de projets et de formations que l'original. S'il en manque une, \
rajoute-la.

=== OFFRE D'EMPLOI ===
Poste : {title}
Entreprise : {company}
Lieu : {location}

{description}

=== MON CV LATEX ACTUEL (à conserver INTÉGRALEMENT, en réordonnant/reformulant) ===
{cv_tex}
"""


def load_base_cv() -> str:
    if not config.CV_TEX_PATH.exists():
        raise CvError(
            f"CV de base introuvable : place ton fichier LaTeX sous le nom "
            f"« {config.CV_TEX_PATH.name} » à la racine du projet "
            f"(à côté de requirements.txt)."
        )
    return config.CV_TEX_PATH.read_text(encoding="utf-8")


def _strip_fences(text: str) -> str:
    """Retire d'éventuelles balises ```latex ... ``` malgré la consigne."""
    text = text.strip()
    match = re.match(r"^```(?:latex|tex)?\s*(.*?)\s*```$", text, re.DOTALL)
    return match.group(1) if match else text


class _Retryable(Exception):
    """Erreur temporaire (503/429/timeout) → on peut réessayer/basculer."""


async def _call_model(
    client: httpx.AsyncClient, model: str, prompt: str, validate=None
) -> str:
    """Un seul appel à un modèle donné. `validate` est une fonction qui prend
    le texte nettoyé et lève _Retryable si la sortie est jugée inexploitable.
    Lève _Retryable si c'est temporaire, CvError si c'est définitif."""
    try:
        resp = await client.post(
            GEMINI_URL.format(model=model),
            headers={"x-goog-api-key": config.GEMINI_API_KEY},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2},
            },
        )
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise _Retryable(f"réseau : {exc}")

    if resp.status_code in (429, 500, 502, 503, 504):
        raise _Retryable(f"{resp.status_code}")
    if resp.status_code == 404:
        # Modèle inconnu pour cette clé : inutile de réessayer, on bascule.
        raise _Retryable(f"404 (modèle « {model} » indisponible)")
    if resp.status_code != 200:
        raise CvError(f"Gemini a répondu {resp.status_code} : {resp.text[:300]}")

    data = resp.json()
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError):
        raise _Retryable(f"réponse vide de « {model} »")

    result = text.strip()
    if validate:
        validate(result)  # peut lever _Retryable
    return result


def _validate_cv(tex: str) -> None:
    if "\\documentclass" not in tex or "\\end{document}" not in tex:
        raise _Retryable("LaTeX incomplet")


async def _generate_with_fallback(prompt: str, validate, clean=None) -> str:
    """Appelle le modèle principal puis les modèles de repli jusqu'à succès."""
    if not config.GEMINI_API_KEY:
        raise CvError(
            "GEMINI_API_KEY manquante dans le .env — clé gratuite sur "
            "https://aistudio.google.com (bouton « Get API key »)."
        )
    models: list[str] = []
    for m in [config.GEMINI_MODEL, *config.GEMINI_FALLBACK_MODELS]:
        if m and m not in models:
            models.append(m)

    last_reason = "aucun modèle disponible"
    async with httpx.AsyncClient(timeout=90) as client:
        for model in models:
            for attempt in range(RETRIES_PER_MODEL):
                try:
                    raw = await _call_model(client, model, prompt, validate)
                    if model != config.GEMINI_MODEL:
                        log.info("Généré via le modèle de repli « %s ».", model)
                    return clean(raw) if clean else raw
                except _Retryable as exc:
                    last_reason = str(exc)
                    log.warning(
                        "Modèle « %s » indisponible (%s), tentative %d/%d.",
                        model, last_reason, attempt + 1, RETRIES_PER_MODEL,
                    )
                    if last_reason.startswith("404") or "vide" in last_reason:
                        break
                    if attempt < RETRIES_PER_MODEL - 1:
                        await asyncio.sleep(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])

    raise CvError(
        "Tous les modèles Gemini sont momentanément indisponibles "
        f"(dernière raison : {last_reason}). Réessaie dans une minute."
    )


async def generate_cv(title: str, company: str, location: str, description: str) -> str:
    if not description or len(description) < 50:
        raise CvError(
            "Description de l'offre trop courte pour adapter le CV utilement."
        )
    prompt = PROMPT_TEMPLATE.format(
        title=title, company=company, location=location,
        description=description[:12000], cv_tex=load_base_cv(),
    )
    return await _generate_with_fallback(
        prompt, validate=_validate_cv, clean=_strip_fences
    )


# --- Lettre de motivation -------------------------------------------------

LETTER_PROMPT = """Tu es un expert en rédaction de lettres de motivation. À partir \
de mon CV et de l'offre d'emploi ci-dessous, rédige une lettre de motivation \
personnalisée et convaincante en français.

RÈGLES ABSOLUES :
1. N'invente JAMAIS d'expérience, diplôme, compétence ou réalisation qui ne \
figure pas dans mon CV. Appuie-toi uniquement sur mon parcours réel.
2. Structure classique d'une lettre de motivation française :
   - un paragraphe d'accroche qui montre l'intérêt pour CE poste et CETTE \
entreprise ;
   - un ou deux paragraphes qui relient mes expériences/compétences réelles aux \
besoins exprimés dans l'offre ;
   - un paragraphe de conclusion proposant un entretien.
3. Ton professionnel, sincère, sans flagornerie ni formules creuses. Longueur : \
une page maximum (environ 250 à 350 mots pour le corps).
4. Reprends le vocabulaire de l'offre quand il correspond à mon profil.
5. Ne mets PAS d'en-tête d'adresse, ni de date, ni de coordonnées : uniquement \
le corps de la lettre, en commençant par une formule d'appel (« Madame, \
Monsieur, ») et en terminant par une formule de politesse.
6. Réponds UNIQUEMENT avec le texte de la lettre. Sépare chaque paragraphe par \
une ligne vide. Aucune balise, aucun commentaire, aucun Markdown.

=== OFFRE D'EMPLOI ===
Poste : {title}
Entreprise : {company}
Lieu : {location}

{description}

=== MON CV ===
{cv_tex}
"""


def _validate_letter(text: str) -> None:
    if len(text) < 200:
        raise _Retryable("lettre trop courte")


async def generate_letter(
    title: str, company: str, location: str, description: str
) -> str:
    """Renvoie le texte brut de la lettre (paragraphes séparés par des sauts)."""
    if not description or len(description) < 50:
        raise CvError(
            "Description de l'offre trop courte pour rédiger la lettre."
        )
    prompt = LETTER_PROMPT.format(
        title=title, company=company, location=location,
        description=description[:12000], cv_tex=load_base_cv(),
    )
    return await _generate_with_fallback(prompt, validate=_validate_letter)


def letter_to_docx(text: str, title: str, company: str) -> bytes:
    """Met en forme le texte de la lettre en document Word et renvoie les octets."""
    import io

    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
    except ImportError:
        raise CvError(
            "Le module python-docx n'est pas installé. Lance dans ton terminal : "
            "python -m pip install python-docx"
        )

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    # Objet de la lettre
    subject = doc.add_paragraph()
    run = subject.add_run(f"Objet : candidature au poste de {title}")
    run.bold = True
    doc.add_paragraph()  # ligne vide

    # Corps : un paragraphe Word par bloc de texte séparé par une ligne vide
    for block in [b.strip() for b in text.split("\n\n") if b.strip()]:
        para = doc.add_paragraph(block)
        para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        para.paragraph_format.space_after = Pt(10)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def cv_filename(company: str, title: str) -> str:
    base = f"cv_{company or title}".lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:60] or "cv_adapte"
    return f"{base}.tex"


def letter_filename(company: str, title: str) -> str:
    base = f"lettre_{company or title}".lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:60] or "lettre_motivation"
    return f"{base}.docx"


def safe_filename(company: str, title: str) -> str:
    # Conservé pour compatibilité avec l'ancien code (CV .tex).
    return cv_filename(company, title)