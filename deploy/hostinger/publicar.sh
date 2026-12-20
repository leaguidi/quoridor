#!/usr/bin/env bash
# Desde la máquina de desarrollo: tests + subir el código (lo commiteado) a ~/quoridor-deploy en hostinger-main.
# Después, en una terminal propia:  ssh -t hostinger-main 'sudo bash ~/quoridor-deploy/deploy/hostinger/setup.sh'
set -euo pipefail
cd "$(dirname "$0")/../.."
HOST="${HOST:-hostinger-main}"

if [ -n "$(git status --porcelain)" ]; then
  echo "Hay cambios sin commitear; se publica solo lo commiteado (HEAD)." >&2
fi

PY="$(realpath -ms "${PY:-.venv/bin/python}")"
if [ -x "$PY" ]; then
  (cd core && "$PY" -m pytest -q -p no:cacheprovider)
  (cd web && "$PY" -m pytest -q -p no:cacheprovider -W ignore)
else
  echo "AVISO: no encontré $PY; los tests se corren igual en el server." >&2
fi

REV="$(git rev-parse --short HEAD)"
TMP="$(mktemp -d)"
git archive --format=tar HEAD | tar -x -C "$TMP"
echo "$REV" > "$TMP/REVISION"
rsync -a --delete "$TMP/" "$HOST:quoridor-deploy/"
rm -rf "$TMP"
echo "Subido $REV a $HOST:~/quoridor-deploy"
echo "Ahora, en tu terminal:  ssh -t $HOST 'sudo bash ~/quoridor-deploy/deploy/hostinger/setup.sh'"
