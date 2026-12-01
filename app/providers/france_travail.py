"""Connecteur France Travail — API « Offres d'emploi v2 ».

Documentation : https://francetravail.io/produits-partages/catalogue/offres-emploi
Authentification : OAuth2 client_credentials, scope api_offresdemploiv2.
"""

from __future__ import annotations

import ssl
import time

import httpx

from .. import config
from .base import Offer, ProviderError

# Certains proxys d'entreprise qui interceptent le HTTPS gèrent mal TLS 1.3
# vers les domaines France Travail (entreprise.francetravail.fr et
# api.francetravail.io) : la poignée de main échoue avec
# « SSL: DECRYPTION_FAILED_OR_BAD_RECORD_MAC ». Limiter la version maximale à
# TLS 1.2 contourne le problème. La vérification des certificats reste active.
# Désactivable via FRANCE_TRAVAIL_FORCE_TLS12=false dans le .env.
_SSL_CTX = ssl.create_default_context()
if config.FRANCE_TRAVAIL_FORCE_TLS12:
    _SSL_CTX.maximum_version = ssl.TLSVersion.TLSv1_2

TOKEN_URL = (
    "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
    "?realm=%2Fpartenaire"
)
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"


class FranceTravailProvider:
    name = "France Travail"

    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expiry: float = 0.0

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        if not (config.FT_CLIENT_ID and config.FT_CLIENT_SECRET):
            raise ProviderError(
                "Clés France Travail manquantes : renseigne FT_CLIENT_ID et "
                "FT_CLIENT_SECRET dans le fichier .env (compte sur francetravail.io)."
            )
        resp = await client.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": config.FT_CLIENT_ID,
                "client_secret": config.FT_CLIENT_SECRET,
                "scope": f"application_{config.FT_CLIENT_ID} api_offresdemploiv2 o2dsoffre",
            },
        )
        if resp.status_code != 200:
            raise ProviderError(
                f"Auth France Travail refusée ({resp.status_code}) : {resp.text[:300]}"
            )
        data = resp.json()
        self._token = data["access_token"]
        self._token_expiry = time.time() + data.get("expires_in", 1500)
        return self._token

    @staticmethod
    def _public_url(item: dict) -> str:
        """URL consultable sans connexion.

        L'urlOrigine renvoyée par l'API contient parfois des paramètres qui
        redirigent vers l'espace candidat authentifié. On construit donc :
        - offres partenaires (origine "2") : le lien direct vers le site
          d'origine (Indeed, APEC, etc.) ;
        - offres France Travail (origine "1") : la page de détail publique
          reconstruite à partir de l'identifiant de l'offre.
        """
        origine = item.get("origineOffre") or {}
        if origine.get("origine") == "2":
            for partenaire in origine.get("partenaires") or []:
                if partenaire.get("url"):
                    return partenaire["url"]
            if origine.get("urlOrigine"):
                return origine["urlOrigine"]
        offer_id = item.get("id", "")
        if offer_id:
            return f"https://candidat.francetravail.fr/offres/recherche/detail/{offer_id}"
        return origine.get("urlOrigine", "")

    MAX_INDEX = 1149  # limite dure de l'API France Travail

    async def search(
        self, keywords: str, location: str = "", page: int = 1
    ) -> tuple[list[Offer], int]:
        per_page = config.MAX_RESULTS_PER_SOURCE
        start = (page - 1) * per_page
        if start > self.MAX_INDEX:
            return [], self.MAX_INDEX + 1
        end = min(start + per_page - 1, self.MAX_INDEX)
        # Ce client sert à la fois au token OAuth et à la recherche d'offres.
        async with httpx.AsyncClient(timeout=15, verify=_SSL_CTX) as client:
            token = await self._get_token(client)
            params: dict[str, str | int] = {
                "motsCles": keywords,
                "range": f"{start}-{end}",
                "sort": 1,  # tri par date décroissante
            }
            # Filtre géographique simple : code postal ou code INSEE commune.
            # Pour un nom de ville, l'API attend un code — on passe le texte
            # dans motsCles en complément, ce qui reste efficace en pratique.
            if location:
                if location.isdigit():
                    params["commune" if len(location) == 5 else "departement"] = location
                else:
                    params["motsCles"] = f"{keywords} {location}"

            resp = await client.get(
                SEARCH_URL,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 204:  # aucun résultat
                return [], 0
            if resp.status_code not in (200, 206):
                raise ProviderError(f"Erreur France Travail ({resp.status_code}).")

            # Total via l'en-tête Content-Range : "offres 0-24/1234"
            total = 0
            content_range = resp.headers.get("Content-Range", "")
            if "/" in content_range:
                try:
                    total = int(content_range.rsplit("/", 1)[1])
                except ValueError:
                    total = 0

            offers = []
            for item in resp.json().get("resultats", []):
                offers.append(
                    Offer(
                        title=item.get("intitule", ""),
                        company=(item.get("entreprise") or {}).get("nom", "Non précisé"),
                        location=(item.get("lieuTravail") or {}).get("libelle", ""),
                        url=self._public_url(item),
                        source=self.name,
                        description=item.get("description", ""),
                        contract_type=item.get("typeContratLibelle", ""),
                        published_at=item.get("dateCreation", ""),
                        salary=(item.get("salaire") or {}).get("libelle", ""),
                        experience=item.get("experienceLibelle", ""),
                    )
                )
            return offers, min(total, self.MAX_INDEX + 1)