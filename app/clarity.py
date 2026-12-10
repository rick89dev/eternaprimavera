"""Microsoft Clarity para Admin → Métricas: cómo navega la gente en la tienda.

Clarity (gratis) graba sesiones y hace mapas de calor. Aquí se usa para dos cosas:
1. Cargar su etiqueta en la tienda (base.html) con el ID de proyecto que se captura en el admin.
2. Leer su API de exportación (Settings → Data export → token) para mostrar en Métricas
   sesiones, clics de enojo, clics muertos, regresos rápidos y qué tanto bajan en la página.

Su API solo entrega las últimas 24-72 horas y permite 10 consultas al día por proyecto, así que
una vez al día (bucle en main.py) se guarda una foto del día anterior en la tabla clarity_dias y
Métricas suma las fotos del periodo. Los nombres de métricas de Clarity se leen sin importar
mayúsculas ni espacios, y la respuesta original se guarda para revisar si Clarity cambia algo.
"""
import json
import re
from datetime import date, datetime, timedelta

import httpx

from .db import ClarityDia, SessionLocal
from .ajustes import _ajuste

API = "https://www.clarity.ms/export-data/api/v1/project-live-insights"
CADA_HORAS = 20  # una foto al día (con margen); usa 2 de las 10 consultas diarias


class ErrorClarity(RuntimeError):
    pass


def proyecto_id(db) -> str:
    """ID del proyecto de Clarity (p. ej. 'abcd1234ef'). Vacío = la tienda no carga Clarity."""
    return re.sub(r"[^a-z0-9]", "", _ajuste(db, "clarity_proyecto").lower())[:20]


def token(db) -> str:
    return _ajuste(db, "clarity_token").strip()


def _clave(texto: str) -> str:
    return re.sub(r"[^a-z]", "", (texto or "").lower())


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return 0.0


def _campo(fila: dict, *nombres) -> float:
    claves = {_clave(k): v for k, v in fila.items()}
    for n in nombres:
        if _clave(n) in claves:
            return _num(claves[_clave(n)])
    return 0.0


def consultar(tok: str, dimension: str = "") -> list:
    params = {"numOfDays": 1}
    if dimension:
        params["dimension1"] = dimension
    try:
        r = httpx.get(API, params=params, timeout=30,
                      headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    except httpx.HTTPError as e:
        raise ErrorClarity(f"No se pudo conectar con Clarity ({e.__class__.__name__}).")
    if r.status_code == 401:
        raise ErrorClarity("Clarity rechazó el token (no existe o ya expiró). Genera otro en Settings → Data export.")
    if r.status_code == 403:
        raise ErrorClarity("Ese token no tiene permiso para este proyecto de Clarity.")
    if r.status_code == 429:
        raise ErrorClarity("Clarity: se acabaron las 10 consultas del día; se reintenta mañana.")
    if r.status_code >= 400:
        raise ErrorClarity(f"Clarity respondió con error {r.status_code}: {r.text[:200]}")
    try:
        d = r.json()
    except ValueError:
        raise ErrorClarity("Clarity respondió algo que no es JSON.")
    return d if isinstance(d, list) else []


def _metricas(respuesta: list) -> dict:
    """{nombre normalizado: lista de filas 'information'}."""
    return {_clave(m.get("metricName", "")): m.get("information") or [] for m in respuesta if isinstance(m, dict)}


def resumir(general: list, por_url: list) -> dict:
    """Resumen de un día con lo que importa para el embudo."""
    m = _metricas(general)
    trafico = (m.get("traffic") or [{}])[0]
    sesiones = _campo(trafico, "totalSessionCount")

    def problema(nombre: str) -> dict:
        fila = (m.get(nombre) or [{}])[0]
        pct = _campo(fila, "sessionsWithMetricPercentage")
        return {"sesiones_pct": round(pct, 1), "total": int(_campo(fila, "subTotal", "sessionsCount"))}

    res = {
        "sesiones": int(sesiones),
        "sesiones_bot": int(_campo(trafico, "totalBotSessionCount")),
        "usuarios": int(_campo(trafico, "distinctUserCount", "distantUserCount")),
        "paginas_por_sesion": round(_campo(trafico, "pagesPerSessionPercentage"), 2),
        "scroll_promedio": round(_campo((m.get("scrolldepth") or [{}])[0], "averageScrollDepth"), 1),
        "tiempo_activo_seg": int(_campo((m.get("engagementtime") or [{}])[0], "activeTime")),
        "tiempo_total_seg": int(_campo((m.get("engagementtime") or [{}])[0], "totalTime")),
        "clics_enojo": problema("rageclickcount"),
        "clics_muertos": problema("deadclickcount"),
        "regresos_rapidos": problema("quickbackclick"),
        "scroll_excesivo": problema("excessivescroll"),
        "clics_con_error": problema("errorclickcount"),
        "errores_js": problema("scripterrorcount"),
        "paginas_problema": [],
    }
    # Páginas con más clics de enojo o muertos (consulta con dimensión URL)
    pu = _metricas(por_url)
    paginas: dict = {}
    for nombre, etiqueta in (("rageclickcount", "enojo"), ("deadclickcount", "muertos"), ("quickbackclick", "regresos")):
        for fila in pu.get(nombre, []):
            url = next((v for k, v in fila.items() if _clave(k) == "url"), "")
            n = int(_campo(fila, "subTotal", "sessionsCount"))
            if url and n:
                paginas.setdefault(url, {"url": url, "enojo": 0, "muertos": 0, "regresos": 0})[etiqueta] += n
    res["paginas_problema"] = sorted(paginas.values(), key=lambda p: -(p["enojo"] * 3 + p["muertos"] + p["regresos"]))[:10]
    return res


def tomar_foto(db, forzar: bool = False) -> str:
    """Guarda la foto de ayer si toca. Regresa '' o un mensaje de error."""
    tok = token(db)
    if not tok or not proyecto_id(db):
        return ""
    ayer = (date.today() - timedelta(days=1)).isoformat()
    actual = db.get(ClarityDia, ayer)
    if actual and not forzar:
        return ""
    ultima = db.query(ClarityDia).order_by(ClarityDia.creado.desc()).first()
    if not forzar and ultima and ultima.creado > datetime.now() - timedelta(hours=CADA_HORAS):
        return ""
    try:
        general = consultar(tok)
        try:
            por_url = consultar(tok, "URL")
        except ErrorClarity:
            por_url = []
    except ErrorClarity as e:
        return str(e)
    fila = actual or ClarityDia(fecha=ayer)
    fila.datos = json.dumps(resumir(general, por_url), ensure_ascii=False)
    fila.crudo = json.dumps({"general": general, "por_url": por_url}, ensure_ascii=False)[:200000]
    fila.creado = datetime.now()
    db.merge(fila)
    from .ajustes import guardar_ajuste
    guardar_ajuste(db, "clarity_error", "")
    db.commit()
    return ""


def resumen_periodo(db, desde: date, hasta: date) -> dict | None:
    """Suma las fotos diarias del periodo. None si no hay ninguna."""
    filas = db.query(ClarityDia).filter(ClarityDia.fecha >= desde.isoformat(), ClarityDia.fecha <= hasta.isoformat()).all()
    dias = [json.loads(f.datos or "{}") for f in filas]
    if not dias:
        return None
    ses = sum(d.get("sesiones", 0) for d in dias)

    def prom(campo):  # promedio ponderado por sesiones
        return round(sum(d.get(campo, 0) * d.get("sesiones", 0) for d in dias) / ses, 1) if ses else 0

    def prob(campo):
        total = sum(d.get(campo, {}).get("total", 0) for d in dias)
        pct = round(sum(d.get(campo, {}).get("sesiones_pct", 0) * d.get("sesiones", 0) for d in dias) / ses, 1) if ses else 0
        return {"sesiones_pct": pct, "total": total}

    paginas: dict = {}
    for d in dias:
        for p in d.get("paginas_problema", []):
            x = paginas.setdefault(p["url"], {"url": p["url"], "enojo": 0, "muertos": 0, "regresos": 0})
            for k in ("enojo", "muertos", "regresos"):
                x[k] += p.get(k, 0)
    return {
        "dias_con_datos": len(dias),
        "sesiones": ses,
        "usuarios": sum(d.get("usuarios", 0) for d in dias),
        "paginas_por_sesion": prom("paginas_por_sesion"),
        "scroll_promedio": prom("scroll_promedio"),
        "tiempo_activo_seg": round(sum(d.get("tiempo_activo_seg", 0) for d in dias) / len(dias)),
        "clics_enojo": prob("clics_enojo"),
        "clics_muertos": prob("clics_muertos"),
        "regresos_rapidos": prob("regresos_rapidos"),
        "scroll_excesivo": prob("scroll_excesivo"),
        "errores_js": prob("errores_js"),
        "paginas_problema": sorted(paginas.values(), key=lambda p: -(p["enojo"] * 3 + p["muertos"] + p["regresos"]))[:10],
    }


def crudo_ultimo(db) -> str:
    f = db.query(ClarityDia).order_by(ClarityDia.creado.desc()).first()
    return f.crudo if f else ""


async def bucle_diario() -> None:
    """Cada hora revisa si falta la foto de ayer (un solo worker, ver reybasar.service)."""
    import asyncio
    await asyncio.sleep(60)
    while True:
        def _una():
            db = SessionLocal()
            try:
                err = tomar_foto(db)
                if err:
                    from .ajustes import guardar_ajuste
                    guardar_ajuste(db, "clarity_error", err[:300])
                    db.commit()
            finally:
                db.close()
        try:
            await asyncio.to_thread(_una)
        except Exception:
            pass
        await asyncio.sleep(3600)
