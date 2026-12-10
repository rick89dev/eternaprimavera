"""URL secreta del back-office (como la "admin URL" personalizada de Magento).

Por dentro las rutas siguen siendo /admin/..., pero desde fuera:
- solo se llega por config.ADMIN_PATH (p. ej. /panel-rb599b/...);
- /admin/... responde 404, para que nadie la encuentre probando la ruta común;
- los enlaces y redirecciones a /admin que salen en las páginas se reescriben a la ruta secreta.
"""
from . import config

INTERNA = "/admin"


class RutaAdmin:
    def __init__(self, app):
        self.app = app
        self.publica = config.ADMIN_PATH.rstrip("/")
        self.b_int, self.b_pub = INTERNA.encode(), self.publica.encode()

    def _reescribir(self, datos: bytes) -> bytes:
        # "/admin" seguido de / ? # " ' o fin; no toca palabras como /administracion.
        import re
        return re.sub(rb"(?<![\w/])/admin(?=[/?#\"'\s<]|$)", self.b_pub, datos)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.publica in ("", INTERNA):
            return await self.app(scope, receive, send)
        ruta = scope["path"]
        if ruta == INTERNA or ruta.startswith(INTERNA + "/"):
            return await self._404(send)
        if ruta == self.publica or ruta.startswith(self.publica + "/"):
            nueva = INTERNA + ruta[len(self.publica):]
            scope = dict(scope, path=nueva, raw_path=nueva.encode())

        inicio, cuerpo, es_html = {}, [], [False]

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                hdrs = []
                for k, v in msg.get("headers", []):
                    if k.lower() == b"location":
                        v = self._reescribir(v)
                    if k.lower() == b"content-type" and v.startswith(b"text/html"):
                        es_html[0] = True
                    hdrs.append((k, v))
                inicio.update(msg, headers=hdrs)
                if not es_html[0]:
                    await send(inicio)
                return
            if not es_html[0]:
                return await send(msg)
            cuerpo.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            datos = self._reescribir(b"".join(cuerpo))
            hdrs = [(k, v) for k, v in inicio["headers"] if k.lower() != b"content-length"]
            hdrs.append((b"content-length", str(len(datos)).encode()))
            await send(dict(inicio, headers=hdrs))
            await send({"type": "http.response.body", "body": datos})

        await self.app(scope, receive, enviar)

    async def _404(self, send):
        await send({"type": "http.response.start", "status": 404,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": "No encontrado".encode()})
