"""Lectura de Google Analytics 4 (API de datos de GA4) para Admin → Métricas.

Se conecta con una cuenta de servicio de Google Cloud (archivo JSON) que tiene acceso de
"Lector" a la propiedad de GA4. El JSON y el número de propiedad se capturan en el admin.
No usa librerías de Google: firma el JWT con pyjwt y llama la API REST con httpx.
"""
import json
import time

import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://analyticsdata.googleapis.com/v1beta/properties/{}:runReport"
ALCANCE = "https://www.googleapis.com/auth/analytics.readonly"
CACHE_SEG = 30 * 60  # los números de GA4 no cambian minuto a minuto; evita lentitud y límites de uso

_tokens: dict = {}
_cache: dict = {}


class ErrorGA(RuntimeError):
    pass


def leer_credenciales(texto: str) -> dict:
    """Valida el JSON de la cuenta de servicio y regresa sus datos."""
    try:
        d = json.loads(texto)
    except ValueError:
        raise ErrorGA("El archivo de la cuenta de servicio no es un JSON válido.")
    if d.get("type") != "service_account" or not d.get("client_email") or not d.get("private_key"):
        raise ErrorGA("Ese JSON no es de una cuenta de servicio (debe traer client_email y private_key).")
    return d


def _token(cred: dict, alcance: str = ALCANCE) -> str:
    """Token de acceso de la cuenta de servicio (la misma sirve para GA4 y Search Console)."""
    llave = (cred["client_email"], alcance)
    guardado = _tokens.get(llave)
    if guardado and guardado[1] > time.time() + 60:
        return guardado[0]
    import jwt  # pyjwt[crypto]
    ahora = int(time.time())
    try:
        firma = jwt.encode({"iss": cred["client_email"], "scope": alcance, "aud": TOKEN_URL,
                            "iat": ahora, "exp": ahora + 3600}, cred["private_key"], algorithm="RS256",
                           headers={"kid": cred.get("private_key_id", "")})
    except Exception as e:  # llave dañada o incompleta
        raise ErrorGA(f"No se pudo firmar con la llave de la cuenta de servicio ({e}).")
    r = httpx.post(TOKEN_URL, timeout=20, data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": firma})
    d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400 or "access_token" not in d:
        raise ErrorGA("Google rechazó la cuenta de servicio: " + str(d.get("error_description") or d.get("error") or r.status_code))
    _tokens[llave] = (d["access_token"], ahora + int(d.get("expires_in", 3600)))
    return d["access_token"]


def reporte(cred: dict, propiedad: str, desde: str, hasta: str, metricas: list[str],
            dimensiones: list[str] | None = None, filtro: dict | None = None,
            orden: str | None = None, limite: int = 50) -> list[dict]:
    """Corre un reporte y regresa filas como diccionarios {dimension: valor, metrica: número}."""
    cuerpo = {"dateRanges": [{"startDate": desde, "endDate": hasta}],
              "metrics": [{"name": m} for m in metricas], "limit": limite}
    if dimensiones:
        cuerpo["dimensions"] = [{"name": d} for d in dimensiones]
    if filtro:
        cuerpo["dimensionFilter"] = filtro
    if orden:
        cuerpo["orderBys"] = [{"metric": {"metricName": orden}, "desc": True}]
    clave = (propiedad, json.dumps(cuerpo, sort_keys=True))
    if clave in _cache and _cache[clave][0] > time.time():
        return _cache[clave][1]
    r = httpx.post(API.format(propiedad), json=cuerpo, timeout=30,
                   headers={"Authorization": f"Bearer {_token(cred)}"})
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        msg = (d.get("error") or {}).get("message") or f"Error {r.status_code}"
        if r.status_code == 403:
            msg = ("La cuenta de servicio no tiene acceso a esa propiedad. En Analytics → Administrar → "
                   "Administración de acceso a la propiedad, agrega su correo como Lector. (" + msg + ")")
        raise ErrorGA(msg)
    dims = [h["name"] for h in d.get("dimensionHeaders", [])]
    mets = [h["name"] for h in d.get("metricHeaders", [])]
    filas = []
    for fila in d.get("rows", []):
        f = {n: v["value"] for n, v in zip(dims, fila.get("dimensionValues", []))}
        for n, v in zip(mets, fila.get("metricValues", [])):
            try:
                f[n] = float(v["value"])
            except (TypeError, ValueError):
                f[n] = 0.0
        filas.append(f)
    _cache[clave] = (time.time() + CACHE_SEG, filas)
    return filas


def en_lista(dimension: str, valores: list[str]) -> dict:
    return {"filter": {"fieldName": dimension, "inListFilter": {"values": valores}}}


def coincide(dimension: str, regex: str) -> dict:
    """Filtro por expresión regular (RE2) en una dimensión, p. ej. la fuente de la sesión."""
    return {"filter": {"fieldName": dimension, "stringFilter": {"matchType": "PARTIAL_REGEXP", "value": regex}}}


def limpiar_cache() -> None:
    _cache.clear()
    _tokens.clear()
