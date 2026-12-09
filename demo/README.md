# Démo interactive : navigation GPS et tableau de bord openpilot

Une page web montre une carte GPS et un tableau de bord (accélérateur, frein, direction, volant) **à côté de la fenêtre openpilot**. La fenêtre openpilot affiche la vidéo et la trajectoire dessinée par l'IA.

C'est une **simulation logicielle** à partir d'une vidéo enregistrée. Aucun véhicule n'est contrôlé.

## Ce qui est réel, ce qui est calculé

| Élément | D'où ça vient |
|---|---|
| Vidéo de la route | Trajet réel enregistré (route de démo comma `5beb9b58bd12b691/0000010a--a51155e496`), rejoué par `replay` |
| Trajectoire dessinée sur la vidéo | **Calculée en direct** par `modeld` sur le PC, à partir des images rejouées (`modelV2` enregistré bloqué avec `-b`) |
| Trajets proposés (départ, destination) | Découpés dans la route réelle : chaque trajet part d'un **arrêt réel** (vitesse ≈ 0 dans `carState`) et finit à l'arrêt suivant |
| Tracé sur la carte | Points GPS réels (`gpsLocationExternal` dans les journaux) |
| Position du véhicule sur la carte | GPS réel du journal, pris au temps exact de l'image affichée |
| Direction (barre + volant), accélérateur, frein (marqueur **rouge**) | **Calculés à partir des sorties du modèle** : `modelV2.action.desiredCurvature` et `desiredAcceleration` (voir plus bas) |
| Marqueurs **gris** | Valeurs réelles enregistrées dans la voiture (angle du volant, accélération mesurée), pour comparer |

**Synchronisation.** Tout passe par le même bus de messages openpilot (cereal/msgq). La vidéo et `carState` sont publiés par `replay`, et `modelV2` par `modeld` à partir de ces mêmes images. `replay` garde le `logMonoTime` d'origine des messages : le serveur s'en sert comme **horloge commune** (temps dans la route) pour placer la voiture sur la carte, calculer la progression et arrêter le rejeu à l'arrivée. Il n'y a ni minuterie séparée ni animation préprogrammée : si on met le rejeu en pause, tout s'arrête.

## Trajets

Une vidéo = un seul trajet réel enregistré (route de démo d'environ 16 min, à San Diego). La démo le découpe en **5 trajets au plus** :

- chaque trajet commence quand la voiture repart d'un arrêt (feu rouge, stop) et finit au prochain arrêt d'au moins 2 s, entre 45 s et 2 min 30 plus tard. Les trajets peuvent se chevaucher (on en joue un à la fois) et peuvent contenir un arrêt intermédiaire. On préfère 30 s à 2 min 30, puis jusqu'à 4 min ; on complète au besoin avec des « presque arrêts » (< 5,4 km/h). La route de démo n'a que 4 arrêts (tous à La Jolla sauf le départ), donc les trajets sont tous à La Jolla ;
- donc la voiture est vraiment arrêtée au départ et à la destination (pas au milieu de l'autoroute) ;
- si aucun arrêt n'est trouvé, la démo prend des portions fixes et l'indique (« ne s'arrête pas au bout »).

On choisit un trajet dans la liste, ou on tape un départ et une destination : la page cherche le trajet dont le départ **et** l'arrivée sont à moins de 500 m. Sinon, elle explique que seuls les trajets enregistrés sont disponibles.

Le rejeu part du début de la route, puis il est déplacé 5 s avant le départ du trajet (voiture encore arrêtée, le temps que le modèle démarre). À l'arrivée, il est mis en pause sur la dernière image.

## Couche de calcul (documentée)

openpilot ne publie pas de « position de pédale » ni d'« angle de volant » de l'IA tant qu'il ne conduit pas une vraie voiture. Le module `controles.py` fait donc le calcul à partir des deux sorties du modèle.

1. **Volant.** La courbure demandée est convertie en angle avec le modèle bicyclette d'openpilot (`opendbc/car/vehicle_model.py`), la même formule que `controlsd` :
   - `angle = courbure × steerRatio / facteur_courbure(vitesse)`
   - les paramètres viennent du `CarParams` de la route (masse, empattement, rigidité des pneus) et de `vehicleParameters` (steerRatio et stiffnessFactor appris) ;
   - le dévers (roll) n'est pas compensé.
2. **Sens du volant.** Dans la version testée, `controlsd` inverse le signe entre courbure et angle. Le serveur le **vérifie automatiquement** : il compare l'angle calculé à l'angle réel enregistré sur au moins 40 mesures, et inverse le signe si la corrélation est négative. Le résultat s'affiche sous la légende (« signe vérifié, corr. … »).
3. **Échelle de direction.** ±100 % correspond à ±90° au volant (`--volant-max-deg`). C'est une échelle d'affichage, pas une limite de la voiture.
4. **Accélérateur et frein.** Ils représentent l'**accélération demandée**, pas une vraie position de pédale :
   - 100 % accélérateur = +2,0 m/s² ;
   - 100 % frein = −3,5 m/s² ;
   - ce sont les limites longitudinales d'openpilot (`opendbc/car/interfaces.py`).

Les tests de ces calculs sont dans `test_controles.py` : `python3 -m unittest demo/test_controles.py`.

## Lancer la démo (JOSH-PC, Ubuntu)

### En un clic

```bash
~/projet3-openpilot/demo/lancer_demo.sh installer   # une seule fois
sudo apt install wmctrl                             # une seule fois, pour placer les fenêtres
```

Ça crée sur le bureau (et dans le menu des applications) quatre icônes :

| Icône | Effet |
|---|---|
| **Démo A (IA en direct)** | `lancer_demo.sh a` : arrête une démo déjà ouverte, vérifie le venv et Internet, lance `serveur_demo.py` |
| **Démo B (fluide)** | `lancer_demo.sh b` : idem avec `--precalcule` (refuse s'il n'y a pas de pré-calcul) |
| **Arrêter la démo** | `lancer_demo.sh arreter` : arrête le serveur, le rejeu, `modeld` et l'UI |
| **Placer les fenêtres** | `lancer_demo.sh placer` : remet la page en plein écran devant les autres fenêtres |

Disposition : la page est en **plein écran** (F11 pour en sortir), le terminal est caché derrière. Pendant un trajet (démarrage, en cours, pause), le serveur (`--placer-fenetres`) pose la fenêtre openpilot « toujours au-dessus » sur le panneau Navigation, en laissant visibles Activer, Pause et Arrêter ; à l'arrêt ou à l'arrivée, il la remet derrière la page pour qu'on puisse choisir le trajet suivant. La page envoie la position du panneau (`/api/zone`) ; c'est le serveur qui décide selon l'état du rejeu. L'UI est lancée à l'échelle **0,39** (variable `ECHELLE_UI`) pour tenir dans ce panneau en 1920 × 1080. GNOME garde la fenêtre à droite du dock (x ≥ 66 px) : une petite bande du panneau reste visible à gauche. Sans `wmctrl`, rien n'est placé (Super + ← / →). Si une icône du bureau affiche une croix : clic droit → « Autoriser le lancement ». Chaque lancement ouvre un nouvel onglet : fermer les anciens avant la démo.

### À la main

```bash
# 1. Récupérer la dernière version du dépôt
cd ~/projet3-openpilot && git pull        # ou : git clone https://github.com/AncientArrow292/projet3-openpilot ~/projet3-openpilot

# 2. Fermer toute autre instance d'openpilot (UI, replay, modeld)

# 3. Lancer avec le venv d'openpilot
cd ~/openpilot && source .venv/bin/activate
python ~/projet3-openpilot/demo/serveur_demo.py
```

Le serveur :

1. extrait le trajet GPS (la première fois, il télécharge les qlogs, qui sont ensuite mis en cache dans `demo/cache/`) ;
2. lance l'UI openpilot et `modeld` (`modeld` est relancé avant chaque trajet : sinon il reste branché sur la caméra du rejeu précédent et ne calcule plus rien au 2e trajet) ;
3. ouvre la page `http://127.0.0.1:8765`.

Dans la page :

1. cliquer sur un des trajets de la liste, ou entrer le départ et la destination (nom de la liste, adresse ou `lat, lon`) puis **Afficher l'itinéraire** ;
2. cliquer **Activer openpilot** : le rejeu se place au départ (quelques secondes), puis la fenêtre openpilot dessine la trajectoire, et le tableau de bord et la carte bougent jusqu'à la destination ;
3. pour arrêter, cliquer **Arrêter** dans la page, puis faire `Ctrl+C` dans le terminal (ça ferme aussi l'UI et `modeld`).

Placer la fenêtre openpilot et le navigateur côte à côte (Super + ← / →).

Options utiles :

| Option | Défaut | Rôle |
|---|---|---|
| `--trajets 5` | `5` | Nombre de trajets proposés (d'arrêt à arrêt) |
| `--vitesse 0.2` | `0.2` | Vitesse du rejeu. À ×0,2, le modèle sur CPU suit ~100 % des images |
| `--echelle-ui 0.5` | `0.5` | `SCALE` de l'UI openpilot (plante sans `BIG=1`) |
| `--placer-fenetres` | | Pendant un trajet, pose la fenêtre openpilot sur le panneau Navigation (`wmctrl`, utilisé par `lancer_demo.sh`) |
| `--pas-lancer` | | N'ouvre pas l'UI ni `modeld` (si on les lance soi-même) |
| `--test` | | **Mode test** : données factices pour développer la page sans openpilot. Bandeau orange « MODE TEST » |

Les journaux des processus sont dans `demo/journaux/` (`ui.log`, `modeld.log`, `replay.log`).

## Version fluide : IA pré-calculée (×1)

En direct, le modèle tourne à ~4 Hz sur le CPU, donc la vidéo est ralentie à ×0,2. Pour une version fluide :

```bash
cd ~/openpilot && source .venv/bin/activate
python ~/projet3-openpilot/demo/precalculer.py --trajets 3   # ou sans --trajets pour tous
python ~/projet3-openpilot/demo/serveur_demo.py --precalcule
```

`precalculer.py` télécharge les journaux complets et les vidéos des segments utiles, fait tourner `modeld` (outil `process_replay` d'openpilot) sur **chaque image**, puis écrit une copie locale de la route (`demo/precalcul/`) où les `modelV2` enregistrés dans la voiture sont remplacés par ceux calculés sur le PC. Le serveur rejoue ensuite cette copie à ×1 (20 images/s), sans lancer `modeld`.

L'IA est donc **calculée sur ce PC, image par image, mais à l'avance** : la page l'indique (badge jaune). La version en direct (×0,2) reste la preuve que le modèle tourne en temps réel sur le PC.

Mesuré sur JOSH-PC : trajet 3 seul, 1187 images en 5,8 min (3,4 images/s) ; ensuite le rejeu à ×1 donne le modèle à 19,8 Hz dans la page. Tous les trajets (segments 11 à 15) : 4249 images en 20,9 min (3,4 images/s).

La copie locale garde les **numéros de segments d'origine** (ex. `…--12`, `…--13`) : chaque segment commence par le même `initData`, daté du début de la route, et le rejeu compte le temps à partir de là.

## Limites

- Une seule vidéo : on ne peut choisir que des départs et arrivées où la voiture est vraiment passée. Un autre lieu est refusé avec une explication.
- À ×0,2, un trajet de 1 min 30 dure environ 7 min 30. La première fois, le rejeu télécharge aussi la vidéo des segments utilisés.
- Les noms de rues (Nominatim) et le fond de carte (OpenStreetMap) demandent Internet. Sans Internet, la page affiche les coordonnées et un tracé simple.
- Les pourcentages sont une **représentation** des décisions du modèle, pas les commandes envoyées à une voiture : openpilot n'est pas engagé, et `controlsd` / `plannerd` ne tournent pas.
- Rejeu ralenti à ×0,2 parce que le modèle tourne sur le CPU (voir le rapport).
