# Migration de PageQuay du Mac mini vers Mac Studio

**Exemple de destination à remplacer :** `new-mac.example.ts.net`. UniversRobot continue de fonctionner sur le Mac mini dans ce scénario. La préparation et la vérification du Studio peuvent être faites pendant que le mini sert les requêtes. Prévoir une fenêtre distincte pour l’export des données, la restauration et le changement de client.

## Préparation sans interruption

Depuis le dépôt PageQuay sur le mini, la commande suivante produit le kit dans un dossier neuf.

```sh
.venv/bin/python scripts/migrate_macos.py prepare dist/pagequay-mac-studio
(
  cd dist &&
  umask 077 &&
  tar -czf pagequay-mac-studio.tar.gz pagequay-mac-studio &&
  shasum -a 256 pagequay-mac-studio.tar.gz > pagequay-mac-studio.tar.gz.sha256
)
```

La commande copie le paquet Python **installé** du LaunchAgent, les deux fichiers de dépendances, le binaire Obscura configuré, le script de migration et le guide. Le manifeste SHA-256 couvre ces fichiers. Le rapport `preparation.json` donne les ports effectifs, le volume de données à prévoir et le nombre de jobs actifs au moment du contrôle. La configuration privée, SQLite, les clés, les cookies, les profils, les logs et les sauvegardes sont réservés à l’export à froid.

Sur le Studio, ouvrir la session graphique du compte qui exploitera PageQuay. Prévoir Python 3, `uv`, Internet pour les dépendances verrouillées et Chromium, et de la place pour le kit, le transfert et la copie restaurée. Un volume privé convient pour transférer le kit. Pour SSH, vérifier d’abord l’empreinte sur le Studio avec `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` et la comparer sur un canal de confiance. Pour l’archive préparée, copier ensemble `pagequay-mac-studio.tar.gz` et `pagequay-mac-studio.tar.gz.sha256`. Dans un répertoire privé neuf du Studio :

```sh
shasum -a 256 -c pagequay-mac-studio.tar.gz.sha256
tar -xzf pagequay-mac-studio.tar.gz
```

Depuis le répertoire contenant le kit décompressé, sur le Studio :

```sh
python3 pagequay-mac-studio/code/scripts/migrate_macos.py check-target pagequay-mac-studio
```

Cette commande vérifie l’intégrité du kit, l’architecture ARM64, la présence de `uv`, le domaine launchd de la session, les destinations, les ports loopback et l’espace disponible. Le précontrôle affiche séparément l’espace libre et la taille des données observée à la source. Une restauration réelle téléchargera aussi des dépendances. Aucun serveur n’est installé par le précontrôle.

## Fenêtre de bascule

1. Suspendre les planifications UniversRobot qui utilisent PageQuay et laisser les jobs finir. Inspecter les onglets et terminer les sessions humaines à conserver. Garder la configuration de connexion actuelle d’UniversRobot pour le retour arrière.
2. Effectuer l’export à froid décrit ci-dessous. Le mini reste allumé pour UniversRobot. Après l’export, déplacer temporairement le plist PageQuay du mini hors de `~/Library/LaunchAgents` pour empêcher sa relance à la prochaine connexion.
3. Transférer le dossier privé complet, restaurer sur le Studio, puis vérifier localement la console sur **8767** (exemple), l’API sur **8787** (exemple) et `GET /openapi.json` avec `POST /v1/projects/{slug}/read`. Garder les consommateurs suspendus pendant ces contrôles.
4. Via la console locale du Studio, configurer Tailscale Serve sur un port HTTPS disponible pour l’API loopback `127.0.0.1:8787`. Consulter d’abord `tailscale serve status` pour respecter les autres services du Studio. La console d’administration reste locale. Vérifier depuis le mini `GET /health/ready`, puis `GET /v1/projects/universrobot/key-info` avec le client et sa clé existante. Une configuration HTTPS valide inclut le port externe lorsque celui-ci diffère de 443.
5. Pour la recette, définir `PQ_URL` vers l’origine HTTPS du Studio dans le seul processus de test UniversRobot. Après recette, appliquer `PQ_URL` aux processus UniversRobot consommateurs et les recharger de façon coordonnée, puis reprendre les planifications. Si UniversRobot est ultérieurement déplacé sur le Studio, sa configuration loopback locale pourra être utilisée à nouveau.

### Recette avant reprise

| Contrôle | Repère sur le mini |
| --- | --- |
| Recherche « Carbonix Ottano VTOL official » | DuckDuckGo via PageQuay avait renvoyé la fiche Carbonix. Le classement peut évoluer. |
| Lecture de `https://carbonix.com.au/ottano/` | Document structuré accepté avec Obscura, repères VTOL et 6,5 m retrouvés. |
| Lecture de `https://www.naio-technologies.com/oz/` | Bascule Chromium et lecteurs intégrés lisibles. Le validateur UniversRobot peut maintenir `partial_content`. |
| État du service | Même projet et mêmes droits de clé. Contrôler le moteur dans le reçu, y compris après ouverture d’une nouvelle session macOS. |

**Retour arrière.** Suspendre les consommateurs, arrêter le LaunchAgent du Studio, puis remettre le plist du mini à son emplacement initial et le recharger dans la session graphique. Rétablir l’ancienne origine UniversRobot et vérifier la disponibilité et une lecture avant de reprendre les jobs. Si le Studio a déjà reçu des écritures, conserver une sauvegarde de son état et réconcilier les nouveaux jobs, artefacts et changements de profils avant de revenir aux données du mini.

## Sur l'ancien Mac

Terminer ou annuler les jobs avant l'export. Depuis le dépôt à jour :

```sh
cd /chemin/vers/PageQuay
.venv/bin/python scripts/migrate_macos.py export "$HOME/PageQuay-transfer"
```

Le script décharge le LaunchAgent `local.pagequay.gateway` s'il tourne, attend la
fermeture des fichiers, puis refuse l'export si un processus utilise encore le
dossier de données. Une instance lancée manuellement doit être arrêtée avec
Ctrl-C. Les fenêtres Chromium de PageQuay doivent être fermées.

Par défaut, le code et la configuration proviennent de la `WorkingDirectory` du LaunchAgent installé. Sans LaunchAgent, le dépôt est utilisé. Le script inclut une copie autonome de lui-même pour la restauration et emporte le binaire Obscura configuré.
Pour exporter explicitement une autre installation :

```sh
.venv/bin/python scripts/migrate_macos.py export "$HOME/PageQuay-transfer" \
  --source "/chemin/du/code" --config-source "/chemin/installation"
```

`--config-source` utilise le `.env` et le venv de ce dossier, sans l'environnement
du LaunchAgent. Les variables `PQ_*` du terminal restent prises en compte comme
lors d'un lancement manuel. Le script affiche les chemins effectivement utilisés.
Ne pas lancer d'autre instance pendant l'export.

Le dossier de transfert contient le code (sans Git, venv ni caches), le `.env`
original, les réglages effectifs et **tout le dossier de données** : SQLite,
WAL/SHM éventuels, comptes, clés API, profils, cookies, artefacts et logs.
Un manifeste SHA-256 permet de détecter un transfert incomplet ou modifié.
Le script vérifie aussi l'intégrité SQLite de la copie.

Copier **le dossier entier**, fichiers cachés et liens symboliques inclus, vers
un disque privé ou via un transfert privé. Sous macOS, `ditto` convient :

```sh
ditto "$HOME/PageQuay-transfer" "/Volumes/DISQUE_PRIVE/PageQuay-transfer"
```

Ce dossier contient des secrets et n'est pas chiffré par le script. Ne pas le
publier ni le placer dans Git. Le manifeste détecte les erreurs de transfert ;
il ne constitue pas une signature authentifiant un export tiers.

L'ancien service reste arrêté après export. Son plist reste installé : une
nouvelle ouverture de session peut le relancer. Pour éviter deux services actifs,
garder le LaunchAgent du mini déchargé et son plist hors du dossier de lancement pendant la bascule. Si la migration est abandonnée :

```sh
launchctl bootstrap "gui/$(id -u)" \
  "$HOME/Library/LaunchAgents/local.pagequay.gateway.plist"
```

## Sur le nouveau Mac

Copier le dossier de transfert sur le disque local, par exemple dans le dossier
personnel. Dans un terminal natif (`uname -m` doit afficher `arm64`) :

```sh
python3 "$HOME/PageQuay-transfer/code/scripts/migrate_macos.py" restore \
  "$HOME/PageQuay-transfer"
```

Pour autoriser également le nouveau hostname Tailscale :

```sh
python3 "$HOME/PageQuay-transfer/code/scripts/migrate_macos.py" restore \
  "$HOME/PageQuay-transfer" --tailnet-host new-mac.example.ts.net
```

La restauration :

1. Vérifie le manifeste avant d'écrire dans les destinations.
2. Refuse un runtime, un dossier de données, un plist ou un service déjà présents.
3. Installe le code dans `~/Library/Application Support/PageQuayService` et les
   données dans `~/Library/Application Support/PageQuay`.
4. Conserve le `.env` original puis ajoute les réglages effectifs, adapte
   `PQ_DATA_DIR` au nouvel utilisateur, repointe Obscura vers le binaire transféré et remplace les hôtes autorisés par
   `127.0.0.1`, `localhost` et le hostname fourni. Les ports enregistrés dans les
   données restent prioritaires comme dans le service habituel.
5. Retire uniquement les anciens liens/fichiers Chromium `SingletonLock`,
   `SingletonSocket`, `SingletonCookie` et `RunningChromeVersion` dans les profils copiés. Refuse les
   autres liens symboliques dans le code et les données restaurés.
6. Recrée un venv ARM64 avec `uv sync --frozen`, installe Chromium, lance
   `pq doctor` et applique ainsi les migrations SQL nécessaires à la copie.
7. Crée un LaunchAgent utilisateur avec chemins absolus, journaux privés et
   démarrage à l'ouverture de session, puis lance le service et vérifie
   `/health/ready`. L'adresse de la console est affichée à la fin.

Si `PQ_BROWSER_CHANNEL=chrome`, Google Chrome doit être installé dans
`/Applications` avant la restauration. Le navigateur et le venv de l'ancien Mac
ne sont pas réutilisés. Aucun nouveau compte admin n'est créé : se connecter avec
le compte existant. Certains sites peuvent invalider leurs cookies ; une nouvelle
connexion peut être nécessaire. Les tâches interrompues ne sont pas rejouées.

Tailscale et sa connexion au tailnet ne sont pas transférés. Le script ne modifie
pas Serve, Funnel, le réseau ni les réglages d'énergie. Pour l'accès distant,
configurer Tailscale Serve sur le nouveau Mac selon le
[guide d'exploitation](OPERATIONS.md#administration-locale-et-tailscale-serve-https),
puis appliquer le changement d’origine aux processus clients. Le démarrage automatique nécessite
l'ouverture de la session utilisateur ; il ne démarre pas avant connexion macOS.

## Vérification et reprise après échec

Vérifier la connexion admin, les projets, les clés API et le lancement d'un
navigateur ; tester aussi après fermeture/réouverture de session. Conserver
l'ancien Mac et l'export jusqu'à validation complète.

En cas d'échec de restauration, le script conserve les nouveaux dossiers pour
diagnostic et refuse de les écraser à la prochaine tentative. Consulter
`~/Library/Application Support/PageQuay/logs/launchd.err.log` si le service a été
créé. Avant de recommencer, décharger le nouveau LaunchAgent s'il est chargé,
puis déplacer vers une sauvegarde les deux dossiers de destination et le plist
créés par cette tentative. Ne pas déplacer une installation en cours d'utilisation.
L'export d'origine reste intact et peut servir à une nouvelle restauration.

Les tests automatisés couvrent la copie des données, les permissions, le manifeste,
les chemins et le plist avec commandes système simulées. L'installation réelle
sur le nouveau Mac, les téléchargements, launchd et les connexions des sites
restent à valider sur la machine cible.
