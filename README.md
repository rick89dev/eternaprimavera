# Motor de tienda (Eterlabs)

Un solo código para varias tiendas. Sale de ReyBasar (FastAPI + SQLite, sin servicios externos) y cada
negocio es una carpeta en `tiendas/<clave>/`. Primera tienda: **Eterna Primavera** (gelatinas bajo pedido).

## Arrancar en local

```bash
./iniciar.sh                          # Eterna Primavera en http://localhost:8030
TIENDA=otra PUERTO=8031 ./iniciar.sh  # otra tienda
```

- La primera vez crea `.venv`, instala dependencias y carga el catálogo inicial de la tienda.
- Clientes y administradores entran por accesos separados: clientes en `/cuenta/entrar`; administradores en `/admin/entrar` (o en `ADMIN_PATH` + `/entrar` si usas ruta secreta), con su propia sesión. Desde la tienda solo se crean clientes: un correo en `ADMINS=` del `.env` se vuelve administrador al entrar por el acceso de admin, y los demás se dan de alta en Admin › Usuarios.
- Datos locales: `datos/<tienda>/` (base de datos y fotos). Bórrala para empezar de cero.

## Qué hay en cada tienda

```
tiendas/eternaprimavera/
  tienda.toml      marca, contacto, módulos, entregas, categorías, preguntas frecuentes
  .env             secretos (Mercado Pago, OpenAI, SECRET_KEY) — copia .env.ejemplo
  ia.txt           instrucciones de la IA que llena fichas desde fotos
  templates/       plantillas propias (tienen prioridad sobre las del motor)
  static/          tienda.css, admin.css, favicon → se sirven en /tienda/
  semilla/         catálogo inicial (productos.json + fotos)
```

### Módulos (`[modulos]` en tienda.toml)
| Clave | Qué hace |
|---|---|
| `modo` | `inventario` (piezas contadas, se apartan) o `bajo_pedido` (nunca se agota; el límite es el cupo por día) |
| `fecha_entrega` | el cliente elige fecha; valida anticipación y cupo (`[entrega]`) |
| `login_obligatorio` | `false` = se puede comprar sin cuenta (enlace privado al pedido) |
| `mercadopago` | pago en línea con Checkout Pro (se activa cuando hay `MP_ACCESS_TOKEN`) |
| `condicion`, `talla`, `marca`, `costo`, `consigna` | campos que se muestran en el admin y la tienda |

## Pagos (Mercado Pago Checkout Pro)
- La tarjeta nunca pasa por el servidor; el precio lo calcula el servidor.
- El pedido queda **apartado** `minutos_para_pagar`; si no se paga, se cancela solo y libera la fecha.
- `/api/mp/webhook` valida la firma `x-signature`, consulta el pago a la API y compara monto y moneda.
- En local (sin https) el webhook no llega: al regresar de Mercado Pago, `/pedido/<token>` consulta el
  pago directo a la API para confirmarlo.
- OXXO y transferencia están excluidos (tardan días en confirmarse).

## Admin (`/admin`)
Resumen y finanzas, productos (fotos, IA, descripción corta/larga, detalles), pedidos (fecha de entrega,
pago en línea, estados), gastos y usuarios.

## Marketing (`/admin/marketing`, módulo `marketing = true`)
Publicaciones para la página de Facebook: campaña de arranque, publicaciones de productos con sus fotos
reales, "parrilla" de varios días (un producto a las 2 pm y un tema libre de la IA a las 8 pm),
calendario para arrastrar fechas y publicación programada. Nada se publica sin aprobación del admin.
- Identidad (colores, fuentes, logo), reglas de la IA y campaña: `tiendas/<clave>/marketing.toml`.
- Facebook: `FB_PAGE_ID` y `FB_PAGE_TOKEN` en el `.env`. La IA usa `OPENAI_API_KEY`.
- Las categorías `adultos = true` nunca se ofrecen para Facebook.

## API para el bot de WhatsApp
Con `BOT_TOKEN` en el `.env`: `Authorization: Bearer <token>`
- `POST /api/productos` (multipart: nombre, categoria, precio, resumen, descripcion, detalles, costo, fotos[])
- `GET /api/productos?q=` · `POST /api/productos/{id}/estado`

## Crear una tienda nueva
1. Copia `tiendas/eternaprimavera` a `tiendas/<clave>` y edita `tienda.toml`.
2. Ajusta `static/tienda.css` (colores) y, si quieres otro diseño, las plantillas de `templates/`.
3. `TIENDA=<clave> PUERTO=8031 ./iniciar.sh`

## Pendiente (siguientes versiones)
- Pasar ReyBasar como tienda (`tiendas/reybasar`), con consignación y contratos como módulo.
- Fondo uniforme automático para fotos que llegan por el bot.
- Avisos por WhatsApp al negocio cuando entra un pedido pagado.
