"""Connecteur Adzuna — agrégateur mondial d'offres d'emploi.

Documentation : https://developer.adzuna.com/docs/search
Clés gratuites après création d'un compte développeur.
"""

from __future__ import annotations

import httpx

from .. import config
from .base import Offer, ProviderError

SEARCH_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"


class AdzunaProvider:
    name = "Adzuna"

    async def search(
        self, keywords: str, location: str = "", page: int = 1
    ) -> tuple[list[Offer], int]:
        if not (config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY):
            raise ProviderError(
                "Clés Adzuna manquantes : renseigne ADZUNA_APP_ID et "
                "ADZUNA_APP_KEY dans le fichier .env (developer.adzuna.com)."
            )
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

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                SEARCH_URL.format(country=config.ADZUNA_COUNTRY, page=page),
                params=params,
            )
            if resp.status_code != 200:
                raise ProviderError(f"Erreur Adzuna ({resp.status_code}).")

            data = resp.json()
            offers = []
            for item in data.get("results", []):
                salary = ""
                if item.get("salary_min"):
                    salary = f"{int(item['salary_min'])}–{int(item.get('salary_max', item['salary_min']))} €/an"
                offers.append(
                    Offer(
                        title=item.get("title", ""),
                        company=(item.get("company") or {}).get(
                            "display_name", "Non précisé"
                        ),
                        location=(item.get("location") or {}).get("display_name", ""),
                        url=item.get("redirect_url", ""),
                        source=self.name,
                        description=item.get("description", ""),
                        contract_type=item.get("contract_time", "") or "",
                        published_at=item.get("created", ""),
                        salary=salary,
                    )
                )
            return offers, int(data.get("count", 0) or 0)