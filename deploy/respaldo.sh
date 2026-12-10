#!/bin/bash
# Respaldo diario de todas las tiendas: base de datos + fotos. Guarda 14 días.
# Cada tienda en la carpeta común de respaldos del servidor: /srv/respaldo/<tienda>/
# Cron (root):  15 3 * * * /srv/tiendas/app/deploy/respaldo.sh
set -e
BASE=/srv/respaldo
HOY=$(date +%F)
for dir in /srv/tiendas/datos/*/; do
  t=$(basename "$dir")
  DEST="$BASE/$t"
  mkdir -p "$DEST"
  [ -f "$dir/tienda.db" ] && sqlite3 "$dir/tienda.db" ".backup '$DEST/$t-$HOY.db'" && gzip -f "$DEST/$t-$HOY.db"
  [ -d "$dir/media" ] && tar -czf "$DEST/$t-media-$HOY.tgz" -C "$dir" media
  find "$DEST" -type f -mtime +14 -delete
done
