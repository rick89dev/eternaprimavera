"""Claves e IDs que se capturan en Admin › Configuración (copiado de ReyBasar y Eterlabs).

Si en el admin no se ha guardado nada, se usa el valor del servidor (.env), para no romper lo que ya
funcionaba. Un valor vacío guardado a propósito apaga la función (p. ej. Analytics).
Se leen desde partes sin sesión de base de datos (plantillas, IA, marketing), por eso cada función
abre la suya y guarda el resultado 30 s en memoria.
"""
import time

from . import config

_cache: dict = {}
OPENAI_SERVIDOR = config.OPENAI_API_KEY      # la del .env, como respaldo
FB_PAGE_ID_SERVIDOR = config.FB_PAGE_ID
FB_PAGE_TOKEN_SERVIDOR = config.FB_PAGE_TOKEN
IA_MODELO_SERVIDOR = config.IA_MODELO
WHATSAPP_SERVIDOR = config.WHATSAPP


def _leer(clave: str, defecto: str) -> str:
    ahora = time.time()
    c = _cache.get(clave)
    if c and ahora - c[0] < 30:
        return c[1]
    try:
        from .db import Ajuste, SessionLocal
        with SessionLocal() as db:
            a = db.get(Ajuste, clave)
            valor = a.valor if a is not None and a.valor is not None else defecto
    except Exception:  # noqa: BLE001  base aún sin tabla: lo del servidor
        valor = defecto
    valor = (valor or "").strip()
    _cache[clave] = (ahora, valor)
    return valor


def limpiar() -> None:
    _cache.clear()


def openai() -> str:
    """Clave de OpenAI: fichas con IA, Marketing y Menciones en IA."""
    return _leer("openai_clave", OPENAI_SERVIDOR)


def aplicar() -> None:
    """Copia a `config` las claves vigentes (admin o .env), que es donde las lee el resto del código.
    Se llama al arrancar y cada vez que se guarda Configuración."""
    limpiar()
    config.OPENAI_API_KEY = openai()
    config.IA_MODELO = _leer("ia_modelo", IA_MODELO_SERVIDOR) or IA_MODELO_SERVIDOR
    config.FB_PAGE_ID = _leer("fb_pagina_id", FB_PAGE_ID_SERVIDOR)
    config.FB_PAGE_TOKEN = _leer("fb_page_token", FB_PAGE_TOKEN_SERVIDOR)
    config.WHATSAPP = whatsapp()   # botones de WhatsApp de la tienda (cfg.WHATSAPP en las plantillas)


aplicar_openai = aplicar   # nombre que usan los módulos copiados de ReyBasar


def ga_id() -> str:
    """ID de medición de Google Analytics 4 (G-...). Vacío = sin Analytics."""
    return _leer("ga_id", config.GA_ID)


def gtm_id() -> str:
    """Contenedor de Google Tag Manager; solo se carga si está encendido."""
    return _leer("gtm_id", config.GTM_ID) if _leer("gtm_activo", "1" if config.GTM_ID else "") == "1" else ""


def clarity_id() -> str:
    return _leer("clarity_proyecto", "")


def verificacion() -> str:
    """Código de la meta google-site-verification (Search Console)."""
    return _leer("google_verificacion", "")


def pixel_id() -> str:
    """ID del Pixel de Meta; vacío = no se carga."""
    return _leer("fb_pixel_id", config.FB_PIXEL_ID)


def whatsapp() -> str:
    """Número de WhatsApp de la tienda (52 + 10 dígitos): el de Configuración o el de tienda.toml."""
    return _leer("whatsapp", WHATSAPP_SERVIDOR)
