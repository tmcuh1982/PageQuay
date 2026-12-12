# Recherche web UniversRobot avec Obscura et Chromium

Le 12 décembre 2026, trois recherches DuckDuckGo connues d’UniversRobot ont déclenché une vérification humaine sur chacun des deux navigateurs. Chaque navigateur a rendu zéro lien exploitable sur les trois tentatives. Deux de ces requêtes avaient autrefois classé la fiche du fabricant en première position. Pour la recherche autonome, cette série ne justifie donc pas un changement de navigateur.

## Recherche en direct

Chaque ligne correspond à une tentative par navigateur sur la première page HTML de DuckDuckGo. Les nombres entre parenthèses sont les limites demandées.

| Requête exacte | Région | Historique UniversRobot | PageQuay + Chromium | Obscura |
| --- | --- | --- | --- | --- |
| Naïo Technologies Oz robot officiel | fr-fr (10) | 30 novembre, 10 résultats en mode visible. En mode sans interface, attente humaine puis délai expiré. | Attente humaine, 0 | Attente humaine, 0 |
| Unitree G1 humanoid robot official | us-en (3) | 13 novembre, 3 résultats. La fiche G1, la fiche G1-D et la boutique Unitree occupaient les trois premières places. | Attente humaine, 0 | Attente humaine, 0 |
| Carbonix Ottano official aircraft product Carbonix | fr-fr (10) | 6 décembre, 10 résultats. La fiche Carbonix Ottano était première. | Attente humaine, 0 | Attente humaine, 0 |

Les références du journal UniversRobot sont CHG-20261130-006/007 pour Oz, CHG-20261113-005 pour Unitree et CHG-20261206-090 pour Ottano. Les limites et régions du test sont indiquées ci-dessus. La région historique d’Ottano reste indéterminée dans l’export consulté.

Un contrôle avec la recherche web intégrée, indépendant de DuckDuckGo et des deux navigateurs, a retrouvé les fiches [Oz](https://www.naio-technologies.com/oz/) et [Unitree G1](https://www.unitree.com/g1/). Pour Ottano, la recherche a aussi remonté d’autres pages de Carbonix. L’URL exacte utilisée pour le test de lecture vient du premier résultat historique d’UniversRobot.

## Lecture de résultats connus

Pour isoler la capacité de lecture, un document HTML minimal au format DuckDuckGo a été reconstruit localement à partir des titres, URL et extraits publics de deux exports historiques. Les liens encodés ont ensuite été relus avec le lecteur isolé de PageQuay et analysés avec son adaptateur DuckDuckGo. Chromium a conservé les 3 résultats Unitree et les 10 résultats Ottano, dans l’ordre et avec les trois champs identiques. Obscura connecté via CDP a obtenu le même résultat. Cette épreuve couvre la lecture d’une liste déjà disponible. Le HTML original des pages du moteur et la pagination en direct restent hors de cette mesure.

## Lecture directe des pages fabricant

Les URL ont été fournies séparément aux navigateurs après les échecs de recherche. Le nombre de caractères porte sur le texte principal rendu à l’adresse exacte au moment de la mesure. La présence d’un champ dépend aussi du contenu rendu et de l’instant de lecture.

| Page | Chromium via l’API PageQuay | Obscura standard | Contenu observé |
| --- | ---: | ---: | --- |
| [Naïo Oz](https://www.naio-technologies.com/oz/) | 4 014 | 4 399 | Les deux lisent une autonomie annoncée de 8 h maximum, le guidage GNSS RTK, une capacité de relevage de 60 kg et une largeur maximale de 100 cm selon l’outil. |
| [Unitree G1](https://www.unitree.com/g1/) | 6 028 | Adresse exacte perdue | Chromium a lu le tableau G1 / G1 EDU et les rubriques poids, charge du bras et batterie. Obscura a obtenu le titre mais observé le chemin /g1 sans slash final. Le texte est écarté de ce résultat. |
| [Carbonix Ottano](https://carbonix.com.au/ottano/) | 2 654 | 2 734 | Les deux retrouvent le modèle, la voilure fixe et le décollage et atterrissage verticaux. |
| [AgXeed](https://www.agxeed.com/) | 5 279 | 7 077 | Les deux lisent la FAQ AgBot T2 5 Series et l’attelage trois points. Obscura restitue plusieurs fois certaines entrées de FAQ. |
| [Clearpath Husky A300](https://clearpathrobotics.com/husky-a300-unmanned-ground-vehicle-robot/) | 6 258 | 6 710 | Les deux lisent la vitesse maximale annoncée de 2 m/s et la mention de ROS 2. |

Le changement de chemin Unitree est cohérent avec la [réécriture différée déjà observée dans Chromium](testing/UNITREE_URL_SCOPE.md). Le succès Chromium de cette série correspond à l’instant de sa capture. Les tests AgXeed et Clearpath portent sur le texte principal. Ils ne requalifient pas les anciens incidents d’export structuré et de couverture des iframes.

## Conditions et reproduction

- macOS 27.2.1, Apple Silicon, Playwright 1.63.0, Chromium distribué avec Playwright (153.0.8010.12), PageQuay 1.2.5 basé sur 604c1e3. Obscura utilise l’archive standard arm64 de la [version v0.2.9](https://github.com/h4ckf0r0day/obscura/releases/tag/v0.2.9), empreinte SHA-256 vérifiée : `4b3dbc9326c935954c6e7f7f119d5e0919b7e9c8647e713f415b87bd036813ca`.
- Chromium a utilisé une instance PageQuay jetable sans interface et une clé éphémère. Envoyer un POST sur la route de recherche avec les chaînes et limites du tableau, moteur duckduckgo et locales fr-FR ou en-US. Chaque job a signalé le défi puis expiré après les 4 secondes prévues pour l’intervention humaine dans ce banc. Pour les fiches, demander la navigation avec respect_robots=true et expected_url, puis l’export de texte avec la même URL attendue.
- Obscura a utilisé un processus de lecture par URL dans un bac à sable macOS, avec le proxy de sortie PageQuay. Pour la recherche, utiliser l’URL produite par l’adaptateur PageQuay, évaluer le DOM après 2 secondes et arrêter la lecture à la détection du formulaire de vérification. Pour les fiches, utiliser l’option --obey-robots, comparer location.href à l’URL exacte et relever le texte du document principal. Ce parcours CLI ne qualifie pas les garanties d’une intégration complète à l’API.
- Le [rejeu local](../scripts/replay_obscura_search.py) accepte en arguments les exports UniversRobot au format JSON. Dans un environnement PageQuay installé, exécuter `python scripts/replay_obscura_search.py UNITREE.json OTTANO.json` pour Chromium. Ajouter `--cdp http://127.0.0.1:PORT` pour un processus Obscura de test dédié. La sonde reconstruit le document en mémoire puis ferme le navigateur de test.
- Les défis ont mis fin à chaque tentative. Aucune intervention sur un défi ni qualification par modèle n’a fait partie de la mesure. Le corpus comprend trois requêtes sur un seul réseau et une seule série en direct.


Les [mesures sur les cinq pages en direct](OBSCURA_DIRECT_UNIVERSROBOT.md) complètent ces premières lectures avec les scripts, les images, les frames et les pics mémoire.

## Comparaison des services de recherche et de la mémoire — 12 décembre 2026

### Quel service retrouve la fiche fabricant ?

Les trois requêtes exactes du premier tableau ont été conservées. Le critère de succès est la présence de l’URL exacte de la fiche dans les dix premières entrées rendues. Une page d’accueil, une boutique, une autre langue, un PDF ou une autre page du même fabricant ne vaut pas la fiche attendue. Les URL de référence sont [Naïo Oz](https://www.naio-technologies.com/oz/), [Unitree G1](https://www.unitree.com/g1/) et [Carbonix Ottano](https://carbonix.com.au/ottano/).

| Service et mode d’accès | Naïo Oz | Unitree G1 | Carbonix Ottano | Fiches exactes obtenues |
| --- | --- | --- | --- | ---: |
| DuckDuckGo HTML, PageQuay | Vérification humaine | Vérification humaine | Vérification humaine | 0/3 |
| Google HTML, PageQuay | Vérification humaine | Vérification humaine | Vérification humaine | 0/3 |
| Brave Search HTML, PageQuay | HTTP 429 | HTTP 429 | HTTP 429 | 0/3 |
| Bing, flux RSS | 10 entrées, fiche absente | 10 entrées, fiche absente | 0 entrée | 0/3 |
| Recherche web intégrée de cette session | Rang 1 | Rang 2 | Absente des 10 premières | 2/3 |

Pour Unitree, un article d’actualité précède la fiche dans la sortie intégrée. Le rang indiqué compte toutes les entrées dans l’ordre rendu. Pour Ottano, la première URL Carbonix dans cette sortie mène au dossier de presse, au rang 4. Une requête complémentaire, `site:carbonix.com.au Ottano`, place la fiche exacte au rang 1. C’est une deuxième étape possible lorsque le domaine officiel est déjà identifié.

Google et Brave ont chacun reçu une requête par sujet via l’adaptateur existant, sur une instance locale jetable, avec Chromium sans interface, limite 10 et locales fr-FR / en-US / fr-FR. Les détections Google ont mis fin à la tentative après la fenêtre humaine de 4 secondes. Brave a renvoyé un 429 amont. Pour DuckDuckGo, les mesures proviennent de la série précédente le même matin (limites 10, 3 et 10), bloquée avant tout résultat. Dans ces neuf tentatives PageQuay, le classement du moteur est inconnu.

Bing a été interrogé séparément, via le proxy public de PageQuay, sur `https://www.bing.com/search` avec les paramètres `q`, `format=rss` et `mkt`. Les trois flux ont renvoyé HTTP 200 et leur titre reprenait la requête. Les deux listes non vides contenaient surtout des pages relatives aux casinos pour Oz et aux forums financiers ou aux exercices pour Unitree. La conclusion porte sur le flux RSS observé. La page de recherche Bing et les API commerciales des fournisseurs restent à qualifier. Le contrôle par la recherche web intégrée mesure le service disponible dans cette session. Son raccordement à UniversRobot et son coût restent à évaluer.

### Combien de mémoire pour lire les mêmes données ?

Cinq paires sur le même Mac, dans un ordre de lancement alterné. Chaque série démarre un processus navigateur neuf, se connecte par CDP et réutilise le même onglet pour quatre documents. Les valeurs sont les médianes de cinq pics échantillonnés par phase, en Mio. L’empreinte physique est la somme simultanée du compteur macOS `ri_phys_footprint` des processus du navigateur et de leurs descendants. La RSS agrégée est fournie séparément car elle peut compter plusieurs fois des pages partagées.

| Document, dans l’ordre de lecture | Empreinte Chromium | Empreinte Obscura | RSS Chromium | RSS Obscura |
| --- | ---: | ---: | ---: | ---: |
| Onglet vide, après connexion | 624,3 | 14,7 | 1 270,8 | 31,7 |
| Liste Unitree, 3 résultats | 630,1 | 15,6 | 1 279,6 | 35,3 |
| Liste Carbonix, 10 résultats | 648,1 | 16,7 | 1 390,5 | 36,8 |
| Texte de la fiche Unitree archivée | 658,3 | 21,0 | 1 400,9 | 41,4 |

Sur les dix résultats Carbonix, l’empreinte d’Obscura représente environ 2,6 % de celle de Chromium. Une grande partie de l’écart existe dès l’onglet vide. Sur ce parcours, l’échantillonnage observe un processus Obscura et jusqu’à dix processus Chromium. Le coût du client Python et du pilote Playwright est exclu des deux côtés.

Les deux listes sont reconstruites depuis les exports réels, avec vérification des titres, URL, extraits et ordre. La dernière phase reconstruit uniquement le texte de la copie Unitree en paragraphes HTML, sans ses scripts, images ni feuilles de style. Le banc relève la mémoire pendant la lecture et 0,8 s après, avec 75 ms entre échantillons en plus de la durée du relevé. Ces valeurs mesurent une lecture locale légère sur macOS Apple Silicon. Le coût d’un site dynamique en direct, d’onglets concurrents ou du service complet peut être différent.

Le [script de mesure](../scripts/benchmark_browser_memory.py) utilise le même préparateur de document que le rejeu. Depuis un environnement PageQuay installé sur macOS, avec les deux exports et la copie HTML de la fiche :

```sh
python scripts/benchmark_browser_memory.py --obscura /chemin/vers/obscura \
  --product unitree-g1.html search-smoke-result.json ottano-pagequay-search.json
```

[Mesures des dix exécutions](OBSCURA_MEMOIRE_MESURES.jsonl)
