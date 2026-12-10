"""De dónde llegó cada cliente (Facebook, Instagram, TikTok, Google, WhatsApp...).

Admin → Métricas (dic 2026): para ver las ventas por canal, la tienda recuerda en una cookie
(tienda_origen, 30 días) por dónde llegó el visitante la última vez que vino de un lugar conocido,
y al hacer el pedido lo guarda en el pedido (Pedido.origen_*).

Cómo se decide, en este orden:
1. Parámetros utm_* del enlace (los que pones tú en tus publicaciones y anuncios).
2. Identificadores de clic de anuncios: fbclid (Meta), gclid (Google Ads), ttclid (TikTok).
3. La página de donde viene (referer): facebook.com, instagram.com, google.com, etc.
Los asistentes de IA (ChatGPT, Perplexity, Gemini, Copilot, Claude...) son su propio canal, "ia",
con el nombre del asistente en la fuente (Admin → Métricas → Visitas desde IA).
Si no hay nada de eso (escribió la dirección o abrió un enlace desde WhatsApp sin utm), no se
toca lo que ya había; si nunca hubo nada, el pedido queda como "directo".
"""
import json
import re
import time
from urllib.parse import parse_qs, quote, unquote, urlparse

COOKIE = "tienda_origen"
DURACION = 60 * 60 * 24 * 30

CANALES = {  # clave → nombre que se ve en el admin
    "facebook": "Facebook", "instagram": "Instagram", "tiktok": "TikTok", "google": "Google",
    "buscadores": "Otros buscadores", "whatsapp": "WhatsApp", "email": "Correo",
    "ia": "Asistentes de IA (ChatGPT, Gemini…)", "otros_sitios": "Otros sitios", "directo": "Directo", "sin_dato": "Sin dato (pedidos anteriores)",
    "en_persona": "Venta en persona",
}

_FUENTES = [  # (texto en utm_source o en el dominio de origen, canal)
    (("email", "correo", "newsletter", "gmail", "mail.google", "outlook", "hotmail", "mail.yahoo"), "email"),
    (("instagram", "ig"), "instagram"),
    (("facebook", "fb", "meta", "messenger"), "facebook"),
    (("tiktok",), "tiktok"),
    (("google", "googleads", "adwords"), "google"),
    (("whatsapp", "wa", "wa.me"), "whatsapp"),
    (("bing", "yahoo", "duckduckgo", "ecosia", "yandex", "baidu"), "buscadores"),
]
# Asistentes de IA (GEO, dic 2026). Van antes que Google y Bing: gemini.google.com no es "Google" y
# copilot.microsoft.com no es "Bing". ChatGPT además pone ?utm_source=chatgpt.com en sus enlaces.
IAS = [  # (texto en utm_source o en el dominio, nombre)
    (("chatgpt", "openai"), "ChatGPT"),
    (("perplexity",), "Perplexity"),
    (("gemini.google", "bard.google", "gemini"), "Gemini"),
    (("copilot.microsoft", "copilot.cloud.microsoft", "copilot"), "Copilot"),
    (("claude.ai", "claude", "anthropic"), "Claude"),
    (("meta.ai",), "Meta AI"),
    (("deepseek",), "DeepSeek"),
    (("grok.com", "grok", "x.ai"), "Grok"),
    (("chat.mistral", "mistral"), "Le Chat (Mistral)"),
    (("you.com", "phind", "kagi"), "Otros asistentes de IA"),
]
# Lo mismo para filtrar la fuente de sesión en Google Analytics (RE2, sin distinguir mayúsculas)
IA_REGEX_GA = r"(?i)chatgpt|openai|perplexity|gemini|bard\.google|copilot|claude|anthropic|meta\.ai|deepseek|grok|mistral|you\.com|phind|kagi"


def ia_de(texto: str) -> str:
    """Nombre del asistente de IA si el texto (dominio o utm_source) es de uno; si no, ''."""
    t = (texto or "").lower()
    for claves, nombre in IAS:
        if any(c in t for c in claves):
            return nombre
    return ""


_PAGADO = {"cpc", "ppc", "paid", "pagado", "ads", "ad", "anuncio", "paid_social", "paidsocial", "display", "cpm"}
_BOTS = re.compile(r"bot|crawl|spider|slurp|facebookexternalhit|preview|lighthouse", re.I)


def _canal_de(texto: str) -> str:
    t = texto.lower()
    partes = set(re.split(r"[^a-z0-9]+", t))
    for claves, canal in _FUENTES:
        if any(c in partes or (len(c) > 3 and c in t) for c in claves):
            return canal
    return ""


def clasificar(query: str, referer: str, host: str) -> dict | None:
    """Origen de una visita, o None si no trae información nueva (visita directa o interna)."""
    q = {k: v[0] for k, v in parse_qs(query or "").items() if v}
    utm = {k: q.get(f"utm_{k}", "").strip()[:80] for k in ("source", "medium", "campaign")}
    ref_host = (urlparse(referer).hostname or "").lower().removeprefix("www.") if referer else ""
    propio = (host or "").lower().split(":")[0].removeprefix("www.")
    if utm["source"]:
        ia = ia_de(utm["source"])
        if ia:
            return {"canal": "ia", "fuente": ia, "medio": "organico", "campana": utm["campaign"]}
        canal = _canal_de(utm["source"]) or "otros_sitios"
        if canal == "facebook" and "instagram" in ref_host:
            canal = "instagram"
        medio = "pagado" if utm["medium"].lower() in _PAGADO else "organico"
        return {"canal": canal, "fuente": utm["source"], "medio": medio, "campana": utm["campaign"]}
    for param, canal in (("gclid", "google"), ("fbclid", "facebook"), ("ttclid", "tiktok")):
        if q.get(param):
            if canal == "facebook" and "instagram" in ref_host:
                canal = "instagram"
            # fbclid también llega en publicaciones normales; gclid y ttclid son de anuncios.
            medio = "organico" if param == "fbclid" else "pagado"
            return {"canal": canal, "fuente": ref_host or param, "medio": medio, "campana": ""}
    if ref_host and ref_host != propio and not ref_host.endswith("." + propio):
        ia = ia_de(ref_host)
        if ia:
            return {"canal": "ia", "fuente": ia, "medio": "organico", "campana": ""}
        canal = _canal_de(ref_host) or "otros_sitios"
        return {"canal": canal, "fuente": ref_host[:80], "medio": "organico", "campana": ""}
    return None


def leer(cookies: dict) -> dict:
    """Origen guardado en la cookie, o el de una visita directa."""
    try:
        d = json.loads(unquote(cookies.get(COOKIE, "")))
        if isinstance(d, dict) and d.get("canal") in CANALES:
            return {k: str(d.get(k, ""))[:80] for k in ("canal", "fuente", "medio", "campana")}
    except ValueError:
        pass
    return {"canal": "directo", "fuente": "", "medio": "", "campana": ""}


class OrigenVisita:
    """Middleware: si la visita trae utm, un clic de anuncio o viene de otro sitio, actualiza la cookie."""

    OMITIR = ("/static", "/media", "/tienda/", "/admin", "/api", "/e/", "/favicon", "/robots.txt", "/sitemap")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "GET" or scope["path"].startswith(self.OMITIR):
            return await self.app(scope, receive, send)
        h = {k: v.decode("latin-1") for k, v in scope.get("headers", [])
             if k in (b"referer", b"host", b"user-agent")}
        if _BOTS.search(h.get(b"user-agent", "")):
            return await self.app(scope, receive, send)
        o = clasificar(scope.get("query_string", b"").decode("latin-1"), h.get(b"referer", ""), h.get(b"host", ""))
        if not o:
            return await self.app(scope, receive, send)
        o["fecha"] = int(time.time())
        valor = quote(json.dumps(o, separators=(",", ":")), safe="")
        cookie = f"{COOKIE}={valor}; Path=/; Max-Age={DURACION}; SameSite=Lax".encode()

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                msg = dict(msg, headers=[*msg.get("headers", []), (b"set-cookie", cookie)])
            await send(msg)

        await self.app(scope, receive, enviar)
