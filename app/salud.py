"""Admin › Métricas: ¿estamos midiendo bien? Revisa cada servicio externo y dice qué falta configurar o corregir.

No basta con que un campo esté lleno: se comprueba la configuración (la etiqueta está en el sitio, el G- es de la
propiedad que se lee, Tag Manager está publicado, Meta reconoce el Pixel...). Que en un rato no haya visitas NO es
error: solo se informa. Cada revisión da: ok | falta | corregir, con el enlace para arreglarla.
Copiado de Eterlabs (app/salud.py); igual al de ReyBasar.
"""
from __future__ import annotations

import time
import httpx

from . import claves, config, ga4

_cache: dict = {}
CACHE_SEG = 600
CONFIG = "/admin/configuracion/"


def limpiar_cache() -> None:
    _cache.clear()


def _guardado(clave, fn):
    if clave in _cache and _cache[clave][0] > time.time():
        return _cache[clave][1]
    try:
        v = fn()
    except Exception as e:  # noqa: BLE001  la revisión nunca tumba la página
        v = ("error", f"{type(e).__name__}: {e}"[:300])
    _cache[clave] = (time.time() + CACHE_SEG, v)
    return v


def _item(nombre: str, estado: str, detalle: str, seccion: str = "") -> dict:
    return {"nombre": nombre, "estado": estado, "detalle": detalle, "enlace": CONFIG + seccion if seccion else ""}


def _aviso(r: dict, prefijo: str) -> str:
    return next((a for a in r.get("avisos", []) if a.startswith(prefijo)), "")


# ---------------------------------------------------------------- comprobaciones con Google
def _flujos_ga(cred: dict, prop: str) -> tuple[str, list[str] | str]:
    """IDs de medición (G-...) de la propiedad, con la Analytics Admin API."""
    r = httpx.get(f"https://analyticsadmin.googleapis.com/v1beta/properties/{prop}/dataStreams", timeout=20,
                  headers={"Authorization": f"Bearer {ga4._token(cred)}"})
    d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400:
        msg = (d.get("error") or {}).get("message", f"Error {r.status_code}")
        if "has not been used" in msg or "disabled" in msg.lower():
            return "api", msg
        return "error", msg
    return "ok", [s["webStreamData"]["measurementId"] for s in d.get("dataStreams", []) if s.get("webStreamData")]


def _tiempo_real(cred: dict, prop: str) -> float:
    """Usuarios activos en los últimos 30 minutos (aparece al instante; los reportes normales tardan horas)."""
    r = httpx.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runRealtimeReport", timeout=20,
                   json={"metrics": [{"name": "activeUsers"}]}, headers={"Authorization": f"Bearer {ga4._token(cred)}"})
    filas = (r.json() if r.status_code < 400 else {}).get("rows", [])
    return sum(float(f["metricValues"][0]["value"]) for f in filas)


def _visitas_recientes(cred: dict, prop: str) -> float:
    filas = ga4.reporte(cred, prop, "2daysAgo", "today", ["activeUsers"])
    total = sum(f.get("activeUsers", 0) for f in filas)
    return total or _tiempo_real(cred, prop)


def _html_sitio() -> str:
    """La página de inicio como la ve un visitante (sin sesión del admin), para comprobar qué etiquetas carga."""
    r = httpx.get(config.SITE_URL.rstrip("/") + "/", timeout=15, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (TiendaDiagnostico)"})
    return r.text if r.status_code == 200 else ""


def _en_sitio(valor: str) -> bool | None:
    """True/False si la etiqueta aparece en el sitio; None si no se pudo revisar (no se marca como error)."""
    html = _guardado("html", _html_sitio)
    if not isinstance(html, str) or not html:
        return None
    return valor in html


def _gtm_publicado(gtm: str) -> bool:
    """El contenedor existe y tiene una versión publicada (si no, Google responde 404)."""
    return httpx.get("https://www.googletagmanager.com/gtm.js", params={"id": gtm}, timeout=15).status_code == 200


# ---------------------------------------------------------------- revisión completa
def revisar(db, r: dict) -> list[dict]:
    from .metricas import conexion_ga  # evita import circular
    out = []

    # Google Analytics: etiqueta en el sitio + lectura de reportes + que coincidan + que lleguen datos
    ga = claves.ga_id()
    cred, prop = conexion_ga(db)
    if not ga:
        out.append(_item("Google Analytics", "falta", "Te falta configurar el ID de medición (G-…): sin él el sitio no cuenta visitas.",
                         "google-analytics"))
    elif not cred:
        out.append(_item("Google Analytics", "falta", "La etiqueta ya está en el sitio, pero te falta la cuenta de servicio (JSON) "
                         "o el ID de la propiedad para leer los reportes.", "google-analytics"))
    elif not r.get("google_analytics"):
        out.append(_item("Google Analytics", "corregir", _aviso(r, "Google Analytics") or "No se pudieron leer los reportes.",
                         "google-analytics"))
    else:
        estado, flujos = _guardado(("flujos", prop), lambda: _flujos_ga(cred, prop))
        if estado == "ok" and ga not in flujos:
            out.append(_item("Google Analytics", "corregir",
                             f"El sitio manda las visitas a {ga}, pero la propiedad {prop} tiene "
                             f"{', '.join(flujos) or 'ningún flujo web'}. Pon ese ID de medición.", "google-analytics"))
        elif _en_sitio(ga) is False:
            out.append(_item("Google Analytics", "corregir", f"{ga} está guardado, pero no aparece en el sitio: revisa que el servidor "
                             "esté actualizado.", "google-analytics"))
        elif estado == "api":
            out.append(_item("Google Analytics", "corregir", "No puedo comprobar que el ID de medición sea de esta propiedad: "
                             "habilita la «Google Analytics Admin API» en el proyecto de Google Cloud.", "google-analytics"))
        else:
            vis = _guardado(("vis", prop), lambda: _visitas_recientes(cred, prop))
            trafico = f"{int(vis)} visitantes en 48 h" if isinstance(vis, float) and vis else "sin visitas en las últimas 48 h (no es error)"
            donde = "instalado en el sitio" if _en_sitio(ga) else "configurado"
            out.append(_item("Google Analytics", "ok", f"{ga} {donde} y es de la propiedad {prop}; {trafico}."))

    # Search Console
    if not cred:
        out.append(_item("Search Console", "falta", "Te falta configurar la cuenta de servicio en Google Analytics (la usa también "
                         "Search Console).", "google-analytics"))
    elif r.get("search_console"):
        out.append(_item("Search Console", "ok", "Lee búsquedas, clics y posición."))
    else:
        out.append(_item("Search Console", "corregir", _aviso(r, "Search Console") or "No se pudo leer Search Console: agrega la "
                         "cuenta de servicio como usuario del sitio.", "search-console"))

    # Tag Manager
    gtm = claves.gtm_id()
    if not gtm:
        out.append(_item("Google Tag Manager", "falta", "Tag Manager está apagado o sin ID. Es opcional: solo hace falta si vas a "
                         "agregar etiquetas de otras plataformas.", "google-tag-manager"))
    else:
        pub = _guardado(("gtm", gtm), lambda: _gtm_publicado(gtm))
        if _en_sitio(gtm) is False:
            out.append(_item("Google Tag Manager", "corregir", f"{gtm} está guardado, pero no aparece en el sitio.", "google-tag-manager"))
        elif pub is True:
            out.append(_item("Google Tag Manager", "ok", f"{gtm} publicado y cargando en el sitio."))
        else:
            out.append(_item("Google Tag Manager", "corregir", f"{gtm} está en el sitio pero el contenedor no tiene una versión "
                             "publicada: en Tag Manager da clic en «Enviar» → «Publicar».", "google-tag-manager"))

    # Meta: Facebook, Instagram y Pixel
    redes = r.get("redes") or {}
    for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
        if k in redes:
            out.append(_item(nombre, "ok", "Métricas conectadas."))
        else:
            aviso = _aviso(r, nombre) or _aviso(r, "Facebook e Instagram")
            falta = "no están conectados" in aviso or not aviso
            out.append(_item(nombre, "falta" if falta else "corregir",
                             aviso or f"Te falta conectar {nombre} (token de Meta, página y cuenta).", "facebook-instagram"))
    px = claves.pixel_id()
    if not px:
        out.append(_item("Pixel de Meta", "falta", "Te falta configurar el Pixel de Meta.", "pixel-meta"))
    elif not (r.get("meta") or {}).get("pixel"):
        out.append(_item("Pixel de Meta", "corregir", _aviso(r, "El Pixel") or _aviso(r, "Pixel de Meta") or
                         "El Pixel está en el sitio, pero no se pudieron leer sus eventos.", "pixel-meta"))
    elif _en_sitio(f'fbq("init", "{px}")') is False:
        out.append(_item("Pixel de Meta", "corregir", f"El Pixel {px} está guardado, pero no aparece en el sitio.", "pixel-meta"))
    else:
        ultimo = r["meta"]["pixel"].get("ultimo_evento") or ""
        nota = f"último evento {ultimo}" if ultimo else "todavía no recibe su primer evento (llega con la primera visita)"
        donde = "instalado en el sitio" if _en_sitio(f'fbq("init", "{px}")') else "configurado"
        out.append(_item("Pixel de Meta", "ok", f"{px} {donde} y Meta lo reconoce; {nota}."))

    # Clarity
    if not claves.clarity_id():
        out.append(_item("Microsoft Clarity", "falta", "Te falta configurar Microsoft Clarity.", "clarity"))
    elif _aviso(r, "Microsoft Clarity: ") and not r.get("clarity"):
        out.append(_item("Microsoft Clarity", "corregir", _aviso(r, "Microsoft Clarity"), "clarity"))
    elif not r.get("clarity"):
        out.append(_item("Microsoft Clarity", "corregir", "Está en el sitio, pero falta el token de la API o todavía no hay foto diaria.",
                         "clarity"))
    else:
        out.append(_item("Microsoft Clarity", "ok", "Grabando sesiones y foto diaria guardada."))

    # Menciones en IA
    if r.get("menciones_ia") is None:
        out.append(_item("Menciones en IA", "falta", "Te falta configurar las claves de las IA (OpenAI, Perplexity o Gemini).",
                         "menciones-ia"))
    elif _aviso(r, "Menciones en IA"):
        out.append(_item("Menciones en IA", "corregir", _aviso(r, "Menciones en IA"), "menciones-ia"))
    else:
        out.append(_item("Menciones en IA", "ok", "Revisión semanal activa."))
    return out
