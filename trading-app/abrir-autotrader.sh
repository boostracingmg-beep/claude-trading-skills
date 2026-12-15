#!/bin/bash
# macOS: double-click to open. Linux: run ./abrir-autotrader.sh
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10+ nao encontrado. Instale gratis em https://www.python.org/downloads/ e abra de novo."
  open "https://www.python.org/downloads/" 2>/dev/null || xdg-open "https://www.python.org/downloads/" 2>/dev/null
  read -r -p "Pressione Enter para sair"
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "Preparando o Autotrader pela primeira vez (1 a 3 minutos)..."
  "$PY" -m venv .venv || { read -r -p "Erro ao criar o ambiente. Enter para sair"; exit 1; }
fi
if [ ! -f .venv/instalado-v2.ok ]; then
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt \
    || { read -r -p "Erro ao instalar dependencias. Enter para sair"; exit 1; }
  touch .venv/instalado-v2.ok
fi
[ -f config.yaml ] || cp config.example.yaml config.yaml

echo "Abrindo o Autotrader no navegador. Deixe esta janela aberta; feche-a para encerrar."
exec .venv/bin/python -m autotrader --config config.yaml serve --open
