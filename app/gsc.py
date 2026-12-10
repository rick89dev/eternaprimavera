"""Lectura de Google Search Console para Admin → Métricas (fase 2, dic 2026).

Usa la MISMA cuenta de servicio que Google Analytics (app/ga4.py): solo hay que agregar su correo
como usuario del sitio en Search Console. El sitio se detecta solo (la propiedad que contenga
reybasar.mx) o se captura a mano en el admin (p. ej. sc-domain:reybasar.mx).
Search Console publica los datos con 2 o 3 días de retraso.
"""
import json
import time
from urllib.parse import quote

import httpx

from .ga4 import ErrorGA, _token

ALCANCE = "https://www.googleapis.com/auth/webmasters.readonly"
API = "https://www.googleapis.com/webmasters/v3"
CACHE_SEG = 60 * 60
_cache: dict = {}


def _pedir(cred: dict, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
    clave = (metodo, ruta, json.dumps(cuerpo, sort_keys=True))
    if clave in _cache and _cache[clave][0] > time.time():
        return _cache[clave][1]
    r = httpx.request(metodo, API + ruta, json=cuerpo, timeout=30,
                      headers={"Authorization": f"Bearer {_token(cred, ALCANCE)}"})
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        msg = (d.get("error") or {}).get("message") or f"Error {r.status_code}"
        if r.status_code == 403:
            msg = ("La cuenta de servicio no tiene acceso al sitio en Search Console (agrégala como usuario) "
                   "o falta habilitar la Search Console API en Google Cloud. (" + msg + ")")
        raise ErrorGA(msg)
    _cache[clave] = (time.time() + CACHE_SEG, d)
    return d


def sitios(cred: dict) -> list[str]:
    return [s["siteUrl"] for s in _pedir(cred, "GET", "/sites").get("siteEntry", [])
            if s.get("permissionLevel") != "siteUnverifiedUser"]


def elegir_sitio(cred: dict, guardado: str, dominio: str) -> str:
    if guardado:
        return guardado
    lista = sitios(cred)
    for preferido in (f"sc-domain:{dominio}", f"https://{dominio}/", f"https://www.{dominio}/"):
        if preferido in lista:
            return preferido
    con = [s for s in lista if dominio in s]
    if not con:
        raise ErrorGA(f"La cuenta de servicio no ve ningún sitio de {dominio} en Search Console. "
                      "Agrega su correo como usuario en Search Console → Configuración → Usuarios y permisos.")
    return con[0]


def consulta(cred: dict, sitio: str, desde: str, hasta: str, dimensiones: list[str] | None = None,
             limite: int = 10) -> list[dict]:
    cuerpo = {"startDate": desde, "endDate": hasta, "rowLimit": limite}
    if dimensiones:
        cuerpo["dimensions"] = dimensiones
    d = _pedir(cred, "POST", f"/sites/{quote(sitio, safe='')}/searchAnalytics/query", cuerpo)
    filas = []
    for f in d.get("rows", []):
        fila = {dim: k for dim, k in zip(dimensiones or [], f.get("keys", []))}
        fila.update(clics=int(f.get("clicks", 0)), impresiones=int(f.get("impressions", 0)),
                    ctr=round(100 * f.get("ctr", 0), 1), posicion=round(f.get("position", 0), 1))
        filas.append(fila)
    return filas


def limpiar_cache() -> None:
    _cache.clear()
