"""Connecteur Adzuna — agrégateur mondial d'offres d'emploi.

Documentation : https://developer.adzuna.com/docs/search
Clés gratuites après création d'un compte développeur.
"""

from __future__ import annotations

import httpx

from .. import config
from .base import Offer, ProviderError

SEARCH_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"

# Adzuna sépare le type de contrat (contract_type : permanent/contract)
# du temps de travail (contract_time : full_time/part_time).
_CONTRACT_TYPES = {"permanent": "CDI", "contract": "CDD"}


def _contract_label(item: dict) -> str:
    label = _CONTRACT_TYPES.get(item.get("contract_type") or "", "")
    if item.get("contract_time") == "part_time":
        label = f"{label} · temps partiel" if label else "Temps partiel"
    return label


def check_keys() -> None:
    if not (config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY):
        raise ProviderError(
            "Clés Adzuna manquantes : renseigne ADZUNA_APP_ID et "
            "ADZUNA_APP_KEY dans le fichier .env (developer.adzuna.com)."
        )


def base_params(keywords: str, location: str = "") -> dict:
    params = {
        "app_id": config.ADZUNA_APP_ID,
        "app_key": config.ADZUNA_APP_KEY,
        "what": keywords,
        "results_per_page": config.MAX_RESULTS_PER_SOURCE,
        "sort_by": "date",
        "content-type": "application/json",
    }
    if location:
        params["where"] = location
    return params


async def fetch(client: httpx.AsyncClient, params: dict, page: int) -> httpx.Response:
    return await client.get(
        SEARCH_URL.format(country=config.ADZUNA_COUNTRY, page=page), params=params
    )


def item_to_offer(item: dict, source: str) -> Offer:
    salary = ""
    if item.get("salary_min"):
        salary = f"{int(item['salary_min'])}–{int(item.get('salary_max', item['salary_min']))} €/an"
    return Offer(
        title=item.get("title", ""),
        company=(item.get("company") or {}).get("display_name", "Non précisé"),
        location=(item.get("location") or {}).get("display_name", ""),
        url=item.get("redirect_url", ""),
        source=source,
        description=item.get("description", ""),
        contract_type=_contract_label(item),
        published_at=item.get("created", ""),
        salary=salary,
    )


class AdzunaProvider:
    name = "Adzuna"

    async def search(
        self, keywords: str, location: str = "", page: int = 1
    ) -> tuple[list[Offer], int]:
        check_keys()
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await fetch(client, base_params(keywords, location), page)
        if resp.status_code != 200:
            raise ProviderError(f"Erreur Adzuna ({resp.status_code}).")
        data = resp.json()
        offers = [item_to_offer(item, self.name) for item in data.get("results", [])]
        return offers, int(data.get("count", 0) or 0)
