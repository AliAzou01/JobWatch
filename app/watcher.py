"""Veille en arrière-plan : tant que le serveur tourne, relance
périodiquement chaque alerte sauvegardée et envoie une notification
Telegram pour toute offre jamais vue correspondant aux critères."""

from __future__ import annotations

import asyncio
import logging

from . import config, db
from .aggregator import search_all
from .notifier import NotifierError, notify_new_offers

log = logging.getLogger("jobwatch.watcher")


async def run_all_watches() -> None:
    watches = db.list_saved_searches()
    if not watches:
        return
    log.info("Vérification de %d alerte(s)…", len(watches))
    for watch in watches:
        sources = [s for s in watch["sources"].split(",") if s] or None
        result = await search_all(
            watch["keywords"], watch["location"], sources,
            watch["experience"], watch.get("contract", ""),
        )
        for name, err in result["errors"].items():
            log.warning("[%s] %s", name, err)
        new_offers = [o for o in result["offers"] if o["is_new"]]
        if not new_offers:
            continue
        try:
            await notify_new_offers(watch, new_offers)
            log.info(
                "Alerte « %s » : %d nouvelle(s) offre(s) notifiée(s).",
                watch["keywords"], len(new_offers),
            )
        except NotifierError as exc:
            log.error("Notification impossible : %s", exc)


async def watch_loop() -> None:
    """Boucle infinie lancée au démarrage du serveur."""
    await asyncio.sleep(10)  # laisse le serveur finir de démarrer
    while True:
        try:
            await run_all_watches()
        except Exception:  # la veille ne doit jamais tuer le serveur
            log.exception("Erreur pendant la vérification des alertes")
        await asyncio.sleep(config.WATCH_INTERVAL_MINUTES * 60)