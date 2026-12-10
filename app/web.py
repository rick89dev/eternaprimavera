"""Piezas comunes de las rutas: plantillas, base de datos y usuario en sesión."""
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader
from sqlalchemy import func, select

from . import claves, config
from .auth import admin_actual, usuario_actual
from .config import BASE_DIR, CATEGORIAS, SUBCATEGORIAS
from .db import Producto, SessionLocal

APP_DIR = BASE_DIR / "app"
templates = Jinja2Templates(directory=APP_DIR / "templates")
# Las plantillas de la tienda (tiendas/<clave>/templates) tienen prioridad sobre las del motor.
templates.env.loader = ChoiceLoader([FileSystemLoader(config.TIENDA_DIR / "templates"),
                                     FileSystemLoader(APP_DIR / "templates")])


def pesos(v) -> str:
    return f"${int(v):,}" if v is not None else ""


# Fotos de categoría: Unsplash (licencia libre, uso comercial permitido). Si existe
# app/static/img/categorias/foto-<clave>.jpg se usa la copia local (diseno/descargar_fotos.sh).
FOTOS_CATEGORIA = {
    "dama": "1612423284934-2850a4ea6b0f",       # blusas estampadas en ganchos de madera
    "caballero": "1489987707025-afc232f7ea0f",  # camisas colgadas
    "ninas": "1622290291720-ac961c43ee30",      # ropa de bebé rosa
    "ninos": "1622290319146-7b63df48a635",      # ropa de bebé azul
    "juguetes": "1596461404969-9ae70f2830c1",   # tren de madera
    "otros": "1540221652346-e5dd6b50f3e7",      # ropa en perchero de madera
    "demo": "1603252109303-2751441dd157",       # camisa blanca en gancho
}


def foto_categoria(clave: str, ancho: int = 900) -> str:
    local = APP_DIR / "static" / "img" / "categorias" / f"foto-{clave}.jpg"
    if local.exists():
        return f"/static/img/categorias/foto-{clave}.jpg"
    return (f"https://images.unsplash.com/photo-{FOTOS_CATEGORIA.get(clave, FOTOS_CATEGORIA['otros'])}"
            f"?w={ancho}&q=60&fit=crop&auto=format")


def _version(ruta) -> str:
    """Huella del archivo estático: cambia sola cuando cambia el archivo (rompe la caché del navegador)."""
    import hashlib
    try:
        return hashlib.md5(ruta.read_bytes()).hexdigest()[:8]
    except OSError:
        return "0"


TIENDA_STATIC = config.TIENDA_DIR / "static"
_MTIMES: dict[str, float] = {}


def _refrescar_versiones() -> None:
    """Si cambió un CSS/JS, cambia su huella sin reiniciar (el navegador baja la versión nueva)."""
    for clave, ruta in (("css", APP_DIR / "static" / "rb.css"), ("js", APP_DIR / "static" / "rb.js"),
                        ("tcss", TIENDA_STATIC / "tienda.css"), ("tjs", TIENDA_STATIC / "tienda.js"),
                        ("mg", APP_DIR / "static" / "admin-mg.css"), ("tadm", TIENDA_STATIC / "admin.css")):
        try:
            m = ruta.stat().st_mtime
        except OSError:
            continue
        if _MTIMES.get(clave) != m:
            _MTIMES[clave] = m
            ASSET_V[clave] = _version(ruta)
ASSET_V = {"css": _version(APP_DIR / "static" / "rb.css"), "js": _version(APP_DIR / "static" / "rb.js"),
           "tcss": _version(TIENDA_STATIC / "tienda.css"), "tjs": _version(TIENDA_STATIC / "tienda.js"),
           "mg": _version(APP_DIR / "static" / "admin-mg.css"), "tadm": _version(TIENDA_STATIC / "admin.css")}

# Menú del admin: los módulos agregan aquí sus páginas al arrancar (admin/base.html).
ADMIN_MENU_CATALOGO: list[tuple[str, str]] = []        # (url, nombre) dentro de Catálogo
ADMIN_MENU_EXTRA: list[tuple[str, str, str]] = []      # (url, nombre, ícono) en el menú principal

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]


def fecha_larga(d) -> str:
    """viernes 27 de noviembre (sin depender del idioma del servidor)."""
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}" if d else ""


def fecha_corta(d) -> str:
    return f"{DIAS[d.weekday()][:3]} {d.day:02d}/{d.month:02d}" if d else ""


templates.env.filters["pesos"] = pesos
templates.env.filters["fecha_larga"] = fecha_larga
templates.env.filters["fecha_corta"] = fecha_corta
templates.env.globals.update(ASSET_V=ASSET_V, cfg=config, CATEGORIAS=CATEGORIAS, SUBCATEGORIAS=SUBCATEGORIAS, quote=quote,
                             foto_categoria=foto_categoria, dict=dict,
                             admin_menu_catalogo=ADMIN_MENU_CATALOGO, admin_menu_extra=ADMIN_MENU_EXTRA,
                             claves=claves)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def o404(obj):
    if obj is None:
        raise HTTPException(404)
    return obj


def menu_categorias(db) -> list[tuple[str, str]]:
    """Categorías del menú: solo las que tienen productos visibles."""
    con = set(db.scalars(select(Producto.categoria).where(Producto.visible.is_(True)).distinct()))
    return [(k, n) for k, n in CATEGORIAS if k in con] or list(CATEGORIAS)


def menu_fotos(db) -> dict[str, str]:
    """Una foto por categoría (la del producto visible más antiguo) para el menú."""
    from .db import Foto
    filas = db.execute(select(Producto.categoria, Foto.archivo)
                       .join(Foto, Foto.producto_id == Producto.id)
                       .where(Producto.visible.is_(True))
                       .order_by(Producto.id, Foto.orden)).all()
    fotos: dict[str, str] = {}
    for cat, archivo in filas:
        if cat not in fotos and cat not in config.CATEGORIAS_ADULTOS:
            fotos[cat] = archivo if archivo.startswith(("/", "http")) else f"/media/{archivo}"
    return fotos


def edad_confirmada(request: Request) -> bool:
    return bool(request.session.get("mayor_edad"))


def render(request: Request, nombre: str, status_code: int = 200, **ctx):
    db = SessionLocal()
    try:
        # Dos sesiones aparte: "admin" (administrador) y "usuario" (cliente). En el admin, usuario = el admin.
        admin = admin_actual(request, db)
        ctx.setdefault("admin", admin)
        ctx.setdefault("usuario", admin if request.url.path.startswith("/admin") else usuario_actual(request, db))
        ctx.setdefault("menu", menu_categorias(db))
        ctx.setdefault("menu_foto", menu_fotos(db))
        _refrescar_versiones()
        return templates.TemplateResponse(request, nombre, ctx, status_code=status_code)
    finally:
        db.close()
