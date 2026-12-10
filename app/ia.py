"""
Llenar la ficha de un producto con IA a partir de fotos + lo que escribe el admin.

Mismas reglas que el agente de WhatsApp: la IA describe SOLO lo que se ve o lo que
dijo el dueño; nunca inventa marcas, tallas ni medidas. Los números (lo que pagó,
precio de venta, piezas) solo se llenan si el dueño los escribió.
"""
from __future__ import annotations

import base64
import json
from io import BytesIO

from PIL import Image, ImageOps

from . import config
from .config import CATEGORIAS

def _reglas() -> str:
    """Instrucciones de la IA: cada tienda pone las suyas en tiendas/<clave>/ia.txt."""
    propia = config.TIENDA_DIR / "ia.txt"
    if propia.exists():
        return propia.read_text(encoding="utf-8")
    return (f"Escribes las fichas del catálogo de {config.NOMBRE}. Recibes fotos de UN producto y lo que "
            "escribió el dueño. Describe SOLO lo que se ve o lo que dijo el dueño; nunca inventes marcas, "
            "medidas ni materiales. Categorías válidas: {categorias}. Nunca inventes números: si el dueño "
            "no los escribió, null.")


def _subcategorias() -> list:
    from .config import SUBCATEGORIAS
    return sorted({k for subs in SUBCATEGORIAS.values() for k, _ in subs}) + [None]


def _esquema() -> dict:
    texto_o_null = {"type": ["string", "null"]}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["nombre", "resumen", "descripcion", "detalles", "categoria", "subcategoria", "condicion",
                     "talla", "marca", "costo", "precio", "piezas"],
        "properties": {
            "nombre": {"type": "string"},
            "resumen": {"type": "string"},
            "descripcion": {"type": "string"},
            "detalles": {"type": "string"},
            "categoria": {"type": "string", "enum": [k for k, _ in CATEGORIAS]},
            "subcategoria": {"type": ["string", "null"], "enum": _subcategorias()},
            "condicion": {"type": "string", "enum": ["nuevo", "usado"]},
            "talla": texto_o_null,
            "marca": texto_o_null,
            "costo": {"type": ["integer", "null"]},
            "precio": {"type": ["integer", "null"]},
            "piezas": {"type": ["integer", "null"]},
        },
    }


class SinClave(RuntimeError):
    pass


def _data_uri(datos: bytes, lado: int = 1024) -> str:
    """Reduce la foto (más rápido y barato) y la manda como JPEG en base64."""
    img = ImageOps.exif_transpose(Image.open(BytesIO(datos)))
    if img.mode != "RGB":
        fondo = Image.new("RGB", img.size, (255, 255, 255))
        fondo.paste(img, mask=img.convert("RGBA").split()[-1])
        img = fondo
    img.thumbnail((lado, lado))
    buf = BytesIO()
    img.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _limpiar(f: dict) -> dict:
    """Valida lo que regresa la IA antes de ponerlo en el formulario."""
    def num(v, minimo=0, maximo=1_000_000):
        return v if isinstance(v, int) and minimo <= v <= maximo else None
    from .config import SUBCATEGORIAS
    cats = {k for k, _ in CATEGORIAS}
    cat = f.get("categoria") if f.get("categoria") in cats else ("otros" if "otros" in cats else CATEGORIAS[-1][0])
    sub = f.get("subcategoria") if f.get("subcategoria") in dict(SUBCATEGORIAS.get(cat, [])) else ""
    return {
        "nombre": (f.get("nombre") or "").strip()[:150],
        "resumen": (f.get("resumen") or "").strip()[:250],
        "detalles": (f.get("detalles") or "").strip()[:1000],
        "descripcion": (f.get("descripcion") or "").strip()[:2000],
        "categoria": cat,
        "subcategoria": sub,
        "condicion": f.get("condicion") if f.get("condicion") in ("nuevo", "usado") else "usado",
        "talla": (f.get("talla") or "").strip()[:30],
        "marca": (f.get("marca") or "").strip()[:60],
        "costo": num(f.get("costo")),
        "precio": num(f.get("precio"), 1),
        "piezas": num(f.get("piezas"), 1, 999),
    }


async def llenar_ficha(fotos: list[bytes], texto: str) -> dict:
    if not config.OPENAI_API_KEY:
        raise SinClave("Falta la clave de OpenAI (OPENAI_API_KEY en el .env de la tienda).")
    from openai import AsyncOpenAI
    cliente = AsyncOpenAI(api_key=config.OPENAI_API_KEY, timeout=60)
    partes = [{"type": "text", "text": f"Lo que escribió el dueño: {texto.strip() or '(nada)'}"}]
    for datos in fotos[:6]:
        partes.append({"type": "image_url", "image_url": {"url": _data_uri(datos), "detail": "high"}})
    categorias = ", ".join(f'"{k}"' for k, _ in CATEGORIAS)
    r = await cliente.chat.completions.create(
        model=config.IA_MODELO,
        messages=[{"role": "system", "content": _reglas().replace("{categorias}", categorias)},
                  {"role": "user", "content": partes}],
        temperature=0.3,
        response_format={"type": "json_schema",
                         "json_schema": {"name": "ficha_producto", "schema": _esquema(), "strict": True}},
    )
    return _limpiar(json.loads(r.choices[0].message.content or "{}"))
