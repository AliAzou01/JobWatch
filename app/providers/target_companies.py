"""Source « Entreprises cibles » : offres publiées par une liste d'entreprises
choisies (TARGET_COMPANIES dans le .env), via l'API officielle Adzuna.

Pourquoi Adzuna plutôt que les sites carrières directement ? Les grands
groupes (Airbus, Thales, Renault…) publient sur Workday, SuccessFactors ou
Taleo, protégés par des anti-robots et sans API publique. Adzuna collecte
déjà ces offres depuis leurs sites carrières et permet de filtrer par
entreprise : c'est la voie officielle et durable.

Fonctionnement : une requête Adzuna par entreprise (mots-clés + filtre
`company`). Si Adzuna ne reconnaît pas le nom (erreur 400), on se rabat sur
une recherche « mots-clés + nom » filtrée sur le nom de l'entreprise.
Les résultats sont mis en cache TARGET_CACHE_MINUTES pour ménager le quota.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import time
import unicodedata

import httpx

from .. import config
from . import adzuna
from .base import Offer, ProviderError

log = logging.getLogger("jobwatch.target")

MAX_PARALLEL = 3  # requêtes simultanées vers Adzuna (limite par minute)


def _norm(text: str) -> str:
    """« Société Générale » → « societegenerale » (comparaison tolérante)."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())


class TargetCompaniesProvider:
    name = "Entreprises cibles"

    def __init__(self) -> None:
        # (mots-clés, lieu, entreprise, page) → (horodatage, offres, total, page pleine)
        self._cache: dict[tuple, tuple[float, list[Offer], int, bool]] = {}
        # Noms qu'Adzuna refuse dans le filtre `company` (on passe en repli)
        self._fallback: set[str] = set()

    async def search(
        self, keywords: str, location: str = "", page: int = 1
    ) -> tuple[list[Offer], int, str | None]:
        """Renvoie (offres, total, date de référence). La date de référence est,
        parmi les entreprises dont la page est pleine, la plus récente de leurs
        dates « offre la plus ancienne de la page » : si elle est postérieure
        au dernier passage de la veille, au moins une entreprise a peut-être
        encore des nouveautés à la page suivante. None = aucune page pleine."""
        adzuna.check_keys()
        if not config.TARGET_COMPANIES:
            raise ProviderError(
                "Aucune entreprise cible : renseigne TARGET_COMPANIES dans le .env."
            )
        sem = asyncio.Semaphore(MAX_PARALLEL)
        async with httpx.AsyncClient(timeout=15) as client:
            results = await asyncio.gather(
                *(self._company(client, sem, name, adz_name, keywords, location, page)
                  for name, adz_name in config.TARGET_COMPANIES),
                return_exceptions=True,
            )

        offers: list[Offer] = []
        total, failures = 0, []
        reference: str | None = None
        for (name, _), result in zip(config.TARGET_COMPANIES, results):
            if isinstance(result, BaseException):
                failures.append(f"{name} ({result})")
                continue
            company_offers, company_total, company_full = result
            offers.extend(company_offers)
            total += company_total
            dates = [o.published_at for o in company_offers if o.published_at]
            if company_full and dates:
                oldest = min(dates)
                reference = oldest if reference is None else max(reference, oldest)

        if failures:
            if len(failures) == len(results):
                raise ProviderError(f"Entreprises cibles indisponibles : {failures[0]}")
            log.warning("Entreprises cibles en erreur : %s", ", ".join(failures))
        return offers, total, reference

    async def _company(
        self, client: httpx.AsyncClient, sem: asyncio.Semaphore,
        name: str, adz_name: str, keywords: str, location: str, page: int,
    ) -> tuple[list[Offer], int, bool]:
        key = (keywords.lower().strip(), location.lower().strip(), adz_name, page)
        cached = self._cache.get(key)
        if cached and time.time() - cached[0] < config.TARGET_CACHE_MINUTES * 60:
            _, offers, total, full = cached
            # Copies : l'agrégateur annote les offres (is_new, etc.)
            return [dataclasses.replace(o) for o in offers], total, full

        async with sem:
            result = await self._query(client, name, adz_name, keywords, location, page)
        self._cache[key] = (time.time(), *result)
        return [dataclasses.replace(o) for o in result[0]], result[1], result[2]

    async def _query(
        self, client: httpx.AsyncClient, name: str, adz_name: str,
        keywords: str, location: str, page: int,
    ) -> tuple[list[Offer], int, bool]:
        per_page = config.MAX_RESULTS_PER_SOURCE

        if adz_name not in self._fallback:
            params = adzuna.base_params(keywords, location) | {"company": adz_name}
            resp = await adzuna.fetch(client, params, page)
            if resp.status_code == 400:
                log.info("Adzuna ne reconnaît pas « %s » comme entreprise : "
                         "recherche par nom à la place.", adz_name)
                self._fallback.add(adz_name)
            else:
                data = self._json(resp)
                items = data.get("results", [])
                offers = [adzuna.item_to_offer(i, self.name) for i in items]
                return offers, int(data.get("count", 0) or 0), len(items) >= per_page

        # Repli : « mots-clés + nom », en ne gardant que les offres dont
        # l'entreprise correspond vraiment (sinon : sous-traitants, intérim…).
        params = adzuna.base_params(f"{keywords} {name}", location)
        data = self._json(await adzuna.fetch(client, params, page))
        items = data.get("results", [])
        wanted = {_norm(name), _norm(adz_name)}
        offers = [
            adzuna.item_to_offer(i, self.name) for i in items
            if any(w in _norm((i.get("company") or {}).get("display_name", ""))
                   for w in wanted)
        ]
        return offers, len(offers), len(items) >= per_page

    @staticmethod
    def _json(resp: httpx.Response) -> dict:
        if resp.status_code == 429:
            raise ProviderError("quota Adzuna atteint (429)")
        if resp.status_code != 200:
            raise ProviderError(f"erreur Adzuna {resp.status_code}")
        return resp.json()
