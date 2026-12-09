# Procédure — jour de la démonstration (cours 14)

Démo d'openpilot sur JOSH-PC (Ubuntu) : navigation GPS et tableau de bord à côté de la fenêtre openpilot, pendant le rejeu d'un trajet réel.

**Durée prévue : environ 10 min** (2 trajets + explications).

## 1. La veille (≈ 20 min)

1. Démarrer **JOSH-PC sur Ubuntu**.
2. Mettre le dépôt à jour :
   ```bash
   cd ~/projet3-openpilot && git pull
   ```
3. Vérifier que le pré-calcul est là (5 trajets, 4249 images) :
   ```bash
   cat ~/projet3-openpilot/demo/precalcul/manifeste.json
   ```
   S'il manque : `python ~/projet3-openpilot/demo/precalculer.py` (≈ 21 min, venv actif).
4. **Faire une répétition complète** des deux modes (section 3). Ça met aussi les vidéos du rejeu en cache.
5. Garder les vidéos de secours sous la main (section 6).

## 2. Avant de commencer (5 min avant)

- [ ] Brancher le réseau : la carte (OpenStreetMap) et les noms de rues ont besoin d'Internet. Sans Internet, la page affiche un tracé simple, la démo marche quand même.
- [ ] Fermer les autres fenêtres (le modèle tourne mieux quand le PC n'a rien d'autre à faire).

**En un clic** : les icônes du bureau **Démo A (IA en direct)**, **Démo B (fluide)**, **Arrêter la démo** et **Placer les fenêtres** (créées par `demo/lancer_demo.sh installer`, voir `demo/README.md`). Chaque icône arrête d'abord une démo déjà ouverte et met la page en plein écran ; pendant un trajet, la fenêtre openpilot se pose sur le choix de trajet, puis repasse derrière à l'arrêt ou à l'arrivée. Fermer les anciens onglets de la démo avant de commencer. Les commandes ci-dessous restent le plan de secours.

À la main : fermer toute autre instance d'openpilot, puis activer le venv :
```bash
pkill -f replay; pkill -f modeld; pkill -f selfdrive.ui; pkill -f serveur_demo
cd ~/openpilot && source .venv/bin/activate
```

## 3. Déroulement

On peut faire plusieurs trajets de suite sans relancer le serveur (`modeld` est relancé à chaque trajet).

### Partie A — IA en direct (trajet 3, ≈ 4 min)

Icône **Démo A (IA en direct)**, ou :
```bash
python ~/projet3-openpilot/demo/serveur_demo.py
```

1. La fenêtre openpilot et la page `http://127.0.0.1:8765` s'ouvrent. Avec l'icône, la page est en plein écran et la fenêtre openpilot apparaît sur le choix de trajet dès qu'on active ; sinon, openpilot à gauche (Super + ←) et Firefox à droite (Super + →).
2. **Montrer la saisie** : taper un départ et une destination qui ne correspondent à aucun trajet → la page explique que seuls les trajets enregistrés sont disponibles.
3. Cliquer sur **Trajet 3** (41 s réelles) → **Activer openpilot**.
4. Pendant le trajet (≈ 3 min 30 à ×0,2), montrer :
   - la **trajectoire** dessinée en direct sur la vidéo ;
   - **Modèle : ~4 Hz** en haut à droite de la page ;
   - le **volant** : marqueur rouge (IA) proche du gris (réel) la plupart du temps ;
   - le **frein** quand la voiture devant ralentit ;
   - l'**arrivée** : arrêt, pause automatique, bandeau « Arrivé à destination ».
5. **Arrêter** dans la page. Pas besoin de `Ctrl+C` si on passe à la partie B avec l'icône.

### Partie B — Version fluide, IA calculée à l'avance (trajet 4, ≈ 3 min)

Icône **Démo B (fluide)** (elle ferme la partie A), ou `Ctrl+C` puis :
```bash
python ~/projet3-openpilot/demo/serveur_demo.py --precalcule
```

1. Montrer le **badge jaune** « IA : calculée À L'AVANCE sur ce PC, image par image » et « rejeu ×1 ».
2. Cliquer sur **Trajet 4** (2 min 24) → **Activer openpilot**.
3. Montrer **Modèle : 20 Hz** : la vidéo est fluide.
4. À la fin : icône **Arrêter la démo** (ou `Ctrl+C`).

## 4. Quoi dire (points clés)

| Moment | Message |
|---|---|
| Début | La vidéo, le GPS et l'angle réel du volant viennent d'un vrai trajet enregistré (San Diego). La trajectoire et les commandes sont calculées par le modèle d'openpilot **sur ce PC**. Aucune voiture n'est contrôlée. |
| Trajets | Une seule vidéo, donc on ne peut choisir que des trajets où la voiture est passée. Chaque trajet part d'un vrai arrêt et finit au suivant. |
| Tableau de bord | Direction : courbure demandée par le modèle, convertie en angle avec le modèle bicyclette d'openpilot. Pédales : accélération demandée (100 % = +2 m/s² ou −3,5 m/s²), pas une vraie position de pédale. |
| Désaccords | Au changement de voie, l'angle calculé peut être loin du réel : le modèle à ~4 Hz réagit en retard. |
| Partie B | Même modèle, mais exécuté à l'avance sur chaque image (4249 images en 21 min). À 20 Hz, c'est fluide : **le CPU limite le temps réel, pas le modèle**. |
| Conclusion | Sur PC, openpilot perçoit bien la route, mais refuse de s'engager en simulation (4 Hz au lieu de 20). Pour une vraie voiture, il faut l'appareil comma. |

## 5. Questions probables

| Question | Réponse courte |
|---|---|
| Est-ce que ça conduit une vraie voiture ? | Non. Les commandes sont calculées et affichées ; `controlsd` ne tourne pas, rien n'est envoyé à un véhicule. |
| Pourquoi ralentir la vidéo à ×0,2 ? | Le modèle tourne à ~4 Hz sur un seul cœur du CPU ; à ×0,2, il traite presque toutes les images. |
| Pourquoi pas le GPU ? | Essai avec `DEV=CL` : 553 sorties sur 553 fausses, refusées par la vérification de tinygrad. |
| La version fluide, c'est truqué ? | Non, c'est le même modèle sur ce PC, mais calculé à l'avance. La page l'indique (badge jaune). La partie A prouve le temps réel. |
| D'où vient le GPS ? | Des journaux du trajet (`gpsLocationExternal`), pris au temps exact de l'image affichée. |

## 6. Si quelque chose plante

| Problème | Solution |
|---|---|
| `MultiplePublishersError` ou fenêtre openpilot qui ne s'ouvre pas | Une autre instance tourne : `pkill` de la section 2, puis relancer |
| Page bloquée sur « Chargement de la vidéo… » plus d'une minute | **Arrêter**, puis réactiver. Sinon `tail -30 ~/projet3-openpilot/demo/journaux/replay.log` |
| Port déjà utilisé | Ajouter `--port 8766` et ouvrir `http://127.0.0.1:8766` |
| « Pas de pré-calcul » | Faire la partie A seulement, ou lancer `precalculer.py --trajets 3` (≈ 6 min) |
| Rien ne marche | **Plan B** : montrer les vidéos et captures de `preuves/` (`demo_replay_ia_en_direct_x5.mp4`, `demo_interactive_*.png`, `demo_fluide_*.png`) et le rapport (test 4) |

## 7. Après

```bash
pkill -f replay; pkill -f modeld; pkill -f selfdrive.ui; pkill -f serveur_demo
```

Le tag `projet3-final` pointe vers la version d'avant la démo interactive : demander à l'enseignant s'il faut le déplacer.
