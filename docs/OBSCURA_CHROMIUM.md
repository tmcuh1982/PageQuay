# Comparer Obscura et Chromium dans PageQuay

**Statut** — La [première campagne UniversRobot](OBSCURA_RECHERCHE_UNIVERSROBOT.md) couvre la recherche et la lecture de cinq pages. Le même rapport compare cinq accès à la recherche et mesure la mémoire sur cinq paires de navigateurs. Les [essais en direct](OBSCURA_DIRECT_UNIVERSROBOT.md) mesurent les pics mémoire et le contenu récupéré sur cinq pages dynamiques. Les autres parcours restent à qualifier.

La question est de savoir si Obscura peut servir les lectures de pages publiques avec la qualité d’extraction et les contrôles attendus par les clients de PageQuay. La référence est le Chromium fourni par Playwright, avec la configuration de PageQuay au commit `604c1e3`. La version candidate est [Obscura v0.2.9](https://github.com/h4ckf0r0day/obscura/releases/tag/v0.2.9), édition standard avec rendu, sur macOS Apple Silicon.

## Parcours à comparer

| Cas | Observation attendue |
| --- | --- |
| Document HTML statique | Vérifier le titre, le texte visible et la liste des liens absolus contre les valeurs attendues de la fixture. |
| Fiche enrichie par JavaScript | Faire apparaître un champ produit après la réponse initiale. Chronométrer jusqu’à la lecture effective du champ et vérifier sa valeur. |
| Fiche avec iframe | Vérifier le texte propre à chaque frame, son attribution et les chemins de provenance dans l’export structuré. Rejouer ensuite la [recette KUKA](KUKA_FRAME_FIX.md) et relever les écarts. |
| Acquisition exacte | Observer le statut du document et l’URL finale. Sur une redirection interdite, exiger un refus explicite et zéro requête reçue par la cible instrumentée. |
| Trafic réseau | Vérifier le passage des requêtes autorisées par le proxy PageQuay et le refus des destinations et WebSockets interdits. S’appuyer sur les [tests réseau navigateur](../tests/test_network_denials_browser.py). |
| Session et reprise | Vérifier les cookies et le stockage après redémarrage, la séparation entre deux projets, puis la mise en attente et la reprise humaine sur une page de test contrôlée. Consigner les capacités indisponibles. |

## Exécution et décision

1. Utiliser une instance PageQuay jetable et des profils neufs pour chaque moteur. Commencer sur des fixtures contrôlées. Vérifier les contrôles réseau avant les essais sur des sites publics.
2. Exécuter les mêmes navigations et lectures API pour les deux moteurs. Relever les versions de macOS, des binaires et de Playwright, les options de lancement et le nombre de workers. Distinguer une sonde CDP isolée d’un essai passant par l’API PageQuay.
3. Alterner l’ordre des moteurs sur cinq séries appariées. Mesurer séparément le démarrage avec processus neuf et la navigation suivante dans le même processus. Pour chaque série, conserver le temps jusqu’au contenu exploitable et le pic de mémoire RSS échantillonné sur l’arbre de processus, à cadence identique.
4. Publier les mesures par parcours, le nombre de réussites sur le total et les champs attendus absents. Comparer les temps médians à qualité équivalente. Compter séparément les échecs, les délais expirés et les attentes humaines.
5. Se prononcer par usage. Une lecture simple peut être recevable si ses contrôles réseau et ses critères de contenu passent. Une redirection interdite suivie, une attribution de frame erronée ou un mélange de profils disqualifie le parcours concerné. Pour conclure à un remplacement général, vérifier aussi les parcours avec intervention humaine.

Le premier point technique à mesurer est l’interception au stade de la réponse. PageQuay la demande pour contrôler une redirection avant son suivi. Dans la version candidate, le gestionnaire de `Fetch.enable` conserve les motifs d’URL et le type de ressource sans lire `requestStage`. Le compteur de requêtes de la cible permet de vérifier le comportement effectif. [Navigation PageQuay](../src/pagequay/navigation.py) · [Gestionnaire Fetch d’Obscura](https://github.com/h4ckf0r0day/obscura/blob/v0.2.9/crates/obscura-cdp/src/domains/fetch.rs#L121-L141)
