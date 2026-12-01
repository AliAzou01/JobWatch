
"""Agrégation : interroge tous les connecteurs en parallèle, fusionne,
déduplique et marque les offres jamais vues auparavant."""

from __future__ import annotations

import asyncio
import math
import re

from . import config, db
from .providers.adzuna import AdzunaProvider
from .providers.base import Offer, ProviderError, locations_compatible
from .providers.france_travail import FranceTravailProvider
from .providers.target_companies import TargetCompaniesProvider

# Enregistre ici tout nouveau connecteur. L'ordre compte pour les doublons :
# une offre trouvée par plusieurs sources garde l'étiquette de la première
# (« Entreprises cibles » passe donc avant « Adzuna », qui la trouve aussi).
PROVIDERS = {
    "france_travail": FranceTravailProvider(),
    "target_companies": TargetCompaniesProvider(),
    "adzuna": AdzunaProvider(),
}


# --- Détection du niveau d'expérience ------------------------------------
# Règle : si aucune expérience n'est mentionnée dans l'offre, on la
# considère comme accessible aux juniors.

# --- Détection du niveau d'expérience ------------------------------------
# Règle : on cherche l'expérience exigée dans le champ officiel, le titre ET
# la description (texte intégral), et on retient la valeur la plus élevée
# trouvée. Si vraiment rien n'est mentionné nulle part, l'offre est
# considérée comme accessible aux juniors.

# Nombres écrits en lettres (jusqu'à dix) → chiffre
_WORD_NUMBERS = {
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
}
_NUM = r"(\d{1,2}|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix)"

# "3 An(s)", "5 ans" — champ officiel France Travail
_RE_EXP_FIELD = re.compile(rf"{_NUM}\s*an", re.IGNORECASE)

# Formulations FR fréquentes dans les descriptions, ex :
#  - "au moins 5 ans d'expérience" / "minimum 3 ans d'expérience"
#  - "5 ans d'expérience minimum" / "3 à 5 ans d'expérience"
#  - "vous justifiez d'au moins 5  ans" / "expérience de 5 ans"
#  - "expérience : 5 ans" / "5+ ans"
_DESC_PATTERNS = [
    re.compile(rf"{_NUM}\s*\+?\s*(?:à|a|-|ou)?\s*(?:\d{{1,2}})?\s*ans?\s*"
               r"(?:minimum\s*)?(?:d['’]\s*|de\s+)?exp[ée]rience", re.IGNORECASE),
    re.compile(rf"exp[ée]rience[^.\n]{{0,60}}?(?:d['’]\s*|de\s+|:\s*|au\s+moins\s+|"
               rf"minimum\s+(?:de\s+)?)?{_NUM}\s*\+?\s*ans?", re.IGNORECASE),
    re.compile(rf"(?:au\s+moins|minimum(?:\s+de)?|justifi\w+\s+d['’]\s*(?:au\s+moins\s+)?)"
               rf"\s*{_NUM}\s*(?:à|a|-)?\s*(?:\d{{1,2}})?\s*ans?", re.IGNORECASE),
    re.compile(rf"{_NUM}\s*\+?\s*years?(?:\s+of)?\s+experience", re.IGNORECASE),
    re.compile(rf"experience[^.\n]{{0,40}}?{_NUM}\s*\+?\s*years?", re.IGNORECASE),
]

# Mots-clés de séniorité dans le titre (sans chiffre)
_RE_TITLE_SENIOR = re.compile(
    r"\b(senior|sénior|expérimenté|experimente|confirmé|confirme|"
    r"lead|principal|expert)\b", re.IGNORECASE
)
_RE_TITLE_JUNIOR = re.compile(
    r"\b(junior|débutant|debutant|stagiaire|alternant|entry[- ]level)\b", re.IGNORECASE
)


def _to_int(token: str) -> int | None:
    token = token.lower().strip()
    if token.isdigit():
        return int(token)
    return _WORD_NUMBERS.get(token)


def _scan(text: str, patterns) -> int | None:
    """Plus grand nombre d'années trouvé via les motifs donnés."""
    best = None
    for pattern in patterns:
        for match in pattern.finditer(text or ""):
            val = _to_int(match.group(1))
            if val is not None and (best is None or val > best):
                best = val
    return best


def estimate_min_years(offer: Offer) -> int | None:
    """Années d'expérience minimales demandées, ou None si vraiment non précisé.
    On combine champ officiel + titre + description et on prend le maximum."""
    candidates: list[int] = []

    # 1. Champ officiel (France Travail)
    exp = (offer.experience or "").lower()
    if "débutant" in exp or "debutant" in exp:
        candidates.append(0)
    field = _scan(exp, [_RE_EXP_FIELD])
    if field is not None:
        candidates.append(field)

    # 2. Description (texte intégral)
    desc_years = _scan(offer.description or "", _DESC_PATTERNS)
    if desc_years is not None:
        candidates.append(desc_years)

    # 3. Titre : mots de séniorité sans chiffre
    title = offer.title or ""
    if _RE_TITLE_SENIOR.search(title):
        candidates.append(5)  # "senior", "expérimenté"… => au moins 5 ans
    elif _RE_TITLE_JUNIOR.search(title):
        candidates.append(0)  # "junior", "débutant" dans le titre

    if not candidates:
        return None
    return max(candidates)


def matches_experience(offer: Offer, level: str) -> bool:
    """level : '' (tous), 'junior', 'confirme' ou 'senior'.
    Non précisé nulle part (titre, champ, description) => considéré junior."""
    years = offer.experience_years
    if not level:
        return True
    if level == "junior":
        return years is None or years <= 2
    if level == "confirme":
        return years is not None and 2 <= years <= 5
    if level == "senior":
        return years is not None and years >= 5
    return True


# --- Détection du type de contrat -----------------------------------------
# Ordre de priorité : le champ contrat officiel, puis le titre, puis la
# description. Les types "spéciaux" (alternance, stage, intérim) sont testés
# avant CDD/CDI car une offre d'alternance mentionne souvent aussi "CDI".

_CONTRACT_RULES: list[tuple[str, re.Pattern]] = [
    ("alternance", re.compile(r"alternance|apprentissage|professionnalisation", re.I)),
    ("stage", re.compile(r"\bstages?\b|stagiaire", re.I)),
    ("interim", re.compile(r"int[ée]rim|mission\s+int[ée]rimaire", re.I)),
    ("cdd", re.compile(r"\bcdd\b|dur[ée]e\s+d[ée]termin[ée]e|fixed[- ]term", re.I)),
    ("cdi", re.compile(r"\bcdi\b|dur[ée]e\s+ind[ée]termin[ée]e|\bpermanent\b", re.I)),
]


def detect_contract(offer: Offer) -> str:
    """'cdi', 'cdd', 'alternance', 'stage', 'interim' ou '' si non détecté."""
    for text in (offer.contract_type, offer.title, offer.description):
        if not text:
            continue
        for kind, pattern in _CONTRACT_RULES:
            if pattern.search(text):
                return kind
    return ""


def matches_contract(offer: Offer, wanted: str) -> bool:
    """wanted : '' (tous), 'cdi', 'cdd', 'alternance', 'stage' ou 'interim'.
    Pour 'cdi', les offres au contrat non identifié sont conservées (elles ne
    contiennent aucun marqueur d'alternance/stage/intérim) ; pour les autres
    filtres, seules les offres explicitement identifiées correspondent."""
    if not wanted:
        return True
    if wanted == "cdi":
        return offer.contract_kind in ("cdi", "")
    return offer.contract_kind == wanted


async def search_all(
    keywords: str,
    location: str = "",
    sources: list[str] | None = None,
    experience_level: str = "",
    contract: str = "",
    page: int = 1,
) -> dict:
    selected = {
        key: p for key, p in PROVIDERS.items() if not sources or key in sources
    }
    # Offres où on a déjà postulé : empreintes exactes + clés de poste tolérantes
    applied, applied_by_key = db.applied_index()

    async def run(key: str, provider):
        try:
            return key, await provider.search(keywords, location, page)
        except ProviderError as exc:
            return key, exc
        except Exception as exc:  # panne réseau, réponse inattendue...
            return key, ProviderError(f"{provider.name} : {exc}")

    results = await asyncio.gather(*(run(k, p) for k, p in selected.items()))

    offers: list[Offer] = []
    errors: dict[str, str] = {}
    seen_fingerprints: set[str] = set()
    # Postes déjà retenus dans cette recherche : clé de poste → lieux
    kept_by_key: dict[str, list[str]] = {}
    provider_totals: list[int] = []
    per_page = max(1, config.MAX_RESULTS_PER_SOURCE)
    # Pour chaque source dont la page est pleine (donc qui a peut-être une
    # page suivante) : date de publication la plus ancienne de cette page,
    # AVANT filtrage. Sert à la veille pour décider s'il faut lire plus loin.
    provider_oldest: dict[str, str] = {}

    for key, result in results:
        if isinstance(result, ProviderError):
            errors[key] = str(result)
            continue
        # Un connecteur renvoie (offres, total), ou (offres, total, date) quand
        # il fusionne plusieurs requêtes (entreprises cibles) : il calcule alors
        # lui-même la date de référence pour la page suivante (None = fini).
        provider_offers, provider_total = result[0], result[1]
        provider_totals.append(provider_total)
        if len(result) > 2:
            if result[2]:
                provider_oldest[key] = result[2]
        else:
            dates = [o.published_at for o in provider_offers if o.published_at]
            if len(provider_offers) >= per_page and dates:
                provider_oldest[key] = min(dates)
        for offer in provider_offers:
            if offer.fingerprint in seen_fingerprints:
                continue  # doublon inter-sites
            seen_fingerprints.add(offer.fingerprint)
            if offer.fingerprint in applied:
                continue  # candidature déjà envoyée : on masque l'offre

            # Même poste republié sous une variante (titre « H/F » / « F/H »,
            # « Thales » / « THALES SA », « Brest » / « France »…).
            job = offer.job_key
            if job:
                if any(locations_compatible(offer.location, loc)
                       for loc, _ in applied_by_key.get(job, [])):
                    continue  # déjà postulé à ce poste : on masque
                if any(locations_compatible(offer.location, loc)
                       for loc in kept_by_key.get(job, [])):
                    continue  # doublon d'une offre déjà dans les résultats
                if job in applied_by_key:
                    # Même intitulé, même entreprise, mais une autre région :
                    # peut-être un autre poste. On garde l'offre, avec un avertissement.
                    loc, date = applied_by_key[job][0]
                    offer.applied_elsewhere = f"{loc}, le {date[8:10]}/{date[5:7]}"
                kept_by_key.setdefault(job, []).append(offer.location)

            offer.experience_years = estimate_min_years(offer)
            offer.contract_kind = detect_contract(offer)
            if not matches_experience(offer, experience_level):
                continue
            if not matches_contract(offer, contract):
                continue
            offers.append(offer)

    # Marque les offres jamais rencontrées lors des recherches précédentes
    new_fps = db.mark_new_offers([o.fingerprint for o in offers])
    for offer in offers:
        offer.is_new = offer.fingerprint in new_fps

    # Tri : la plus récente d'abord
    offers.sort(key=lambda o: o.published_at or "", reverse=True)

    total = max(provider_totals) if provider_totals else 0
    pages = max(1, math.ceil(total / per_page)) if total else 1

    return {
        "count": len(offers),
        "new_count": len(new_fps),
        "offers": [o.to_dict() for o in offers],
        "errors": errors,
        "page": page,
        "pages": pages,
        "total": total,
        "provider_oldest": provider_oldest,
    }