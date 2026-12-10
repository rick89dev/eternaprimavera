"""Admin › Insumos: ingredientes y materiales para preparar (leche, grenetina, crema, vasos…).

- Compra: suma cantidad y lo pagado. El costo por unidad es el promedio de lo comprado (costo promedio ponderado):
  si compraste 5 L a $100 y luego 5 L a $120, cada litro cuesta $22.
- Uso: quien prepara anota lo que gastó, en un pedido o sin pedido (merma, pruebas). Se descuenta de la existencia
  y cuesta cantidad × costo promedio. La suma de los usos de un pedido es su costo de preparación.
- Ajuste: al contar lo que hay, se corrige la existencia (la diferencia cuesta al costo promedio).
Todo se recalcula repasando los movimientos en orden, así borrar uno deja los números bien.
"""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from urllib.parse import quote

from .admin_extra import solo_admin
from .db import UNIDADES_INSUMO, Insumo, MovimientoInsumo, Pedido, Usuario
from .web import get_db, o404, render

router = APIRouter(prefix="/admin")


def numero(texto) -> float | None:
    """'2.5', '2,5' o '2 1/2' → 2.5; vacío o inválido → None."""
    t = str(texto or "").strip().replace(",", ".")
    if not t:
        return None
    try:
        if " " in t and "/" in t:
            entero, frac = t.split(" ", 1)
            a, b = frac.split("/")
            return float(entero) + float(a) / float(b)
        if "/" in t:
            a, b = t.split("/")
            return float(a) / float(b)
        return float(t)
    except (ValueError, ZeroDivisionError):
        return None


def recalcular(db, ins: Insumo) -> None:
    """Repasa los movimientos en orden: existencia, costo promedio y costo de cada uso."""
    existencia, promedio = 0.0, 0.0
    for m in sorted(ins.movimientos, key=lambda m: (m.fecha, m.id or 0)):
        if m.tipo == "compra":
            base = max(existencia, 0)
            if base + m.cantidad > 0:
                promedio = (base * promedio + (m.costo or 0)) / (base + m.cantidad)
            existencia += m.cantidad
        elif m.tipo == "uso":
            m.costo = round(m.cantidad * promedio, 2)
            existencia -= m.cantidad
        else:  # ajuste
            m.costo = round(m.cantidad * promedio, 2)
            existencia += m.cantidad
    ins.existencia, ins.costo_promedio = round(existencia, 4), round(promedio, 4)


def _mover(db, ins: Insumo, tipo: str, cantidad: float, *, costo: float = 0, pedido_id: int | None = None,
           nota: str = "", quien: str = "") -> MovimientoInsumo:
    m = MovimientoInsumo(insumo=ins, tipo=tipo, cantidad=cantidad, costo=costo, pedido_id=pedido_id,
                         nota=nota.strip()[:200], quien=quien[:60], fecha=datetime.now())
    db.add(m)
    db.flush()
    recalcular(db, ins)
    return m


def costo_pedido(db, pedido_id: int) -> float:
    return db.scalar(select(func.coalesce(func.sum(MovimientoInsumo.costo), 0))
                     .where(MovimientoInsumo.pedido_id == pedido_id, MovimientoInsumo.tipo == "uso")) or 0


def usos_pedido(db, pedido_id: int) -> list[MovimientoInsumo]:
    return list(db.scalars(select(MovimientoInsumo).where(MovimientoInsumo.pedido_id == pedido_id,
                                                          MovimientoInsumo.tipo == "uso").order_by(MovimientoInsumo.id)))


def resumen(db, desde: date, hasta: date) -> dict:
    """Para Métricas y el panel: compras y usos del periodo, valor del inventario y lo que se está acabando."""
    ini, fin = datetime.combine(desde, datetime.min.time()), datetime.combine(hasta + timedelta(days=1), datetime.min.time())

    def suma(tipo):
        return round(db.scalar(select(func.coalesce(func.sum(MovimientoInsumo.costo), 0)).where(
            MovimientoInsumo.tipo == tipo, MovimientoInsumo.fecha >= ini, MovimientoInsumo.fecha < fin)) or 0, 2)

    activos = list(db.scalars(select(Insumo).where(Insumo.activo.is_(True))))
    return {"comprado": suma("compra"), "usado": suma("uso"),
            "usado_en_pedidos": round(db.scalar(select(func.coalesce(func.sum(MovimientoInsumo.costo), 0)).where(
                MovimientoInsumo.tipo == "uso", MovimientoInsumo.pedido_id.is_not(None),
                MovimientoInsumo.fecha >= ini, MovimientoInsumo.fecha < fin)) or 0, 2),
            "valor_inventario": round(sum(i.valor for i in activos), 2),
            "por_acabarse": [{"insumo": i.nombre, "queda": round(i.existencia, 2), "unidad": i.unidad}
                             for i in activos if i.bajo]}


def _volver(url: str, **q) -> RedirectResponse:
    extra = "&".join(f"{k}={quote(str(v))}" for k, v in q.items() if v)
    return RedirectResponse(url + ("?" + extra if extra else ""), 303)


# ---------------------------------------------------------------- lista
@router.get("/insumos", response_class=HTMLResponse)
def lista(request: Request, ok: str = "", error: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    insumos = list(db.scalars(select(Insumo).where(Insumo.activo.is_(True)).order_by(Insumo.nombre)))
    hoy = date.today()
    return render(request, "admin/insumos.html", insumos=insumos, unidades=UNIDADES_INSUMO, ok=ok, error=error,
                  mes=resumen(db, hoy.replace(day=1), hoy))


@router.post("/insumos")
def crear(nombre: str = Form(...), unidad: str = Form("pieza"), cantidad: str = Form(""), costo: str = Form(""),
          minimo: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    nombre = " ".join(nombre.split())[:120]
    if not nombre:
        return _volver("/admin/insumos", error="Escribe el nombre del insumo.")
    if unidad not in dict(UNIDADES_INSUMO):
        unidad = "pieza"
    ins = Insumo(nombre=nombre, unidad=unidad, minimo=max(numero(minimo) or 0, 0))
    db.add(ins)
    db.flush()
    cant, pesos = numero(cantidad), numero(costo)
    if cant and cant > 0:
        _mover(db, ins, "compra", cant, costo=max(pesos or 0, 0), nota="Primera compra", quien=yo.primer_nombre)
    db.commit()
    return _volver("/admin/insumos", ok="creado")


@router.post("/insumos/{iid}/compra")
def compra(iid: int, cantidad: str = Form(""), costo: str = Form(""), nota: str = Form(""), volver: str = Form(""),
           yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    ins = o404(db.get(Insumo, iid))
    cant, pesos = numero(cantidad), numero(costo)
    destino = f"/admin/insumos/{iid}" if volver == "ficha" else "/admin/insumos"
    if not cant or cant <= 0 or pesos is None or pesos < 0:
        return _volver(destino, error="Escribe cuánto compraste y cuánto pagaste en total.")
    _mover(db, ins, "compra", cant, costo=pesos, nota=nota, quien=yo.primer_nombre)
    db.commit()
    return _volver(destino, ok="compra")


# ---------------------------------------------------------------- ficha de un insumo
@router.get("/insumos/{iid}", response_class=HTMLResponse)
def ficha(request: Request, iid: int, ok: str = "", error: str = "", yo: Usuario = Depends(solo_admin),
          db=Depends(get_db)):
    ins = o404(db.get(Insumo, iid))
    return render(request, "admin/insumo.html", ins=ins, unidades=UNIDADES_INSUMO, ok=ok, error=error,
                  movimientos=sorted(ins.movimientos, key=lambda m: (m.fecha, m.id), reverse=True))


@router.post("/insumos/{iid}/editar")
def editar(iid: int, nombre: str = Form(...), unidad: str = Form("pieza"), minimo: str = Form(""),
           yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    ins = o404(db.get(Insumo, iid))
    ins.nombre = " ".join(nombre.split())[:120] or ins.nombre
    if unidad in dict(UNIDADES_INSUMO):
        ins.unidad = unidad
    ins.minimo = max(numero(minimo) or 0, 0)
    db.commit()
    return _volver(f"/admin/insumos/{iid}", ok="guardado")


@router.post("/insumos/{iid}/uso")
def uso_general(iid: int, cantidad: str = Form(""), nota: str = Form(""), yo: Usuario = Depends(solo_admin),
                db=Depends(get_db)):
    """Uso sin pedido: merma, pruebas, algo que se echó a perder."""
    ins = o404(db.get(Insumo, iid))
    cant = numero(cantidad)
    if not cant or cant <= 0:
        return _volver(f"/admin/insumos/{iid}", error="Escribe cuánto se usó.")
    _mover(db, ins, "uso", cant, nota=nota or "Uso sin pedido", quien=yo.primer_nombre)
    db.commit()
    return _volver(f"/admin/insumos/{iid}", ok="uso")


@router.post("/insumos/{iid}/conteo")
def conteo(iid: int, hay: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Contaste lo que hay: la diferencia queda como ajuste."""
    ins = o404(db.get(Insumo, iid))
    real = numero(hay)
    if real is None or real < 0:
        return _volver(f"/admin/insumos/{iid}", error="Escribe cuánto hay en realidad.")
    diferencia = round(real - (ins.existencia or 0), 4)
    if diferencia:
        _mover(db, ins, "ajuste", diferencia, nota=f"Conteo: había {real:g}", quien=yo.primer_nombre)
        db.commit()
    return _volver(f"/admin/insumos/{iid}", ok="conteo")


@router.post("/insumos/{iid}/archivar")
def archivar(iid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    ins = o404(db.get(Insumo, iid))
    ins.activo = False
    db.commit()
    return _volver("/admin/insumos", ok="archivado")


@router.post("/insumos/movimiento/{mid}/borrar")
def borrar_movimiento(mid: int, volver: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    m = o404(db.get(MovimientoInsumo, mid))
    ins, pedido_id = m.insumo, m.pedido_id
    ins.movimientos.remove(m)
    db.flush()
    recalcular(db, ins)
    db.commit()
    if volver == "pedido" and pedido_id:
        return _volver(f"/admin/pedidos/{pedido_id}", ok="insumo_borrado")
    return _volver(f"/admin/insumos/{ins.id}", ok="borrado")


# ---------------------------------------------------------------- usos en un pedido
@router.post("/pedidos/{pid}/insumos")
async def usar_en_pedido(request: Request, pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Lo que se gastó para preparar el pedido: varios renglones insumo + cantidad."""
    p = o404(db.get(Pedido, pid))
    f = await request.form()
    hechos, errores = 0, []
    for i in range(10):
        iid, cant = str(f.get(f"insumo_{i}", "")), numero(f.get(f"cantidad_{i}"))
        if not iid:
            continue
        ins = db.get(Insumo, int(iid)) if iid.isdigit() else None
        if not ins:
            continue
        if not cant or cant <= 0:
            errores.append(f"{ins.nombre}: escribe la cantidad")
            continue
        _mover(db, ins, "uso", cant, pedido_id=p.id, nota=str(f.get(f"nota_{i}", "")), quien=yo.primer_nombre)
        hechos += 1
    db.commit()
    return _volver(f"/admin/pedidos/{pid}", ok="insumos" if hechos else "", error_insumos=" · ".join(errores))


def contexto_pedido(db, pid: int) -> dict:
    """Lo que la página del pedido necesita para la sección de insumos."""
    return {"usos": usos_pedido(db, pid), "costo_prep": round(costo_pedido(db, pid), 2),
            "insumos_activos": list(db.scalars(select(Insumo).where(Insumo.activo.is_(True)).order_by(Insumo.nombre)))}
