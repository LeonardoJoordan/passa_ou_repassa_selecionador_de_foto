#!/bin/sh
export PYTHONPATH="/app/share/passa-ou-repassa-selecionador:${PYTHONPATH}"
# -s: ignora pacotes Python instalados na pasta pessoal do usuário.
exec python3 -s /app/share/passa-ou-repassa-selecionador/culling.py "$@"
