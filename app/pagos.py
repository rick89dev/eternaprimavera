"""
Fechas de entrega con cupo y pago en línea con Mercado Pago (Checkout Pro).

Seguridad del pago:
- La tarjeta nunca pasa por este servidor: el cliente paga en el sitio de Mercado Pago.
- El precio lo calcula el servidor al crear el pedido (cuenta.crear_pedido), nunca el navegador.
- El webhook valida la firma x-signature (HMAC SHA-256), consulta el pago a la API de Mercado Pago
  y solo marca pagado si el pago está aprobado y el monto y la moneda coinciden con el pedido.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import catalogo, config
from .db import Pedido, PedidoItem, Producto
from .web import get_db

log = logging.getLogger("tienda.pagos")
router = APIRouter()


# ---------------------------------------------------------------- fechas y cupo
def hoy() -> date:
    return datetime.now(ZoneInfo(config.ZONA_HORARIA)).date()


def fecha_minima(preparacion: bool = True) -> date:
    """Primer día de entrega: con anticipación si el pedido lleva algo que se prepara."""
    return hoy() + timedelta(days=config.ANTICIPACION_DIAS if preparacion else config.ANTICIPACION_EXISTENCIA)


def _se_prepara():
    """Renglones que ocupan cupo: los de productos que se preparan (o de productos ya borrados)."""
    return or_(PedidoItem.producto_id.is_(None), Producto.id.is_(None),
               Producto.categoria.in_(sorted(config.CATEGORIAS_PREPARACION)))


def _cuenta_para_cupo():
    """Pedidos que ocupan cupo: no cancelados y, si esperan pago en línea, que no hayan vencido."""
    ahora = datetime.now()
    return (Pedido.estado != "cancelado",
            or_(Pedido.pago_estado != "pendiente", Pedido.expira_en.is_(None), Pedido.expira_en > ahora))


def ocupadas_en(db: Session, fecha: date) -> int:
    return db.scalar(select(func.coalesce(func.sum(PedidoItem.cantidad), 0))
                     .join(Pedido, Pedido.id == PedidoItem.pedido_id)
                     .outerjoin(Producto, Producto.id == PedidoItem.producto_id)
                     .where(Pedido.fecha_entrega == fecha, _se_prepara(), *_cuenta_para_cupo())) or 0


def disponibles_en(db: Session, fecha: date) -> int | None:
    """Piezas que aún caben ese día (None = sin límite)."""
    if not config.CUPO_POR_DIA:
        return None
    return max(config.CUPO_POR_DIA - ocupadas_en(db, fecha), 0)


def vencer_pendientes(db: Session) -> int:
    """Cancela los pedidos que esperaban pago en línea y ya vencieron (liberan su fecha)."""
    vencidos = db.scalars(select(Pedido).where(Pedido.pago_estado == "pendiente",
                                               Pedido.expira_en.is_not(None),
                                               Pedido.expira_en < datetime.now(),
                                               Pedido.estado == "nuevo")).all()
    for p in vencidos:
        p.estado, p.pago_estado = "cancelado", "vencido"
        for it in p.items:
            if it.producto:
                catalogo.recalcular(db, it.producto)
    if vencidos:
        db.commit()
    return len(vencidos)


@router.get("/api/fechas")
def fechas(dias: int = 45, prep: int = 1, db=Depends(get_db)):
    """Calendario para el carrito: fecha mínima y días llenos. prep=0 si el carrito no lleva nada que se prepare
    (solo piezas en existencia): entonces no hay cupo que cuidar y la anticipación es la corta."""
    vencer_pendientes(db)
    inicio = fecha_minima(bool(prep))
    llenos = []
    if config.CUPO_POR_DIA and prep:
        filas = db.execute(select(Pedido.fecha_entrega, func.sum(PedidoItem.cantidad))
                           .join(PedidoItem, PedidoItem.pedido_id == Pedido.id)
                           .outerjoin(Producto, Producto.id == PedidoItem.producto_id)
                           .where(_se_prepara(), Pedido.fecha_entrega >= inicio,
                                  Pedido.fecha_entrega <= inicio + timedelta(days=min(dias, 120)),
                                  *_cuenta_para_cupo())
                           .group_by(Pedido.fecha_entrega)).all()
        llenos = [f.isoformat() for f, n in filas if (n or 0) >= config.CUPO_POR_DIA]
    return {"minima": inicio.isoformat(), "cupo": (config.CUPO_POR_DIA or None) if prep else None, "llenos": llenos,
            "anticipacion": config.ANTICIPACION_DIAS if prep else config.ANTICIPACION_EXISTENCIA}


# ---------------------------------------------------------------- Mercado Pago
def _mp(path: str, metodo: str = "GET", cuerpo: dict | None = None) -> dict:
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(f"https://api.mercadopago.com{path}", data=datos, method=metodo, headers={
        "Authorization": f"Bearer {config.MP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
        "X-Idempotency-Key": uuid.uuid4().hex,
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Mercado Pago {e.code}: {e.read()[:300]!r}") from None


def crear_preferencia(p: Pedido) -> str:
    """Crea el cobro en Checkout Pro y devuelve la URL a donde se manda al cliente."""
    p.expira_en = datetime.now() + timedelta(minutes=config.MINUTOS_PARA_PAGAR)
    vence = (datetime.now(ZoneInfo(config.ZONA_HORARIA))
             + timedelta(minutes=config.MINUTOS_PARA_PAGAR)).isoformat(timespec="milliseconds")
    regreso = f"{config.SITE_URL}/pedido/{p.token}"
    items = [{"id": str(it.producto_id or it.sku), "title": f"{it.nombre} · {config.NOMBRE}"[:250],
              "quantity": it.cantidad, "unit_price": it.precio, "currency_id": "MXN"} for it in p.items]
    if p.envio:
        items.append({"id": "envio", "title": "Entrega", "quantity": 1, "unit_price": p.envio, "currency_id": "MXN"})
    cuerpo = {
        "items": items,
        "payer": {"name": p.nombre},
        "external_reference": p.token,
        "statement_descriptor": config.NOMBRE.upper().replace(" ", "")[:22],
        "back_urls": {"success": regreso, "pending": regreso, "failure": regreso},
        "expires": True,
        "expiration_date_to": vence,
        # Solo pagos inmediatos: OXXO y transferencia tardan días y la fecha se liberaría antes.
        "payment_methods": {"excluded_payment_types": [{"id": "ticket"}, {"id": "atm"}], "installments": 1},
        "metadata": {"pedido_id": p.id},
    }
    if config.SITE_URL.startswith("https://"):   # Mercado Pago exige https para estos dos
        cuerpo["notification_url"] = f"{config.SITE_URL}/api/mp/webhook"
        cuerpo["auto_return"] = "approved"
    pref = _mp("/checkout/preferences", "POST", cuerpo)
    p.mp_preferencia_id = pref.get("id", "")
    p.pago_estado = "pendiente"
    return pref["init_point"]


def firma_valida(x_signature: str, x_request_id: str, data_id: str, secreto: str) -> bool:
    """Manifest de Mercado Pago: id:{data.id};request-id:{x-request-id};ts:{ts};"""
    if not x_signature or not secreto:
        return False
    partes = dict(p.strip().split("=", 1) for p in x_signature.split(",") if "=" in p)
    ts, v1 = partes.get("ts", ""), partes.get("v1", "")
    if not ts or not v1:
        return False
    manifest = (f"id:{data_id.lower()};" if data_id else "") + \
               (f"request-id:{x_request_id};" if x_request_id else "") + f"ts:{ts};"
    esperado = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, v1)


def aplicar_pago(db: Session, pago: dict) -> str:
    """Revisa un pago consultado a Mercado Pago y actualiza su pedido. Devuelve qué pasó."""
    p = db.scalar(select(Pedido).where(Pedido.token == (pago.get("external_reference") or "-")))
    if not p:
        return "sin_pedido"
    if p.pagado:
        return "ya_pagado"
    p.mp_pago_id = str(pago.get("id", ""))
    estado = pago.get("status")
    monto_ok = float(pago.get("transaction_amount") or 0) == float(p.total) and pago.get("currency_id") == "MXN"
    if estado == "approved" and monto_ok:
        p.pagado, p.pago_estado, p.metodo_pago = True, "aprobado", "mercadopago"
        p.monto_pagado, p.fecha_pago, p.expira_en = p.total, datetime.now(), None
        if p.estado in ("nuevo", "cancelado"):
            p.estado = "confirmado"
            for it in p.items:
                if it.producto:
                    catalogo.recalcular(db, it.producto)
        resultado = "pagado"
    elif estado == "approved":
        p.pago_estado, p.nota_pago = "revisar", f"Monto distinto: MP cobró {pago.get('transaction_amount')}"
        resultado = "monto_distinto"
    elif estado in ("rejected", "cancelled"):
        p.pago_estado = "rechazado"
        resultado = "rechazado"
    else:
        resultado = estado or "desconocido"
    db.commit()
    return resultado


@router.post("/api/mp/webhook")
async def webhook(request: Request, db=Depends(get_db)):
    q = request.query_params
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    tipo = q.get("type") or q.get("topic") or cuerpo.get("type") or cuerpo.get("topic")
    data_id = str(q.get("data.id") or q.get("id") or (cuerpo.get("data") or {}).get("id") or "")
    if tipo != "payment" or not data_id:
        return {"ok": True, "ignorado": True}
    if not firma_valida(request.headers.get("x-signature", ""), request.headers.get("x-request-id", ""),
                        data_id, config.MP_WEBHOOK_SECRET):
        log.warning("webhook MP con firma inválida (%s)", data_id)
        return JSONResponse({"error": "firma inválida"}, 401)
    try:
        pago = _mp(f"/v1/payments/{data_id}")
    except Exception as e:  # MP reintenta si respondemos 500
        log.error("no pude consultar el pago %s: %s", data_id, e)
        return JSONResponse({"error": "reintentar"}, 500)
    return {"ok": True, "resultado": aplicar_pago(db, pago)}


def revisar_al_regresar(db: Session, p: Pedido, payment_id: str) -> None:
    """
    Cuando Mercado Pago regresa al cliente, consultamos el pago directo a la API (no confiamos en los
    parámetros de la URL). Sirve en local, donde el webhook no puede llegar.
    """
    if not config.PAGO_EN_LINEA or p.pagado or not payment_id.isdigit():
        return
    try:
        aplicar_pago(db, _mp(f"/v1/payments/{payment_id}"))
    except Exception as e:
        log.warning("no pude revisar el pago %s: %s", payment_id, e)
