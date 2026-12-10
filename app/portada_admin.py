"""Admin › Catálogo › Portada: qué carruseles salen en la portada, en qué orden, con qué título y cuántos productos.

Inspirado en los Carruseles de portada de ReyBasar. Se guarda en el Ajuste "portada" (JSON). Sin ajuste, la
portada muestra un carrusel por cada categoría con productos (como siempre). Cada carrusel saca sus productos de:
una categoría (o subcategoría), las Favoritas (productos marcados como destacados), lo más nuevo o lo que tiene descuento.
"""
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import catalogo, config
from .admin_extra import solo_admin
from .ajustes import _ajuste, guardar_ajuste
from .db import Usuario
from .web import ADMIN_MENU_CATALOGO, get_db, menu_categorias, render

router = APIRouter(prefix="/admin/portada")
AJUSTE = "portada"
CUANTOS = (4, 8, 12)
ESPECIALES = [("destacados", "★ Favoritas (productos destacados)"), ("nuevos", "Lo más nuevo"),
              ("descuentos", "Con descuento")]


def fuentes() -> list[tuple[str, str]]:
    """(valor, nombre) de donde puede salir un carrusel: especiales, categorías y subcategorías."""
    filas = list(ESPECIALES)
    for k, n in config.CATEGORIAS:
        filas.append((f"cat:{k}", n))
        filas += [(f"cat:{k}/{s}", f"{n} · {sn}") for s, sn in config.SUBCATEGORIAS.get(k, [])]
    return filas


def guardadas(db) -> list[dict]:
    try:
        return json.loads(_ajuste(db, AJUSTE) or "[]")
    except ValueError:
        return []


def _por_defecto(db) -> list[dict]:
    return [{"fuente": f"cat:{k}", "titulo": "", "cuantos": 8} for k, _ in menu_categorias(db)
            if k not in config.CATEGORIAS_ADULTOS]


def secciones(db) -> list[dict]:
    """Carruseles listos para la portada: titulo, liga y productos (los vacíos no salen)."""
    salida = []
    for s in guardadas(db) or _por_defecto(db):
        fuente, n = s.get("fuente", ""), int(s.get("cuantos") or 8)
        if fuente == "destacados":
            ps, liga, nombre = catalogo.listar(db, destacados=True, limite=n), "", "Favoritas"
        elif fuente == "nuevos":
            ps, liga, nombre = catalogo.listar(db, limite=n), "", "Lo más nuevo"
        elif fuente == "descuentos":
            ps, liga, nombre = catalogo.listar(db, descuentos=True, limite=n), "/descuentos", "Con descuento"
        elif fuente.startswith("cat:"):
            cat, _, sub = fuente[4:].partition("/")
            if cat not in config.CATEGORIA_NOMBRE:
                continue
            ps = catalogo.listar(db, categoria=cat, subcategoria=sub or None, limite=n)
            liga = f"/categoria/{cat}" + (f"/{sub}" if sub else "")
            nombre = config.CATEGORIA_NOMBRE[cat] + (f" · {dict(config.SUBCATEGORIAS.get(cat, [])).get(sub, '')}" if sub else "")
        else:
            continue
        if ps:
            salida.append({"titulo": (s.get("titulo") or "").strip() or nombre, "liga": liga, "productos": ps,
                           "clave": fuente.replace("cat:", "").replace("/", "-")})
    return salida


@router.get("", response_class=HTMLResponse)
def ver(request: Request, ok: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    filas = guardadas(db) or _por_defecto(db)
    return render(request, "admin/portada.html", filas=filas, fuentes=fuentes(), cuantos=CUANTOS, ok=ok,
                  personalizada=bool(guardadas(db)))


@router.post("/guardar")
async def guardar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    f = await request.form()
    validas = {v for v, _ in fuentes()}
    filas = []
    for i in range(int(str(f.get("total", "0")) or 0)):
        fuente = str(f.get(f"fuente_{i}", ""))
        if f.get(f"quitar_{i}") or fuente not in validas:
            continue
        try:
            orden = int(str(f.get(f"orden_{i}", i)))
        except ValueError:
            orden = i
        cuantos = int(f.get(f"cuantos_{i}", 8)) if str(f.get(f"cuantos_{i}", "8")).isdigit() else 8
        filas.append((orden, {"fuente": fuente, "titulo": str(f.get(f"titulo_{i}", "")).strip()[:60],
                              "cuantos": cuantos if cuantos in CUANTOS else 8}))
    lista = [s for _, s in sorted(filas, key=lambda x: x[0])]
    guardar_ajuste(db, AJUSTE, json.dumps(lista, ensure_ascii=False) if lista else "")
    db.commit()
    return RedirectResponse("/admin/portada?ok=1", 303)


@router.post("/restablecer")
def restablecer(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    guardar_ajuste(db, AJUSTE, "")
    db.commit()
    return RedirectResponse("/admin/portada?ok=1", 303)


ADMIN_MENU_CATALOGO.append(("/admin/portada", "Portada"))
