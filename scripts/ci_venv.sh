# Environnements Python de la CI locale, à sourcer depuis scripts/ci.sh (testé par tests/test_ci_venv.py).
# preparer_venv VERSION DOSSIER FICHIER_REQUIREMENTS... : garde l'environnement d'un lancement à l'autre
# tant que les fichiers de dépendances ne changent pas ; sinon le refait à neuf, pour qu'une dépendance
# retirée ou rétrogradée ne reste pas installée. L'empreinte n'est écrite qu'après une installation réussie.
# Si la reconstruction échoue, l'ancien environnement est remis en place (un venv ne se déplace pas :
# on construit au bon endroit après avoir mis l'ancien de côté).
# Dans le bac à sable (CI_SANDBOXED=1, pas de réseau), uv n'utilise que son cache (--offline).
preparer_venv() {
  local version=$1 venv=$2; shift 2
  local empreinte hors_ligne=() args=() f
  empreinte=$( { echo "python $version"; cat -- "$@"; } | sha256sum | cut -d' ' -f1)
  if [ -x "$venv/bin/python" ] && [ "$(cat "$venv/.ci-empreinte" 2>/dev/null)" = "$empreinte" ]; then
    return 0
  fi
  [ "${CI_SANDBOXED:-0}" = 1 ] && hors_ligne=(--offline)
  for f in "$@"; do args+=(-r "$f"); done
  rm -rf "$venv.ancien"
  [ -d "$venv" ] && mv "$venv" "$venv.ancien"
  if uv venv -q "${hors_ligne[@]}" --python "$version" "$venv" &&
     uv pip install -q "${hors_ligne[@]}" --python "$venv/bin/python" "${args[@]}"; then
    echo "$empreinte" > "$venv/.ci-empreinte"
    rm -rf "$venv.ancien"
    return 0
  fi
  rm -rf "$venv"
  [ -d "$venv.ancien" ] && mv "$venv.ancien" "$venv"
  return 1
}
