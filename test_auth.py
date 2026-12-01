import truststore
truststore.inject_into_ssl()

import base64
import httpx
from app import config

URL = ("https://entreprise.francetravail.fr/connexion/oauth2/access_token"
       "?realm=%2Fpartenaire")
cid, secret = config.FT_CLIENT_ID, config.FT_CLIENT_SECRET

def show(label, resp):
    print(f"\n[{label}] Statut : {resp.status_code}")
    print(resp.text[:200])

# Variante 1 : credentials dans le corps, scope avec application_
r = httpx.post(URL, data={
    "grant_type": "client_credentials",
    "client_id": cid, "client_secret": secret,
    "scope": f"application_{cid} api_offresdemploiv2 o2dsoffre",
}, timeout=15)
show("corps + scope application_", r)

# Variante 2 : credentials dans le corps, scope simple
r = httpx.post(URL, data={
    "grant_type": "client_credentials",
    "client_id": cid, "client_secret": secret,
    "scope": "api_offresdemploiv2 o2dsoffre",
}, timeout=15)
show("corps + scope simple", r)

# Variante 3 : credentials en en-tête HTTP Basic
basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
r = httpx.post(URL,
    headers={"Authorization": f"Basic {basic}"},
    data={"grant_type": "client_credentials",
          "scope": "api_offresdemploiv2 o2dsoffre"},
    timeout=15)
show("HTTP Basic", r)