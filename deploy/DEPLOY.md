# Despliegue

Un solo código en `/srv/tiendas/app` y una instancia por tienda (`tienda@<clave>`), cada una con su
puerto, su `.env` en `/etc/tiendas/<clave>.env` y sus datos en `/srv/tiendas/datos/<clave>/`.

## Primera vez (por tienda)
1. `cp deploy/tienda.env.ejemplo /etc/tiendas/eternaprimavera.env` y llénalo (chmod 600).
2. `cp deploy/tienda@.service /etc/systemd/system/ && systemctl daemon-reload`
3. `sudo -u tiendas TIENDA=eternaprimavera DATOS_DIR=/srv/tiendas/datos/eternaprimavera .venv/bin/python -m app.semilla`
4. `systemctl enable --now tienda@eternaprimavera`
5. nginx con `deploy/nginx-tienda.conf` + certbot (Mercado Pago exige https).
6. En Mercado Pago → Webhooks: URL `https://<dominio>/api/mp/webhook`, evento "Pagos"; copia la clave secreta a `MP_WEBHOOK_SECRET`.

## Actualizar
    cd /srv/tiendas/app && sudo -u tiendas git pull && sudo -u tiendas .venv/bin/pip install -q -r requirements.txt && systemctl restart 'tienda@*'
