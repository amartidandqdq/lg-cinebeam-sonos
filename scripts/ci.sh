#!/usr/bin/env bash
# Vérifications de la CI locale (remplace les workflows GitHub ci.yml, gitleaks.yml, codeql.yml et scorecard.yml).
# Lancé par `ci-local` (hook pre-push) sur une copie propre du commit ; à la main : `ci-local`.
set -euo pipefail

# ruff + pytest sur les trois versions de Python de l'ancienne matrice, en parallèle.
# Les environnements restent dans CI_ENV et sont refaits quand requirements*.txt change.
. scripts/ci_venv.sh
verifier() { # $1 = version de Python
  local venv=$CI_ENV/py$1
  preparer_venv "$1" "$venv" requirements.txt requirements-dev.txt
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

# Dépendances épinglées (équivalent local de Scorecard « Pinned-Dependencies ») : name==version, rien d'autre.
echo "::: dépendances épinglées"
for f in requirements*.txt; do
  non_epinglees=$(grep -vE '^[[:space:]]*(#|$)' "$f" | grep -vE '^[A-Za-z0-9._-]+==[A-Za-z0-9._+!-]+$' || true)
  if [ -n "$non_epinglees" ]; then
    echo "$f : dépendance non épinglée (il faut name==version) :"; echo "$non_epinglees"; exit 1
  fi
done

# Analyse de sécurité statique (équivalent local de CodeQL) : bandit, avis moyens et graves seulement (-ll).
# Un faux positif se marque sur sa ligne : « # raison  # nosec Bxxx » (voir README, « Développement »).
echo "::: bandit"
"$CI_ENV/py3.13/bin/bandit" -q -r . -x ./.venv -ll

# Secrets : les commits poussés. Base connue : CI_BASE..CI_REV. Base inconnue (nouvelle branche) :
# tous les commits de CI_REV qui ne sont encore sur aucune branche distante, pas seulement le dernier.
echo "::: gitleaks"
if [ -n "${CI_BASE:-}" ]; then
  plage="$CI_BASE..$CI_REV"
else
  plage="$CI_REV --not --remotes"
fi
gitleaks git --no-banner --redact --log-opts "$plage" "$CI_REPO"
