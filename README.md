# JobWatch

Petit système de veille d'offres d'emploi : tu saisis des mots-clés dans une
interface web, le backend interroge plusieurs sites d'emploi en parallèle via
leurs API officielles, déduplique les résultats et met en avant les offres
jamais vues auparavant (badge « NOUVEAU »).

Sources incluses : **France Travail** (API Offres d'emploi v2) et **Adzuna**.

## Installation

```bash
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # puis renseigne tes clés API
```

### Obtenir les clés API (gratuites)

- **France Travail** : crée un compte sur https://francetravail.io, déclare
  une application et abonne-la à l'API « Offres d'emploi v2 ». Récupère le
  client ID et le client secret.
- **Adzuna** : inscris-toi sur https://developer.adzuna.com pour obtenir un
  App ID et une App Key.

Le projet fonctionne même si une seule des deux sources est configurée :
l'autre affichera simplement un message d'erreur explicite.

## Lancement

```bash
uvicorn app.main:app --reload
```

Puis ouvre http://localhost:8000

## Architecture

```
app/
  main.py            # FastAPI : sert l'interface + endpoints /api/*
  aggregator.py      # interroge les connecteurs en parallèle, fusionne
  db.py              # SQLite : mémoire des offres déjà vues (is_new)
  config.py          # clés API via .env
  providers/
    base.py          # modèle Offer + interface commune
    france_travail.py
    adzuna.py
static/
  index.html         # interface web (HTML/CSS/JS, un seul fichier)
```

### Ajouter un site d'emploi

1. Crée `app/providers/mon_site.py` avec une classe exposant
   `async def search(self, keywords, location) -> list[Offer]`.
2. Enregistre-la dans le dictionnaire `PROVIDERS` de `app/aggregator.py`.

C'est tout : la déduplication, le tri et l'affichage sont automatiques.

## Notifications (WhatsApp ou Telegram)

Le canal est choisi dans le `.env` via `NOTIFY_CHANNEL=whatsapp` (défaut)
ou `NOTIFY_CHANNEL=telegram`. Tant que le serveur tourne, chaque alerte
sauvegardée est relancée automatiquement (toutes les 15 min par défaut) et
chaque nouvelle offre correspondante t'est envoyée.

### WhatsApp (via CallMeBot, gratuit, usage personnel)

1. Va sur https://www.callmebot.com → page « WhatsApp Text Messages » et
   note le **numéro actuel du bot** (il change régulièrement, toujours
   vérifier sur le site). Ajoute-le à tes contacts téléphone.
2. Envoie-lui sur WhatsApp le message exact :
   `I allow callmebot to send me messages`
3. Il répond avec ton **APIKEY** (si rien en 2 min, réessaie après 24 h).
4. Dans le `.env` : `WHATSAPP_PHONE=+33612345678` (ton numéro au format
   international) et `CALLMEBOT_APIKEY=...`
5. Serveur lancé, ouvre http://localhost:8000/api/notify/test : tu dois
   recevoir un message de confirmation sur WhatsApp.

Note : CallMeBot est un service tiers gratuit tenu par un particulier ;
tes notifications transitent par ses serveurs. Très bien pour des alertes
d'offres d'emploi, à éviter pour des contenus sensibles.

### Telegram

1. Dans Telegram, parle à **@BotFather** → `/newbot` → récupère le
   **token** → `TELEGRAM_BOT_TOKEN` dans le `.env`.
2. Envoie un message quelconque à ton bot.
3. Ouvre http://localhost:8000/api/telegram/detect → copie ton **chat_id**
   dans `TELEGRAM_CHAT_ID`.
4. Mets `NOTIFY_CHANNEL=telegram`, redémarre, teste via
   http://localhost:8000/api/notify/test.

### Fonctionnement des alertes

Dans l'interface, remplis tes critères puis « Créer une alerte ». Le passage
initial mémorise les offres existantes ; seules les offres publiées ensuite
déclencheront une notification. `WATCH_INTERVAL_MINUTES` règle la fréquence.
Les alertes ne tournent que quand le serveur est lancé : pense à le démarrer
le matin, ou configure le Planificateur de tâches Windows pour le lancer à
l'ouverture de session.

## Pistes d'évolution

- Recherches sauvegardées et exécutées automatiquement chaque matin
  (tâche cron ou GitHub Actions) avec notification email/Telegram.
- Filtres supplémentaires : type de contrat, salaire minimum, télétravail.
- Export CSV des résultats.
- Scoring des offres selon la fréquence de tes mots-clés dans la description.

## Note sur le scraping

Ce projet utilise volontairement des API officielles. Scraper Indeed,
LinkedIn ou Welcome to the Jungle est techniquement fragile (protections
anti-bot) et contraire à leurs conditions d'utilisation — les API et flux
officiels sont la voie durable.