"""
Configuración del motor de tienda.

Cada negocio es una "tienda": una carpeta en tiendas/<clave>/ con su tienda.toml (marca, categorías,
módulos encendidos), sus plantillas y su estilo. Se elige con la variable de entorno TIENDA.
Los secretos (llaves, tokens) van en el .env de la tienda, nunca en el tienda.toml.
"""
import os
import time
import tomllib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _cargar_env(ruta: Path) -> None:
    """Lee KEY=VALOR de .env (sin pisar variables ya definidas)."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_cargar_env(BASE_DIR / ".env")

# ---------------------------------------------------------------- tienda activa
TIENDA = os.getenv("TIENDA", "eternaprimavera")
TIENDA_DIR = BASE_DIR / "tiendas" / TIENDA
if not (TIENDA_DIR / "tienda.toml").exists():
    raise SystemExit(f"No existe tiendas/{TIENDA}/tienda.toml (revisa la variable TIENDA)")
_cargar_env(TIENDA_DIR / ".env")
T = tomllib.loads((TIENDA_DIR / "tienda.toml").read_text(encoding="utf-8"))

_marca = T.get("marca", {})
_contacto = T.get("contacto", {})
_mod = T.get("modulos", {})
_ent = T.get("entrega", {})

NOMBRE = _marca.get("nombre", TIENDA)
ESLOGAN = _marca.get("eslogan", "")
DESCRIPCION = _marca.get("descripcion", ESLOGAN)
COLOR_TEMA = _marca.get("color_tema", "#000000")
SKU_PREFIJO = _marca.get("sku_prefijo", "P")

WHATSAPP = os.getenv("WHATSAPP", _contacto.get("whatsapp", ""))
TELEFONO = _contacto.get("telefono", "")
FACEBOOK = _contacto.get("facebook", "")
INSTAGRAM = _contacto.get("instagram", "")
ACTUALIZACION_LEGAL = _contacto.get("actualizacion_legal", "")

# Módulos: qué funciones usa esta tienda
MODO = _mod.get("modo", "inventario")          # inventario (piezas contadas) | bajo_pedido (se hace al pedir)
# Modo de la tienda = lo normal de sus categorías. Cada categoría puede decir otra cosa con `preparacion`:
# preparacion = true  → se hace al pedir: sin piezas contadas, con anticipación y cupo por día;
# preparacion = false → piezas en existencia (artículos de fiesta): se agotan y se entregan antes.
BAJO_PEDIDO = MODO == "bajo_pedido"
FECHA_ENTREGA = bool(_mod.get("fecha_entrega", False))
LOGIN_OBLIGATORIO = bool(_mod.get("login_obligatorio", True))
USA_CONDICION = bool(_mod.get("condicion", False))   # nuevo / seminuevo
USA_TALLA = bool(_mod.get("talla", False))
USA_MARCA = bool(_mod.get("marca", False))
USA_COSTO = bool(_mod.get("costo", True))           # costo privado y finanzas de inventario
MERCADOPAGO = bool(_mod.get("mercadopago", False))
USA_CONSIGNA = bool(_mod.get("consigna", False))       # piezas a consignación con vendedor
MARKETING = bool(_mod.get("marketing", False))         # Admin → Marketing (Facebook)

# Entregas
ENTREGA_CIUDAD = _ent.get("ciudad", "")
ENTREGA_COSTO = int(_ent.get("costo", 0))                 # 0 = se confirma por WhatsApp
ENTREGA_GRATIS_DESDE = int(_ent.get("gratis_desde", 0))   # 0 = sin promoción
ANTICIPACION_DIAS = int(_ent.get("anticipacion_dias", 0))                 # productos que se preparan
ANTICIPACION_EXISTENCIA = int(_ent.get("anticipacion_existencia", 0))     # pedidos solo con piezas en existencia
CUPO_POR_DIA = int(_ent.get("cupo_por_dia", 0))           # piezas que se preparan por día; 0 = sin límite
MINUTOS_PARA_PAGAR = int(_ent.get("minutos_para_pagar", 30))
ZONA_HORARIA = os.getenv("TZ_TIENDA", _ent.get("zona_horaria", "America/Mexico_City"))
# Todas las horas de la tienda (pedidos, publicaciones programadas) son hora local aunque el
# servidor esté en UTC. Sin esto "programar a las 8 pm" publicaba a las 2 pm.
os.environ["TZ"] = ZONA_HORARIA
time.tzset()

CATEGORIAS = [(c["clave"], c["nombre"]) for c in T.get("categorias", [])] or [("otros", "Otros")]
CATEGORIA_NOMBRE = dict(CATEGORIAS)
# Categorías solo para adultos: no salen en portada, búsqueda ni relacionados, y piden confirmar la edad
CATEGORIAS_ADULTOS = {c["clave"] for c in T.get("categorias", []) if c.get("adultos")}
# Categorías que se preparan al pedir (ver `preparacion` arriba, en Módulos)
CATEGORIAS_PREPARACION = {c["clave"] for c in T.get("categorias", []) if c.get("preparacion", BAJO_PEDIDO)}
if not T.get("categorias") and BAJO_PEDIDO:
    CATEGORIAS_PREPARACION = {"otros"}


def se_prepara(categoria: str | None) -> bool:
    """True si los productos de esa categoría se hacen al pedir (anticipación y cupo por día)."""
    return (categoria or "") in CATEGORIAS_PREPARACION


SUBCATEGORIAS = {c["clave"]: [tuple(s) for s in c.get("sub", [])] for c in T.get("categorias", []) if c.get("sub")}
CATEGORIAS_ANTERIORES: dict[str, str] = {}
CONDICIONES = [("nuevo", "Nuevo"), ("usado", "Usado")]
ORIGENES = [("propio", "Propio"), ("consigna", "Consignación")]
BANNERS = T.get("banners", [])
PREGUNTAS = T.get("preguntas", [])

# ---------------------------------------------------------------- datos y secretos
DATOS_DIR = Path(os.getenv("DATOS_DIR", BASE_DIR / "datos" / TIENDA))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATOS_DIR / 'tienda.db'}")
MEDIA_DIR = Path(os.getenv("MEDIA_DIR", DATOS_DIR / "media"))
SECRET_KEY = os.getenv("SECRET_KEY", "cambia-esto-en-produccion")
# Correos que nacen administradores al registrarse (separados por coma). Vacío = el primero que se registre.
ADMINS = os.getenv("ADMINS", "")
DEMO = os.getenv("DEMO", "") == "1"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
IA_MODELO = os.getenv("IA_MODELO", "gpt-4o")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")  # Bearer para el bot de WhatsApp
# Bearer de solo lectura para Eter (el asesor de finanzas): solo puede leer /api/finanzas. Vacío = apagado.
ETER_TOKEN = os.getenv("ETER_TOKEN", "")

# Mercado Pago (Checkout Pro)
MP_ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN", "")
MP_WEBHOOK_SECRET = os.getenv("MP_WEBHOOK_SECRET", "")
SITE_URL = os.getenv("SITE_URL", "http://localhost:8030").rstrip("/")
PAGO_EN_LINEA = MERCADOPAGO and bool(MP_ACCESS_TOKEN)

# Marketing (Admin → Marketing): identidad y textos en tiendas/<clave>/marketing.toml
_mk_archivo = TIENDA_DIR / "marketing.toml"
MK = tomllib.loads(_mk_archivo.read_text(encoding="utf-8")) if _mk_archivo.exists() else {}
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "")
FB_PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN", "")
FB_GRAPH = os.getenv("FB_GRAPH", "https://graph.facebook.com/v23.0")
SITIO_URL = SITE_URL   # enlaces que salen en las publicaciones
DOMINIO = SITE_URL.split("://", 1)[-1].split("/")[0].removeprefix("www.")

# Dirección secreta del admin (como la "admin URL" de Magento). En producción pon ADMIN_PATH=/panel-algo
# en el .env: el admin solo responde ahí y /admin da 404. Vacío o /admin = el admin queda en /admin.
ADMIN_PATH = "/" + (os.getenv("ADMIN_PATH", "/admin").strip().strip("/") or "admin")

# Medición (Admin › Configuración): lo guardado en el admin manda; esto es solo el valor inicial.
GA_ID = os.getenv("GA_ID", "")            # Google Analytics 4 (G-XXXXXXXXXX)
GTM_ID = os.getenv("GTM_ID", "")          # Google Tag Manager (GTM-XXXXXXX)
FB_PIXEL_ID = os.getenv("FB_PIXEL_ID", "")

DATOS_DIR.mkdir(parents=True, exist_ok=True)
