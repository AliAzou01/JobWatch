

"""Modèle commun d'offre d'emploi + interface de base d'un connecteur.

Chaque site d'emploi est un "provider" qui renvoie des objets Offer
normalisés. Pour ajouter un nouveau site, il suffit de créer une classe
avec une méthode `async def search(keywords, location) -> list[Offer]`
et de l'enregistrer dans app/aggregator.py.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, asdict


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _tokens(text: str) -> list[str]:
    """« Ingénieur-e Système (H/F) » → ['ingenieur', 'e', 'systeme', 'h', 'f']"""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9+#]+", text.lower())


# Bruit dans les titres : lettres isolées (H/F, F/H, -e, ·e…) et types de
# contrat que certains sites ajoutent au titre (« (CDI) »).
_TITLE_NOISE = {"cdi", "cdd"}
# Mots sans valeur pour identifier une entreprise.
_COMPANY_NOISE = {
    "sa", "sas", "sasu", "sarl", "se", "group", "groupe", "france", "the",
    "le", "la", "les", "l", "societe", "ste",
}
_UNKNOWN_COMPANIES = {"", "non precise", "nonprecise", "confidentiel", "anonyme"}


def job_key(title: str, company: str) -> str | None:
    """Clé tolérante d'un poste : titre normalisé + nom principal de l'entreprise,
    SANS le lieu. Sert à reconnaître une même offre republiée sous des variantes
    (« Thales » / « THALES SA » / « Thales DMS France SAS », « (H/F) » / « F/H »,
    « Brest » / « France »…). None si l'entreprise est inconnue : on ne peut
    alors pas distinguer deux postes au titre générique."""
    company_tokens = _tokens(company)
    if " ".join(company_tokens) in _UNKNOWN_COMPANIES:
        return None
    core = [t for t in company_tokens if t not in _COMPANY_NOISE]
    title_tokens = [t for t in _tokens(title) if len(t) > 1 and t not in _TITLE_NOISE]
    if not core or not title_tokens:
        return None
    return f"{' '.join(title_tokens)}|{core[0]}"


# --- Lieux -----------------------------------------------------------------
# France Travail écrit « 29 - Brest », Adzuna « Brest, Finistère » : on traduit
# le numéro de département en nom pour pouvoir comparer les deux.
_DEPARTMENTS: dict[str, str] = dict(
    item.strip().split(":") for item in (
        "01:ain;02:aisne;03:allier;04:alpes haute provence;05:hautes alpes;"
        "06:alpes maritimes;07:ardeche;08:ardennes;09:ariege;10:aube;11:aude;"
        "12:aveyron;13:bouches rhone;14:calvados;15:cantal;16:charente;"
        "17:charente maritime;18:cher;19:correze;2a:corse sud;2b:haute corse;"
        "21:cote or;22:cotes armor;23:creuse;24:dordogne;25:doubs;26:drome;"
        "27:eure;28:eure loir;29:finistere;30:gard;31:haute garonne;32:gers;"
        "33:gironde;34:herault;35:ille vilaine;36:indre;37:indre loire;"
        "38:isere;39:jura;40:landes;41:loir cher;42:loire;43:haute loire;"
        "44:loire atlantique;45:loiret;46:lot;47:lot garonne;48:lozere;"
        "49:maine loire;50:manche;51:marne;52:haute marne;53:mayenne;"
        "54:meurthe moselle;55:meuse;56:morbihan;57:moselle;58:nievre;"
        "59:nord;60:oise;61:orne;62:pas calais;63:puy dome;"
        "64:pyrenees atlantiques;65:hautes pyrenees;66:pyrenees orientales;"
        "67:bas rhin;68:haut rhin;69:rhone;70:haute saone;71:saone loire;"
        "72:sarthe;73:savoie;74:haute savoie;75:paris;76:seine maritime;"
        "77:seine marne;78:yvelines;79:deux sevres;80:somme;81:tarn;"
        "82:tarn garonne;83:var;84:vaucluse;85:vendee;86:vienne;"
        "87:haute vienne;88:vosges;89:yonne;90:territoire belfort;91:essonne;"
        "92:hauts seine;93:seine saint denis;94:val marne;95:val oise;"
        "971:guadeloupe;972:martinique;973:guyane;974:reunion;976:mayotte"
    ).split(";")
)
# Noms de départements → numéro, les plus longs d'abord (« loire atlantique »
# doit être reconnu avant « loire »).
_DEPARTMENT_NAMES = sorted(
    ((name, num) for num, name in _DEPARTMENTS.items()),
    key=lambda pair: -len(pair[0]),
)
# Régions : trop vastes pour prouver qu'il s'agit du même lieu, on les retire
# (avant les départements : « centre val loire » contient « loire »).
_REGIONS = sorted([
    "ile france", "hauts france", "pays loire", "bretagne", "normandie",
    "nouvelle aquitaine", "occitanie", "grand est", "bourgogne franche comte",
    "auvergne rhone alpes", "provence alpes cote azur", "centre val loire",
    "centre",
], key=len, reverse=True)
# Mots de liaison retirés avant comparaison (« Ille-et-Vilaine » → « ille vilaine »).
_LOCATION_LINKS = {"de", "du", "des", "la", "le", "les", "et", "sur", "sous", "en"}
# Mots trop communs pour prouver qu'il s'agit de la même ville.
_LOCATION_NOISE = {"saint", "sainte", "arrondissement", "eme", "er", "canton"}
# Lieux vagues : compatibles avec n'importe quel lieu.
_VAGUE_LOCATIONS = {"", "france", "teletravail", "remote", "france entiere"}


def location_tokens(location: str) -> set[str] | None:
    """Éléments distinctifs d'un lieu : « dep:29 » pour un département (écrit
    en chiffres ou en lettres) + les mots du nom de ville. None si le lieu est
    vague (« France », vide, région seule…)."""
    tokens = [t for t in _tokens(location) if len(t) > 1 and t not in _LOCATION_LINKS]
    if " ".join(tokens) in _VAGUE_LOCATIONS:
        return None
    units: set[str] = set()
    words = []
    for tok in tokens:
        if tok in _DEPARTMENTS:  # « 29 » (France Travail : « 29 - Brest »)
            units.add(f"dep:{tok}")
        elif not tok.isdigit():
            words.append(tok)
    text = f" {' '.join(words)} "
    for region in _REGIONS:
        text = text.replace(f" {region} ", " ")
    # « Brest, Finistère » → dep:29. Inutile si le numéro est déjà donné
    # (« 44 - Saint-Sébastien-sur-Loire » ne doit pas donner « Loire » = 42).
    for name, num in [] if units else _DEPARTMENT_NAMES:
        if f" {name} " in text:
            units.add(f"dep:{num}")
            text = text.replace(f" {name} ", " ")
    units.update(w for w in text.split() if len(w) > 2 and w not in _LOCATION_NOISE)
    return units or None


def locations_compatible(a: str, b: str) -> bool:
    """Vrai si les deux lieux peuvent désigner le même endroit : l'un est vague,
    ou ils partagent une ville ou un département."""
    ta, tb = location_tokens(a), location_tokens(b)
    return ta is None or tb is None or bool(ta & tb)


@dataclass
class Offer:
    title: str
    company: str
    location: str
    url: str
    source: str
    description: str = ""
    contract_type: str = ""
    published_at: str = ""  # ISO 8601 si disponible
    salary: str = ""
    experience: str = ""  # libellé brut (ex. "3 An(s)", "Débutant accepté")
    experience_years: int | None = field(default=None)  # années min détectées
    contract_kind: str = ""  # 'cdi', 'cdd', 'alternance', 'stage', 'interim' ou ''
    is_new: bool = field(default=False)
    # Même poste déjà postulé ailleurs (ex. « Brest, le 20/11 ») ; vide sinon
    applied_elsewhere: str = ""

    @property
    def fingerprint(self) -> str:
        """Empreinte stable pour dédupliquer une même offre publiée
        sur plusieurs sites (titre + entreprise + ville normalisés)."""
        raw = f"{_norm(self.title)}|{_norm(self.company)}|{_norm(self.location)}"
        return hashlib.sha1(raw.encode()).hexdigest()

    @property
    def job_key(self) -> str | None:
        return job_key(self.title, self.company)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fingerprint"] = self.fingerprint
        d["description_full"] = self.description  # texte intégral (génération CV)
        # Extrait court pour l'affichage
        if len(d["description"]) > 280:
            d["description"] = d["description"][:277].rstrip() + "…"
        return d


class ProviderError(Exception):
    """Erreur d'un connecteur (clés manquantes, API en panne...)."""