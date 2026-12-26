# Travailler sur PageQuay avec Codex

PageQuay est une passerelle Web privée et auto-hébergée. Pour situer la demande, consulte les sections utiles du README, de docs/STATUS.md et de decisions.md. Les fichiers de docs/definition/ décrivent le projet initial. Vérifie le comportement actuel dans le code, les tests et, pour l’API, docs/openapi.json.

## Conduire la tâche

- Définis le résultat observable attendu. Pour un correctif, reproduis le problème si possible et vérifie le même scénario après modification.
- Si une hypothèse est contestée, cherche une preuve dans le dépôt ou par un test ciblé. Corrige les erreurs établies et explique les désaccords qui subsistent.
- Si une méthode échoue, essaie une autre approche dans le périmètre autorisé. Demande l’accord de l’utilisateur avant de remplacer le résultat demandé. Termine les parties indépendantes et précise ce qui reste bloqué et pourquoi.
- Pour un travail long, annonce le plan puis signale les avancées utiles environ une fois par minute, surtout si un constat change la direction du travail. Évite les messages répétitifs pendant une attente.

## Préserver les garanties de PageQuay

- Maintiens l’isolation des profils Chromium par projet, les contrôles d’accès côté serveur et les restrictions réseau. Utilise des profils de test dédiés. Une vérification humaine exige une intervention manuelle.
- Distingue expiration du cache, redémarrage avec conservation de session et réinitialisation destructive. Cette dernière exige une confirmation explicite.
- Garde l’administration en français. Pour les guides bilingues concernés, synchronise les versions française et anglaise. Adapte les explications au lecteur et écarte les notes internes, les clés, les cookies et les données de navigation privées.

## Vérifier et rendre compte

Choisis les contrôles adaptés au changement. Pour le code Python, lance les tests ciblés avec `.venv/bin/pytest -q` suivi des chemins concernés. Pour une modification du contrat HTTP, vérifie aussi `tests/test_openapi.py`. Le README détaille les contrôles Ruff et les recettes navigateur.

Indique ce qui a été exécuté, les résultats et les limites. Distingue les simulations, les essais Chromium locaux et les essais sur des sites réels. Par exemple, un test sur une page enregistrée ne confirme pas la disponibilité actuelle d’un moteur de recherche.

Pour évaluer une évolution de ces consignes, modifie une règle à la fois et compare les mêmes tâches à modèle et effort de raisonnement constants. Vérifie notamment qu’un correctif inclut une preuve de régression et qu’une recette bloquée est signalée comme telle.
