#!/usr/bin/env bash
# Vérifications de la CI locale (remplace .github/workflows/ci.yml et gitleaks.yml).
# Lancé par `ci-local` (hook pre-push) sur une copie propre du commit ; à la main : `ci-local`.
set -euo pipefail

# ruff + pytest sur les trois versions de Python de l'ancienne matrice.
for py in 3.11 3.12 3.13; do
  echo "::: Python $py"
  venv=$CI_ENV/py$py
  [ -d "$venv" ] || uv venv -q --python "$py" "$venv"
  uv pip install -q --python "$venv/bin/python" -r requirements.txt -r requirements-dev.txt
  "$venv/bin/ruff" check .
  "$venv/bin/python" -m pytest -q
done

# Secrets : les commits poussés (tout l'historique si on ne connaît pas la base).
echo "::: gitleaks"
range=()
[ -n "${CI_BASE:-}" ] && range=(--log-opts "$CI_BASE..$CI_REV")
gitleaks git --no-banner --redact "${range[@]}" "$CI_REPO"
