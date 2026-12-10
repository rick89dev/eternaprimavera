"""Leer y guardar ajustes (tabla Ajuste). Igual que en Eterlabs; en ReyBasar vivían en envia.py."""
from .db import Ajuste


def _ajuste(db, clave: str, defecto: str = "") -> str:
    a = db.get(Ajuste, clave)
    return a.valor if a and a.valor is not None else defecto


def guardar_ajuste(db, clave: str, valor: str) -> None:
    a = db.get(Ajuste, clave)
    if a is None:
        db.add(Ajuste(clave=clave, valor=valor))
    else:
        a.valor = valor


def token_meta(db) -> str:
    """Token para leer métricas de Facebook e Instagram y el catálogo: el guardado en Configuración
    o el token de la página del .env (FB_PAGE_TOKEN), que también sirve para leer sus métricas."""
    from . import config
    return _ajuste(db, "fb_token").strip() or config.FB_PAGE_TOKEN


def pagina_fb(db) -> str:
    """ID de la página de Facebook: el de Configuración o el del .env."""
    import re
    from . import config
    return re.sub(r"\D", "", _ajuste(db, "fb_pagina_id")) or config.FB_PAGE_ID
