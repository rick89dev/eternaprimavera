"""Admin › Configuración: los ajustes de la tienda en un solo lugar, como Tiendas › Configuración de Magento
(secciones a la izquierda; cada una con su página y su botón Guardar). Copiado de ReyBasar y Eterlabs.

Aquí solo viven los ajustes (IDs, tokens, claves); todo va a la tabla Ajuste (clave → valor) y manda sobre
el .env. Las páginas de trabajo (Métricas, Marketing) siguen en su lugar.
"""
import json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import claves, clarity, config, ga4, geo, gsc, meta_metricas
from .admin_extra import solo_admin
from .ajustes import _ajuste, guardar_ajuste, pagina_fb, token_meta
from .db import Usuario
from .web import get_db, render

router = APIRouter(prefix="/admin/configuracion")

# (grupo, [(slug, nombre)]): el menú de la izquierda, en este orden
SECCIONES = [
    ("Tienda", [("whatsapp", "WhatsApp")]),
    ("Inteligencia artificial", [("openai", "OpenAI")]),
    ("Google", [("google-analytics", "Google Analytics"), ("google-tag-manager", "Google Tag Manager"),
                ("search-console", "Search Console")]),
    ("Meta", [("facebook-instagram", "Facebook e Instagram"), ("pixel-meta", "Pixel de Meta")]),
    ("Medición e IA", [("clarity", "Microsoft Clarity"), ("menciones-ia", "Menciones en IA"),
                       ("agente-ia", "Agente de IA")]),
]
NOMBRES = {slug: n for _, secs in SECCIONES for slug, n in secs}
GA_RE = re.compile(r"^G-[A-Z0-9]{4,16}$")
GTM_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")


def agregar_seccion(grupo: str, slug: str, nombre: str) -> None:
    """Para módulos que agregan su sección (p. ej. Catálogo de Facebook)."""
    for g, secs in SECCIONES:
        if g == grupo:
            if slug not in dict(secs):
                secs.append((slug, nombre))
            break
    NOMBRES[slug] = nombre


def _mask(tk: str) -> str:
    return ("••••" + tk[-4:]) if tk else ""


def _correo_servicio(db) -> str:
    try:
        return ga4.leer_credenciales(_ajuste(db, "ga4_credenciales").strip())["client_email"]
    except ga4.ErrorGA:
        return ""


def _codigo_verificacion(texto: str) -> str:
    """Acepta la etiqueta completa <meta name="google-site-verification" content="..."> o solo el código."""
    m = re.search(r'content="([^"]+)"', texto)
    return re.sub(r"[^\w\-]", "", (m.group(1) if m else texto).strip())[:120]


def _limpiar_caches() -> None:
    claves.aplicar()
    ga4.limpiar_cache()
    gsc.limpiar_cache()
    meta_metricas.limpiar_cache()


def _secreto(db, clave: str, servidor: str) -> dict:
    """Estado de una clave secreta: guardada aquí, la del .env o ninguna (nunca se muestra completa)."""
    guardada = _ajuste(db, clave).strip()
    return dict(origen="admin" if guardada else ("servidor" if servidor else ""), mascara=_mask(guardada or servidor))


# ---------------------------------------------------------------- datos de cada sección
def _ctx(seccion: str, request: Request, db) -> dict:
    if seccion == "whatsapp":
        return dict(whatsapp=claves.whatsapp(), whatsapp_toml=claves.WHATSAPP_SERVIDOR)
    if seccion == "openai":
        return dict(openai=_secreto(db, "openai_clave", claves.OPENAI_SERVIDOR),
                    ia_modelo=_ajuste(db, "ia_modelo") or config.IA_MODELO)
    if seccion == "google-analytics":
        return dict(ga_id=claves.ga_id(), ga_prop=re.sub(r"\D", "", _ajuste(db, "ga4_propiedad")),
                    correo=_correo_servicio(db), ga_guardado=bool(_ajuste(db, "ga4_credenciales").strip()))
    if seccion == "google-tag-manager":
        return dict(gtm_id=_ajuste(db, "gtm_id", config.GTM_ID).strip(),
                    gtm_activo=_ajuste(db, "gtm_activo", "1" if config.GTM_ID else "") == "1")
    if seccion == "search-console":
        return dict(gsc_sitio=_ajuste(db, "gsc_sitio"), verif=_ajuste(db, "google_verificacion"),
                    correo=_correo_servicio(db))
    if seccion == "facebook-instagram":
        tk, pagina, negocio = token_meta(db), pagina_fb(db), re.sub(r"\D", "", _ajuste(db, "fb_negocio_id"))
        try:
            cuentas_ig = meta_metricas.cuentas_instagram(tk, pagina, negocio) if tk and pagina else []
        except Exception:  # noqa: BLE001
            cuentas_ig = []
        return dict(fb_pagina=pagina, fb_negocio=negocio, cuentas_ig=cuentas_ig, ig_elegida=_ajuste(db, "ig_cuenta_id"),
                    hay_token=bool(tk), page_token=_secreto(db, "fb_page_token", claves.FB_PAGE_TOKEN_SERVIDOR),
                    token_mask=_mask(_ajuste(db, "fb_token").strip()))
    if seccion == "pixel-meta":
        return dict(pixel=claves.pixel_id())
    if seccion == "clarity":
        return dict(clarity_proyecto=clarity.proyecto_id(db), clarity_token=bool(clarity.token(db)),
                    clarity_error=_ajuste(db, "clarity_error"))
    if seccion == "menciones-ia":
        return dict(geo_preguntas="\n".join(geo.preguntas(db)), openai_mask=_mask(claves.openai()),
                    geo_claves={x: bool(geo.clave(db, x)) for x in geo.IAS_AUTO if x != "chatgpt"},
                    geo_modelos={x: geo.modelo(db, x) for x in geo.IAS_AUTO}, geo_nombres=geo.NOMBRES)
    if seccion == "agente-ia":
        clave = _ajuste(db, "metricas_clave_agente").strip()
        base = config.SITE_URL
        return dict(url_agente=f"{base}/metricas/agente.md?clave={clave}" if clave else "",
                    url_agente_json=f"{base}/metricas/agente.json?clave={clave}" if clave else "")
    extra = EXTRA_CTX.get(seccion)
    return extra(request, db) if extra else {}


EXTRA_CTX: dict = {}      # slug → función(request, db) de los módulos que agregan sección
EXTRA_GUARDAR: dict = {}  # slug → función(f, db) que regresa un error o ""


def _pagina(request: Request, db, seccion: str, ok: str = "", error: str = "", **extra):
    if seccion not in NOMBRES:
        raise HTTPException(404)
    return render(request, "admin/configuracion.html", secciones=SECCIONES, seccion=seccion,
                  titulo=NOMBRES[seccion], ok=ok, error=error, **{**_ctx(seccion, request, db), **extra})


# ---------------------------------------------------------------- guardar cada sección
def _guardar_secreto(db, f, campo: str, clave: str, n: int = 2000) -> None:
    nuevo = str(f.get(campo, "")).strip()[:n]
    if f.get(f"borrar_{campo}"):
        guardar_ajuste(db, clave, "")
    elif nuevo:  # vacío = conservar lo que ya está guardado
        guardar_ajuste(db, clave, nuevo)


async def _guardar(seccion: str, f, db) -> str:
    """Guarda los campos de la sección. Regresa un mensaje de error o vacío."""
    t = lambda k, n=200: str(f.get(k, "")).strip()[:n]  # noqa: E731
    digitos = lambda k, n=30: re.sub(r"\D", "", str(f.get(k, "")))[:n]  # noqa: E731

    if seccion == "whatsapp":
        n = digitos("whatsapp", 15)
        if n and len(n) == 10:
            n = "52" + n
        if n and len(n) < 12:
            return "Escribe el número con lada: 52 y los 10 dígitos (ej. 527771234567)."
        guardar_ajuste(db, "whatsapp", n)
    elif seccion == "openai":
        _guardar_secreto(db, f, "openai_clave", "openai_clave", 500)
        m = re.sub(r"[^\w.\-/:]", "", t("ia_modelo", 80))
        guardar_ajuste(db, "ia_modelo", "" if m == claves.IA_MODELO_SERVIDOR else m)
    elif seccion == "google-analytics":
        gid = t("ga_id", 30).upper()
        if gid and not GA_RE.match(gid):
            return "El ID de medición debe verse así: G-XXXXXXXXXX."
        guardar_ajuste(db, "ga_id", gid)
        texto = str(f.get("credenciales", "")).strip()
        archivo = f.get("archivo")
        if archivo is not None and hasattr(archivo, "read"):
            contenido = (await archivo.read())[:20000]
            if contenido:
                texto = contenido.decode("utf-8", "ignore").strip()
        if texto:
            try:
                ga4.leer_credenciales(texto)
            except ga4.ErrorGA as e:
                return str(e)
            guardar_ajuste(db, "ga4_credenciales", texto)
        if f.get("borrar"):
            guardar_ajuste(db, "ga4_credenciales", "")
        guardar_ajuste(db, "ga4_propiedad", digitos("propiedad", 20))
    elif seccion == "google-tag-manager":
        gid = t("gtm_id", 30).upper()
        if gid and not GTM_RE.match(gid):
            return "El ID del contenedor debe verse así: GTM-XXXXXXX."
        guardar_ajuste(db, "gtm_id", gid)
        guardar_ajuste(db, "gtm_activo", "1" if f.get("gtm_activo") and gid else "0")
    elif seccion == "search-console":
        guardar_ajuste(db, "gsc_sitio", t("gsc_sitio", 120))
        guardar_ajuste(db, "google_verificacion", _codigo_verificacion(str(f.get("verificacion", ""))))
    elif seccion == "facebook-instagram":
        guardar_ajuste(db, "fb_pagina_id", digitos("fb_pagina_id"))
        guardar_ajuste(db, "ig_cuenta_id", digitos("ig_cuenta_id"))
        guardar_ajuste(db, "fb_negocio_id", digitos("fb_negocio_id"))
        _guardar_secreto(db, f, "fb_page_token", "fb_page_token", 600)
        _guardar_secreto(db, f, "fb_token", "fb_token", 600)
    elif seccion == "pixel-meta":
        guardar_ajuste(db, "fb_pixel_id", digitos("pixel_id", 20))
    elif seccion == "clarity":
        guardar_ajuste(db, "clarity_proyecto", re.sub(r"[^a-z0-9]", "", t("clarity_proyecto").lower())[:20])
        tok = t("clarity_token", 2000)
        if tok:
            guardar_ajuste(db, "clarity_token", tok)
        if f.get("clarity_borrar"):
            guardar_ajuste(db, "clarity_token", "")
        if tok:  # primera foto en cuanto se guarda
            db.commit()
            guardar_ajuste(db, "clarity_error", clarity.tomar_foto(db)[:300])
    elif seccion == "menciones-ia":
        lineas = [x.strip()[:300] for x in str(f.get("geo_preguntas", "")).splitlines() if x.strip()][:geo.MAX_PREGUNTAS]
        guardar_ajuste(db, "geo_preguntas", "\n".join(lineas))
        for x in ("perplexity", "gemini"):
            k = t(f"geo_clave_{x}", 500)
            if k:
                guardar_ajuste(db, f"geo_clave_{x}", k)
            if f.get(f"geo_borrar_{x}"):
                guardar_ajuste(db, f"geo_clave_{x}", "")
        for x in geo.IAS_AUTO:
            if f"geo_modelo_{x}" in f:
                m = re.sub(r"[^\w.\-/:]", "", str(f.get(f"geo_modelo_{x}", "")))[:80]
                guardar_ajuste(db, f"geo_modelo_{x}", "" if m == geo.MODELOS_DEFECTO[x] else m)
    elif seccion == "agente-ia":
        guardar_ajuste(db, "metricas_clave_agente", "" if f.get("quitar") else secrets.token_urlsafe(24))
    elif seccion in EXTRA_GUARDAR:
        r = EXTRA_GUARDAR[seccion](f, db)
        return (await r) if hasattr(r, "__await__") else r
    return ""


# ---------------------------------------------------------------- rutas
@router.get("", response_class=HTMLResponse)
def inicio(yo: Usuario = Depends(solo_admin)):
    return RedirectResponse(f"/admin/configuracion/{SECCIONES[0][1][0][0]}", 303)


@router.get("/facebook-instagram/diagnostico", response_class=HTMLResponse)
def diagnostico_meta(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Qué responde Meta a cada consulta de Facebook e Instagram (para saber por qué un número sale en 0)."""
    tk, pagina, negocio = token_meta(db), pagina_fb(db), re.sub(r"\D", "", _ajuste(db, "fb_negocio_id"))
    if not tk or not pagina:
        diag = [{"prueba": "Token", "consulta": "", "estado": 0,
                 "respuesta": {"error": "Falta el token o el ID de la página en esta sección."}}]
    else:
        cuentas = meta_metricas.cuentas_instagram(tk, pagina, negocio)
        ig = re.sub(r"\D", "", _ajuste(db, "ig_cuenta_id")) or (cuentas[0]["id"] if cuentas else "")
        diag = meta_metricas.diagnostico(tk, pagina, ig, negocio)
    for d in diag:
        d["texto"] = json.dumps(d["respuesta"], ensure_ascii=False, indent=1)[:2500]
    return _pagina(request, db, "facebook-instagram", diag=diag)


@router.get("/clarity/diagnostico", response_class=HTMLResponse)
def diagnostico_clarity(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Respuesta original de Clarity de la última foto (para revisar si cambió algo)."""
    crudo = clarity.crudo_ultimo(db)
    try:
        crudo = json.dumps(json.loads(crudo), ensure_ascii=False, indent=1)[:6000] if crudo else "Todavía no hay fotos de Clarity."
    except ValueError:
        pass
    return _pagina(request, db, "clarity", clarity_crudo=crudo)


@router.get("/{seccion}", response_class=HTMLResponse)
def pagina(seccion: str, request: Request, ok: int = 0, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _pagina(request, db, seccion, ok="1" if ok else "")


@router.post("/{seccion}", response_class=HTMLResponse)
async def guardar(seccion: str, request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    if seccion not in NOMBRES:
        raise HTTPException(404)
    error = await _guardar(seccion, await request.form(), db)
    if error:
        db.rollback()
        return _pagina(request, db, seccion, error=error)
    db.commit()
    _limpiar_caches()
    return RedirectResponse(f"/admin/configuracion/{seccion}?ok=1", 303)
