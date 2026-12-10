"""SEO: robots.txt y sitemap.xml (copiado de ReyBasar y adaptado).

Todo se arma con el dominio que se está visitando. El sitemap se genera en cada visita: un producto
nuevo aparece solo y uno que se oculta sale solo. Las categorías de adultos no se anuncian
(piden confirmar la edad, y Google no debe mostrarlas).
"""
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response

from . import catalogo, config
from .web import get_db, menu_categorias

router = APIRouter()

# Páginas que no sirven en Google: carrito, cuenta del cliente, pedidos, búsquedas, API.
# El admin no se menciona: su dirección puede ser secreta y sus páginas ya llevan "noindex".
NO_RASTREAR = ("/carrito", "/cuenta", "/pedido/", "/buscar", "/api/", "/e/")

PAGINAS_FIJAS = [("", "daily", "1.0"), ("preguntas-frecuentes", "monthly", "0.5"),
                 ("aviso-de-privacidad", "yearly", "0.1"), ("terminos-y-condiciones", "yearly", "0.1")]


def raiz(request: Request) -> str:
    """https://dominio sin diagonal final (en producción, el dominio de la tienda)."""
    return str(request.base_url).rstrip("/")


def absoluta(base: str, url: str) -> str:
    if url.startswith("//"):
        return "https:" + url
    return url if url.startswith("http") else base + "/" + url.lstrip("/")


@router.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    lineas = ["User-agent: *", "Allow: /"] + [f"Disallow: {r}" for r in NO_RASTREAR]
    lineas += [f"Disallow: /categoria/{c}" for c in sorted(config.CATEGORIAS_ADULTOS)]
    lineas += ["", f"Sitemap: {raiz(request)}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(lineas), headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request, db=Depends(get_db)):
    base = raiz(request)

    def url(ruta: str, frecuencia: str, prioridad: str, extra: str = "", fecha: str = "") -> str:
        f = f"<lastmod>{fecha}</lastmod>" if fecha else ""
        return (f"<url><loc>{escape(base + '/' + ruta)}</loc>{f}<changefreq>{frecuencia}</changefreq>"
                f"<priority>{prioridad}</priority>{extra}</url>")

    partes = [url(r, fr, pr) for r, fr, pr in PAGINAS_FIJAS]
    for clave, _ in menu_categorias(db):  # solo categorías con productos visibles
        if clave in config.CATEGORIAS_ADULTOS:
            continue
        partes.append(url(f"categoria/{clave}", "daily", "0.7"))
        partes += [url(f"categoria/{clave}/{sub}", "weekly", "0.6") for sub, _ in config.SUBCATEGORIAS.get(clave, [])]
    for p in catalogo.listar(db):  # a la venta y sin lo de adultos
        fotos = "".join(f"<image:image><image:loc>{escape(absoluta(base, f.url))}</image:loc></image:image>"
                        for f in p.fotos[:5])
        fecha = p.creado.strftime("%Y-%m-%d") if getattr(p, "creado", None) else ""
        partes.append(url(f"producto/{p.slug}", "weekly", "0.8", fotos, fecha))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
           + "\n".join(partes) + "\n</urlset>\n")
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=900"})
