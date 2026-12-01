

"""Notifications multi-canaux : WhatsApp (via CallMeBot) ou Telegram.

Le canal actif est choisi par NOTIFY_CHANNEL dans le .env.

WhatsApp / CallMeBot (gratuit, usage personnel — voir README) :
1. Sur https://www.callmebot.com (page "WhatsApp Text Messages"), récupère
   le numéro actuel du bot et ajoute-le à tes contacts téléphone.
2. Envoie-lui sur WhatsApp : "I allow callmebot to send me messages".
3. Il répond avec ton APIKEY → renseigne WHATSAPP_PHONE (ton numéro au
   format international, ex. +33612345678) et CALLMEBOT_APIKEY dans le .env.
"""

from __future__ import annotations

import httpx

from . import config

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
CALLMEBOT_URL = "https://api.callmebot.com/whatsapp.php"


class NotifierError(Exception):
    pass


# --------- Telegram ---------

def _esc_html(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def telegram_call(method: str, **payload) -> dict | list:
    if not config.TELEGRAM_BOT_TOKEN:
        raise NotifierError(
            "TELEGRAM_BOT_TOKEN manquant dans le .env (bot à créer via @BotFather)."
        )
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            TELEGRAM_API.format(token=config.TELEGRAM_BOT_TOKEN, method=method),
            json=payload,
        )
        data = resp.json()
        if not data.get("ok"):
            raise NotifierError(
                f"Telegram a répondu : {data.get('description', resp.status_code)}"
            )
        return data["result"]


async def send_telegram(html_text: str) -> None:
    if not config.TELEGRAM_CHAT_ID:
        raise NotifierError(
            "TELEGRAM_CHAT_ID manquant dans le .env "
            "(envoie un message à ton bot puis ouvre /api/telegram/detect)."
        )
    await telegram_call(
        "sendMessage",
        chat_id=config.TELEGRAM_CHAT_ID,
        text=html_text,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


# --------- WhatsApp (CallMeBot) ---------

async def send_whatsapp(text: str) -> None:
    if not (config.WHATSAPP_PHONE and config.CALLMEBOT_APIKEY):
        raise NotifierError(
            "WHATSAPP_PHONE ou CALLMEBOT_APIKEY manquant dans le .env "
            "(activation via callmebot.com, voir README)."
        )
    async with httpx.AsyncClient(timeout=25) as client:
        resp = await client.get(
            CALLMEBOT_URL,
            params={
                "phone": config.WHATSAPP_PHONE,
                "text": text,
                "apikey": config.CALLMEBOT_APIKEY,
            },
        )
    body = resp.text[:200]
    # CallMeBot renvoie parfois 208 (Already Reported) pour un envoi réussi :
    # tout code 2xx est donc considéré comme un succès.
    if not (200 <= resp.status_code < 300) or "ERROR" in body.upper():
        raise NotifierError(f"CallMeBot a répondu ({resp.status_code}) : {body}")


# --------- Envoi générique ---------

async def send_notification(plain_text: str, html_text: str | None = None) -> None:
    """Envoie sur le canal configuré (NOTIFY_CHANNEL)."""
    if config.NOTIFY_CHANNEL == "telegram":
        await send_telegram(html_text or _esc_html(plain_text))
    else:
        await send_whatsapp(plain_text)


_LEVEL_LABELS = {"junior": "junior", "confirme": "confirmé", "senior": "senior"}
_CONTRACT_LABELS = {"cdi": "CDI", "cdd": "CDD", "alternance": "Alternance",
                    "stage": "Stage", "interim": "Intérim"}
MAX_OFFERS_PER_MESSAGE = 8
_APPLIED_WARNING = "\N{WARNING SIGN} Déjà postulé au même intitulé :"


async def notify_new_offers(watch: dict, offers: list[dict]) -> None:
    """Notifie les nouvelles offres d'une alerte sur le canal actif."""
    criteria = [watch["keywords"]]
    if watch.get("location"):
        criteria.append(watch["location"])
    if watch.get("experience"):
        criteria.append(_LEVEL_LABELS.get(watch["experience"], watch["experience"]))
    if watch.get("contract"):
        criteria.append(_CONTRACT_LABELS.get(watch["contract"], watch["contract"]))
    crit = " · ".join(criteria)
    n = len(offers)
    s = "s" if n > 1 else ""
    shown = offers[:MAX_OFFERS_PER_MESSAGE]
    extra = n - len(shown)

    # Version texte brut (WhatsApp) — *gras* natif WhatsApp
    plain_lines = [f"\N{BELL} *{n} nouvelle{s} offre{s}* — {crit}", ""]
    for o in shown:
        plain_lines.append(f"\N{BULLET} {o['title']}")
        plain_lines.append(f"   {o['company']} — {o['location']}")
        if o.get("applied_elsewhere"):
            plain_lines.append(f"   {_APPLIED_WARNING} {o['applied_elsewhere']}")
        if o.get("url"):
            plain_lines.append(f"   {o['url']}")
        plain_lines.append("")
    if extra > 0:
        plain_lines.append(f"… et {extra} autres dans l'interface.")
    plain_lines.append("")
    plain_lines.append(
        "\N{HIGH VOLTAGE SIGN} Ouvre JobWatch et clique « Préparer ma candidature » "
        "pour générer ton CV adapté et postuler vite."
    )
    plain = "\n".join(plain_lines).rstrip()

    # Version HTML (Telegram)
    html_lines = [f"\N{BELL} <b>{n} nouvelle{s} offre{s}</b> — {_esc_html(crit)}", ""]
    for o in shown:
        title = (
            f"<a href=\"{o['url']}\">{_esc_html(o['title'])}</a>"
            if o.get("url") else _esc_html(o["title"])
        )
        html_lines.append(f"\N{BULLET} {title}")
        html_lines.append(f"   {_esc_html(o['company'])} — {_esc_html(o['location'])}")
        if o.get("applied_elsewhere"):
            html_lines.append(
                f"   {_APPLIED_WARNING} {_esc_html(o['applied_elsewhere'])}"
            )
        html_lines.append("")
    if extra > 0:
        html_lines.append(f"… et {extra} autres dans l'interface.")
    html_lines.append("")
    html_lines.append(
        "\N{HIGH VOLTAGE SIGN} Ouvre JobWatch et clique « Préparer ma candidature » "
        "pour générer ton CV adapté et postuler vite."
    )
    html = "\n".join(html_lines).rstrip()

    await send_notification(plain, html)