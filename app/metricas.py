"""Admin → Métricas: el tablero que junta los números de la tienda y de Google Analytics.

"Los números son mágicos. No se puede mejorar lo que no se puede medir."

Copiado de ReyBasar (dic 2026) y adaptado a Eterna Primavera: además de lo de ReyBasar muestra las
entregas por fecha (cupo diario ocupado) y las ventas por categoría.

Fase 1 (dic 2026):
- tienda (base de datos): ventas, pedidos, ticket promedio, ventas por canal (Pedido.origen_*),
  productos más vendidos;
- Google Analytics 4 (app/ga4.py): visitas, embudo (visita → producto visto → carrito →
  inicio de compra → compra), tráfico por canal y productos más vistos;
- observaciones automáticas (dónde se pierde la gente, qué canal vende más...);
- archivo para un agente de IA: /metricas/agente.json y /metricas/agente.md con una clave
  secreta que se genera aquí (el agente no necesita entrar al admin).

Todo sale de resumen(db, dias): la página, el JSON y el Markdown muestran exactamente lo mismo.
Pensado para reusarse con otros negocios: los datos de conexión viven en Ajustes y cada fuente
(tienda, GA4 y después Search Console, Meta, TikTok) es una función que regresa un diccionario.
"""
import hmac
import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select

from . import clarity, config, ga4, geo, gsc, meta_metricas
from .admin_extra import solo_admin
from .ajustes import _ajuste, guardar_ajuste, pagina_fb, token_meta
from .db import ClicWhatsapp, Pedido, PedidoItem, Producto, Usuario, Venta
from .origen import CANALES, IA_REGEX_GA, ia_de, leer as leer_origen
from .web import get_db, render

router = APIRouter(prefix="/admin/metricas")
router_agente = APIRouter()

NEGOCIO = config.NOMBRE
PERIODOS = (7, 30, 90)
LEMA = "Los números son mágicos. No se puede mejorar lo que no se puede medir."

EMBUDO = [  # (evento de GA4, nombre del paso)
    ("session_start", "Visitaron la tienda"),
    ("view_item", "Vieron un producto"),
    ("add_to_cart", "Agregaron al carrito"),
    ("begin_checkout", "Iniciaron la compra"),
    ("purchase", "Compraron"),
]
CANALES_GA = {
    "Direct": "Directo", "Organic Search": "Google y buscadores (orgánico)", "Paid Search": "Google (anuncios)",
    "Organic Social": "Redes sociales (orgánico)", "Paid Social": "Redes sociales (anuncios)",
    "Referral": "Otros sitios", "Email": "Correo", "Unassigned": "Sin asignar", "Organic Shopping": "Shopping (orgánico)",
    "Paid Shopping": "Shopping (anuncios)", "Organic Video": "Video (orgánico)", "Paid Video": "Video (anuncios)",
    "Display": "Display (anuncios)", "Cross-network": "Varias redes (anuncios)", "SMS": "SMS",
    "Paid Other": "Otros anuncios", "Affiliates": "Afiliados", "Audio": "Audio", "Mobile Push Notifications": "Notificaciones",
}
PENDIENTES = ["TikTok", "Anuncios de Meta"]
UBICACIONES_WA = {"producto": "Botón «Pregunta por WhatsApp» del producto", "carrito": "Carrito",
                  "menu": "Menú del celular", "flotante": "Botón flotante", "pie": "Pie de página",
                  "sitio": "Otros enlaces del sitio", "pedido": "Después de pedir"}
DOMINIO = config.DOMINIO

DEFINICIONES = {
    "ventas": "Dinero de piezas vendidas en el periodo (pedidos web entregados + ventas en persona), menos devoluciones. MXN.",
    "pedidos": "Pedidos hechos en la tienda en línea en el periodo, sin contar cancelados (incluye los que aún no se entregan).",
    "ticket_promedio": "Total promedio por pedido web (incluye envío). MXN.",
    "piezas_vendidas": "Piezas vendidas en el periodo, menos devueltas.",
    "visitantes": "Personas distintas que entraron a la tienda (Google Analytics, totalUsers).",
    "sesiones": "Visitas a la tienda; una persona puede hacer varias (Google Analytics, sessions).",
    "usuarios_nuevos": "Visitantes que entraron por primera vez.",
    "tasa_conversion": "Porcentaje de visitantes que compraron (compradores / visitantes, según Google Analytics).",
    "embudo": "Personas en cada paso de la compra. pasa_pct = porcentaje que llega al siguiente paso.",
    "ventas_por_canal": "Ventas de la tienda según por dónde llegó el cliente (utm, clic de anuncio o sitio de origen). "
                        "'Directo' = sin dato de origen (escribió la dirección o abrió un enlace sin utm, p. ej. WhatsApp). "
                        "'Sin dato' = pedidos anteriores a que se empezara a medir.",
    "trafico_por_canal": "Visitas según la clasificación de canales de Google Analytics.",
    "productos_vistos_sin_venta": "Productos con más vistas que no se vendieron en el periodo: revisar precio, fotos o descripción.",
    "cambio_pct": "Cambio contra el periodo anterior de la misma duración. null = no hay con qué comparar.",
    "search_console": "Cómo te encuentran en Google (búsqueda orgánica, no anuncios). impresiones = veces que saliste en "
                      "resultados; clics = veces que entraron; ctr = clics/impresiones en %; posicion = lugar promedio (1 = primero). "
                      "Google publica estos datos con 2-3 días de retraso.",
    "redes.vistas": "Veces que se vio tu contenido (publicaciones, reels, historias) en Facebook o Instagram.",
    "redes.personas_alcanzadas": "Personas distintas que vieron tu contenido. En periodos largos es la suma por tramos (aproximado).",
    "redes.interacciones": "Reacciones o likes, comentarios, compartidos y guardados.",
    "redes.seguidores_neto": "Nuevos seguidores menos los que dejaron de seguir en el periodo.",
    "redes.clics_en_perfil": "Instagram: toques en el enlace o botones del perfil (llevan a la tienda o a WhatsApp).",
    "meta.pixel": "Eventos que el Pixel de Meta recibió desde la tienda; sirven para que los anuncios encuentren compradores.",
    "whatsapp": "Clics a botones de WhatsApp de la tienda (medidos por la propia tienda, sin contar al personal). "
                "contactos = clics antes de comprar (sin contar los de 'después de comprar'); es la conversión principal "
                "porque muchas ventas se cierran por chat. Un clic abre WhatsApp, no garantiza que la persona escribió.",
    "ia": "Visitas desde asistentes de IA (ChatGPT, Perplexity, Gemini, Copilot, Claude...): personas que le preguntaron "
          "algo a una IA y entraron a la tienda desde su respuesta. visitas = Google Analytics (fuente de la sesión); "
          "pedidos, ventas y clics a WhatsApp = la tienda, según la cookie de origen. Indica qué tanto te recomiendan las IA (GEO).",
    "menciones_ia": "Revisión semanal (lunes): se hacen las mismas preguntas a ChatGPT, Perplexity y Gemini (por su API, con "
                    "búsqueda web) y a Google (resúmenes con IA, marcado a mano). mencionado = la respuesta nombra a la tienda; "
                    "enlazado = incluye un enlace a su sitio. aparicion_pct = % de respuestas que la mencionan. Las respuestas por API "
                    "se parecen a las de las apps, pero no son idénticas.",
    "clarity": "Microsoft Clarity: cómo navega la gente. clics_enojo = clics repetidos con frustración en el mismo lugar; "
               "clics_muertos = clics en algo que no responde; regresos_rapidos = entraron a una página y regresaron enseguida; "
               "scroll_promedio = % de la página que bajan en promedio; sesiones_pct = % de sesiones con ese problema.",
    "meta.catalogo": "Productos en el catálogo de Facebook/Instagram y su revisión (los rechazados no se pueden anunciar).",
    "entregas": "Pedidos por fecha de entrega en los próximos días contra el cupo diario de la tienda (solo productos que "
                "requieren preparación). ocupado_pct = piezas comprometidas / cupo. Sirve para saber qué días ya no hay lugar.",
    "ventas_por_categoria": "Ventas del periodo por categoría del producto (gelatinas, artículos de fiesta...). MXN.",
    "insumos": "Ingredientes y materiales (Admin › Insumos). comprado = pagado en compras del periodo; usado = costo de lo que se "
               "gastó (cantidad × costo promedio); usado_en_pedidos = la parte anotada en pedidos (costo de preparación); "
               "valor_inventario = lo que hay guardado hoy; por_acabarse = insumos en su mínimo o menos. MXN.",
}


# ---------------------------------------------------------------- utilidades
def periodo(dias: int, hoy: date | None = None) -> dict:
    hoy = hoy or date.today()
    desde = hoy - timedelta(days=dias - 1)
    ant_hasta = desde - timedelta(days=1)
    return {"dias": dias, "desde": desde, "hasta": hoy, "ant_desde": ant_hasta - timedelta(days=dias - 1), "ant_hasta": ant_hasta}


def cambio(actual, anterior) -> float | None:
    if actual is None or not anterior:
        return None
    return round(100 * (actual - anterior) / anterior, 1)


def _n(v) -> float:
    return round(float(v or 0), 2)


def _pct(a, b) -> float | None:
    return round(100 * a / b, 1) if b else None


def _rango(desde: date, hasta: date):
    return datetime.combine(desde, time.min), datetime.combine(hasta + timedelta(days=1), time.min)


# ---------------------------------------------------------------- fuente: la tienda
def datos_tienda(db, desde: date, hasta: date) -> dict:
    ini, fin = _rango(desde, hasta)
    ventas = db.scalars(select(Venta).where(Venta.fecha >= ini, Venta.fecha < fin)).all()
    pedidos = db.scalars(select(Pedido).where(Pedido.creado >= ini, Pedido.creado < fin,
                                              Pedido.estado != "cancelado")).all()
    # canal de cada pedido que tuvo ventas (aunque se haya hecho antes del periodo)
    ids = {v.pedido_id for v in ventas if v.pedido_id}
    canal_pedido = {p.id: (p.origen_canal or "sin_dato") for p in
                    db.scalars(select(Pedido).where(Pedido.id.in_(ids)))} if ids else {}
    por_canal = defaultdict(lambda: {"ventas": 0.0, "piezas": 0, "pedidos": 0})
    vendidos = defaultdict(lambda: {"nombre": "", "piezas": 0, "ventas": 0.0})
    cat_de = {pid: c for pid, c in db.execute(select(Producto.id, Producto.categoria).where(
        Producto.id.in_({v.producto_id for v in ventas if v.producto_id})))} if ventas else {}
    por_cat = defaultdict(lambda: {"ventas": 0.0, "piezas": 0})
    for v in ventas:
        c = por_cat[cat_de.get(v.producto_id, "")]
        c["ventas"] += _n(v.total)
        c["piezas"] += v.cantidad
        canal = canal_pedido.get(v.pedido_id, "sin_dato") if v.pedido_id else "en_persona"
        por_canal[canal]["ventas"] += _n(v.total)
        por_canal[canal]["piezas"] += v.cantidad
        s = vendidos[v.sku or v.nombre]
        s["nombre"] = s["nombre"] or v.nombre
        s["piezas"] += v.cantidad
        s["ventas"] += _n(v.total)
    for p in pedidos:
        por_canal[p.origen_canal or "sin_dato"]["pedidos"] += 1
    total = sum(_n(v.total) for v in ventas)
    canales = sorted(({"canal": k, "nombre": CANALES.get(k, k), "ventas": round(d["ventas"], 2),
                       "piezas": d["piezas"], "pedidos": d["pedidos"], "porcentaje": _pct(d["ventas"], total)}
                      for k, d in por_canal.items()), key=lambda c: (-c["ventas"], -c["pedidos"]))
    top = sorted(({"sku": k, **d, "ventas": round(d["ventas"], 2)} for k, d in vendidos.items() if d["piezas"] > 0),
                 key=lambda x: (-x["piezas"], -x["ventas"]))
    total_ped = sum(_n(p.total) for p in pedidos)
    return {
        "ventas": round(total, 2),
        "piezas_vendidas": sum(v.cantidad for v in ventas),
        "pedidos": len(pedidos),
        "pedidos_entregados": sum(1 for p in pedidos if p.estado == "entregado"),
        "ticket_promedio": round(total_ped / len(pedidos), 2) if pedidos else 0,
        "ventas_por_canal": canales,
        "mas_vendidos": top[:10],
        "ventas_por_categoria": sorted(({"categoria": k, "nombre": config.CATEGORIA_NOMBRE.get(k, "Sin categoría"),
                                         "ventas": round(d["ventas"], 2), "piezas": d["piezas"], "porcentaje": _pct(d["ventas"], total)}
                                        for k, d in por_cat.items() if d["piezas"]), key=lambda x: -x["ventas"]),
        "skus_vendidos": sorted(vendidos),
        "insumos": _insumos(db, desde, hasta),
    }


def _insumos(db, desde: date, hasta: date) -> dict:
    """Ingredientes y materiales (Admin › Insumos): comprado y usado en el periodo, valor guardado, por acabarse."""
    from .insumos import resumen
    return resumen(db, desde, hasta)


# ---------------------------------------------------------------- fuente: clics a WhatsApp (tienda)
def datos_whatsapp(db, desde: date, hasta: date) -> dict:
    ini, fin = _rango(desde, hasta)
    clics = db.scalars(select(ClicWhatsapp).where(ClicWhatsapp.fecha >= ini, ClicWhatsapp.fecha < fin)).all()
    antes = [c for c in clics if c.ubicacion != "pedido"]
    por_ub, por_canal, prods = defaultdict(int), defaultdict(int), {}
    for c in clics:
        por_ub[c.ubicacion] += 1
    for c in antes:
        por_canal[c.origen_canal or "directo"] += 1
        if c.sku:
            x = prods.setdefault(c.sku, {"sku": c.sku, "nombre": c.nombre, "clics": 0})
            x["clics"] += 1
    return {
        "contactos": len(antes),
        "por_ubicacion": sorted(({"ubicacion": k, "nombre": UBICACIONES_WA.get(k, k), "clics": n} for k, n in por_ub.items()),
                                key=lambda x: -x["clics"]),
        "por_canal": sorted(({"canal": k, "nombre": CANALES.get(k, k), "clics": n, "porcentaje": _pct(n, len(antes))}
                             for k, n in por_canal.items()), key=lambda x: -x["clics"]),
        "productos_mas_preguntados": sorted(prods.values(), key=lambda x: -x["clics"])[:10],
    }


# ---------------------------------------------------------------- visitas desde asistentes de IA (GEO)
def datos_ia(db, desde: date, hasta: date, cred: dict | None = None, prop: str = "") -> dict:
    """Por asistente: visitas (GA4), pedidos y ventas (tienda) y clics a WhatsApp (tienda)."""
    ini, fin = _rango(desde, hasta)
    filas = defaultdict(lambda: {"visitas": 0, "visitantes": 0, "compras_ga": 0, "pedidos": 0, "ventas": 0.0, "whatsapp": 0})
    for p in db.scalars(select(Pedido).where(Pedido.creado >= ini, Pedido.creado < fin, Pedido.estado != "cancelado",
                                             Pedido.origen_canal == "ia")):
        filas[p.origen_fuente or "Otros asistentes de IA"]["pedidos"] += 1
    ventas = db.scalars(select(Venta).where(Venta.fecha >= ini, Venta.fecha < fin, Venta.pedido_id.is_not(None))).all()
    ids = {v.pedido_id for v in ventas}
    fuente = {p.id: p.origen_fuente or "Otros asistentes de IA" for p in
              db.scalars(select(Pedido).where(Pedido.id.in_(ids), Pedido.origen_canal == "ia"))} if ids else {}
    for v in ventas:
        if v.pedido_id in fuente:
            filas[fuente[v.pedido_id]]["ventas"] += _n(v.total)
    for c in db.scalars(select(ClicWhatsapp).where(ClicWhatsapp.fecha >= ini, ClicWhatsapp.fecha < fin,
                                                   ClicWhatsapp.origen_canal == "ia", ClicWhatsapp.ubicacion != "pedido")):
        filas[c.origen_fuente or "Otros asistentes de IA"]["whatsapp"] += 1
    ga_ok = False
    if cred:
        for f in ga4.reporte(cred, prop, desde.isoformat(), hasta.isoformat(),
                             ["sessions", "totalUsers", "ecommercePurchases"], ["sessionSource"],
                             ga4.coincide("sessionSource", IA_REGEX_GA), orden="sessions", limite=50):
            x = filas[ia_de(f["sessionSource"]) or "Otros asistentes de IA"]
            x["visitas"] += int(f["sessions"])
            x["visitantes"] += int(f["totalUsers"])
            x["compras_ga"] += int(f["ecommercePurchases"])
        ga_ok = True
    lista = sorted(({"ia": k, **v, "ventas": round(v["ventas"], 2)} for k, v in filas.items()),
                   key=lambda x: (-x["visitas"], -x["pedidos"], -x["whatsapp"]))
    tot = {k: sum(x[k] for x in lista) for k in ("visitas", "visitantes", "pedidos", "whatsapp")}
    tot["ventas"] = round(sum(x["ventas"] for x in lista), 2)
    return {**tot, "por_asistente": lista, "con_google_analytics": ga_ok}


# ---------------------------------------------------------------- fuente: Google Analytics 4
def conexion_ga(db) -> tuple[dict | None, str]:
    texto, prop = _ajuste(db, "ga4_credenciales").strip(), re.sub(r"\D", "", _ajuste(db, "ga4_propiedad"))
    if not texto or not prop:
        return None, prop
    try:
        return ga4.leer_credenciales(texto), prop
    except ga4.ErrorGA:
        return None, prop


def datos_ga(cred: dict, prop: str, desde: date, hasta: date, completo: bool = True) -> dict:
    d, h = desde.isoformat(), hasta.isoformat()
    t = (ga4.reporte(cred, prop, d, h, ["sessions", "totalUsers", "newUsers", "engagedSessions"]) or [{}])[0]
    eventos = {f["eventName"]: f for f in ga4.reporte(cred, prop, d, h, ["totalUsers", "eventCount"], ["eventName"],
                                                       ga4.en_lista("eventName", [e for e, _ in EMBUDO] + ["generate_lead"]))}
    visitantes = int(t.get("totalUsers", 0))
    pasos = []
    for i, (ev, nombre) in enumerate(EMBUDO):
        personas = visitantes if ev == "session_start" else int(eventos.get(ev, {}).get("totalUsers", 0))
        pasos.append({"paso": nombre, "evento": ev, "personas": personas,
                      "veces": int(eventos.get(ev, {}).get("eventCount", 0))})
    for i, p in enumerate(pasos[:-1]):
        p["pasa_pct"] = _pct(pasos[i + 1]["personas"], p["personas"])
    r = {
        "sesiones": int(t.get("sessions", 0)),
        "visitantes": visitantes,
        "usuarios_nuevos": int(t.get("newUsers", 0)),
        "tasa_interaccion": _pct(t.get("engagedSessions", 0), t.get("sessions", 0)),
        "compradores": pasos[-1]["personas"],
        "tasa_conversion": _pct(pasos[-1]["personas"], visitantes),
        "embudo": pasos,
        "contactos_whatsapp": int(eventos.get("generate_lead", {}).get("totalUsers", 0)),  # personas, según GA4
    }
    if not completo:
        return r
    canales = ga4.reporte(cred, prop, d, h, ["sessions", "totalUsers", "ecommercePurchases", "purchaseRevenue"],
                          ["sessionDefaultChannelGroup"], orden="sessions", limite=20)
    r["trafico_por_canal"] = [{"canal": CANALES_GA.get(c["sessionDefaultChannelGroup"], c["sessionDefaultChannelGroup"]),
                               "sesiones": int(c["sessions"]), "visitantes": int(c["totalUsers"]),
                               "compras": int(c["ecommercePurchases"]), "ingresos": _n(c["purchaseRevenue"]),
                               "porcentaje": _pct(c["sessions"], r["sesiones"])} for c in canales]
    fuentes = ga4.reporte(cred, prop, d, h, ["sessions"], ["sessionSource", "sessionMedium"], orden="sessions", limite=10)
    r["fuentes"] = [{"fuente": f["sessionSource"], "medio": f["sessionMedium"], "sesiones": int(f["sessions"])} for f in fuentes]
    items = ga4.reporte(cred, prop, d, h, ["itemsViewed", "itemsAddedToCart", "itemsPurchased"],
                        ["itemId", "itemName"], orden="itemsViewed", limite=50)
    r["productos_vistos"] = [{"sku": i["itemId"], "nombre": i["itemName"], "vistas": int(i["itemsViewed"]),
                              "al_carrito": int(i["itemsAddedToCart"]), "comprados": int(i["itemsPurchased"])}
                             for i in items if i["itemsViewed"] > 0]
    return r


# ---------------------------------------------------------------- entregas por fecha (bajo pedido)
def datos_entregas(db, dias: int = 14) -> dict | None:
    """Próximos días: pedidos y piezas por fecha de entrega contra el cupo diario. Solo cuentan para el cupo los
    productos que requieren preparación (ver catalogo.cuenta_para_cupo)."""
    if not config.FECHA_ENTREGA:
        return None
    from . import catalogo
    hoy = date.today()
    fin = hoy + timedelta(days=dias)
    peds = db.scalars(select(Pedido).where(Pedido.fecha_entrega >= hoy, Pedido.fecha_entrega < fin,
                                           Pedido.estado != "cancelado")).all()
    por_dia = defaultdict(lambda: {"pedidos": 0, "piezas": 0, "total": 0.0})
    for p in peds:
        if p.pago_estado in ("vencido", "rechazado"):
            continue
        d = por_dia[p.fecha_entrega]
        d["pedidos"] += 1
        d["piezas"] += sum(catalogo.piezas_de_cupo(i) for i in p.items)
        d["total"] += _n(p.total)
    cupo = catalogo.cupo_por_dia()
    filas = []
    for i in range(dias):
        f = hoy + timedelta(days=i)
        d = por_dia.get(f, {"pedidos": 0, "piezas": 0, "total": 0.0})
        filas.append({"fecha": f.isoformat(), "pedidos": d["pedidos"], "piezas": d["piezas"], "total": round(d["total"], 2),
                      "cupo": cupo or None, "ocupado_pct": _pct(d["piezas"], cupo) if cupo else None})
    return {"cupo_por_dia": cupo or None, "dias": filas,
            "llenos": [x["fecha"] for x in filas if cupo and x["piezas"] >= cupo]}


# ---------------------------------------------------------------- todo junto
def _comparar(actual: dict, anterior: dict, claves) -> dict:
    return {k: {"actual": actual.get(k), "anterior": anterior.get(k), "cambio_pct": cambio(actual.get(k), anterior.get(k))}
            for k in claves}


def observaciones(r: dict) -> list[str]:
    obs = []
    t = r["tienda"]
    v = t["ventas"]
    if v["cambio_pct"] is not None:
        obs.append(f"Las ventas {'subieron' if v['cambio_pct'] >= 0 else 'bajaron'} {abs(v['cambio_pct'])}% "
                   f"contra los {r['periodo']['dias']} días anteriores (${v['actual']:,.0f} vs ${v['anterior']:,.0f}).")
    elif v["actual"] == 0:
        obs.append("No hubo ventas registradas en el periodo.")
    canales = [c for c in t["ventas_por_canal"] if c["ventas"] > 0]
    if canales:
        c = canales[0]
        obs.append(f"El canal que más vendió fue {c['nombre']} (${c['ventas']:,.0f}, {c['porcentaje']}% de las ventas).")
    sin = sum(c["ventas"] for c in canales if c["canal"] in ("directo", "sin_dato"))
    if v["actual"] and sin / v["actual"] > 0.4:
        obs.append("Más del 40% de las ventas no tiene canal claro. Usa enlaces con utm al publicar "
                   "(p. ej. ?utm_source=whatsapp, ?utm_source=instagram&utm_medium=bio) para saber qué funciona.")
    cats = t.get("ventas_por_categoria") or []
    if len(cats) > 1:
        obs.append("Ventas por categoría: " + ", ".join(f"{c['nombre']} ${c['ventas']:,.0f}" for c in cats[:4]) + ".")
    ent = r.get("entregas")
    if ent and ent["cupo_por_dia"]:
        llenos = ent["llenos"]
        semana = [x for x in ent["dias"][:7]]
        ocup = sum(x["piezas"] for x in semana)
        obs.append(f"Próximos 7 días: {ocup} piezas comprometidas de {ent['cupo_por_dia'] * 7} posibles"
                   + (f"; ya no hay cupo el {', '.join(llenos[:3])}." if llenos else "."))
    ga = r.get("google_analytics")
    if ga and ga.get("embudo"):
        pasos = [p for p in ga["embudo"][:-1] if p.get("pasa_pct") is not None and p["personas"] >= 5]
        if pasos:
            peor = min(pasos, key=lambda p: p["pasa_pct"])
            sig = ga["embudo"][ga["embudo"].index(peor) + 1]["paso"].lower()
            obs.append(f"Donde más gente se pierde: de «{peor['paso'].lower()}» a «{sig}» solo pasa el {peor['pasa_pct']}%.")
        tc = ga.get("tasa_conversion", {})
        if tc.get("actual") is not None:
            obs.append(f"De cada 100 visitantes, {tc['actual']} compran (tasa de conversión {tc['actual']}%).")
        vistos = ga.get("productos_vistos_sin_venta") or []
        if vistos:
            obs.append("Muy vistos pero sin venta: " + ", ".join(f"{p['nombre']} ({p['vistas']} vistas)" for p in vistos[:3])
                       + ". Revisa precio, fotos o descripción.")
        trafico = ga.get("trafico_por_canal") or []
        if trafico:
            obs.append(f"La mayor parte de las visitas llega por {trafico[0]['canal']} ({trafico[0]['porcentaje']}%).")
    sc = r.get("search_console")
    if sc:
        obs.append(f"En Google saliste {sc['impresiones']['actual']:,} veces en resultados y entraron {sc['clics']['actual']:,} "
                   f"(posición promedio {sc['posicion']['actual'] or '—'}).")
        if sc["busquedas"]:
            b = max(sc["busquedas"], key=lambda x: x["clics"])
            obs.append(f"La búsqueda que más visitas te trae es «{b['busqueda']}» ({b['clics']} clics, posición {b['posicion']}).")
            casi = [x for x in sc["busquedas"] if 4 <= x["posicion"] <= 15 and x["impresiones"] >= 20]
            if casi:
                x = max(casi, key=lambda x: x["impresiones"])
                obs.append(f"Oportunidad en Google: «{x['busqueda']}» se busca mucho ({x['impresiones']} veces) pero sales en "
                           f"el lugar {x['posicion']}. Una página o productos con esas palabras podrían subirte.")
    redes = r.get("redes")
    if redes:
        partes = []
        for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
            if k in redes:
                neto = redes[k]["seguidores_neto"]["actual"] if "seguidores_neto" in redes[k] else None
                partes.append(f"{nombre} {redes[k]['seguidores']:,}" + (f" ({'+' if neto >= 0 else ''}{neto} en el periodo)" if neto is not None else ""))
        obs.append(f"Seguidores: {redes['seguidores_totales']:,} en total (" + ", ".join(partes) + ").")
        for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
            mejores = redes.get(k, {}).get("mejores_publicaciones") or []
            if mejores and mejores[0]["interacciones"]:
                m = mejores[0]
                obs.append(f"Tu mejor publicación en {nombre} ({m['fecha']}) tuvo {m['interacciones']} interacciones: «{m['texto'][:60]}».")
        pubs = sum(redes[k]["publicaciones"]["actual"] or 0 for k in ("facebook", "instagram") if k in redes)
        if pubs < r["periodo"]["dias"] / 7:
            obs.append(f"Solo hubo {pubs} publicaciones en redes en el periodo. Publicar con más frecuencia suele subir las visitas.")
    wa = r.get("whatsapp") or {}
    if wa.get("contactos"):
        c = wa["contactos"]
        obs.append(f"{c['actual']} contactos por WhatsApp en el periodo" + (f" ({'+' if c['cambio_pct'] >= 0 else ''}{c['cambio_pct']}% vs. antes)" if c["cambio_pct"] is not None else "")
                   + (f"; de cada 100 visitantes, {wa['tasa_contacto']} escriben." if wa.get("tasa_contacto") is not None else "."))
        top = wa.get("productos_mas_preguntados") or []
        if top:
            obs.append("Los productos que más preguntan por WhatsApp: " + ", ".join(f"{x['nombre']} ({x['clics']})" for x in top[:3]) + ".")
    ia = r.get("ia")
    if ia:
        v = ia["visitas"]
        if v["actual"]:
            top = ia["por_asistente"][0]
            obs.append(f"{v['actual']} visitas llegaron desde asistentes de IA"
                       + (f" ({ia['porcentaje_de_visitas']}% del total)" if ia.get("porcentaje_de_visitas") is not None else "")
                       + f"; el que más manda es {top['ia']} ({top['visitas']})."
                       + (f" Generaron {ia['pedidos']['actual']} pedidos y {ia['whatsapp']['actual']} contactos por WhatsApp."
                          if ia["pedidos"]["actual"] or ia["whatsapp"]["actual"] else ""))
        elif ia.get("con_google_analytics"):
            obs.append("Ninguna visita llegó desde ChatGPT, Gemini, Perplexity u otra IA en el periodo: todavía no te recomiendan. "
                       "Ayuda tener descripciones claras de productos, preguntas frecuentes y reseñas en Google.")
    mi = r.get("menciones_ia")
    if mi and mi["aparicion_pct"] is not None:
        quien = [x["nombre"] for x in mi["por_asistente"] if x["menciones"]]
        obs.append(f"Menciones en IA (semana del {mi['semana']}): apareces en el {mi['aparicion_pct']}% de las respuestas"
                   + (f" y te enlazan en el {mi['enlace_pct']}%" if mi["enlace_pct"] else "")
                   + (f"; te mencionan {', '.join(quien)}." if quien else "; ninguna IA te mencionó todavía."))
        if len(mi["tendencia"]) >= 2:
            a, b = mi["tendencia"][-2]["mencion_pct"], mi["tendencia"][-1]["mencion_pct"]
            if a != b:
                obs.append(f"La aparición en IA {'subió' if b > a else 'bajó'} de {a}% a {b}% contra la semana anterior.")
    cl = r.get("clarity")
    if cl and cl["sesiones"]:
        if cl["clics_enojo"]["sesiones_pct"] >= 3:
            obs.append(f"En {cl['clics_enojo']['sesiones_pct']}% de las visitas hubo clics de enojo (algo no responde como esperan).")
        if cl["clics_muertos"]["sesiones_pct"] >= 10:
            obs.append(f"En {cl['clics_muertos']['sesiones_pct']}% de las visitas hacen clic en cosas que no son botones o enlaces.")
        if cl["paginas_problema"]:
            obs.append(f"La página con más frustración según Clarity: {cl['paginas_problema'][0]['url']}. Revisa sus grabaciones.")
        if cl["scroll_promedio"] and cl["scroll_promedio"] < 40:
            obs.append(f"En promedio solo bajan el {cl['scroll_promedio']}% de la página: lo importante debe ir arriba.")
    meta = r.get("meta") or {}
    px = meta.get("pixel")
    if px and not any(e["veces"] for e in px["eventos"]):
        obs.append("El Pixel de Meta no recibió eventos en el periodo: revisa que esté instalado en la tienda.")
    cat = meta.get("catalogo")
    if cat and cat["rechazados"]:
        obs.append(f"{cat['rechazados']} productos del catálogo de Meta están rechazados y no se pueden anunciar.")
    return obs


# ---------------------------------------------------------------- fuente: Google Search Console
def datos_search_console(db, cred: dict, p: dict) -> dict:
    sitio = gsc.elegir_sitio(cred, _ajuste(db, "gsc_sitio").strip(), DOMINIO)
    d, h, ad, ah = (x.isoformat() for x in (p["desde"], p["hasta"], p["ant_desde"], p["ant_hasta"]))
    act = (gsc.consulta(cred, sitio, d, h) or [{"clics": 0, "impresiones": 0, "ctr": 0, "posicion": None}])[0]
    ant = (gsc.consulta(cred, sitio, ad, ah) or [{"clics": 0, "impresiones": 0, "ctr": 0, "posicion": None}])[0]
    return {"sitio": sitio, **_comparar(act, ant, ("clics", "impresiones", "ctr", "posicion")),
            "busquedas": [{"busqueda": f["query"], **{k: f[k] for k in ("clics", "impresiones", "ctr", "posicion")}}
                          for f in gsc.consulta(cred, sitio, d, h, ["query"], 15)],
            "paginas": [{"pagina": f["page"].replace(config.SITIO_URL.rstrip("/"), "") or "/",
                         **{k: f[k] for k in ("clics", "impresiones", "posicion")}}
                        for f in gsc.consulta(cred, sitio, d, h, ["page"], 10)]}


# ---------------------------------------------------------------- fuente: Meta (Facebook, Instagram, Pixel, catálogo)
def datos_meta(db, p: dict, avisos: list) -> tuple[dict | None, dict | None]:
    from .claves import pixel_id
    tk, pagina = token_meta(db), pagina_fb(db)
    if not tk or not pagina:
        avisos.append("Facebook e Instagram no están conectados: falta el token o la página en Admin → Configuración → Facebook e Instagram.")
        return None, None
    redes, salud = {}, {}
    try:
        fb, fb_ant = (meta_metricas.facebook(tk, pagina, p["desde"], p["hasta"]),
                      meta_metricas.facebook(tk, pagina, p["ant_desde"], p["ant_hasta"], False))
        redes["facebook"] = {"nombre": fb["nombre"], "enlace": fb["enlace"], "seguidores": fb["seguidores"],
                             **_comparar(fb, fb_ant, ("vistas", "personas_alcanzadas", "interacciones", "seguidores_neto", "publicaciones")),
                             "mejores_publicaciones": fb["mejores_publicaciones"]}
        avisos += fb["avisos"]
        ig_id = fb["instagram_id"]
    except meta_metricas.ErrorMeta as e:
        avisos.append(f"Facebook respondió con error: {e}")
        ig_id = ""
    ig_id = re.sub(r"\D", "", _ajuste(db, "ig_cuenta_id")) or ig_id  # la elegida en Configuración manda
    if ig_id:
        try:
            ig, ig_ant = (meta_metricas.instagram(tk, ig_id, p["desde"], p["hasta"]),
                          meta_metricas.instagram(tk, ig_id, p["ant_desde"], p["ant_hasta"], False))
            redes["instagram"] = {"usuario": ig["usuario"], "seguidores": ig["seguidores"],
                                  **_comparar(ig, ig_ant, ("vistas", "personas_alcanzadas", "cuentas_que_interactuaron",
                                                           "interacciones", "clics_en_perfil", "publicaciones")),
                                  "mejores_publicaciones": ig["mejores_publicaciones"]}
            avisos += ig["avisos"]
        except meta_metricas.ErrorMeta as e:
            avisos.append(f"Instagram respondió con error: {e}")
    elif "facebook" in redes:
        avisos.append("La página de Facebook no tiene una cuenta de Instagram de empresa vinculada (o el token no la puede ver).")
    if redes:
        redes["seguidores_totales"] = sum(redes[k]["seguidores"] or 0 for k in ("facebook", "instagram") if k in redes)
        vistas = [redes[k]["vistas"] for k in ("facebook", "instagram") if k in redes]
        act = [v["actual"] for v in vistas if v["actual"] is not None]
        ant = [v["anterior"] for v in vistas if v["anterior"] is not None]
        redes["vistas_totales"] = {"actual": sum(act) if act else None, "anterior": sum(ant) if ant else None,
                                   "cambio_pct": cambio(sum(act), sum(ant)) if act and ant else None}
    px = pixel_id()
    if px:
        try:
            salud["pixel"] = meta_metricas.pixel(tk, px, p["desde"], p["hasta"])
        except meta_metricas.ErrorMeta as e:
            avisos.append(f"Pixel de Meta: {e}")
    cat = re.sub(r"\D", "", _ajuste(db, "fb_catalogo_id"))
    if cat:
        try:
            salud["catalogo"] = meta_metricas.catalogo(tk, cat)
        except meta_metricas.ErrorMeta as e:
            avisos.append(f"Catálogo de Meta: {e}")
    return redes or None, salud or None


def resumen(db, dias: int = 30) -> dict:
    dias = dias if dias in PERIODOS else 30
    p = periodo(dias)
    act, ant = datos_tienda(db, p["desde"], p["hasta"]), datos_tienda(db, p["ant_desde"], p["ant_hasta"])
    r = {
        "negocio": NEGOCIO,
        "sitio": config.SITIO_URL,
        "lema": LEMA,
        "generado": datetime.now().isoformat(timespec="minutes"),
        "moneda": "MXN",
        "periodo": {"dias": dias, "desde": p["desde"].isoformat(), "hasta": p["hasta"].isoformat()},
        "periodo_anterior": {"desde": p["ant_desde"].isoformat(), "hasta": p["ant_hasta"].isoformat()},
        "tienda": {**_comparar(act, ant, ("ventas", "pedidos", "ticket_promedio", "piezas_vendidas", "pedidos_entregados")),
                   "ventas_por_canal": act["ventas_por_canal"], "mas_vendidos": act["mas_vendidos"],
                   "ventas_por_categoria": act["ventas_por_categoria"], "insumos": act["insumos"]},
        "entregas": datos_entregas(db),
        "google_analytics": None,
        "fuentes_conectadas": ["Tienda (base de datos)"],
        "fuentes_pendientes": list(PENDIENTES),
        "avisos": [],
    }
    cred, prop = conexion_ga(db)
    if not cred:
        r["fuentes_pendientes"].insert(0, "Google Analytics 4")
        r["avisos"].append("Google Analytics no está conectado: falta la cuenta de servicio o el número de propiedad.")
    else:
        try:
            g, ga_ant = datos_ga(cred, prop, p["desde"], p["hasta"]), datos_ga(cred, prop, p["ant_desde"], p["ant_hasta"], False)
            pasos_ant = {x["evento"]: x for x in ga_ant["embudo"]}
            for x in g["embudo"]:
                x["anterior"] = pasos_ant.get(x["evento"], {}).get("personas")
                x["cambio_pct"] = cambio(x["personas"], x["anterior"])
            vendidos = set(act["skus_vendidos"])
            r["google_analytics"] = {
                **_comparar(g, ga_ant, ("visitantes", "sesiones", "usuarios_nuevos", "compradores", "tasa_conversion", "tasa_interaccion",
                                       "contactos_whatsapp")),
                "embudo": g["embudo"], "trafico_por_canal": g["trafico_por_canal"], "fuentes": g["fuentes"],
                "productos_mas_vistos": g["productos_vistos"][:10],
                "productos_vistos_sin_venta": [x for x in g["productos_vistos"] if x["sku"] not in vendidos and x["comprados"] == 0][:10],
            }
            r["fuentes_conectadas"].append("Google Analytics 4")
        except (ga4.ErrorGA, Exception) as e:  # que un error de Google no tire la página
            r["avisos"].append(f"Google Analytics respondió con error: {e}")
    r["search_console"] = None
    if cred:
        try:
            r["search_console"] = datos_search_console(db, cred, p)
            r["fuentes_conectadas"].append("Google Search Console")
        except Exception as e:
            r["avisos"].append(f"Search Console: {e}")
    if not r["search_console"]:
        r["fuentes_pendientes"].insert(0, "Google Search Console")
    r["redes"], r["meta"] = datos_meta(db, p, r["avisos"])
    for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
        (r["fuentes_conectadas"] if r["redes"] and k in r["redes"] else r["fuentes_pendientes"]).append(nombre)
    for k, nombre in (("pixel", "Pixel de Meta"), ("catalogo", "Catálogo de Meta")):
        (r["fuentes_conectadas"] if r["meta"] and k in r["meta"] else r["fuentes_pendientes"]).append(nombre)
    wa, wa_ant = datos_whatsapp(db, p["desde"], p["hasta"]), datos_whatsapp(db, p["ant_desde"], p["ant_hasta"])
    r["whatsapp"] = {**_comparar(wa, wa_ant, ("contactos",)), **{k: v for k, v in wa.items() if k != "contactos"}}
    vis = ((r.get("google_analytics") or {}).get("visitantes") or {}).get("actual")
    r["whatsapp"]["tasa_contacto"] = _pct(wa["contactos"], vis) if vis else None
    try:
        ia, ia_ant = datos_ia(db, p["desde"], p["hasta"], cred, prop), datos_ia(db, p["ant_desde"], p["ant_hasta"], cred, prop)
    except Exception as e:  # que un error de Google no tire la sección: se muestra solo lo de la tienda
        r["avisos"].append(f"Visitas desde IA (Google Analytics): {e}")
        ia, ia_ant = datos_ia(db, p["desde"], p["hasta"]), datos_ia(db, p["ant_desde"], p["ant_hasta"])
    r["ia"] = {**_comparar(ia, ia_ant, ("visitas", "visitantes", "pedidos", "ventas", "whatsapp")),
               "por_asistente": ia["por_asistente"], "con_google_analytics": ia["con_google_analytics"]}
    vis_tot = ((r.get("google_analytics") or {}).get("sesiones") or {}).get("actual")
    r["ia"]["porcentaje_de_visitas"] = _pct(ia["visitas"], vis_tot) if vis_tot else None
    r["menciones_ia"] = geo.resumen(db)
    if r["menciones_ia"] is not None:
        r["fuentes_conectadas"].append("Menciones en IA")
        if _ajuste(db, "geo_estado"):
            r["avisos"].append(f"Menciones en IA: {_ajuste(db, 'geo_estado')}")
    else:
        r["fuentes_pendientes"].append("Menciones en IA")
    r["clarity"] = None
    if clarity.token(db) and clarity.proyecto_id(db):
        r["clarity"] = clarity.resumen_periodo(db, p["desde"], p["hasta"])
        err = _ajuste(db, "clarity_error")
        if err:
            r["avisos"].append(f"Microsoft Clarity: {err}")
        elif not r["clarity"]:
            r["avisos"].append("Microsoft Clarity está conectado; la primera foto diaria se guarda en la próxima hora.")
    (r["fuentes_conectadas"] if r["clarity"] else r["fuentes_pendientes"]).append("Microsoft Clarity")
    r["fuentes_conectadas"].insert(1, "Clics a WhatsApp (tienda)")
    r["observaciones"] = observaciones(r)
    r["definiciones"] = DEFINICIONES
    return r


# ---------------------------------------------------------------- archivo para la IA (Markdown)
def _m(v) -> str:
    return "—" if v is None else f"${v:,.0f}"


def _c(x) -> str:
    return "—" if x is None else (f"+{x}%" if x > 0 else f"{x}%")


def a_markdown(r: dict) -> str:
    pe, pa = r["periodo"], r["periodo_anterior"]
    t = r["tienda"]
    L = [f"# Métricas de {r['negocio']}", "",
         f"> {r['lema']}", "",
         f"- Sitio: {r['sitio']}",
         f"- Periodo: {pe['desde']} a {pe['hasta']} ({pe['dias']} días). Se compara con {pa['desde']} a {pa['hasta']}.",
         f"- Generado: {r['generado']} · Moneda: {r['moneda']}",
         f"- Fuentes conectadas: {', '.join(r['fuentes_conectadas'])}",
         f"- Fuentes pendientes: {', '.join(r['fuentes_pendientes'])}", ""]
    if r["avisos"]:
        L += ["## Avisos", ""] + [f"- {a}" for a in r["avisos"]] + [""]
    L += ["## Observaciones", ""] + [f"- {o}" for o in r["observaciones"] or ["Sin observaciones."]] + [""]
    L += ["## Tienda", "", "| Métrica | Actual | Anterior | Cambio |", "|---|---|---|---|"]
    for k, nombre, dinero in (("ventas", "Ventas", True), ("pedidos", "Pedidos", False), ("ticket_promedio", "Ticket promedio", True),
                              ("piezas_vendidas", "Piezas vendidas", False), ("pedidos_entregados", "Pedidos entregados", False)):
        x = t[k]
        f = _m if dinero else (lambda v: "—" if v is None else f"{v:,}")
        L.append(f"| {nombre} | {f(x['actual'])} | {f(x['anterior'])} | {_c(x['cambio_pct'])} |")
    L += ["", "### Ventas por canal", "", "| Canal | Ventas | % | Piezas | Pedidos |", "|---|---|---|---|---|"]
    L += [f"| {c['nombre']} | {_m(c['ventas'])} | {c['porcentaje'] if c['porcentaje'] is not None else '—'} | {c['piezas']} | {c['pedidos']} |"
          for c in t["ventas_por_canal"]] or ["| Sin ventas | — | — | — | — |"]
    L += ["", "### Más vendidos", "", "| SKU | Producto | Piezas | Ventas |", "|---|---|---|---|"]
    L += [f"| {p['sku']} | {p['nombre']} | {p['piezas']} | {_m(p['ventas'])} |" for p in t["mas_vendidos"]] or ["| — | Sin ventas | — | — |"]
    if t.get("ventas_por_categoria"):
        L += ["", "### Ventas por categoría", "", "| Categoría | Ventas | % | Piezas |", "|---|---|---|---|"]
        L += [f"| {c['nombre']} | {_m(c['ventas'])} | {c['porcentaje'] if c['porcentaje'] is not None else '—'} | {c['piezas']} |"
              for c in t["ventas_por_categoria"]]
    ins = t.get("insumos")
    if ins and (ins["comprado"] or ins["usado"] or ins["valor_inventario"]):
        L += ["", "### Insumos (ingredientes y materiales)", "",
              f"- Comprado: {_m(ins['comprado'])} · usado: {_m(ins['usado'])} (en pedidos: {_m(ins['usado_en_pedidos'])})",
              f"- Valor guardado hoy: {_m(ins['valor_inventario'])}"]
        if ins["por_acabarse"]:
            L.append("- Por acabarse: " + ", ".join(f"{x['insumo']} ({x['queda']} {x['unidad']})" for x in ins["por_acabarse"]))
    ent = r.get("entregas")
    if ent:
        L += ["", f"## Entregas próximas (cupo por día: {ent['cupo_por_dia'] or 'sin límite'})", "",
              "| Fecha | Pedidos | Piezas | Ocupado |", "|---|---|---|---|"]
        L += [f"| {x['fecha']} | {x['pedidos']} | {x['piezas']} | {str(x['ocupado_pct']) + '%' if x['ocupado_pct'] is not None else '—'} |"
              for x in ent["dias"] if x["pedidos"]] or ["| — | 0 | 0 | — |"]
    g = r.get("google_analytics")
    if g:
        L += ["", "## Google Analytics", "", "| Métrica | Actual | Anterior | Cambio |", "|---|---|---|---|"]
        for k, nombre, pct in (("visitantes", "Visitantes", False), ("sesiones", "Sesiones", False), ("usuarios_nuevos", "Usuarios nuevos", False),
                               ("compradores", "Compradores", False), ("tasa_conversion", "Tasa de conversión", True),
                               ("tasa_interaccion", "Sesiones con interacción", True)):
            x = g[k]
            f = (lambda v: "—" if v is None else f"{v}%") if pct else (lambda v: "—" if v is None else f"{v:,}")
            L.append(f"| {nombre} | {f(x['actual'])} | {f(x['anterior'])} | {_c(x['cambio_pct'])} |")
        L += ["", "### Embudo", "", "| Paso | Personas | Pasa al siguiente | Anterior | Cambio |", "|---|---|---|---|---|"]
        L += [f"| {p['paso']} | {p['personas']:,} | {str(p['pasa_pct']) + '%' if p.get('pasa_pct') is not None else '—'} | "
              f"{p['anterior'] if p.get('anterior') is not None else '—'} | {_c(p.get('cambio_pct'))} |" for p in g["embudo"]]
        L += ["", "### Tráfico por canal", "", "| Canal | Sesiones | % | Compras | Ingresos |", "|---|---|---|---|---|"]
        L += [f"| {c['canal']} | {c['sesiones']:,} | {c['porcentaje']} | {c['compras']} | {_m(c['ingresos'])} |" for c in g["trafico_por_canal"]]
        L += ["", "### Principales fuentes", "", "| Fuente | Medio | Sesiones |", "|---|---|---|"]
        L += [f"| {f['fuente']} | {f['medio']} | {f['sesiones']:,} |" for f in g["fuentes"]]
        L += ["", "### Productos más vistos", "", "| SKU | Producto | Vistas | Al carrito | Comprados |", "|---|---|---|---|---|"]
        L += [f"| {p['sku']} | {p['nombre']} | {p['vistas']} | {p['al_carrito']} | {p['comprados']} |" for p in g["productos_mas_vistos"]]
        L += ["", "### Muy vistos sin venta", "", "| SKU | Producto | Vistas | Al carrito |", "|---|---|---|---|"]
        L += [f"| {p['sku']} | {p['nombre']} | {p['vistas']} | {p['al_carrito']} |" for p in g["productos_vistos_sin_venta"]] or ["| — | Ninguno | — | — |"]
    sc = r.get("search_console")
    if sc:
        L += ["", f"## Google Search Console ({sc['sitio']})", "", "| Métrica | Actual | Anterior | Cambio |", "|---|---|---|---|"]
        for k, nombre in (("impresiones", "Veces que saliste en Google"), ("clics", "Clics desde Google"),
                          ("ctr", "CTR (%)"), ("posicion", "Posición promedio")):
            x = sc[k]
            L.append(f"| {nombre} | {x['actual'] if x['actual'] is not None else '—'} | {x['anterior'] if x['anterior'] is not None else '—'} | {_c(x['cambio_pct'])} |")
        L += ["", "### Búsquedas", "", "| Búsqueda | Clics | Impresiones | CTR % | Posición |", "|---|---|---|---|---|"]
        L += [f"| {b['busqueda']} | {b['clics']} | {b['impresiones']} | {b['ctr']} | {b['posicion']} |" for b in sc["busquedas"]] or ["| — | — | — | — | — |"]
        L += ["", "### Páginas que más entran desde Google", "", "| Página | Clics | Impresiones | Posición |", "|---|---|---|---|"]
        L += [f"| {x['pagina']} | {x['clics']} | {x['impresiones']} | {x['posicion']} |" for x in sc["paginas"]] or ["| — | — | — | — |"]
    redes = r.get("redes")
    if redes:
        vt = redes["vistas_totales"]
        L += ["", "## Redes sociales", "", f"- Seguidores totales: {redes['seguidores_totales']:,}",
              f"- Vistas totales (Facebook + Instagram): {vt['actual'] if vt['actual'] is not None else '—'} "
              f"(antes {vt['anterior'] if vt['anterior'] is not None else '—'}, {_c(vt['cambio_pct'])})"]
        for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
            if k not in redes:
                continue
            x = redes[k]
            L += ["", f"### {nombre} ({x.get('nombre') or '@' + x.get('usuario', '')}) · {x['seguidores']:,} seguidores", "",
                  "| Métrica | Actual | Anterior | Cambio |", "|---|---|---|---|"]
            for m in ("vistas", "personas_alcanzadas", "interacciones", "cuentas_que_interactuaron", "clics_en_perfil",
                      "seguidores_neto", "publicaciones"):
                if m in x:
                    v = x[m]
                    L.append(f"| {m} | {v['actual'] if v['actual'] is not None else '—'} | {v['anterior'] if v['anterior'] is not None else '—'} | {_c(v['cambio_pct'])} |")
            if x["mejores_publicaciones"]:
                L += ["", "Mejores publicaciones:", "", "| Fecha | Texto | Interacciones | Vistas | Enlace |", "|---|---|---|---|---|"]
                L += [f"| {m['fecha']} | {m['texto'][:70].replace('|', '/').replace(chr(10), ' ')} | {m['interacciones']} | "
                      f"{m.get('vistas') if m.get('vistas') is not None else '—'} | {m['enlace']} |" for m in x["mejores_publicaciones"]]
    meta = r.get("meta")
    if meta:
        L += ["", "## Meta: Pixel y catálogo", ""]
        if meta.get("pixel"):
            px = meta["pixel"]
            L += [f"Pixel «{px['nombre']}» · último evento: {px['ultimo_evento'] or '—'}", "", "| Evento | Veces |", "|---|---|"]
            L += [f"| {e['nombre']} ({e['evento']}) | {e['veces']:,} |" for e in px["eventos"]]
        if meta.get("catalogo"):
            c = meta["catalogo"]
            L += ["", f"Catálogo «{c['nombre']}»: {c['productos']} productos · {c['aprobados']} aprobados · "
                      f"{c['rechazados']} rechazados · {c['en_revision']} en revisión"]
    wa = r.get("whatsapp")
    if wa:
        c = wa["contactos"]
        L += ["", "## Contactos por WhatsApp", "",
              f"- Contactos (clics antes de comprar): {c['actual']} (antes {c['anterior']}, {_c(c['cambio_pct'])})"
              + (f" · {wa['tasa_contacto']}% de los visitantes" if wa.get("tasa_contacto") is not None else ""), "",
              "| Dónde hicieron clic | Clics |", "|---|---|"]
        L += [f"| {u['nombre']} | {u['clics']} |" for u in wa["por_ubicacion"]] or ["| — | 0 |"]
        if wa["por_canal"]:
            L += ["", "Por canal de llegada: " + ", ".join(f"{x['nombre']} {x['clics']} ({x['porcentaje']}%)" for x in wa["por_canal"])]
        if wa["productos_mas_preguntados"]:
            L += ["", "| Producto más preguntado | Clics |", "|---|---|"]
            L += [f"| {x['sku']} {x['nombre']} | {x['clics']} |" for x in wa["productos_mas_preguntados"]]
    ia = r.get("ia")
    if ia:
        L += ["", "## Visitas desde asistentes de IA (GEO)", ""]
        for k, n in (("visitas", "Visitas"), ("pedidos", "Pedidos"), ("ventas", "Ventas MXN"), ("whatsapp", "Contactos por WhatsApp")):
            x = ia[k]
            L.append(f"- {n}: {x['actual']} (antes {x['anterior']}, {_c(x['cambio_pct'])})")
        if ia.get("porcentaje_de_visitas") is not None:
            L.append(f"- Porcentaje de todas las visitas: {ia['porcentaje_de_visitas']}%")
        if not ia["con_google_analytics"]:
            L.append("- (Sin Google Analytics: las visitas no están disponibles; pedidos y WhatsApp sí.)")
        if ia["por_asistente"]:
            L += ["", "| Asistente | Visitas | Pedidos | Ventas | WhatsApp |", "|---|---|---|---|---|"]
            L += [f"| {x['ia']} | {x['visitas']} | {x['pedidos']} | {x['ventas']} | {x['whatsapp']} |" for x in ia["por_asistente"]]
    mi = r.get("menciones_ia")
    if mi:
        L += ["", f"## Menciones en IA (semana del {mi['semana']})", "",
              f"- Aparición: {mi['aparicion_pct'] if mi['aparicion_pct'] is not None else '—'}% de las respuestas · "
              f"enlace al sitio: {mi['enlace_pct'] if mi['enlace_pct'] is not None else '—'}%"]
        if mi["por_asistente"]:
            L += ["", "| Asistente | Preguntas | Lo menciona | Lo enlaza |", "|---|---|---|---|"]
            L += [f"| {x['nombre']} | {x['preguntas']} | {x['menciones']} | {x['enlaces']} |" for x in mi["por_asistente"]]
        L += ["", "| Pregunta | " + " | ".join(geo.NOMBRES.values()) + " |", "|---|" + "---|" * len(geo.NOMBRES)]
        for f in mi["por_pregunta"]:
            celdas = []
            for clave_ia in geo.NOMBRES:
                x = f["ias"].get(clave_ia)
                celdas.append("—" if not x else ("enlaza" if x["enlazado"] else ("menciona" if x["mencionado"] else "no")))
            L.append(f"| {f['pregunta']} | " + " | ".join(celdas) + " |")
        if mi["tendencia"]:
            L += ["", "Tendencia semanal (% de respuestas que mencionan): "
                  + ", ".join(f"{t['semana']} {t['mencion_pct']}%" for t in mi["tendencia"])]
    cl = r.get("clarity")
    if cl:
        L += ["", f"## Microsoft Clarity (cómo navegan; {cl['dias_con_datos']} días con datos)", "",
              f"- Sesiones: {cl['sesiones']:,} · páginas por visita: {cl['paginas_por_sesion']} · scroll promedio: {cl['scroll_promedio']}%",
              f"- Tiempo activo promedio por día: {cl['tiempo_activo_seg']} s"]
        for k, n in (("clics_enojo", "Clics de enojo"), ("clics_muertos", "Clics muertos"), ("regresos_rapidos", "Regresos rápidos"),
                     ("scroll_excesivo", "Scroll excesivo"), ("errores_js", "Errores de JavaScript")):
            L.append(f"- {n}: {cl[k]['sesiones_pct']}% de las sesiones ({cl[k]['total']})")
        if cl["paginas_problema"]:
            L += ["", "| Página con frustración | Enojo | Muertos | Regresos |", "|---|---|---|---|"]
            L += [f"| {x['url']} | {x['enojo']} | {x['muertos']} | {x['regresos']} |" for x in cl["paginas_problema"]]
    L += ["", "## Definiciones", ""] + [f"- **{k}**: {v}" for k, v in r["definiciones"].items()]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- admin
def _clave(db) -> str:
    return _ajuste(db, "metricas_clave_agente").strip()


def _ctx(request: Request, db, dias: int, **extra):
    """Solo reportes: los ajustes (conexiones, claves, enlace del agente) viven en Admin › Configuración."""
    from . import salud  # aquí para evitar import circular
    r = resumen(db, dias)
    return dict(r=r, dias=r["periodo"]["dias"], periodos=PERIODOS, medicion=salud.revisar(db, r),
                geo_claves={ia: bool(geo.clave(db, ia)) for ia in geo.IAS_AUTO}, geo_nombres=geo.NOMBRES,
                geo_preguntas="\n".join(geo.preguntas(db)), clarity_proyecto=clarity.proyecto_id(db), geo_semana=geo.lunes().isoformat(), **extra)


@router.get("", response_class=HTMLResponse)
def pagina(request: Request, dias: int = 30, ok: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return render(request, "admin/metricas.html", ok=ok, error="", **_ctx(request, db, dias))


def _limpiar() -> None:
    from . import salud
    ga4.limpiar_cache()
    gsc.limpiar_cache()
    meta_metricas.limpiar_cache()
    salud.limpiar_cache()


@router.get("/diagnostico")
def diagnostico_meta(yo: Usuario = Depends(solo_admin)):
    """Dirección vieja: el diagnóstico vive en Configuración › Facebook e Instagram."""
    return RedirectResponse("/admin/configuracion/facebook-instagram/diagnostico#diagnostico", 303)


@router.get("/clarity")
def diagnostico_clarity(yo: Usuario = Depends(solo_admin)):
    """Dirección vieja: el diagnóstico vive en Configuración › Microsoft Clarity."""
    return RedirectResponse("/admin/configuracion/clarity/diagnostico#clarity-crudo", 303)


@router.post("/diagnosticar")
async def diagnosticar(request: Request, yo: Usuario = Depends(solo_admin)):
    """«Diagnosticar ahora»: borra lo guardado en memoria y vuelve a revisar cada servicio en este momento."""
    f = await request.form()
    dias = int(f.get("dias") or 30) if str(f.get("dias") or "30").isdigit() else 30
    _limpiar()
    return RedirectResponse(f"/admin/metricas?dias={dias}&ok=diagnostico#medicion", 303)


@router.post("/menciones/revisar")
def menciones_revisar(yo: Usuario = Depends(solo_admin)):
    """Corre la revisión de esta semana en segundo plano (tarda unos minutos)."""
    geo.revisar_en_fondo(forzar=True)
    return RedirectResponse("/admin/metricas?ok=menciones#menciones", 303)


@router.post("/menciones/google")
async def menciones_google(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    f = await request.form()
    semana = geo.lunes().isoformat()
    marcas = {}
    for i, p in enumerate(geo.preguntas(db)):
        marcas[p] = (bool(f.get(f"m{i}")), bool(f.get(f"e{i}")))
    geo.guardar_google(db, semana, marcas)
    return RedirectResponse("/admin/metricas?ok=google#menciones", 303)


@router.post("/actualizar")
def actualizar(yo: Usuario = Depends(solo_admin)):
    _limpiar()
    return RedirectResponse("/admin/metricas?ok=actualizado", 303)


@router_agente.get("/admin/metricas.json")
def admin_json(dias: int = 30, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return JSONResponse(resumen(db, dias))


@router_agente.get("/admin/metricas.md")
def admin_md(dias: int = 30, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return PlainTextResponse(a_markdown(resumen(db, dias)), media_type="text/markdown; charset=utf-8")


# ---------------------------------------------------------------- para el agente de IA (sin entrar al admin)
def _validar(db, clave: str) -> None:
    guardada = _clave(db)
    if not guardada or not hmac.compare_digest(clave.encode(), guardada.encode()):
        raise HTTPException(404)


_SIN_INDICE = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"}


@router_agente.get("/metricas/agente.json")
def agente_json(clave: str = "", dias: int = 30, db=Depends(get_db)):
    _validar(db, clave)
    return JSONResponse(resumen(db, dias), headers=_SIN_INDICE)


@router_agente.get("/metricas/agente.md")
def agente_md(clave: str = "", dias: int = 30, db=Depends(get_db)):
    _validar(db, clave)
    return PlainTextResponse(a_markdown(resumen(db, dias)), media_type="text/markdown; charset=utf-8", headers=_SIN_INDICE)


# ---------------------------------------------------------------- clic a WhatsApp (lo manda rb.js)
_BOT = re.compile(r"bot|crawl|spider|preview|lighthouse|headless", re.I)


@router_agente.post("/e/wa", include_in_schema=False)
async def clic_whatsapp(request: Request, db=Depends(get_db)):
    from .auth import admin_actual
    from .no_medir import sin_medir
    if _BOT.search(request.headers.get("user-agent", "")) or sin_medir(request.cookies) or admin_actual(request, db):
        return PlainTextResponse("", 204)
    try:
        d = json.loads((await request.body())[:2000] or b"{}")
    except ValueError:
        return PlainTextResponse("", 204)
    ub = str(d.get("u", ""))[:20]
    c = ClicWhatsapp(ubicacion=ub if ub in UBICACIONES_WA else "sitio", ruta=str(d.get("ruta", ""))[:200],
                     origen_canal=(leer_origen(request.cookies) or {}).get("canal", "")[:20],
                     origen_fuente=(leer_origen(request.cookies) or {}).get("fuente", "")[:80])
    pid = str(d.get("id", ""))
    if pid.isdigit():
        prod = db.get(Producto, int(pid))
        if prod:
            c.producto_id, c.sku, c.nombre = prod.id, prod.sku or "", (prod.nombre or "")[:200]
    db.add(c)
    db.commit()
    return PlainTextResponse("", 204)
