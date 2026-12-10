"""Catálogo de Facebook e Instagram (copiado de ReyBasar y adaptado).

Admin › Catálogo › Sincronizar catálogo manda los productos a la venta al catálogo de Meta
(Commerce Manager); los ajustes (número de catálogo y token) están en Configuración › Catálogo de Facebook.
Con el catálogo se pueden etiquetar productos en Instagram y hacer anuncios de catálogo.

- Solo van productos visibles con foto (Meta exige imagen); la página dice cuáles no tienen.
- Las gelatinas (se preparan al pedir) van como "available for order"; los artículos de fiesta,
  solo mientras haya piezas en existencia.
- Lo que ya no está a la venta se borra del catálogo al sincronizar.

Usa la API de lotes de Meta (POST /{catalog_id}/items_batch): UPDATE crea o actualiza cada
producto por su SKU (EP-0001, el mismo que mandan el Pixel y GA4) y DELETE quita los que ya no están.
"""
import json
import re
import time
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from . import catalogo, config, configuracion
from .admin_extra import solo_admin
from .ajustes import _ajuste, guardar_ajuste, token_meta
from .config import CATEGORIA_NOMBRE, SUBCATEGORIAS
from .db import Usuario
from .web import ADMIN_MENU_CATALOGO, get_db, render

router = APIRouter(prefix="/admin/sincronizar")

LOTE = 1000  # Meta acepta hasta 5000 por llamada; recomienda menos de 3000

# Categoría de Google (Meta la acepta por número). 96 = Arts & Entertainment > Party & Celebration > Party Supplies.
CATEGORIA_GOOGLE = {"articulos": "96"}


def catalogo_id(db) -> str:
    return re.sub(r"\D", "", _ajuste(db, "fb_catalogo_id"))


def token_propio(db) -> str:
    return _ajuste(db, "fb_catalogo_token").strip()


def token(db) -> str:
    """El token del catálogo; si no hay, el de Facebook e Instagram (sirve si tiene permiso de catálogo)."""
    return token_propio(db) or token_meta(db)


def _precio(v) -> str:
    return f"{float(v or 0):.2f} MXN"


def _texto(s: str, limite: int) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()[:limite]


def _url(ruta: str) -> str:
    if ruta.startswith("//"):
        return "https:" + ruta
    return ruta if ruta.startswith("http") else config.SITIO_URL.rstrip("/") + ruta


def armar(db) -> tuple[list[dict], list]:
    """(datos de cada producto para Meta, productos a la venta que no se mandan por no tener foto)."""
    subs = {k: n for lista in SUBCATEGORIAS.values() for k, n in lista}
    items, sin_foto = [], []
    for p in catalogo.listar(db):  # visibles, no vendidos y sin lo de adultos
        if not p.precio or (not p.se_prepara and p.disponibles <= 0):
            continue
        if not p.fotos:
            sin_foto.append(p)
            continue
        oferta = bool(p.precio_antes and p.precio_antes > p.precio)
        tipo = CATEGORIA_NOMBRE.get(p.categoria, "")
        if p.subcategoria in subs:
            tipo += " > " + subs[p.subcategoria]
        nombre = _texto(p.nombre, 100)
        d = {
            "id": p.sku,
            "title": nombre,
            "description": _texto(p.descripcion or p.resumen, 5000) or nombre,
            "availability": "available for order" if p.se_prepara else "in stock",
            "condition": "new",
            "price": _precio(p.precio_antes if oferta else p.precio),
            "link": _url(f"/producto/{p.slug}"),
            "image": [{"url": _url(f.url)} for f in p.fotos[:21]],
            "brand": config.NOMBRE,
        }
        extra = {"sale_price": _precio(p.precio) if oferta else "",
                 "google_product_category": CATEGORIA_GOOGLE.get(p.categoria, ""),
                 "product_type": tipo,
                 "inventory": str(p.disponibles) if not p.se_prepara else ""}
        d.update({k: v for k, v in extra.items() if v})
        items.append(d)
    return items, sin_foto


def _graph(metodo: str, ruta: str, tk: str, **kw) -> dict:
    r = httpx.request(metodo, f"{config.FB_GRAPH}/{ruta}", timeout=60,
                      headers={"Authorization": f"Bearer {tk}"}, **kw)
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    if r.status_code >= 400 or "error" in datos:
        e = datos.get("error", {})
        raise RuntimeError(e.get("error_user_msg") or e.get("message") or f"Error {r.status_code} de Facebook")
    return datos


def sincronizar(db) -> dict:
    cid, tk = catalogo_id(db), token(db)
    if not cid or not tk:
        return {"ok": False, "mensaje": "Falta guardar el número de catálogo o el token."}
    items, sin_foto = armar(db)
    actuales = {d["id"] for d in items}
    try:
        antes = set(json.loads(_ajuste(db, "fb_catalogo_ids", "[]")))
    except ValueError:
        antes = set()
    borrar = sorted(antes - actuales)
    peticiones = ([{"method": "UPDATE", "data": d} for d in items]
                  + [{"method": "DELETE", "data": {"id": i}} for i in borrar])
    errores, handles = [], []
    try:
        for i in range(0, len(peticiones), LOTE):
            r = _graph("POST", f"{cid}/items_batch", tk, data={
                "item_type": "PRODUCT_ITEM", "allow_upsert": "true",
                "requests": json.dumps(peticiones[i:i + LOTE], ensure_ascii=False)})
            handles += r.get("handles", [])
            for v in r.get("validation_status", []):
                for e in v.get("errors", []):
                    errores.append(f"{v.get('retailer_id', '')}: {e.get('message', '')}")
        # Meta procesa el lote en segundo plano: esperamos un poco y leemos el resultado.
        for h in handles:
            est = {}
            for _ in range(10):
                time.sleep(2)
                est = _graph("GET", f"{cid}/check_batch_request_status", tk, params={
                    "handle": h, "load_ids_of_invalid_requests": "true",
                    "fields": "status,errors,errors_total_count,ids_of_invalid_requests"}).get("data", [{}])[0]
                if est.get("status") not in ("started", "in_progress", "dispatched"):
                    break
            for e in est.get("errors", []) or []:
                errores.append(f"{e.get('id', '')}: {e.get('message', '')}")
    except (RuntimeError, httpx.HTTPError) as e:
        return {"ok": False, "mensaje": f"Facebook respondió: {e}", "sin_foto": [p.id for p in sin_foto]}
    guardar_ajuste(db, "fb_catalogo_ids", json.dumps(sorted(actuales)))
    resultado = {"ok": not errores, "fecha": datetime.now().strftime("%d/%m/%Y %H:%M"),
                 "enviados": len(items), "borrados": len(borrar), "errores": errores[:50],
                 "sin_foto": [p.id for p in sin_foto]}
    guardar_ajuste(db, "fb_catalogo_resultado", json.dumps(resultado, ensure_ascii=False))
    db.commit()
    return resultado


def _ctx(db) -> dict:
    try:
        ultimo = json.loads(_ajuste(db, "fb_catalogo_resultado", "{}"))
    except ValueError:
        ultimo = {}
    items, sin_foto = armar(db)
    return dict(cid=catalogo_id(db), hay_token=bool(token(db)), ultimo=ultimo, disponibles=len(items), sin_foto=sin_foto)


@router.get("", response_class=HTMLResponse)
def pagina(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return render(request, "admin/sincronizar.html", fb=_ctx(db), fb_resultado=None)


@router.post("/facebook", response_class=HTMLResponse)
def boton_sincronizar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    resultado = sincronizar(db)
    return render(request, "admin/sincronizar.html", fb=_ctx(db), fb_resultado=resultado)


# ---------------------------------------------------------------- Configuración › Catálogo de Facebook
def _config_ctx(request: Request, db) -> dict:
    tk = token_propio(db)
    return dict(cid=catalogo_id(db), token_mask=("••••" + tk[-4:]) if tk else "", usa_token_meta=not tk and bool(token_meta(db)))


def _config_guardar(f, db) -> str:
    guardar_ajuste(db, "fb_catalogo_id", re.sub(r"\D", "", str(f.get("catalogo_id", "")))[:30])
    nuevo = str(f.get("token", "")).strip()[:600]
    if f.get("borrar_token"):
        guardar_ajuste(db, "fb_catalogo_token", "")
    elif nuevo:  # vacío = conservar el que ya está guardado
        guardar_ajuste(db, "fb_catalogo_token", nuevo)
    db.commit()
    return ""


configuracion.agregar_seccion("Meta", "catalogo-facebook", "Catálogo de Facebook")
configuracion.EXTRA_CTX["catalogo-facebook"] = _config_ctx
configuracion.EXTRA_GUARDAR["catalogo-facebook"] = _config_guardar
ADMIN_MENU_CATALOGO.append(("/admin/sincronizar", "Sincronizar catálogo"))
