#!/bin/sh
export PYTHONPATH="/app/share/passa-ou-repassa-selecionador:${PYTHONPATH}"
exec python3 /app/share/passa-ou-repassa-selecionador/culling.py "$@"
