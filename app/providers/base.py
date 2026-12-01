

"""Modèle commun d'offre d'emploi + interface de base d'un connecteur.

Chaque site d'emploi est un "provider" qui renvoie des objets Offer
normalisés. Pour ajouter un nouveau site, il suffit de créer une classe
avec une méthode `async def search(keywords, location) -> list[Offer]`
et de l'enregistrer dans app/aggregator.py.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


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

    @property
    def fingerprint(self) -> str:
        """Empreinte stable pour dédupliquer une même offre publiée
        sur plusieurs sites (titre + entreprise + ville normalisés)."""
        raw = f"{_norm(self.title)}|{_norm(self.company)}|{_norm(self.location)}"
        return hashlib.sha1(raw.encode()).hexdigest()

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