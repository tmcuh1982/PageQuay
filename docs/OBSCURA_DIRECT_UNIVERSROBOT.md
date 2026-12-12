# Mémoire et contenu récupéré sur cinq pages UniversRobot en direct

Le 12 décembre 2026 sur un Mac Apple Silicon, Obscura 0.2.9 et Chromium 153.0.8010.12 ont chargé les pages publiques avec JavaScript, images et frames actifs. Les navigateurs ont retrouvé les mêmes marqueurs produit sur les quatre URL restées exactes. La couverture des ressources intégrées diffère, particulièrement sur Clearpath et sur les lecteurs YouTube de Naïo.

## Mémoire pendant la navigation et la lecture

Chaque valeur est la médiane de trois pics d’empreinte physique macOS, en Mio. La plage entre parenthèses donne le plus petit et le plus grand pic. Les pics couvrent la navigation, le défilement, l’attente, la lecture des frames et le test des images.

| Page | Obscura, Mio | Chromium, Mio | Rapport Chromium / Obscura |
| --- | --- | --- | --- |
| Oz | 159,6 (149,4–163,4) | 1377,9 (1354,7–1419,0) | 8,6 × |
| Unitree | 199,0 (183,6–202,1) | 1384,4 (1308,2–1401,6) | 7,0 × |
| Ottano | 81,9 (80,6–82,5) | 832,5 (826,7–850,2) | 10,2 × |
| AgXeed | 141,8 (112,4–148,4) | 1064,8 (1064,3–1073,0) | 7,5 × |
| Clearpath | 178,0 (177,9–178,3) | 1220,0 (1208,3–1253,6) | 6,9 × |

## Données métier

| Page | Texte Obscura, caractères | Texte Chromium, caractères | Marqueurs trouvés aux six lectures |
| --- | --- | --- | --- |
| Oz | 4399 | 4014 | 100 cm, 60 kg, 8 h, GNSS RTK |
| Unitree | — | — | Adresse finale différente |
| Ottano | 2734 | 2654 | 6,5 m, Ottano, VTOL, voilure fixe |
| AgXeed | 7077 | 7011 | AgBot T2 5 Series, attelage trois points |
| Clearpath | 6710 | 6344 | 100 kg, 2 m/s, Husky A300, IP54, ROS 2 |

La taille compte les caractères du texte rendu du document principal. Les répétitions, les éléments d’interface et la présentation peuvent allonger le texte. Les marqueurs sont recherchés dans le texte effectivement lu par le lecteur isolé PageQuay. Les caractéristiques chiffrées sont celles annoncées par les fabricants.

Les sources sont les pages fabricant de [Naïo Oz](https://www.naio-technologies.com/oz/), [Unitree G1](https://www.unitree.com/g1/), [Carbonix Ottano](https://carbonix.com.au/ottano/), [AgXeed](https://www.agxeed.com/) et [Clearpath Husky A300](https://clearpathrobotics.com/husky-a300-unmanned-ground-vehicle-robot/).

Lors des six ouvertures de /g1/, la page a réécrit son adresse en /g1. Le contrôle complémentaire a demandé indépendamment [l’URL sans slash](https://www.unitree.com/g1). Les deux navigateurs ont alors lu le tableau G1 / G1 EDU et extrait environ 35 kg / 35 kg ou plus avec batterie, environ 2 kg / 3 kg de charge maximale du bras et environ 2 h d’autonomie pour les deux variantes.

## Images, scripts et iframes

Dans les deux tableaux suivants, chaque cellule donne **Obscura / Chromium**. Les intervalles couvrent les trois passages. Les balises image appartiennent au document principal ; les frames attachées incluent les sous-frames, même locales ou vides.

| Page | Images DOM | Images dimensionnées | decode() réussi | Pixels multicolores | Frames attachées | Frames HTTP(S) avec texte |
| --- | --- | --- | --- | --- | --- | --- |
| Oz | 34 / 34 | 34 / 34 | 12 / 12 | 0 / 7 | 6 / 7 | 1 / 4 |
| Unitree | 17 / 17 | 17 / 17 | 12 / 12 | 0 / 12 | 0 / 0 | 0 / 0 |
| Ottano | 14 / 14 | 13–14 / 14 | 12 / 12 | 0 / 6 | 0 / 0 | 0 / 0 |
| AgXeed | 25 / 25 | 25 / 25 | 12 / 12 | 0 / 9 | 2 / 2 | 1 / 1 |
| Clearpath | 50–51 / 51 | 7 / 50 | 7 / 12 | 0 / 4 | 6 / 6 | 0 / 5 |

Une image dimensionnée a terminé son chargement d’après le navigateur et possède une largeur et une hauteur naturelles supérieures à un pixel. La sonde demande ensuite `decode()` aux douze premières images admissibles au maximum. Le contrôle Canvas essaie de lire un échantillon de pixels non transparents d’au moins deux couleurs. Les restrictions d’origine, les images uniformes et les différences d’implémentation peuvent empêcher cette lecture. Le contrôle des octets ci-dessous complète cette observation.

| Page | Balises script | Réponses script 2xx | Réponses image 2xx | Liens DOM |
| --- | --- | --- | --- | --- |
| Oz | 23 / 23 | 15 / 32 | 35–36 / 39 | 72 / 72 |
| Unitree | 4 / 4 | 186 / 186 | 59 / 28 | 139 / 139 |
| Ottano | 55 / 55 | 1 / 1 | 48–56 / 18 | 46 / 46 |
| AgXeed | 51 / 50 | 23 / 25 | 46–60 / 24 | 135 / 135 |
| Clearpath | 80–82 / 85–86 | 46–48 / 82–83 | 49 / 52 | 96 / 106 |

Les réponses 2xx sont des événements réseau exposés à Playwright pour toute la page. Une URL peut être comptée plusieurs fois. Les balises script incluent les scripts internes. Les deux navigateurs ont exposé GSAP sur Oz, jQuery, Elementor et Swiper sur AgXeed, et jQuery et Swiper sur Clearpath. Les réponses et les balises ne suffisent pas à compter les scripts exécutés jusqu’à leur terme.

Sur Oz, Chromium a lu du texte et trouvé un élément média dans trois frames YouTube. Obscura a attaché les trois frames mais y a lu un corps vide. Sur Clearpath, l’observation se répète pour quatre lecteurs YouTube. Le formulaire AgXeed expose du texte dans une frame sur les deux navigateurs. La colonne des frames avec texte compte un document HTTP(S) lisible avec un corps non vide, hors messages de blocage reconnus. Une interface de lecteur peut fournir du texte sans que la lecture de la vidéo ait été testée.

## Contrôle séparé des fichiers image et du rendu

Un quatrième passage par navigateur capture le viewport, puis tente de décoder avec Pillow jusqu’à six fichiers image issus des réponses réseau déjà chargées. Le tableau indique les fichiers décodés sur les fichiers essayés. La colonne SHA-256 compte les fichiers distincts identiques entre les deux échantillons. Les sélections peuvent différer selon les URL et les variantes résolues par chaque navigateur. Aucun téléchargement Python de remplacement.

| Page | Fichiers décodés Obscura | Fichiers décodés Chromium | Images identiques (SHA-256) | Capture et couleurs, O / C | Pic du contrôle, Mio O / C |
| --- | --- | --- | --- | --- | --- |
| Oz | 6/6 | 6/6 | 6 | 1280×900 (1668) / 1280×900 (1664) | 251 / 1395 |
| Unitree | 6/6 | 6/6 | 6 | 1280×900 (1531) / 1280×900 (1589) | 312 / 1322 |
| Ottano | 6/6 | 6/6 | 6 | 1280×900 (2062) / 1280×900 (2430) | 135 / 851 |
| AgXeed | 6/6 | 6/6 | 6 | 1280×900 (2240) / 1280×900 (2202) | 165 / 1048 |
| Clearpath | 6/6 | 6/6 | 6 | 1280×900 (151) / 1280×900 (2078) | 181 / 1195 |

Sur chaque site, les six fichiers sélectionnés ont été décodés par Pillow et appariés par leur empreinte exacte entre navigateurs, soit 30 correspondances sur 30. La restitution visuelle et l’accès aux octets sont donc deux résultats distincts. Sur Clearpath, Obscura a rendu les six mêmes JPEG alors qu’il indiquait des dimensions utilisables pour seulement sept images pendant les essais principaux. Sur cette page, les captures de contrôle ont également donné 151 couleurs dans la miniature Obscura et 2 078 dans celle de Chromium. Un modèle à tester pour UniversRobot est d’utiliser Obscura pour lire les champs et récupérer une image ciblée, puis Chromium lorsque l’inventaire d’images ou le texte des frames conditionne la qualité de la fiche.

Les dimensions et le nombre de couleurs d’une miniature de 64 × 45 pixels attestent une capture non uniforme. Ils ne mesurent pas la fidélité visuelle entre les navigateurs. Le pic mémoire de ce passage supplémentaire intègre aussi la capture et la relecture des corps. Il est fourni à titre de contrôle unique, à part des médianes de navigation.

## Méthode et reproduction

- Trois paires par site et un contrôle de fichiers par site, soit 40 ouvertures indépendantes. Un navigateur actif à la fois, processus neuf, profil de test, onglet 1 280 × 900. L’ordre des navigateurs alterne selon le site et le passage. Aucune connexion à un compte fabricant, acceptation de cookies ou lecture vidéo déclenchée.
- Navigation CDP vers la page réelle avec Playwright 1.63.0 sur macOS 27.2.1. Contrôle robots de l’URL, proxy de sortie PageQuay, Chromium headless et Obscura standard mono-processus sous bac à sable macOS. Les règles de proxy et les architectures propres aux navigateurs peuvent aussi influer sur les contenus rendus. Le banc n’est pas une qualification de l’intégralité de l’API de production PageQuay.
- Après le chargement DOM, six positions de défilement entre haut et bas, avec 0,8 s par position, puis 4 s d’attente. Le nombre d’images et la présence de frames décrivent cette fenêtre d’observation. Les médias CSS en arrière-plan ne sont pas inclus dans le compte des balises img.
- Somme simultanée des `ri_phys_footprint` du navigateur et de ses descendants à intervalles de 120 ms plus la durée du relevé. La mesure commence avant la navigation et finit après la lecture. Le client Playwright, Python et le proxy sont hors de l’arbre. Les traces fournissent aussi la RSS, le nombre de processus et le nombre d’échantillons. L’empreinte totale est sensible au contenu, aux consentements et à l’état du réseau.
- Contrôle binaire parmi les URL courantes des images du DOM, triées, avec réponse image HTTP 200 observée, type raster reconnu, taille connue inférieure ou égale à 2 Mo et décodage plafonné à 16 mégapixels. Les données publiées contiennent tailles et empreintes des fichiers vérifiés. Les originaux et les captures restent en mémoire pendant les essais.

Depuis un environnement PageQuay de test installé, dans la branche dédiée :

```sh
python scripts/benchmark_live_pages.py --obscura /chemin/vers/obscura
python scripts/benchmark_live_pages.py --obscura /chemin/vers/obscura --pairs 1 --assets --canonical-unitree
```

[30 mesures appariées](OBSCURA_DIRECT_MESURES.jsonl) · [10 contrôles de rendu et de fichiers](OBSCURA_DIRECT_IMAGES.jsonl) · [Banc de mesure](../scripts/benchmark_live_pages.py)
