# Sécurité

Ce dépôt contient un petit programme personnel, public, qui tourne sur une seule machine.

## Signaler une faille

Ne publiez pas le détail d'une faille dans une issue ou une discussion publique.
Écrivez en privé à l'auteur du dépôt, en passant par son profil GitHub, et décrivez :

- ce qui ne va pas, et où (fichier, fonction ou commande) ;
- comment le reproduire ;
- ce que cela permet à quelqu'un de faire.

Les corrections de sécurité se font sur la branche principale (`main`).

## Ce qui ne doit jamais être publié

Clés d'appairage, adresses Bluetooth réelles, identifiants, captures d'écran privées.
Les règles détaillées sont dans [AGENTS.md](AGENTS.md).

## Contrôles automatiques

La CI locale (`scripts/ci.sh`) vérifie les secrets (gitleaks), les dépendances épinglées
et fait une analyse statique de sécurité (bandit). Voir le README, section « Development and release ».
