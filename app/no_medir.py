"""Aparatos de la familia que no se cuentan en las métricas (dic 2026).

En cada computadora o celular propio se abre una vez /no-contarme: el sitio pone la cookie no_medir=1
(400 días, se renueva en cada visita) y desde ahí en ese aparato no se cargan Google Analytics, Tag Manager,
el Pixel de Meta ni Microsoft Clarity, y los clics a WhatsApp no se guardan en las métricas.
Los pedidos, formularios y prospectos se guardan igual: solo se deja de medir. /contarme la quita.
"""
from http.cookies import SimpleCookie

COOKIE = "no_medir"
DURACION = 34560000  # 400 días, el máximo que aceptan los navegadores
OMITIR = ("/static", "/media", "/favicon", "/robots.txt")

_PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{titulo}</title></head>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:15vh auto;padding:0 20px;line-height:1.5">
<p style="font-size:20px">{titulo}</p>
<p><a href="{href}">{enlace}</a> · <a href="/">Ir al sitio</a></p>
</body></html>"""

_RUTAS = {
    "/no-contarme": ("1", DURACION, "Listo: las visitas desde este aparato ya no se cuentan en las métricas.",
                     "/contarme", "Volver a contar este aparato"),
    "/contarme": ("", 0, "Listo: este aparato vuelve a contarse.",
                  "/no-contarme", "Dejar de contar este aparato"),
}


def sin_medir(cookies) -> bool:
    """True si la visita viene de un aparato marcado con /no-contarme."""
    return (cookies or {}).get(COOKIE) == "1"


def _cookie(valor: str, edad: int) -> bytes:
    return f"{COOKIE}={valor}; Path=/; Max-Age={edad}; SameSite=Lax; Secure; HttpOnly".encode()


def _tiene_cookie(scope) -> bool:
    for k, v in scope.get("headers", []):
        if k == b"cookie":
            c = SimpleCookie()
            try:
                c.load(v.decode("latin-1"))
            except Exception:  # noqa: BLE001 - una cookie mal formada no debe tirar la página
                continue
            if COOKIE in c and c[COOKIE].value == "1":
                return True
    return False


class NoMedir:
    """Middleware: sirve /no-contarme y /contarme, y renueva la cookie mientras exista."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        ruta = scope["path"].rstrip("/") or "/"
        if ruta in _RUTAS and scope.get("method") in ("GET", "HEAD"):
            valor, edad, titulo, href, enlace = _RUTAS[ruta]
            cuerpo = _PAGINA.format(titulo=titulo, href=href, enlace=enlace).encode()
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store"),
                (b"x-robots-tag", b"noindex"), (b"content-length", str(len(cuerpo)).encode()),
                (b"set-cookie", _cookie(valor, edad))]})
            await send({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else cuerpo})
            return
        if scope.get("method") != "GET" or scope["path"].startswith(OMITIR) or not _tiene_cookie(scope):
            return await self.app(scope, receive, send)

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                msg = dict(msg, headers=[*msg.get("headers", []), (b"set-cookie", _cookie("1", DURACION))])
            await send(msg)

        await self.app(scope, receive, enviar)
