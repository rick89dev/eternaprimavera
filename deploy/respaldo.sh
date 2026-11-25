#!/bin/bash
# Respaldo diario de todas las tiendas: base de datos + fotos. Guarda 14 días.
# Cron (root):  15 3 * * * /srv/tiendas/app/deploy/respaldo.sh
set -e
DEST=/srv/tiendas/respaldos
HOY=$(date +%F)
mkdir -p "$DEST"
for dir in /srv/tiendas/datos/*/; do
  t=$(basename "$dir")
  [ -f "$dir/tienda.db" ] && sqlite3 "$dir/tienda.db" ".backup '$DEST/$t-$HOY.db'" && gzip -f "$DEST/$t-$HOY.db"
  [ -d "$dir/media" ] && tar -czf "$DEST/$t-media-$HOY.tgz" -C "$dir" media
done
find "$DEST" -type f -mtime +14 -delete
