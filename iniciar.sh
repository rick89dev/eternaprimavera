#!/bin/bash
# Arranca una tienda en local:  ./iniciar.sh                 → Eterna Primavera en http://localhost:8030
#                               TIENDA=otra PUERTO=8031 ./iniciar.sh
cd "$(dirname "$0")"
export TIENDA="${TIENDA:-eternaprimavera}"
PUERTO="${PUERTO:-8030}"

# Se necesita Python 3.11 o más nuevo (el python3 de Xcode en macOS es 3.9).
PY=""
for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Necesitas Python 3.11 o más nuevo. Instálalo con:  brew install python@3.12"
  exit 1
fi

# Si el entorno se creó con un Python viejo, se vuelve a crear
if [ -x .venv/bin/python ] && ! .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  echo "El entorno .venv usa un Python viejo; lo vuelvo a crear con $($PY --version)…"
  rm -rf .venv
fi
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m app.semilla || exit 1
echo ""
echo "  Tienda:  http://localhost:$PUERTO"
echo "  Admin:   http://localhost:$PUERTO/admin   (la primera cuenta que registres queda como administrador)"
echo ""
exec .venv/bin/uvicorn app.main:app --reload --port "$PUERTO" --reload-dir app --reload-dir "tiendas/$TIENDA"
