#!/usr/bin/env python3
"""Démo interactive openpilot : GPS + tableau de bord synchronisés avec le modèle d'IA.

Ce serveur :
  1. extrait le trajet GPS réel de la portion de route choisie (journaux openpilot) ;
  2. lance l'interface openpilot (vidéo + trajectoire) et le modèle d'IA (modeld) ;
  3. lance le rejeu de la route quand on clique « Activer openpilot » dans la page web ;
  4. lit en direct les messages openpilot (modelV2, carState, GPS…) et les envoie à la page web.

Usage (sur JOSH-PC, venv openpilot activé) :
  python demo/serveur_demo.py                 # démo complète
  python demo/serveur_demo.py --test          # sans openpilot, données de TEST factices (mise au point)

Voir demo/README.md.
"""

import argparse
import json
import math
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))

import controles as C  # noqa: E402
import trajet as T     # noqa: E402

OPENPILOT = Path(os.environ.get("OPENPILOT_DIR", Path.home() / "openpilot"))
BLOQUES = "modelV2,cameraOdometry,drivingModelData"


class Etat:
  """État partagé entre la lecture openpilot, le rejeu et le serveur web."""

  def __init__(self, args):
    self.args = args
    self.verrou = threading.Lock()
    self.trajet = {"pret": False, "erreur": None}
    self.rejeu = "arrete"        # arrete | demarrage | en_cours | pause | termine
    self.mesures = {}
    self.version = 0

  def publier(self, mesures: dict):
    with self.verrou:
      self.mesures = mesures
      self.version += 1

  def instantane(self) -> dict:
    with self.verrou:
      return {"rejeu": self.rejeu, "test": self.args.test, **self.mesures}


# ---------------------------------------------------------------- processus openpilot

class Processus:
  def __init__(self, etat: Etat):
    self.etat = etat
    self.args = etat.args
    self.enfants = {}
    self.rejeu_proc = None
    self.journaux = ICI / "journaux"
    self.journaux.mkdir(exist_ok=True)

  def _lancer(self, nom, cmd, env=None, stdin=None):
    log = open(self.journaux / f"{nom}.log", "w")
    e = dict(os.environ, **(env or {}))
    p = subprocess.Popen(cmd, cwd=OPENPILOT, env=e, stdout=log, stderr=subprocess.STDOUT,
                         stdin=stdin, start_new_session=True)
    self.enfants[nom] = p
    print(f"[demo] {nom} lancé (pid {p.pid}), journal : demo/journaux/{nom}.log")
    return p

  def lancer_ui_et_modele(self):
    py = sys.executable
    self._lancer("ui", [py, "-c", "from openpilot.selfdrive.ui.ui import main; main()"],
                 env={"BIG": "1", "SCALE": str(self.args.echelle_ui)})
    self._lancer("modeld", [py, "-c", "from openpilot.selfdrive.modeld.modeld import main; main()"])

  def lancer_rejeu(self):
    if self.rejeu_proc and self.rejeu_proc.poll() is None:
      return
    a, b = self.args.segments.split(":")
    plage = f"{a}:{int(b) - 1}"  # replay : fin incluse ; nous : notation Python (fin exclue)
    route = f"{self.args.route}/{plage}"
    exe = OPENPILOT / "openpilot/tools/replay/replay"
    cmd = f"{shlex.quote(str(exe))} {shlex.quote(route)} -b {BLOQUES} -x {self.args.vitesse} --no-loop"
    # `script` donne un pseudo-terminal au rejeu (son interface texte en a besoin)
    self.rejeu_proc = self._lancer("replay", ["script", "-qfec", cmd, "/dev/null"], stdin=subprocess.PIPE)
    self.etat.rejeu = "demarrage"
    threading.Thread(target=self._surveiller_rejeu, daemon=True).start()

  def _surveiller_rejeu(self):
    p = self.rejeu_proc
    p.wait()
    if self.etat.rejeu != "arrete":
      self.etat.rejeu = "termine"

  def touche_rejeu(self, touche: bytes):
    p = self.rejeu_proc
    if p and p.poll() is None and p.stdin:
      try:
        p.stdin.write(touche)
        p.stdin.flush()
      except OSError:
        pass

  def arreter_rejeu(self):
    self.etat.rejeu = "arrete"
    self.touche_rejeu(b"q")
    p = self.rejeu_proc
    if p:
      try:
        p.wait(timeout=5)
      except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM)

  def tout_arreter(self):
    self.arreter_rejeu()
    for nom, p in self.enfants.items():
      if p.poll() is None:
        try:
          os.killpg(p.pid, signal.SIGINT)
          p.wait(timeout=5)
        except Exception:
          os.killpg(p.pid, signal.SIGKILL)


# ---------------------------------------------------------------- lecture des messages openpilot

class LecteurOpenpilot(threading.Thread):
  daemon = True

  def __init__(self, etat: Etat, params: C.ParamsVehicule, points):
    super().__init__()
    self.etat = etat
    self.params = params
    self.progression = T.Progression(points)
    self.signe = C.SigneAuto()

  def run(self):
    try:
      import cereal.messaging as messaging
    except ImportError:
      import openpilot.cereal.messaging as messaging

    services = ["modelV2", "carState", "vehicleParameters", "gpsLocationExternal", "gpsLocation"]
    sm = messaging.SubMaster(services)
    nb_modele, t_hz, hz = 0, time.monotonic(), 0.0
    derniere_action = None
    gps = None
    while True:
      sm.update(50)
      if sm.updated["vehicleParameters"]:
        vp = sm["vehicleParameters"]
        if vp.steerRatio > 0:
          self.params.rapport_direction = vp.steerRatio
        if vp.stiffnessFactor > 0:
          self.params.facteur_rigidite = vp.stiffnessFactor
      if sm.updated["modelV2"]:
        nb_modele += 1
        a = sm["modelV2"].action
        derniere_action = (a.desiredCurvature, a.desiredAcceleration, a.shouldStop, sm.logMonoTime["modelV2"])
        if self.etat.rejeu == "demarrage":
          self.etat.rejeu = "en_cours"
      for s in ("gpsLocationExternal", "gpsLocation"):
        if sm.updated[s]:
          g = sm[s]
          if g.latitude != 0.0 or g.longitude != 0.0:
            gps = {"lat": g.latitude, "lon": g.longitude, "cap": g.bearingDeg, "source": s}
          break

      now = time.monotonic()
      if now - t_hz >= 1.0:
        hz = nb_modele / (now - t_hz)
        nb_modele, t_hz = 0, now

      cs = sm["carState"]
      v = cs.vEgo
      vp = sm["vehicleParameters"]
      angle_reel = cs.steeringAngleDeg - vp.angleOffsetDeg
      mesures = {
        "vitesse_kmh": round(v * 3.6, 1),
        "reel": {
          "angle_deg": round(angle_reel, 1),
          "direction_pct": round(C.pourcentage_direction(angle_reel, self.etat.args.volant_max_deg), 1),
          "accel": round(cs.aEgo, 2),
        },
        "modele": {"hz": round(hz, 1), "actif": derniere_action is not None},
        "params": {"rapport_direction": round(self.params.rapport_direction, 2), "source": self.params.source},
      }
      if derniere_action:
        courbure, accel, arret, t_mono = derniere_action
        angle = C.angle_volant_deg(courbure, v, self.params, self.signe.signe)
        self.signe.ajouter(C.angle_volant_deg(courbure, v, self.params, -1), angle_reel)
        gaz, frein = C.accel_vers_pedales(accel)
        mesures["ia"] = {
          "courbure": round(courbure, 5),
          "accel": round(accel, 2),
          "arret": bool(arret),
          "angle_deg": round(angle, 1),
          "direction_pct": round(C.pourcentage_direction(angle, self.etat.args.volant_max_deg), 1),
          "accelerateur_pct": round(gaz, 1),
          "frein_pct": round(frein, 1),
          "age_s": round((time.monotonic_ns() - t_mono) / 1e9, 2),
        }
        mesures["signe"] = {"decide": self.signe.decide, "valeur": self.signe.signe,
                            "correlation": round(getattr(self.signe, "correlation", 0.0), 2)}
      if gps:
        idx, pct = self.progression.mettre_a_jour(gps["lat"], gps["lon"])
        gps.update({"idx": idx, "pct": round(pct, 1), "reel": True})
        mesures["gps"] = gps
      self.etat.publier(mesures)


class LecteurTest(threading.Thread):
  """MODE TEST seulement (--test) : données FACTICES pour mettre au point la page sans openpilot.

  Le véhicule avance sur le trajet ; la courbure est calculée à partir de la géométrie du trajet
  et l'accélération à partir d'un profil de vitesse fixe. Tout est marqué « TEST » dans la page.
  """
  daemon = True

  def __init__(self, etat: Etat, params: C.ParamsVehicule, points):
    super().__init__()
    self.etat, self.params, self.points = etat, params, points

  def run(self):
    i, f, v = 0, 0.0, 0.0
    while True:
      time.sleep(0.1)
      if self.etat.rejeu not in ("en_cours", "demarrage"):
        if self.etat.rejeu in ("arrete", "termine"):
          i, f, v = 0, 0.0, 0.0
        self.etat.publier({**self.etat.mesures})
        continue
      self.etat.rejeu = "en_cours"
      cible = 8.0 + 6.0 * math.sin(i / 40.0)  # profil de vitesse de test
      accel = max(C.ACCEL_MIN, min(C.ACCEL_MAX, (cible - v) * 0.8))
      v = max(0.0, v + accel * 0.1)
      if i >= len(self.points) - 3:
        self.etat.rejeu = "termine"
        continue
      courbure = _courbure_geom(self.points[i], self.points[i + 1], self.points[i + 2])
      f += v * 0.1 / max(1.0, T.distance_m(*self.points[i][:2], *self.points[i + 1][:2]))
      while f >= 1.0 and i < len(self.points) - 3:
        f -= 1.0
        i += 1
      p, q = self.points[i], self.points[i + 1]
      lat, lon = p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f
      angle = C.angle_volant_deg(courbure, v, self.params, signe=1)
      gaz, frein = C.accel_vers_pedales(accel)
      self.etat.publier({
        "vitesse_kmh": round(v * 3.6, 1),
        "reel": {"angle_deg": None, "direction_pct": None, "accel": None},
        "modele": {"hz": 10.0, "actif": True},
        "params": {"rapport_direction": self.params.rapport_direction, "source": "TEST"},
        "ia": {"courbure": round(courbure, 5), "accel": round(accel, 2), "arret": False,
               "angle_deg": round(angle, 1),
               "direction_pct": round(C.pourcentage_direction(angle, self.etat.args.volant_max_deg), 1),
               "accelerateur_pct": round(gaz, 1), "frein_pct": round(frein, 1), "age_s": 0.0},
        "gps": {"lat": lat, "lon": lon, "cap": 0.0, "idx": i,
                "pct": round(100.0 * i / (len(self.points) - 1), 1), "reel": False, "source": "TEST"},
      })


def _courbure_geom(a, b, c):
  """Courbure signée (+ = gauche) passant par trois points GPS (mode test seulement)."""
  def xy(p):
    return (math.radians(p[1]) * 6371000 * math.cos(math.radians(a[0])), math.radians(p[0]) * 6371000)
  (x1, y1), (x2, y2), (x3, y3) = xy(a), xy(b), xy(c)
  croix = (x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1)
  d12 = math.hypot(x2 - x1, y2 - y1)
  d23 = math.hypot(x3 - x2, y3 - y2)
  d13 = math.hypot(x3 - x1, y3 - y1)
  if d12 * d23 * d13 < 1e-6:
    return 0.0
  return 2.0 * croix / (d12 * d23 * d13)


def trajet_de_test():
  """Trajet FACTICE pour le mode --test (aucune donnée réelle)."""
  pts, lat, lon, cap = [], 45.4040, -71.8929, 0.0
  for k in range(400):
    cap += 0.02 * math.sin(k / 30.0)
    lat += 5 * math.cos(cap) / 111320
    lon += 5 * math.sin(cap) / (111320 * math.cos(math.radians(lat)))
    pts.append([round(lat, 6), round(lon, 6), k * 0.5])
  return {"route": "TEST", "segments": "-", "points": pts, "params": None, "source": "TEST",
          "longueur_m": 5 * 399}


# ---------------------------------------------------------------- serveur web

def creer_gestionnaire(etat: Etat, proc: Processus | None):
  class Gestionnaire(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
      super().__init__(*a, directory=str(ICI / "web"), **k)

    def log_message(self, *a):
      pass

    def _json(self, obj, code=200):
      corps = json.dumps(obj).encode()
      self.send_response(code)
      self.send_header("Content-Type", "application/json")
      self.send_header("Content-Length", str(len(corps)))
      self.end_headers()
      self.wfile.write(corps)

    def do_GET(self):
      if self.path == "/api/trajet":
        return self._json({**etat.trajet, "vitesse_rejeu": etat.args.vitesse,
                           "volant_max_deg": etat.args.volant_max_deg, "test": etat.args.test})
      if self.path == "/api/flux":
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
          while True:
            self.wfile.write(f"data: {json.dumps(etat.instantane())}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError):
          return
      return super().do_GET()

    def do_POST(self):
      if self.path == "/api/activer":
        if etat.args.test:
          etat.rejeu = "demarrage"
        elif proc:
          proc.lancer_rejeu()
        return self._json({"ok": True, "rejeu": etat.rejeu})
      if self.path == "/api/pause":
        if etat.rejeu == "en_cours":
          etat.rejeu = "pause"
        elif etat.rejeu == "pause":
          etat.rejeu = "en_cours"
        if proc:
          proc.touche_rejeu(b" ")
        return self._json({"ok": True, "rejeu": etat.rejeu})
      if self.path == "/api/arreter":
        if proc:
          proc.arreter_rejeu()
        etat.rejeu = "arrete"
        return self._json({"ok": True, "rejeu": etat.rejeu})
      self._json({"erreur": "inconnu"}, 404)

  return Gestionnaire


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--route", default=T.ROUTE_DEMO)
  ap.add_argument("--segments", default="0:2", help="portion de la route, notation Python (défaut 0:2 = 2 min)")
  ap.add_argument("--vitesse", type=float, default=0.2, help="vitesse du rejeu (0.2 = le modèle traite ~toutes les images)")
  ap.add_argument("--volant-max-deg", type=float, default=C.VOLANT_MAX_DEG, help="angle au volant affiché comme ±100 %%")
  ap.add_argument("--echelle-ui", type=float, default=0.5, help="SCALE de l'interface openpilot")
  ap.add_argument("--port", type=int, default=8765)
  ap.add_argument("--pas-lancer", action="store_true", help="ne pas lancer l'UI et modeld (déjà lancés à la main)")
  ap.add_argument("--pas-navigateur", action="store_true")
  ap.add_argument("--test", action="store_true", help="sans openpilot : données FACTICES pour tester la page")
  args = ap.parse_args()

  etat = Etat(args)
  params = C.ParamsVehicule()

  if args.test:
    tr = trajet_de_test()
  else:
    print(f"[demo] extraction du trajet GPS réel ({args.route}, segments {args.segments})…")
    try:
      tr = T.extraire(args.route, args.segments)
    except Exception as e:  # pas de réseau, route introuvable…
      print(f"[demo] ERREUR extraction du trajet : {e}")
      tr = {"points": [], "params": None, "source": None, "erreur": str(e)}
  if tr.get("params"):
    p = tr["params"]
    params = C.ParamsVehicule(masse=p["masse"], empattement=p["empattement"], centre_avant=p["centre_avant"],
                              rapport_direction=p["rapport_direction"], rapport_arriere=p["rapport_arriere"],
                              rigidite_avant=p["rigidite_avant"], rigidite_arriere=p["rigidite_arriere"],
                              source=f"CarParams de la route ({p.get('voiture')})")
  etat.trajet = {"pret": True, **tr, "params_source": params.source}
  print(f"[demo] trajet : {len(tr.get('points', []))} points, source GPS : {tr.get('source')}")

  proc = None
  if args.test:
    LecteurTest(etat, params, tr["points"]).start()
  else:
    proc = Processus(etat)
    if not args.pas_lancer:
      proc.lancer_ui_et_modele()
    LecteurOpenpilot(etat, params, tr.get("points", [])).start()

  serveur = ThreadingHTTPServer(("127.0.0.1", args.port), creer_gestionnaire(etat, proc))
  url = f"http://127.0.0.1:{args.port}/"
  print(f"[demo] page : {url}  (Ctrl+C pour tout arrêter)")
  if not args.pas_navigateur:
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
  try:
    serveur.serve_forever()
  except KeyboardInterrupt:
    pass
  finally:
    print("\n[demo] arrêt…")
    if proc:
      proc.tout_arreter()


if __name__ == "__main__":
  main()
