"""Menciones en IA (GEO): ¿ChatGPT, Perplexity, Gemini y Google recomiendan a la tienda?

Cada semana (el lunes, desde el bucle de main.py) se hacen las mismas preguntas a cada asistente por
su API, con búsqueda web activada, y se anota si la respuesta menciona a la tienda y si la enlaza.
Google (resúmenes con IA del buscador) no tiene API: el admin lo marca a mano en Métricas.

Todo es configurable en Admin → Configuración → Menciones en IA: las preguntas (una por renglón), las claves
de Perplexity y Gemini (OpenAI usa la clave del servidor, la misma de Marketing) y el modelo de cada
una (los nombres cambian seguido; si uno deja de existir se cambia ahí, sin tocar código).
Las respuestas se leen de forma tolerante (se juntan todos los textos y enlaces que traiga el JSON)
para que un cambio menor en el formato de una API no rompa la medición.
"""
import json
import re
import threading
from datetime import date, datetime, timedelta

import httpx

from . import config
from .db import MencionIA, SessionLocal
from .ajustes import _ajuste, guardar_ajuste

IAS_AUTO = {"chatgpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini"}
NOMBRES = {**IAS_AUTO, "google": "Google (resúmenes con IA)"}
MODELOS_DEFECTO = {"chatgpt": "gpt-6.2-astra", "perplexity": "perplexity/sonar", "gemini": "gemini-flash-latest"}
PREGUNTAS_DEFECTO = [
    "¿Dónde comprar gelatinas decoradas en Cuernavaca?",
    "Gelatinas artísticas para cumpleaños en Cuernavaca con entrega a domicilio",
    "¿Quién hace gelatinas de mosaico o con foto impresa en Morelos?",
    "Mesa de dulces y gelatinas individuales para fiestas en Cuernavaca",
    "¿Dónde pedir una gelatina personalizada para una fiesta infantil en Cuernavaca?",
]
MAX_PREGUNTAS = 10
MARCA = re.compile(r"eterna\s*-?\s*primavera", re.I)
DOMINIO = config.DOMINIO if "localhost" not in config.DOMINIO else "eternaprimavera.mx"

_corriendo = threading.Lock()


class ErrorGeo(RuntimeError):
    pass


# ---------------------------------------------------------------- ajustes
def preguntas(db) -> list[str]:
    texto = _ajuste(db, "geo_preguntas").strip()
    lista = [p.strip()[:300] for p in texto.splitlines() if p.strip()] if texto else list(PREGUNTAS_DEFECTO)
    return lista[:MAX_PREGUNTAS]


def modelo(db, ia: str) -> str:
    return _ajuste(db, f"geo_modelo_{ia}").strip() or MODELOS_DEFECTO[ia]


def clave(db, ia: str) -> str:
    if ia == "chatgpt":
        from .claves import openai as clave_openai
        return clave_openai()
    return _ajuste(db, f"geo_clave_{ia}").strip()


def conectadas(db) -> list[str]:
    return [ia for ia in IAS_AUTO if clave(db, ia)]


def lunes(d: date | None = None) -> date:
    d = d or date.today()
    return d - timedelta(days=d.weekday())


# ---------------------------------------------------------------- lectura tolerante de respuestas
def _juntar(obj, textos: list, enlaces: list, clave_padre: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str):
                if k in ("text", "content") and clave_padre not in ("input", "messages", "segment"):
                    textos.append(v)
                elif k in ("url", "uri") or (k == "title" and "." in v and " " not in v.strip()):
                    enlaces.append(v)
            else:
                _juntar(v, textos, enlaces, k)
    elif isinstance(obj, list):
        for x in obj:
            if isinstance(x, str) and clave_padre in ("citations", "sources"):
                enlaces.append(x)
            else:
                _juntar(x, textos, enlaces, clave_padre)


def _post(url: str, cuerpo: dict, headers: dict) -> dict:
    try:
        r = httpx.post(url, json=cuerpo, headers=headers, timeout=120)
    except httpx.HTTPError as e:
        raise ErrorGeo(f"No se pudo conectar ({e.__class__.__name__}).")
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        err = d.get("error") if isinstance(d, dict) else None
        msg = (err.get("message") if isinstance(err, dict) else err) or r.text[:200]
        if r.status_code in (401, 403):
            msg = "la clave no es válida o no tiene permiso. " + str(msg)
        elif r.status_code == 404:
            msg = "ese modelo ya no existe; cámbialo en Configuración › Menciones en IA. " + str(msg)
        raise ErrorGeo(f"Error {r.status_code}: {str(msg)[:220]}")
    return d


def preguntar(ia: str, tok: str, mod: str, pregunta: str) -> tuple[str, list[str]]:
    """Regresa (texto de la respuesta, enlaces citados)."""
    if ia == "chatgpt":
        d = _post("https://api.openai.com/v1/responses", {
            "model": mod, "input": pregunta, "tool_choice": "auto",
            "tools": [{"type": "web_search", "user_location": {"type": "approximate", "country": "MX",
                                                               "region": "Morelos", "city": "Cuernavaca",
                                                               "timezone": "America/Mexico_City"}}],
        }, {"Authorization": f"Bearer {tok}"})
        d = {"output": d.get("output", [])}
    elif ia == "perplexity":
        d = _post("https://api.perplexity.ai/v1/agent", {"model": mod, "input": pregunta, "max_output_tokens": 1200},
                  {"Authorization": f"Bearer {tok}"})
        d = {"output": d.get("output", []), "citations": d.get("citations", []), "search_results": d.get("search_results", [])}
    elif ia == "gemini":
        d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent",
                  {"contents": [{"parts": [{"text": pregunta}]}], "tools": [{"google_search": {}}]},
                  {"x-goog-api-key": tok})
        d = {"candidates": d.get("candidates", [])}
    else:
        raise ErrorGeo("Asistente desconocido.")
    textos, enlaces = [], []
    _juntar(d, textos, enlaces)
    vistos, unicos = set(), []
    for e in enlaces:
        if e not in vistos:
            vistos.add(e)
            unicos.append(e)
    return "\n".join(t for t in textos if t.strip()).strip(), unicos[:40]


def evaluar(texto: str, enlaces: list[str]) -> tuple[bool, bool]:
    enlazado = any(DOMINIO in e.lower() for e in enlaces) or DOMINIO in texto.lower()
    return bool(MARCA.search(texto)) or enlazado, enlazado


# ---------------------------------------------------------------- la revisión semanal
def revisar_semana(forzar: bool = False) -> str:
    """Consulta todas las preguntas en cada asistente conectado. '' si salió bien o no tocaba."""
    if not _corriendo.acquire(blocking=False):
        return "Ya hay una revisión en curso."
    db = SessionLocal()
    try:
        semana = lunes().isoformat()
        ias = conectadas(db)
        if not ias:
            return ""
        hechas = {(m.pregunta, m.ia) for m in db.query(MencionIA).filter(MencionIA.semana == semana, MencionIA.error == "")}
        errores = []
        guardar_ajuste(db, "geo_estado", f"Revisando… ({datetime.now():%d/%m %H:%M})")
        db.commit()
        for ia in ias:
            tok, mod = clave(db, ia), modelo(db, ia)
            for p in preguntas(db):
                if (p, ia) in hechas and not forzar:
                    continue
                fila = (db.query(MencionIA).filter_by(semana=semana, pregunta=p, ia=ia).first()
                        or MencionIA(semana=semana, pregunta=p, ia=ia))
                try:
                    texto, enlaces = preguntar(ia, tok, mod, p)
                    fila.mencionado, fila.enlazado = evaluar(texto, enlaces)
                    fila.respuesta, fila.fuentes, fila.error = texto[:6000], json.dumps(enlaces), ""
                except ErrorGeo as e:
                    fila.error = str(e)[:300]
                    errores.append(f"{IAS_AUTO[ia]}: {e}")
                fila.creado = datetime.now()
                db.add(fila)
                db.commit()
                if errores and errores[-1].startswith(IAS_AUTO[ia]) and "clave" in errores[-1]:
                    break  # clave mala: no gastar las demás preguntas
        estado = "; ".join(dict.fromkeys(errores))[:300]
        guardar_ajuste(db, "geo_estado", estado)
        db.commit()
        return estado
    finally:
        db.close()
        _corriendo.release()


def revisar_en_fondo(forzar: bool = False) -> None:
    threading.Thread(target=revisar_semana, args=(forzar,), daemon=True).start()


def toca_revisar(db) -> bool:
    """Una vez por semana: si esta semana aún no tiene respuestas de algún asistente conectado."""
    semana = lunes().isoformat()
    ias = conectadas(db)
    if not ias:
        return False
    hechas = {m.ia for m in db.query(MencionIA).filter(MencionIA.semana == semana, MencionIA.ia.in_(ias))}
    return bool(set(ias) - hechas)


async def bucle_semanal() -> None:
    import asyncio
    await asyncio.sleep(120)
    while True:
        try:
            db = SessionLocal()
            try:
                toca = toca_revisar(db)
            finally:
                db.close()
            if toca:
                await asyncio.to_thread(revisar_semana)
        except Exception:
            pass
        await asyncio.sleep(3600)


# ---------------------------------------------------------------- Google, a mano
def guardar_google(db, semana: str, marcas: dict) -> None:
    """marcas = {pregunta: (mencionado, enlazado)} para la semana dada."""
    for p, (men, enl) in marcas.items():
        fila = db.query(MencionIA).filter_by(semana=semana, pregunta=p, ia="google").first() \
            or MencionIA(semana=semana, pregunta=p, ia="google")
        fila.mencionado, fila.enlazado, fila.error, fila.creado = men or enl, enl, "", datetime.now()
        db.add(fila)
    db.commit()


# ---------------------------------------------------------------- resumen para Métricas
def resumen(db, semanas: int = 8) -> dict | None:
    desde = (lunes() - timedelta(weeks=semanas - 1)).isoformat()
    filas = db.query(MencionIA).filter(MencionIA.semana >= desde, MencionIA.error == "").all()
    lista_p = preguntas(db)
    activas = conectadas(db)
    if not filas and not activas:
        return None
    por_semana: dict = {}
    for f in filas:
        por_semana.setdefault(f.semana, []).append(f)
    tendencia = []
    for s in sorted(por_semana):
        fs = por_semana[s]
        tendencia.append({"semana": s, "respuestas": len(fs), "mencion_pct": round(100 * sum(f.mencionado for f in fs) / len(fs), 1),
                          "enlace_pct": round(100 * sum(f.enlazado for f in fs) / len(fs), 1)})
    ultima = max(por_semana) if por_semana else lunes().isoformat()
    fs = por_semana.get(ultima, [])
    por_ia = []
    for ia, nombre in NOMBRES.items():
        x = [f for f in fs if f.ia == ia]
        if x:
            por_ia.append({"ia": ia, "nombre": nombre, "preguntas": len(x), "menciones": sum(f.mencionado for f in x),
                           "enlaces": sum(f.enlazado for f in x),
                           "mencion_pct": round(100 * sum(f.mencionado for f in x) / len(x), 1)})
    celdas = {(f.pregunta, f.ia): f for f in fs}
    tabla = []
    for p in lista_p:
        fila = {"pregunta": p, "ias": {}}
        for ia in NOMBRES:
            f = celdas.get((p, ia))
            if f:
                fila["ias"][ia] = {"mencionado": f.mencionado, "enlazado": f.enlazado,
                                   "respuesta": f.respuesta[:1500], "fuentes": json.loads(f.fuentes or "[]")[:10]}
        tabla.append(fila)
    total = len(fs)
    return {
        "semana": ultima,
        "asistentes_automaticos": [IAS_AUTO[i] for i in activas],
        "aparicion_pct": round(100 * sum(f.mencionado for f in fs) / total, 1) if total else None,
        "enlace_pct": round(100 * sum(f.enlazado for f in fs) / total, 1) if total else None,
        "por_asistente": por_ia,
        "por_pregunta": tabla,
        "tendencia": tendencia,
        "google_marcado": any(f.ia == "google" for f in fs),
    }
