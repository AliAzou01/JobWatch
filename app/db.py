"""Persistance SQLite : mémorise les offres déjà rencontrées pour pouvoir
marquer les nouveautés ("is_new") d'une recherche à l'autre."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from . import config


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS seen_offers (
            fingerprint TEXT PRIMARY KEY,
            first_seen  TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS saved_searches (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            keywords   TEXT NOT NULL,
            location   TEXT NOT NULL DEFAULT '',
            experience TEXT NOT NULL DEFAULT '',
            sources    TEXT NOT NULL DEFAULT '',
            contract   TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )"""
    )
    # Migration douce pour les bases créées avant l'ajout du filtre contrat
    try:
        conn.execute(
            "ALTER TABLE saved_searches ADD COLUMN contract TEXT NOT NULL DEFAULT ''"
        )
    except sqlite3.OperationalError:
        pass  # la colonne existe déjà
    # 1 quand le passage initial de l'alerte a été fait (offres existantes
    # mémorisées sans notification). Les alertes créées avant cette colonne
    # valent 0 et seront initialisées au prochain passage de la veille.
    try:
        conn.execute(
            "ALTER TABLE saved_searches ADD COLUMN baseline_done INTEGER NOT NULL DEFAULT 0"
        )
    except sqlite3.OperationalError:
        pass
    # Heure (UTC, ISO) du dernier passage réussi de la veille pour l'alerte :
    # sert à savoir jusqu'où remonter dans les pages de résultats.
    try:
        conn.execute(
            "ALTER TABLE saved_searches ADD COLUMN last_checked_at TEXT NOT NULL DEFAULT ''"
        )
    except sqlite3.OperationalError:
        pass
    # Offres déjà traitées PAR ALERTE : indépendant des recherches manuelles
    # et des autres alertes, pour ne jamais « consommer » une nouveauté.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS watch_seen (
            watch_id    INTEGER NOT NULL,
            fingerprint TEXT NOT NULL,
            first_seen  TEXT NOT NULL,
            PRIMARY KEY (watch_id, fingerprint)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS applications (
            fingerprint  TEXT PRIMARY KEY,
            title        TEXT NOT NULL,
            company      TEXT NOT NULL DEFAULT '',
            location     TEXT NOT NULL DEFAULT '',
            url          TEXT NOT NULL DEFAULT '',
            source       TEXT NOT NULL DEFAULT '',
            contract_type TEXT NOT NULL DEFAULT '',
            salary       TEXT NOT NULL DEFAULT '',
            published_at TEXT NOT NULL DEFAULT '',
            applied_at   TEXT NOT NULL,
            status       TEXT NOT NULL DEFAULT 'postule'
        )"""
    )
    return conn


def add_saved_search(
    keywords: str, location: str = "", experience: str = "",
    sources: str = "", contract: str = "",
) -> dict:
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO saved_searches"
            " (keywords, location, experience, sources, contract, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (keywords, location, experience, sources, contract,
             datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        return {"id": cur.lastrowid, "keywords": keywords, "location": location,
                "experience": experience, "sources": sources, "contract": contract}
    finally:
        conn.close()


def list_saved_searches() -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, keywords, location, experience, sources, contract,"
            " baseline_done, last_checked_at FROM saved_searches ORDER BY id"
        ).fetchall()
        return [
            {"id": r[0], "keywords": r[1], "location": r[2],
             "experience": r[3], "sources": r[4], "contract": r[5],
             "baseline_done": bool(r[6]), "last_checked_at": r[7]}
            for r in rows
        ]
    finally:
        conn.close()


def delete_saved_search(search_id: int) -> bool:
    conn = _connect()
    try:
        cur = conn.execute("DELETE FROM saved_searches WHERE id = ?", (search_id,))
        conn.execute("DELETE FROM watch_seen WHERE watch_id = ?", (search_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# --------- Offres déjà traitées par alerte ---------

def watch_unseen(watch_id: int, fingerprints: list[str]) -> set[str]:
    """Renvoie les empreintes que cette alerte n'a encore jamais traitées.
    Ne modifie rien : l'enregistrement se fait via mark_watch_seen, une fois
    la notification envoyée avec succès."""
    if not fingerprints:
        return set()
    conn = _connect()
    try:
        known = {
            row[0]
            for row in conn.execute(
                f"SELECT fingerprint FROM watch_seen WHERE watch_id = ? AND "
                f"fingerprint IN ({','.join('?' * len(fingerprints))})",
                [watch_id, *fingerprints],
            )
        }
        return set(fingerprints) - known
    finally:
        conn.close()


def set_watch_checked(watch_id: int, checked_at: str) -> None:
    """Enregistre l'heure du dernier passage réussi de la veille."""
    conn = _connect()
    try:
        conn.execute(
            "UPDATE saved_searches SET last_checked_at = ? WHERE id = ?",
            (checked_at, watch_id),
        )
        conn.commit()
    finally:
        conn.close()


def mark_watch_seen(
    watch_id: int, fingerprints: list[str], baseline: bool = False
) -> None:
    """Mémorise les empreintes comme traitées pour cette alerte. Avec
    baseline=True, marque aussi le passage initial de l'alerte comme fait
    (et note l'heure, point de départ de la veille)."""
    now = datetime.now(timezone.utc).isoformat()
    conn = _connect()
    try:
        conn.executemany(
            "INSERT OR IGNORE INTO watch_seen (watch_id, fingerprint, first_seen)"
            " VALUES (?, ?, ?)",
            [(watch_id, fp, now) for fp in fingerprints],
        )
        if baseline:
            conn.execute(
                "UPDATE saved_searches SET baseline_done = 1, last_checked_at = ?"
                " WHERE id = ?",
                (now, watch_id),
            )
        conn.commit()
    finally:
        conn.close()


def mark_new_offers(fingerprints: list[str]) -> set[str]:
    """Insère les empreintes inconnues et renvoie l'ensemble de celles
    qui étaient nouvelles (jamais vues avant cet appel)."""
    now = datetime.now(timezone.utc).isoformat()
    conn = _connect()
    try:
        known = {
            row[0]
            for row in conn.execute(
                f"SELECT fingerprint FROM seen_offers WHERE fingerprint IN "
                f"({','.join('?' * len(fingerprints))})",
                fingerprints,
            )
        } if fingerprints else set()
        new = set(fingerprints) - known
        conn.executemany(
            "INSERT OR IGNORE INTO seen_offers (fingerprint, first_seen) VALUES (?, ?)",
            [(fp, now) for fp in new],
        )
        conn.commit()
        return new
    finally:
        conn.close()


# --------- Candidatures ---------

APPLICATION_STATUSES = ("postule", "relance", "entretien", "refuse", "accepte")


def add_application(offer: dict) -> dict:
    """Enregistre une candidature (l'offre disparaît des recherches)."""
    now = datetime.now(timezone.utc).isoformat()
    conn = _connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO applications"
            " (fingerprint, title, company, location, url, source,"
            "  contract_type, salary, published_at, applied_at, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'postule')",
            (offer["fingerprint"], offer.get("title", ""), offer.get("company", ""),
             offer.get("location", ""), offer.get("url", ""), offer.get("source", ""),
             offer.get("contract_type", ""), offer.get("salary", ""),
             offer.get("published_at", ""), now),
        )
        conn.commit()
        return {"fingerprint": offer["fingerprint"], "applied_at": now,
                "status": "postule"}
    finally:
        conn.close()


def list_applications() -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT fingerprint, title, company, location, url, source,"
            " contract_type, salary, published_at, applied_at, status"
            " FROM applications ORDER BY applied_at DESC"
        ).fetchall()
        keys = ("fingerprint", "title", "company", "location", "url", "source",
                "contract_type", "salary", "published_at", "applied_at", "status")
        return [dict(zip(keys, r)) for r in rows]
    finally:
        conn.close()


def update_application_status(fingerprint: str, status: str) -> bool:
    if status not in APPLICATION_STATUSES:
        return False
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE applications SET status = ? WHERE fingerprint = ?",
            (status, fingerprint),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_application(fingerprint: str) -> bool:
    """Retire une candidature (l'offre pourra réapparaître dans les recherches)."""
    conn = _connect()
    try:
        cur = conn.execute(
            "DELETE FROM applications WHERE fingerprint = ?", (fingerprint,)
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def applied_fingerprints() -> set[str]:
    conn = _connect()
    try:
        return {r[0] for r in conn.execute("SELECT fingerprint FROM applications")}
    finally:
        conn.close()


def applied_index() -> tuple[set[str], dict[str, list[tuple[str, str]]]]:
    """Candidatures, sous deux formes : empreintes exactes, et par clé de poste
    tolérante (job_key) → [(lieu, date de candidature)], pour reconnaître une
    même offre republiée avec un titre, une entreprise ou un lieu un peu différent."""
    from .providers.base import job_key

    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT fingerprint, title, company, location, applied_at FROM applications"
        ).fetchall()
    finally:
        conn.close()
    fingerprints = {r[0] for r in rows}
    by_key: dict[str, list[tuple[str, str]]] = {}
    for _, title, company, location, applied_at in rows:
        key = job_key(title, company)
        if key:
            by_key.setdefault(key, []).append((location, applied_at))
    return fingerprints, by_key