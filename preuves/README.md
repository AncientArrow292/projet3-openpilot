# Preuves

| Fichier | Contenu |
|---------|---------|
| `sim_ui_plantee_engaged_false.png` | Avant le correctif : `ui` en rouge (plante) dans la liste des processus, `Engaged: False` malgré la touche 2 |
| `sim_ui_fonctionnelle.png` | UI openpilot fonctionnelle dans MetaDrive après le contournement `BIG=1 SCALE=0.5` |
| `sim_alerte_communication_issue.png` | Alerte « Communication Issue Between Processes » : openpilot refuse de s'engager (échec sécuritaire) |
| `test4_htop_simulation.png` | Ressources pendant la simulation : `modeld` ~100 % d'un cœur, `run_bridge.py` ~45+33 %, UI ~29 % |
| `test4_frequences_simulation.txt` | Fréquences en simulation : caméra 15-16 Hz, `modelV2` 3-4 Hz (attendu 20 Hz), `cameraOdometry`/`deviceMotion` invalides |
| `calibration_vitesse_simulation.txt` | Calibration déjà à 100 % ; vitesse max au clavier ~13,7 mph |
| `test5_replay_ia_enregistree.png` | Rejeu de la route de démo avec les sorties IA enregistrées dans le véhicule |
| `test5_replay_ia_en_direct_courbe.png` | Rejeu à 0,2× avec `modeld` exécuté sur le PC : trajectoire qui suit une courbe en ville |
| `test5_replay_ia_en_direct_autoroute_hz.png` | Rejeu à 0,2× sur autoroute : lignes, trajectoire et véhicule devant (chevron jaune) + mesures de fréquence |
| `test5_vehicule_devant_arret.png` | Extrait de la vidéo de démonstration (rejeu, IA sur le PC, enregistrement accéléré 5×) : arrêt derrière un véhicule, chevron rouge = véhicule devant proche détecté |
| `demo_replay_ia_en_direct_x5.mp4` | **Vidéo enregistrée** (1 min 24 s), accélérée 5× : rejeu à 0,2× de la route de démo, IA calculée sur le PC. Vidéo de secours pour la démonstration |
| `demo_simulation_conduite_manuelle.mp4` | **Vidéo enregistrée** (1 min 11 s, vitesse réelle) : simulation MetaDrive, conduite manuelle au clavier jusqu'à ~15 mph, trajectoire de l'IA affichée, sortie de route puis retour à l'écran hors route. L'alerte « Communication Issue » n'y apparaît pas (voir la capture `sim_alerte_communication_issue.png`) |
| `demo_simulation_planche.png` | Une image toutes les 4 s de la vidéo ci-dessus ; on y voit aussi l'avertissement « This branch is not tested (master) » |
| `test5_frequences_replay.txt` | Fréquences en rejeu à 0,2× : caméra 4 Hz, `modelV2` ~3,9 Hz en moyenne (~97 % des images), tout valide |
| `demo_interactive_depart.png` | Démo interactive (`demo/`), trajet 3 (41 s réelles, La Jolla) à 0:02 : fenêtre openpilot (vidéo rejouée + trajectoire calculée sur le PC) et page web (carte, tableau de bord). Modèle à 3,8 Hz ; angle IA 5° G contre 4° G réel |
| `demo_interactive_freinage.png` | Même trajet à 0:37 (91 %) : la voiture devant ralentit (chevron rouge) ; l'IA demande −1,13 m/s², affiché comme frein 32 % ; angle IA 14° D contre 13° D réel |
| `demo_interactive_desaccord_volant.png` | Même trajet à 0:32 : **désaccord** entre l'angle calculé à partir du modèle (8° D) et l'angle réel (29° G). Avec le modèle à ~4 Hz sur CPU et une trajectoire en changement de voie, la valeur calculée ne suit pas toujours le conducteur |
| `demo_fluide_precalcule.png` | Démo en version fluide (`serveur_demo.py --precalcule`) : rejeu à ×1, modèle à 19,8 Hz dans la page, trajectoire dessinée, accélérateur 55 % (1,11 m/s² demandés), sens du volant vérifié (corr. 0,99). L'IA a été calculée **à l'avance** sur le PC, image par image (`precalculer.py` : 1187 `modelV2` en 5,8 min, soit 3,4 images/s) ; elle n'est pas calculée en direct pendant ce rejeu |
| `demo_fluide_trajet4.png` | Version fluide, trajet 4 (2 min 24 réelles, 1,17 km) après le pré-calcul de tous les trajets : modèle à 20 Hz, accélération demandée 1,05 m/s², sens du volant vérifié (corr. 0,99). Capture à 0:08 du trajet seulement : elle ne montre pas l'arrivée |
| `demo_interactive_arrivee.png` | Arrivée à 0:41 / 0:41 : voiture arrêtée, le modèle demande l'arrêt (« ARRÊT demandé »), rejeu mis en pause automatiquement, bandeau « Arrivé à destination » |

Ces captures **ne montrent pas** : une voiture contrôlée (aucun véhicule n'est commandé, openpilot n'est pas engagé et `controlsd` ne tourne pas) ; les pourcentages de pédales sont une représentation de l'accélération demandée par le modèle, pas des positions de pédales réelles (voir `demo/README.md`). Un seul trajet de 41 s a été testé jusqu'au bout.

## Cas ratés (test 5)

Aucune erreur visible sur la route de démo (lignes, trajectoire et véhicule devant toujours détectés). Échantillon limité : une seule route, de jour, par temps clair.
