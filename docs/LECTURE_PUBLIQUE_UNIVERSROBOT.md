# Lire les pages trouvées par la recherche

Sur la branche `test/obscura-chromium`, le client peut soumettre une URL issue de `POST /search` à `POST /v1/projects/{slug}/read`. Le moteur de recherche fournit le classement des liens. PageQuay ouvre ensuite la page choisie dans une session anonyme éphémère. Le parcours des onglets persistants conserve son API pour les sessions interactives.

## Appel

Configurer `PQ_OBSCURA_EXECUTABLE` avec le chemin absolu du binaire Obscura sur l’hôte PageQuay, ou installer `obscura` dans le PATH du service. Redémarrer le service de test après configuration. L’intégration Obscura a été essayée avec la version 0.2.9 sur macOS Apple Silicon. Le secours utilise le Chromium installé par Playwright.

Envoyer `{"url":"https://carbonix.com.au/ottano/"}` avec les droits `content:read` et `browser:interact`. L’en-tête facultatif `Idempotency-Key` permet de retrouver le même job. La réponse HTTP 202 donne son URL. Quand `status` vaut `completed`, télécharger `result.url` avec la clé du projet pour obtenir le document structuré 1.0. Le reçu et le document contiennent `browser_routing`. Un job en échec expose son erreur et, si la lecture a commencé, les moteurs tentés.

## Décision de bascule

PageQuay exécute les scripts, fait défiler la page et contrôle le DOM monté après une attente. Il examine les dimensions naturelles et l’état de chargement des images pertinentes, demande le décodage de douze images admissibles au maximum et associe chaque iframe visible à son propre document extrait. Le contrôle continue dans les iframes lisibles. Un inventaire plafonné, une image manquante ou indécodable, une iframe vide ou illisible déclenchent un essai Chromium. Si Obscura classe toutes les iframes Web détectées comme masquées, Chromium revérifie leur visibilité. Un binaire Obscura indisponible déclenche aussi le secours. Le processus du premier navigateur est fermé avant le lancement du second.

Chaque tentative enregistre ses compteurs et ses motifs. `media_complete` indique si le contrôle du dernier navigateur a réussi. Le champ `partial` du document couvre également les refus réseau et les limites de l’export structuré. Les nombres d’images peuvent différer entre navigateurs, car leur mise en page et les DOM montés peuvent différer. Les fonds CSS, les éléments jamais montés et la lecture effective des vidéos échappent à ce contrôle.

Chaque tentative vérifie robots.txt pour son agent utilisateur. Le document principal doit rester sur l’URL HTTPS demandée. PageQuay arrête le job en cas de refus d’accès, de redirection du document, de défi ou de limitation par le serveur. Les lectures utilisent le proxy de sortie PageQuay. Obscura reçoit les réponses via CDP dans un processus dont les connexions sortantes sont bloquées. Chromium utilise son propre transport réseau et un profil neuf. Les requêtes applicatives demandant une méthode autre que GET ou HEAD peuvent laisser le document partiel.

## Vérification en direct

Le script crée un projet et une clé temporaires, appelle les routes publiques de soumission, de suivi et de téléchargement, et ouvre les pages des fabricants en direct. Pour reproduire le contrôle depuis l’environnement de développement de la branche :

```sh
python scripts/verify_public_read.py --obscura /chemin/vers/obscura
```

L’option `--artifacts /dossier/prive` conserve les documents complets pour le validateur du projet consommateur. Les compteurs, marqueurs attendus retrouvés et verdicts du passage du 12 décembre 2026 figurent dans les [mesures de la branche](LECTURE_PUBLIQUE_MESURES.jsonl). Les mesures antérieures de mémoire et de lecture directe sont dans le [comparatif des deux navigateurs](OBSCURA_DIRECT_UNIVERSROBOT.md).

| Page | Moteur retenu | Contenu retrouvé | Validateur UniversRobot |
| --- | --- | --- | --- |
| Naïo Oz | Chromium | Trois lecteurs YouTube lisibles, GNSS RTK, 8 h, 60 kg et 100 cm | `partial_content` |
| Unitree G1, `/g1/` | Obscura | 17 images dimensionnées et liste technique G1 / G1 EDU avec poids et charge du bras | Accepté |
| Carbonix Ottano | Obscura | 14 images dimensionnées, voilure fixe, VTOL et 6,5 m | Accepté |
| AgXeed | Chromium | Une iframe de formulaire lisible. Les deux marqueurs historiques du produit manquent dans les passages structurés | `partial_content` |
| Clearpath Husky A300 | Chromium | Quatre lecteurs intégrés lisibles, 100 kg, 2 m/s, ROS 2 et IP54. Une image reste incomplète | `partial_content` |
| Unitree G1, contrôle supplémentaire `/g1` | Arrêt pendant la tentative Obscura | Redirection HTTP vers `/g1/` refusée par le contrat d’URL exacte | Aucun document |

Le contrôle indépendant a passé chaque document téléchargé à `universrobot.pagequay_page.validate` avec `allow_truncated_strings=True`. Les documents Oz, AgXeed et Clearpath signalent des requêtes refusées par la règle de méthode HTTP de la lecture publique. AgXeed signale aussi une chaîne tronquée, Clearpath une image incomplète. Les valeurs techniques retrouvées sont les indications présentes dans les pages fabricant. Le passage par l’API de la branche vérifie la lecture des résultats de recherche. Le branchement de cette route dans le client UniversRobot relève de la mise à jour suivante.
