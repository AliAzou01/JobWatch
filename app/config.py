# """Configuration centralisée — les clés API sont lues depuis les variables
# d'environnement (fichier .env à la racine du projet)."""

# import os
# from pathlib import Path

# from dotenv import load_dotenv

# BASE_DIR = Path(__file__).resolve().parent.parent
# load_dotenv(BASE_DIR / ".env")

# # France Travail (https://francetravail.io — API "Offres d'emploi v2")
# FT_CLIENT_ID = os.getenv("FT_CLIENT_ID", "")
# FT_CLIENT_SECRET = os.getenv("FT_CLIENT_SECRET", "")

# # Adzuna (https://developer.adzuna.com)
# ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
# ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
# ADZUNA_COUNTRY = os.getenv("ADZUNA_COUNTRY", "fr")

# # Notifications : canal au choix ("whatsapp" ou "telegram")
# NOTIFY_CHANNEL = os.getenv("NOTIFY_CHANNEL", "whatsapp").lower()

# # WhatsApp via CallMeBot (https://www.callmebot.com — gratuit, usage personnel)
# WHATSAPP_PHONE = os.getenv("WHATSAPP_PHONE", "")  # ex. +33612345678
# CALLMEBOT_APIKEY = os.getenv("CALLMEBOT_APIKEY", "")

# # Telegram (bot créé via @BotFather)
# TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
# TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# # Intervalle de vérification des alertes, en minutes
# WATCH_INTERVAL_MINUTES = int(os.getenv("WATCH_INTERVAL_MINUTES", "15"))

# # Génération de CV adaptés — API Gemini (clé gratuite sur aistudio.google.com)
# GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
# # Modèles de repli essayés dans l'ordre si le principal est saturé/indispo.
# # Personnalisable via GEMINI_FALLBACK_MODELS (noms séparés par des virgules).
# GEMINI_FALLBACK_MODELS = [
#     m.strip()
#     for m in os.getenv(
#         "GEMINI_FALLBACK_MODELS",
#         "gemini-2.0-flash,gemini-2.5-flash-lite,gemini-flash-lite-latest",
#     ).split(",")
#     if m.strip()
# ]
# # CV LaTeX de base, à placer à la racine du projet
# CV_TEX_PATH = BASE_DIR / os.getenv("CV_TEX_FILE", "cv_base.tex")

# # Base SQLite (déduplication / offres déjà vues)
# DB_PATH = BASE_DIR / "jobwatch.db"

# # Nombre max de résultats demandés à chaque source
# MAX_RESULTS_PER_SOURCE = int(os.getenv("MAX_RESULTS_PER_SOURCE", "30"))

"""Configuration centralisée — les clés API sont lues depuis les variables
d'environnement (fichier .env à la racine du projet)."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# France Travail (https://francetravail.io — API "Offres d'emploi v2")
FT_CLIENT_ID = os.getenv("FT_CLIENT_ID", "")
FT_CLIENT_SECRET = os.getenv("FT_CLIENT_SECRET", "")
# Force TLS 1.2 vers France Travail (contournement proxy d'entreprise qui casse TLS 1.3)
FRANCE_TRAVAIL_FORCE_TLS12 = (
    os.getenv("FRANCE_TRAVAIL_FORCE_TLS12", "true").lower() == "true"
)

# Adzuna (https://developer.adzuna.com)
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
ADZUNA_COUNTRY = os.getenv("ADZUNA_COUNTRY", "fr")

# Entreprises cibles (source « Entreprises cibles », via Adzuna). Liste séparée
# par des virgules. « Nom=NomAdzuna » quand Adzuna connaît l'entreprise sous
# un autre nom (ex. « Air France=AirFrance »). Un nom inconnu d'Adzuna marche
# quand même (recherche par nom, un peu moins précise).
_DEFAULT_TARGET_COMPANIES = (
    "Air France=AirFrance, Airbus, RTE, EDF, Capgemini, Thales, Safran, "
    "Orange, Sopra Steria=Sopra Steria Group, Renault Group, Dassault Systèmes, "
    "Dassault Aviation, Alstom, SNCF, TotalEnergies, Engie, Naval Group, MBDA, "
    "Schneider Electric"
)
TARGET_COMPANIES: list[tuple[str, str]] = [
    (name.strip(), (alias or name).strip())
    for name, _, alias in (
        entry.partition("=")
        for entry in os.getenv("TARGET_COMPANIES", _DEFAULT_TARGET_COMPANIES).split(",")
    )
    if name.strip()
]
# Durée (minutes) pendant laquelle les résultats d'une entreprise sont réutilisés
# avant de réinterroger Adzuna : une requête par entreprise coûte du quota.
TARGET_CACHE_MINUTES = int(os.getenv("TARGET_CACHE_MINUTES", "60"))

# Notifications : canal au choix ("whatsapp" ou "telegram")
NOTIFY_CHANNEL = os.getenv("NOTIFY_CHANNEL", "whatsapp").lower()

# WhatsApp via CallMeBot (https://www.callmebot.com — gratuit, usage personnel)
WHATSAPP_PHONE = os.getenv("WHATSAPP_PHONE", "")  # ex. +33612345678
CALLMEBOT_APIKEY = os.getenv("CALLMEBOT_APIKEY", "")

# Telegram (bot créé via @BotFather)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# Intervalle de vérification des alertes, en minutes
WATCH_INTERVAL_MINUTES = int(os.getenv("WATCH_INTERVAL_MINUTES", "15"))

# Nombre max de pages lues par source à chaque passage de la veille. La veille
# ne tourne les pages que si une source a publié plus d'offres que n'en
# contient une page depuis le dernier passage ; ce plafond protège les quotas.
WATCH_MAX_PAGES = max(1, int(os.getenv("WATCH_MAX_PAGES", "5")))

# Jeton secret protégeant l'endpoint /api/cron/run (déclenchement externe).
# À définir sur l'hébergeur ; si vide, la boucle interne reste utilisée en local.
CRON_TOKEN = os.getenv("CRON_TOKEN", "")

# Active la boucle de veille interne (True en local, False sur hébergeur gratuit
# où c'est un cron externe qui déclenche /api/cron/run).
ENABLE_INTERNAL_WATCH = os.getenv("ENABLE_INTERNAL_WATCH", "true").lower() == "true"

# Génération de CV adaptés — API Gemini (clé gratuite sur aistudio.google.com)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
# Modèles de repli essayés dans l'ordre si le principal est saturé/indispo.
# Personnalisable via GEMINI_FALLBACK_MODELS (noms séparés par des virgules).
GEMINI_FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-2.0-flash,gemini-2.5-flash-lite,gemini-flash-lite-latest",
    ).split(",")
    if m.strip()
]
# CV LaTeX de base, à placer à la racine du projet
CV_TEX_PATH = BASE_DIR / os.getenv("CV_TEX_FILE", "cv_base.tex")

# Base SQLite (déduplication / offres déjà vues)
DB_PATH = BASE_DIR / "jobwatch.db"

# Nombre max de résultats demandés à chaque source
MAX_RESULTS_PER_SOURCE = int(os.getenv("MAX_RESULTS_PER_SOURCE", "30"))