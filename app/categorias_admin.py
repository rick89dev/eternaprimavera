"""Admin › Catálogo › Categorías: nombre, orden, subcategorías y si se preparan al pedir o son para adultos.

Lo que viene en tienda.toml es el punto de partida; lo que se guarda aquí (Ajuste "categorias", JSON) manda.
Las listas de config (CATEGORIAS, CATEGORIA_NOMBRE, SUBCATEGORIAS, CATEGORIAS_ADULTOS, CATEGORIAS_PREPARACION)
se cambian en su lugar: los módulos que las importaron ven el cambio sin reiniciar.

Una categoría con productos no se puede quitar (primero muévelos a otra). La clave (la dirección
/categoria/<clave>) no cambia al renombrar, para no romper enlaces ni productos.
"""
import copy
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from . import config
from .admin_extra import solo_admin
from .ajustes import _ajuste, guardar_ajuste
from .catalogo import slugify
from .db import Producto, SessionLocal, Usuario
from .web import ADMIN_MENU_CATALOGO, get_db, render

router = APIRouter(prefix="/admin/categorias")
AJUSTE = "categorias"


def _desde_toml() -> list[dict]:
    lista = []
    for c in copy.deepcopy(config.T.get("categorias", [])) or [{"clave": "otros", "nombre": "Otros"}]:
        lista.append({"clave": c["clave"], "nombre": c["nombre"],
                      "preparacion": bool(c.get("preparacion", config.BAJO_PEDIDO)),
                      "adultos": bool(c.get("adultos")), "sub": [list(s) for s in c.get("sub", [])]})
    return lista


def leer(db) -> list[dict]:
    try:
        guardadas = json.loads(_ajuste(db, AJUSTE) or "[]")
    except ValueError:
        guardadas = []
    return guardadas or _desde_toml()


def aplicar(lista: list[dict]) -> None:
    """Pone la lista en config, cambiando los objetos en su lugar."""
    config.CATEGORIAS[:] = [(c["clave"], c["nombre"]) for c in lista]
    config.CATEGORIA_NOMBRE.clear()
    config.CATEGORIA_NOMBRE.update(config.CATEGORIAS)
    config.SUBCATEGORIAS.clear()
    config.SUBCATEGORIAS.update({c["clave"]: [tuple(s) for s in c["sub"]] for c in lista if c.get("sub")})
    config.CATEGORIAS_ADULTOS.clear()
    config.CATEGORIAS_ADULTOS.update(c["clave"] for c in lista if c.get("adultos"))
    config.CATEGORIAS_PREPARACION.clear()
    config.CATEGORIAS_PREPARACION.update(c["clave"] for c in lista if c.get("preparacion"))


def aplicar_guardadas() -> None:
    """Al arrancar: si hay categorías guardadas en el admin, mandan sobre tienda.toml."""
    with SessionLocal() as db:
        if _ajuste(db, AJUSTE):
            aplicar(leer(db))


def _subs(texto: str, antes: list) -> list[list[str]]:
    """Un renglón por subcategoría: "Nombre" o "clave: Nombre". Sin clave, se conserva la de antes si el
    nombre es el mismo; si no, se arma del nombre."""
    por_nombre = {n.strip().lower(): k for k, n in antes}
    salida, vistas = [], set()
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea:
            continue
        clave, _, nombre = linea.partition(":") if ":" in linea else ("", "", linea)
        nombre = nombre.strip()[:60]
        clave = slugify(clave.strip()) if clave.strip() else por_nombre.get(nombre.lower()) or slugify(nombre)
        if nombre and clave not in vistas:
            vistas.add(clave)
            salida.append([clave[:30], nombre])
    return salida


def _entero(v, defecto: int = 0) -> int:
    try:
        return int(str(v or "").strip())
    except ValueError:
        return defecto


def _conteo(db) -> dict[str, int]:
    return dict(db.execute(select(Producto.categoria, func.count()).group_by(Producto.categoria)).all())


@router.get("", response_class=HTMLResponse)
def ver(request: Request, ok: str = "", error: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return render(request, "admin/categorias.html", cats=leer(db), conteo=_conteo(db), ok=ok, error=error,
                  personalizadas=bool(_ajuste(db, AJUSTE)))


@router.post("/guardar")
async def guardar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    f = await request.form()
    antes = {c["clave"]: c for c in leer(db)}
    conteo = _conteo(db)
    filas = []
    for clave, c in antes.items():
        if f.get(f"quitar_{clave}"):
            if conteo.get(clave):
                return RedirectResponse("/admin/categorias?error=" + "No se puede quitar «%s»: tiene %d producto(s). "
                                        "Muévelos a otra categoría primero." % (c["nombre"], conteo[clave]), 303)
            continue
        nombre = str(f.get(f"nombre_{clave}", "")).strip()[:60] or c["nombre"]
        filas.append((_entero(f.get(f"orden_{clave}")),
                      {"clave": clave, "nombre": nombre, "preparacion": bool(f.get(f"prep_{clave}")),
                       "adultos": bool(f.get(f"adultos_{clave}")),
                       "sub": _subs(str(f.get(f"sub_{clave}", "")), c.get("sub", []))}))
    nueva = str(f.get("nueva_nombre", "")).strip()[:60]
    if nueva:
        clave = slugify(nueva)[:30]
        if clave in antes:
            return RedirectResponse("/admin/categorias?error=Ya existe una categoría con ese nombre.", 303)
        filas.append((999, {"clave": clave, "nombre": nueva, "preparacion": bool(f.get("nueva_prep")),
                            "adultos": False, "sub": _subs(str(f.get("nueva_sub", "")), [])}))
    if not filas:
        return RedirectResponse("/admin/categorias?error=Debe quedar al menos una categoría.", 303)
    lista = [c for _, c in sorted(filas, key=lambda x: x[0])]
    guardar_ajuste(db, AJUSTE, json.dumps(lista, ensure_ascii=False))
    db.commit()
    aplicar(lista)
    return RedirectResponse("/admin/categorias?ok=1", 303)


@router.post("/restablecer")
def restablecer(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Vuelve a las categorías de tienda.toml (si alguna ya no existe ahí y tiene productos, no se puede)."""
    lista = _desde_toml()
    claves = {c["clave"] for c in lista}
    huerfanas = [k for k, n in _conteo(db).items() if n and k not in claves]
    if huerfanas:
        return RedirectResponse("/admin/categorias?error=Hay productos en categorías que no vienen en tienda.toml: "
                                + ", ".join(huerfanas), 303)
    guardar_ajuste(db, AJUSTE, "")
    db.commit()
    aplicar(lista)
    return RedirectResponse("/admin/categorias?ok=1", 303)


ADMIN_MENU_CATALOGO.append(("/admin/categorias", "Categorías"))
