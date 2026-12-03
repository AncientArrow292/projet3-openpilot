#!/usr/bin/env python3
"""Pré-calcul de l'IA pour une démo fluide (×1, 20 images/s).

Le modèle d'openpilot tourne à ~4 Hz sur le CPU de JOSH-PC : en direct, il faut ralentir le rejeu à ×0,2.
Ce script fait tourner le MÊME modèle (modeld, via l'outil process_replay d'openpilot) sur CHAQUE image
des trajets choisis, lentement, puis écrit une copie locale de la route où les messages `modelV2`
enregistrés dans la voiture sont remplacés par ceux calculés sur ce PC.

Ensuite : `python demo/serveur_demo.py --precalcule` rejoue cette copie à ×1.
L'IA est donc calculée sur ce PC, image par image, mais À L'AVANCE (pas en direct).

Usage (venv d'openpilot actif, depuis n'importe où) :
  python ~/projet3-openpilot/demo/precalculer.py              # tous les trajets proposés par la démo
  python ~/projet3-openpilot/demo/precalculer.py --trajets 3  # seulement le trajet 3
"""

import argparse
import json
import os
import shutil
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
import trajet as T  # noqa: E402

SORTIE = ICI / "precalcul"            # copie locale de la route (pour replay --data_dir)
TELECHARGEMENTS = ICI / "cache" / "segments"
MODELE = ("modelV2", "drivingModelData", "cameraOdometry")   # messages produits par modeld
CAMERAS = {"narrowRoadCameraState": "fcamera.hevc", "wideRoadCameraState": "ecamera.hevc"}
IMAGES_PAR_SEGMENT = 1200   # 60 s à 20 images/s ; après migration, frameId = n° d'image dans le segment
MARGE_AVANT_S = 15.0        # le modèle a une mémoire de quelques secondes : on le démarre avant le trajet


class LecteurConcat:
  """Plusieurs fichiers vidéo (un par segment) vus comme un seul : image n -> segment n // 1200."""

  def __init__(self, lecteurs):
    self.lecteurs = lecteurs
    self.w, self.h, self.pix_fmt = lecteurs[0].w, lecteurs[0].h, lecteurs[0].pix_fmt

  def get(self, n):
    return self.lecteurs[n // IMAGES_PAR_SEGMENT].get(n % IMAGES_PAR_SEGMENT)


def telecharger(url: str, dest: Path):
  if dest.exists() and dest.stat().st_size > 0:
    return
  dest.parent.mkdir(parents=True, exist_ok=True)
  print(f"  téléchargement {dest.parent.name}/{dest.name}…", flush=True)
  tmp = dest.with_suffix(dest.suffix + ".part")
  urllib.request.urlretrieve(url, tmp)
  tmp.rename(dest)


def avec_temps(msg, t_ns: int):
  b = msg.as_builder()
  b.logMonoTime = t_ns
  return b.as_reader()


def main():
  ap = argparse.ArgumentParser(description="Pré-calcul de l'IA openpilot sur chaque image des trajets de la démo")
  ap.add_argument("--route", default=T.ROUTE_DEMO)
  ap.add_argument("--trajets", default="", help="numéros des trajets (comme dans la page), ex. 3 ou 1,3 ; défaut : tous")
  ap.add_argument("--nb-trajets", type=int, default=5, help="même valeur que --trajets du serveur")
  args = ap.parse_args()

  from openpilot.tools.lib.framereader import FrameReader
  from openpilot.tools.lib.logreader import LogReader, save_log
  from openpilot.tools.lib.route import Route
  from openpilot.selfdrive.test.process_replay.migration import migrate_all
  from openpilot.selfdrive.test.process_replay.process_replay import get_process_config, _replay_multi_process

  # 1. Trajets à calculer (mêmes trajets que la page)
  rt = T.extraire_route(args.route)
  trajets = T.decouper_trajets(rt["gps"], rt["vitesses"], n=args.nb_trajets)
  if args.trajets:
    voulus = {int(x) - 1 for x in args.trajets.split(",")}
    trajets = [t for t in trajets if t["id"] in voulus]
  if not trajets:
    sys.exit("Aucun trajet à calculer.")
  a = max(0.0, min(t["debut_s"] for t in trajets) - MARGE_AVANT_S)
  b = max(t["fin_s"] for t in trajets) + 3.0
  segments = list(range(int(a // 60), int(b // 60) + 1))
  print(f"Trajets {[t['id'] + 1 for t in trajets]} : de {a:.0f} s à {b:.0f} s de la route, segments {segments}")

  # 2. Téléchargement des journaux complets (rlog) et des vidéos des segments
  route = Route(args.route.replace("/", "|"))
  logs, cams, ecams = route.log_paths(), route.camera_paths(), route.ecamera_paths()
  fichiers = []
  for s in segments:
    d = TELECHARGEMENTS / f"{s:02d}"
    if not logs[s] or not cams[s]:
      sys.exit(f"Segment {s} : journal ou vidéo introuvable sur le serveur de comma.")
    rlog = d / ("rlog" + (".zst" if ".zst" in logs[s] else ".bz2" if ".bz2" in logs[s] else ""))
    telecharger(logs[s], rlog)
    telecharger(cams[s], d / "fcamera.hevc")
    if ecams[s]:
      telecharger(ecams[s], d / "ecamera.hevc")
    fichiers.append({"rlog": rlog, "fcamera.hevc": d / "fcamera.hevc",
                     "ecamera.hevc": d / "ecamera.hevc" if ecams[s] else None})
  avec_grand_angle = all(f["ecamera.hevc"] for f in fichiers)

  # 3. Entrées de modeld : messages de la fenêtre, images renumérotées en continu entre les segments
  t0 = rt["t0_ns"]
  A, B = t0 + int(a * 1e9), t0 + int(b * 1e9)
  originaux, entrees = [], []
  cp = calib = etat_app = None
  for k, f in enumerate(fichiers):
    msgs = list(LogReader(str(f["rlog"])))
    originaux.append(msgs)
    for m in migrate_all(msgs, manager_states=True, camera_states=True):
      w = m.which()
      if w == "carParams" and cp is None:
        cp = m
      if m.logMonoTime < A:
        if w == "extrinsicsCalibration":
          calib = m
        elif w == "deviceState":
          etat_app = m
        continue
      if m.logMonoTime > B or w in MODELE:
        continue
      if not avec_grand_angle and w in ("wideRoadCameraState", "wideRoadEncodeIdx"):
        continue
      if w in CAMERAS:
        bld = m.as_builder()
        st = getattr(bld, w)
        st.frameId += k * IMAGES_PAR_SEGMENT
        st.encodeId += k * IMAGES_PAR_SEGMENT
        m = bld.as_reader()
      entrees.append(m)
  if cp is None:
    sys.exit("Pas de carParams dans les journaux de ces segments.")
  depart = [avec_temps(cp, A - 3)]
  for m in (calib, etat_app):
    if m is not None:
      depart.append(avec_temps(m, A - 2))
  entrees = depart + entrees

  frs = {"narrowRoadCameraState": LecteurConcat([FrameReader(str(f["fcamera.hevc"]), pix_fmt="nv12") for f in fichiers])}
  if avec_grand_angle:
    frs["wideRoadCameraState"] = LecteurConcat([FrameReader(str(f["ecamera.hevc"]), pix_fmt="nv12") for f in fichiers])
  nb_images = sum(1 for m in entrees if m.which() == "narrowRoadCameraState")
  print(f"Calcul du modèle sur {nb_images} images ({'2 caméras' if avec_grand_angle else 'caméra principale'}). "
        f"Compter environ {nb_images * 0.3 / 60:.0f} min sur CPU…", flush=True)

  # 4. modeld sur chaque image (outil process_replay d'openpilot)
  t_debut = time.time()
  sorties = _replay_multi_process([get_process_config("modeld")], entrees, frs, None, None, None, False)
  duree = time.time() - t_debut
  nb_modele = sum(1 for m in sorties if m.which() == "modelV2")
  print(f"modelV2 calculés : {nb_modele} en {duree / 60:.1f} min ({nb_modele / max(duree, 1e-6):.1f} images/s)")

  # 5. Copie locale de la route avec les MÊMES numéros de segments : chaque segment commence par le
  #    même initData (temps du début de la route), donc le rejeu compte le temps depuis le début de la
  #    route ; renuméroter à partir de 0 le ferait chercher les images au mauvais endroit.
  #    Les modelV2 enregistrés dans la voiture sont remplacés par ceux calculés ici.
  if SORTIE.exists():
    shutil.rmtree(SORTIE)
  nom = args.route.split("/")[-1].split("|")[-1]
  debuts = [t0 + int(s * 60e9) for s in segments[1:]]
  debuts = [0] + debuts + [2**63]   # répartition des modelV2 calculés entre les segments
  for k, (f, msgs) in enumerate(zip(fichiers, originaux)):
    d = SORTIE / f"{nom}--{segments[k]}"
    d.mkdir(parents=True)
    calcules = [m for m in sorties if debuts[k] <= m.logMonoTime < debuts[k + 1]]
    garde = [m for m in msgs if m.which() not in MODELE]
    save_log(str(d / "rlog.zst"), sorted(garde + calcules, key=lambda m: m.logMonoTime))
    for cle in ("fcamera.hevc", "ecamera.hevc"):
      if f[cle]:
        try:
          os.link(f[cle], d / cle)
        except OSError:
          shutil.copy2(f[cle], d / cle)

  manifeste = {
    "route": args.route,
    "segments_origine": segments,
    "decalage_s": 0.0,   # même base de temps que la route d'origine
    "fenetre_s": [round(a, 1), round(b, 1)],
    "trajets": [{"debut_s": t["debut_s"], "fin_s": t["fin_s"]} for t in trajets],
    "images": nb_images,
    "modelV2_calcules": nb_modele,
    "duree_calcul_s": round(duree),
    "date": datetime.now().isoformat(timespec="seconds"),
  }
  (SORTIE / "manifeste.json").write_text(json.dumps(manifeste, indent=2, ensure_ascii=False))
  print(f"Terminé : {SORTIE}\nLancer la démo fluide : python {ICI / 'serveur_demo.py'} --precalcule")


if __name__ == "__main__":
  main()
