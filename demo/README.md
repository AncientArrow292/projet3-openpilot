# Démo interactive : navigation GPS et tableau de bord openpilot

Une page web montre une carte GPS et un tableau de bord (accélérateur, frein, direction, volant) **à côté de la fenêtre openpilot**. La fenêtre openpilot affiche la vidéo et la trajectoire dessinée par l'IA.

C'est une **simulation logicielle** à partir d'une vidéo enregistrée. Aucun véhicule n'est contrôlé.

## Ce qui est réel, ce qui est calculé

| Élément | D'où ça vient |
|---|---|
| Vidéo de la route | Trajet réel enregistré (route de démo comma `5beb9b58bd12b691/0000010a--a51155e496`), rejoué par `replay` |
| Trajectoire dessinée sur la vidéo | **Calculée en direct** par `modeld` sur le PC, à partir des images rejouées (`modelV2` enregistré bloqué avec `-b`) |
| Départ, destination, tracé sur la carte | Points GPS réels du trajet (`gpsLocationExternal` dans les journaux) |
| Position du véhicule sur la carte | GPS réel rejoué en même temps que la vidéo |
| Direction (barre + volant), accélérateur, frein (marqueur **rouge**) | **Calculés à partir des sorties du modèle** : `modelV2.action.desiredCurvature` et `desiredAcceleration` (voir plus bas) |
| Marqueurs **gris** | Valeurs réelles enregistrées dans la voiture (angle du volant, accélération mesurée), pour comparer |

**Synchronisation.** Tout passe par le même bus de messages openpilot (cereal/msgq). La vidéo, le GPS et `carState` sont publiés par `replay`, et `modelV2` par `modeld` à partir de ces mêmes images. Le serveur lit le bus et envoie l'état à la page 10 fois par seconde. Il n'y a ni minuterie séparée ni animation préprogrammée : si on met le rejeu en pause, tout s'arrête.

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
2. lance l'UI openpilot et `modeld` ;
3. ouvre la page `http://127.0.0.1:8765`.

Dans la page :

1. cliquer **Utiliser le trajet de la vidéo**, ou entrer le départ et la destination (adresse ou `lat, lon`, à moins de 500 m des points réels) ;
2. cliquer **Activer openpilot** : le rejeu démarre à ×0,2, la fenêtre openpilot dessine la trajectoire, et le tableau de bord et la carte bougent ;
3. pour arrêter, cliquer **Arrêter** dans la page, puis faire `Ctrl+C` dans le terminal (ça ferme aussi l'UI et `modeld`).

Placer la fenêtre openpilot et le navigateur côte à côte (Super + ← / →).

Options utiles :

| Option | Défaut | Rôle |
|---|---|---|
| `--segments 0:2` | `0:2` | Portion de la route (segments d'une minute). `0:2` = 2 min réelles ≈ 10 min à ×0,2 |
| `--vitesse 0.2` | `0.2` | Vitesse du rejeu. À ×0,2, le modèle sur CPU suit ~100 % des images |
| `--echelle-ui 0.5` | `0.5` | `SCALE` de l'UI openpilot (plante sans `BIG=1`) |
| `--pas-lancer` | | N'ouvre pas l'UI ni `modeld` (si on les lance soi-même) |
| `--test` | | **Mode test** : données factices pour développer la page sans openpilot. Bandeau orange « MODE TEST » |

Les journaux des processus sont dans `demo/journaux/` (`ui.log`, `modeld.log`, `replay.log`).

## Limites

- Un seul trajet : on ne peut choisir que le départ et l'arrivée réels de la vidéo. Un autre lieu est refusé avec une explication.
- Les noms de rues (Nominatim) et le fond de carte (OpenStreetMap) demandent Internet. Sans Internet, la page affiche les coordonnées et un tracé simple.
- Les pourcentages sont une **représentation** des décisions du modèle, pas les commandes envoyées à une voiture : openpilot n'est pas engagé, et `controlsd` / `plannerd` ne tournent pas.
- Rejeu ralenti à ×0,2 parce que le modèle tourne sur le CPU (voir le rapport).
