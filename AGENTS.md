# lg-cinebeam-sonos — fiche projet et consignes agents

> Dernière mise à jour de la fiche : 2026-12-04

## Fiche projet

- **À quoi ça sert** : Un petit programme qui rebranche la barre de son Sonos en Bluetooth quand le projecteur LG CineBeam se rallume. Il marche avec ou sans accès administrateur (« root ») au projecteur.
- **État au 2026-11-29** : Version 0.5.1 en service sur le m720q. Une branche `untangle/2026-11-29` réorganise le code sans changer son comportement, et corrige quelques défauts (voir `CHANGELOG.md`, section Unreleased). Elle n'est pas encore déployée : le service tourne toujours avec l'ancien code. Les 163 tests automatiques passent sur cette branche. Le fichier `~/sonos-watcher/VERSION` affiche encore 0.3.2 : ne pas s'y fier. Attention : les anciens tests écrivaient de fausses lignes de tentative dans le vrai journal `~/sonos-watcher/watcher.log` ; ce défaut est corrigé, mais des lignes du 29 novembre y restent.
- **Fichiers clés** :
  - `watcher/sonos-watcher.py` : le programme principal
  - `watcher/sonos-watcher.service` et `watcher/watcher.env.example` : le service et le modèle de réglages
  - `tools/install.py` : installe le programme (sans le démarrer)
  - `README.md` : fonctionnement, réglages, dépannage
  - `docs/validation.md` : ce qui a été vraiment testé sur le matériel
- **Lancer / tester** :
  - Tests : `.venv/bin/python -m pytest -q` et `.venv/bin/ruff check .`
  - CI complète (tout ce qui compte avant un push) : `ci-local run` lance `scripts/ci.sh`. Voir la section « CI locale » plus bas.
  - État du service : `systemctl --user status sonos-watcher`
  - Installation et diagnostic : voir `README.md`. Mise à jour et retour arrière : voir `docs/operations.md`.
  - Le dépôt est **public** : jamais de clé, d'adresse Bluetooth réelle ni de capture d'écran privée.
  - Ne pas déployer ni redémarrer le service sans demande explicite.
- **Liens** : projecteur LG CineBeam (HU710QKE), barre Sonos Arc Ultra, machine m720q (fait tourner le service). Dossiers voisins : `lg-cinebeam-sonos-campaign` (essais répétés d'extinction et rallumage), `cinebeam-projector` (accès root du projecteur).
- **En attente** :
  - Essais sur le matériel ([ticket #11](https://github.com/amartidandqdq/lg-cinebeam-sonos/issues/11)) : 30 cycles réussis d'affilée, 48 h sans interruption, vérification stricte du certificat, droits d'appairage minimaux
  - Relire et déployer la branche `untangle/2026-11-29` (pas encore poussée sur GitHub)
  - Nettoyer à la main les fausses lignes de test du 29 novembre dans `~/sonos-watcher/watcher.log`

## CI locale

- La CI tourne sur le m720q depuis le 2026-12-03. GitHub Actions ne lance plus rien pour les pushes.
- `scripts/ci.sh` est la suite de référence : ruff et pytest sur Python 3.11, 3.12 et 3.13, dépendances épinglées, analyse de sécurité bandit, recherche de secrets gitleaks.
- Le hook `.githooks/pre-push` lance `ci-local`. Si la CI échoue, le push est bloqué.
- Après un clone : `ci-local install` (active le hook).
- Tester avant de pousser : `ci-local run`. Pour tout forcer : `ci-local run --full`.
- Relire un échec : `ci-local log`.
- `SKIP_CI=1` seulement à titre exceptionnel, et sur demande explicite de l'utilisateur.
- Un échec poussé est corrigé tout seul par `rustrak-autofix/ci_local_fix.py`, qui pousse directement sur la branche suivie (`main`).
- Les dépendances (mises à jour patch et mineures de `requirements*.txt`) sont mises à jour le lundi par `rustrak-autofix/deps_local.py`. Dependabot n'est plus utilisé.
- Ne pas attendre de checks GitHub, et ne pas ouvrir de PR pour faire tourner la CI.
- Décision (2026-12-04) : CodeQL et OpenSSF Scorecard sont remplacés par `bandit -ll` (avis moyens et graves) et gitleaks, en local. Bandit trouve moins que CodeQL (il ne suit pas les données d'une fonction à l'autre) ; c'est accepté. Un faux positif bandit se marque sur sa ligne (`# raison  # nosec Bxxx`), jamais en excluant un fichier entier.
- Les environnements Python de la CI sont gardés d'un push à l'autre et refaits à neuf quand `requirements*.txt` change (`scripts/ci_venv.sh`).

## Règle d'auto-mise-à-jour (obligatoire)

1. Tout agent lit cette fiche avant de travailler dans ce dépôt.
2. Tout agent qui modifie ce dépôt met à jour la fiche dans le même commit : la date en tête, la ligne « État au », et « En attente » si le changement les concerne. Un commit qui laisse la fiche fausse est incomplet.
3. Phrases courtes en français simple : l'utilisateur n'est pas développeur.
