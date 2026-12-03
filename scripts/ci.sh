#!/usr/bin/env bash
# Vérifications de la CI locale (remplace .github/workflows/ci.yml et gitleaks.yml).
# Lancé par `ci-local` (hook pre-push) sur une copie propre du commit ; à la main : `ci-local`.
set -euo pipefail

# ruff + pytest sur les trois versions de Python de l'ancienne matrice, en parallèle.
verifier() { # $1 = version de Python
  local venv=$CI_ENV/py$1
  [ -d "$venv" ] || uv venv -q --python "$1" "$venv"
  uv pip install -q --python "$venv/bin/python" -r requirements.txt -r requirements-dev.txt
  "$venv/bin/ruff" check .
  "$venv/bin/python" -m pytest -q
}
pids=()
for py in 3.11 3.12 3.13; do
  ( verifier "$py" > "$CI_ENV/sortie-$py.log" 2>&1 ) & pids+=($!)
done
echec=0
for i in "${!pids[@]}"; do
  py=$(echo "3.11 3.12 3.13" | cut -d' ' -f$((i + 1)))
  wait "${pids[$i]}" || echec=1
  echo "::: Python $py"; cat "$CI_ENV/sortie-$py.log"
done
[ "$echec" = 0 ] || { echo "Échec sur au moins une version de Python."; exit 1; }

# Secrets : les commits poussés (tout l'historique si on ne connaît pas la base).
echo "::: gitleaks"
range=()
[ -n "${CI_BASE:-}" ] && range=(--log-opts "$CI_BASE..$CI_REV")
gitleaks git --no-banner --redact "${range[@]}" "$CI_REPO"
