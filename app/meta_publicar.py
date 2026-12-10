"""Publicar en la página de Facebook y en Instagram de la tienda (Admin › Marketing).

Copiado de ReyBasar (dic 2026) y adaptado:
- Tokens a probar: el de usuario del sistema guardado en Configuración › Catálogo de Facebook (con él se pide el
  de la página) y el de la página de Configuración › Facebook e Instagram (o del .env).
- Página: la de Configuración › Facebook e Instagram. Instagram: la cuenta elegida ahí o la ligada a la página.
- Instagram descarga la imagen de una URL pública (JPEG): https://dominio/media/marketing/...
"""
from __future__ import annotations

import asyncio
import logging
import re

import httpx

from . import config, meta_metricas
from .ajustes import _ajuste, pagina_fb

log = logging.getLogger("tienda.meta")
PERMISO = (10, 190, 200)            # códigos de Meta: sin permiso o token vencido


class ErrorMeta(Exception):
    pass


def pagina_id(db) -> str:
    return re.sub(r"\D", "", pagina_fb(db) or "") or config.FB_PAGE_ID


def tokens(db) -> list[str]:
    """Tokens de página a probar, en orden: el que sale del usuario del sistema y el de la página."""
    from .facebook_catalogo import token_propio
    lista = []
    sistema = token_propio(db)
    if sistema:
        try:
            lista.append(meta_metricas.token_pagina(sistema, pagina_id(db)))
        except Exception:
            pass
    if config.FB_PAGE_TOKEN and config.FB_PAGE_TOKEN not in lista:
        lista.append(config.FB_PAGE_TOKEN)
    return [t for t in lista if t]


def listo(db) -> bool:
    """Hay con qué publicar (sin llamar a Meta: se usa al pintar las páginas)."""
    from .facebook_catalogo import token_propio
    return bool(token_propio(db) or config.FB_PAGE_TOKEN)


def _error(r: httpx.Response) -> tuple[int | None, str]:
    try:
        e = r.json().get("error") or {}
    except ValueError:
        e = {}
    return e.get("code"), e.get("error_user_msg") or e.get("message") or r.text[:200]


async def publicar_facebook(db, mensaje: str, imagen: bytes, nombre: str) -> str:
    """Sube la imagen con su texto a la página. Devuelve el id del post."""
    pagina, lista = pagina_id(db), tokens(db)
    if not lista:
        raise ErrorMeta("Falta conectar la página en Configuración › Facebook e Instagram.")
    ultimo = ""
    for tk in lista:
        async with httpx.AsyncClient(timeout=90) as c:
            r = await c.post(f"{config.FB_GRAPH}/{pagina}/photos",
                             data={"message": mensaje, "published": "true", "access_token": tk},
                             files={"source": (nombre, imagen, "image/jpeg")})
        d = r.json() if r.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else {}
        if r.status_code == 200 and (d.get("post_id") or d.get("id")):
            return d.get("post_id") or f"{pagina}_{d['id']}"
        codigo, ultimo = _error(r)
        if codigo not in PERMISO:   # error que no se arregla con otro token
            break
    raise ErrorMeta(f"Facebook: {ultimo}")


async def cuenta_instagram(db, tk: str) -> str:
    """ID de la cuenta de Instagram profesional: la elegida en Configuración o la ligada a la página."""
    guardada = re.sub(r"\D", "", _ajuste(db, "ig_cuenta_id", ""))
    if guardada:
        return guardada
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{config.FB_GRAPH}/{pagina_id(db)}",
                            params={"fields": "instagram_business_account", "access_token": tk})
        return ((r.json().get("instagram_business_account") or {}).get("id")) or ""
    except (httpx.HTTPError, ValueError):
        return ""


async def _publicar_ig(c: httpx.AsyncClient, ig: str, tk: str, caption: str, imagen_url: str) -> dict:
    r = await c.post(f"{config.FB_GRAPH}/{ig}/media", data={"image_url": imagen_url, "caption": caption, "access_token": tk})
    if r.status_code >= 400 or "id" not in r.json():
        codigo, msg = _error(r)
        return {"ok": False, "codigo": codigo, "error": msg or "Instagram no aceptó la imagen."}
    contenedor = r.json()["id"]
    for _ in range(15):   # Meta procesa la imagen; normalmente tarda unos segundos
        e = (await c.get(f"{config.FB_GRAPH}/{contenedor}", params={"fields": "status_code", "access_token": tk})).json()
        if e.get("status_code") == "FINISHED":
            break
        if e.get("status_code") == "ERROR":
            return {"ok": False, "codigo": None, "error": "Instagram no pudo procesar la imagen."}
        await asyncio.sleep(2)
    r = await c.post(f"{config.FB_GRAPH}/{ig}/media_publish", data={"creation_id": contenedor, "access_token": tk})
    if r.status_code >= 400 or "id" not in r.json():
        codigo, msg = _error(r)
        return {"ok": False, "codigo": codigo, "error": msg or "No se pudo publicar en Instagram."}
    post = r.json()["id"]
    enlace = (await c.get(f"{config.FB_GRAPH}/{post}", params={"fields": "permalink", "access_token": tk})).json()
    return {"ok": True, "id": post, "permalink": enlace.get("permalink", "")}


async def publicar_instagram(db, caption: str, imagen_url: str) -> tuple[str, str]:
    """Publica una foto en Instagram. Devuelve (id, enlace)."""
    lista = tokens(db)
    if not lista:
        raise ErrorMeta("Falta conectar la página en Configuración › Facebook e Instagram.")
    ultimo = "No encontré la cuenta de Instagram: elígela en Configuración › Facebook e Instagram."
    for tk in lista:
        ig = await cuenta_instagram(db, tk)
        if not ig:
            continue
        async with httpx.AsyncClient(timeout=60) as c:
            r = await _publicar_ig(c, ig, tk, caption, imagen_url)
        if r["ok"]:
            log.info("Instagram: publicado %s", r["id"])
            return r["id"], r["permalink"]
        ultimo = r["error"]
        if r["codigo"] not in PERMISO:
            break
    raise ErrorMeta(f"Instagram: {ultimo}")


def revisar_instagram(db) -> tuple[str, str]:
    """Para el diagnóstico de Métricas, sin publicar nada: ¿algún token puede publicar en Instagram?
    Devuelve (ok | falta | corregir, detalle). Consulta el límite de publicaciones, que pide instagram_content_publish."""
    lista = tokens(db)
    if not lista:
        return "falta", "Falta conectar la página en Configuración › Facebook e Instagram."
    ultimo, permiso = "", False
    for tk in lista:
        try:
            ig = re.sub(r"\D", "", _ajuste(db, "ig_cuenta_id", "")) or ((httpx.get(
                f"{config.FB_GRAPH}/{pagina_id(db)}", params={"fields": "instagram_business_account", "access_token": tk},
                timeout=20).json().get("instagram_business_account") or {}).get("id") or "")
            if not ig:
                ultimo = "No encuentro la cuenta de Instagram: elígela en Configuración › Facebook e Instagram."
                continue
            r = httpx.get(f"{config.FB_GRAPH}/{ig}/content_publishing_limit", timeout=20,
                          params={"fields": "quota_usage,config", "access_token": tk})
        except (httpx.HTTPError, ValueError) as e:
            ultimo = f"No se pudo conectar con Meta ({type(e).__name__})."
            continue
        if r.status_code < 400:
            d = (r.json().get("data") or [{}])[0]
            usadas, limite = d.get("quota_usage", 0), (d.get("config") or {}).get("quota_total", 50)
            return "ok", f"Marketing puede publicar en Instagram ({usadas} de {limite} publicaciones permitidas en 24 h)."
        codigo, ultimo = _error(r)
        permiso = permiso or codigo in PERMISO
    if permiso:
        return "corregir", ("Al token de Meta le falta el permiso instagram_content_publish: agrégalo al token "
                            f"y genéralo otra vez. Meta dice: {ultimo}")
    return "corregir", ultimo or "No se pudo comprobar si se puede publicar en Instagram."
