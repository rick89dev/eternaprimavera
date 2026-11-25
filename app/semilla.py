"""
Carga el catálogo inicial de la tienda (tiendas/<clave>/semilla/productos.json) si aún no hay productos.
Uso:  python -m app.semilla          (no hace nada si ya hay productos)
      python -m app.semilla --forzar (agrega aunque ya haya)
"""
import json
import sys

from sqlalchemy import func, select

from . import catalogo, config
from .db import Producto, SessionLocal, init_db


def cargar(forzar: bool = False) -> int:
    archivo = config.TIENDA_DIR / "semilla" / "productos.json"
    if not archivo.exists():
        return 0
    init_db()
    with SessionLocal() as db:
        if not forzar and db.scalar(select(func.count()).select_from(Producto)):
            return 0
        n = 0
        for d in json.loads(archivo.read_text(encoding="utf-8")):
            fotos = [(config.TIENDA_DIR / "semilla" / "img" / f).read_bytes() for f in d.pop("fotos", [])]
            catalogo.crear(db, fotos=fotos, creado_por="semilla", piezas=1, **d)
            n += 1
        return n


if __name__ == "__main__":
    n = cargar("--forzar" in sys.argv)
    print(f"Catálogo inicial: {n} productos cargados." if n else "Catálogo inicial: ya había productos, no se cargó nada.")
