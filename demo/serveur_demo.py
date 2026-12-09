#!/usr/bin/env python3
"""Démo interactive openpilot : GPS + tableau de bord synchronisés avec le modèle d'IA.

Ce serveur :
  1. lit les journaux de la route (GPS, vitesse) et la découpe en trajets qui partent d'un arrêt
     et finissent à l'arrêt suivant ;
  2. lance l'interface openpilot (vidéo + trajectoire) et le modèle d'IA (modeld) ;
  3. lance le rejeu du trajet choisi quand on clique « Activer openpilot » dans la page web ;
  4. lit en direct les messages openpilot (modelV2, carState…) et les envoie à la page web ;
  5. met le rejeu en pause quand le temps du trajet atteint l'arrivée (la voiture y est arrêtée).

Référence de temps commune : `replay` republie les messages avec leur logMonoTime d'origine, donc
le temps de carState donne la position exacte dans la route, la même que celle de l'image affichée.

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
import shutil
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
PRECALCUL = ICI / "precalcul"   # copie locale produite par precalculer.py


class Etat:
  """État partagé entre la lecture openpilot, le rejeu et le serveur web."""

  def __init__(self, args):
    self.args = args
    self.verrou = threading.Lock()
    self.trajet = {"pret": False, "erreur": None}   # route : trajets, paramètres, source GPS
    self.trajets = []
    self.choisi = None           # id du trajet choisi dans la page
    self.t0_ns = None            # logMonoTime du premier message de la route
    self.manifeste = None        # mode --precalcule : description de la copie locale (demo/precalcul)
    self.rejeu = "arrete"        # arrete | demarrage | en_cours | pause | termine
    # (x, y) à l'écran du choix de trajet, envoyé par la page (--placer-fenetres). Par défaut : la
    # position mesurée en plein écran 1920 × 1080, pour le cas où l'onglet affiché ne l'envoie pas
    # (ancien onglet ouvert avant cette version de la page).
    self.zone = (16, 64)
    self.mesures = {}
    self.version = 0

  def publier(self, mesures: dict):
    with self.verrou:
      self.mesures = mesures
      self.version += 1

  def instantane(self) -> dict:
    with self.verrou:
      return {"rejeu": self.rejeu, "test": self.args.test, "choisi": self.choisi, **self.mesures}

  def trajet_choisi(self):
    if self.choisi is None or not (0 <= self.choisi < len(self.trajets)):
      return None
    return self.trajets[self.choisi]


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
    self.lancer_ui_seule()
    if not self.args.precalcule:
      self.lancer_modele()

  def lancer_ui_seule(self):
    """Mode pré-calculé : l'IA est déjà dans les journaux, on ne lance pas modeld."""
    self._lancer("ui", [sys.executable, "-c", "from openpilot.selfdrive.ui.ui import main; main()"],
                 env={"BIG": "1", "SCALE": str(self.args.echelle_ui)})

  def lancer_modele(self):
    self._lancer("modeld", [sys.executable, "-c", "from openpilot.selfdrive.modeld.modeld import main; main()"])

  def _arreter(self, nom):
    p = self.enfants.get(nom)
    if p and p.poll() is None:
      try:
        os.killpg(p.pid, signal.SIGINT)
        p.wait(timeout=5)
      except Exception:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()

  def fenetre_ui(self, montrer: bool, x=0, y=0):
    """Pose la fenêtre openpilot (« UI ») au-dessus de la page, au point (x, y) de l'écran, ou la
    remet derrière Firefox. Seulement avec --placer-fenetres (lancer_demo.sh) et si wmctrl existe."""
    if not self.args.placer_fenetres or not shutil.which("wmctrl"):
      return
    def wm(*a):
      subprocess.run(["wmctrl", *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    print(f"[demo] fenêtre openpilot : {'sur le choix de trajet' if montrer else 'derrière la page'}"
          + (f" (x = {int(x)}, y = {int(y)})" if montrer else ""))
    if montrer:
      wm("-F", "-r", "UI", "-b", "add,above")
      wm("-F", "-r", "UI", "-e", f"0,{int(x)},{int(y)},-1,-1")
    else:
      wm("-F", "-r", "UI", "-b", "remove,above")
      wm("-a", "conduite assist")  # remet Firefox (plein écran) devant

  def suivre_fenetre_ui(self):
    """Pose la fenêtre openpilot sur le choix de trajet pendant un trajet (démarrage, en cours,
    pause), et la remet derrière la page à l'arrêt ou à l'arrivée. Décidé ici, selon l'état du
    rejeu, et pas dans la page : ça ne dépend pas de l'onglet qui a le focus."""
    if not self.args.placer_fenetres:
      return
    montree, zone_posee = None, None
    while True:
      voulu = self.etat.rejeu in ("demarrage", "en_cours", "pause") and self.etat.zone is not None
      if voulu != montree or (voulu and self.etat.zone != zone_posee):
        if voulu:
          self.fenetre_ui(True, *self.etat.zone)
          zone_posee = self.etat.zone
        else:
          self.fenetre_ui(False)
        montree = voulu
      elif voulu:
        self._garder_ui_devant()
      time.sleep(0.2)

  def _garder_ui_devant(self):
    """Un clic dans Firefox (plein écran) le remonte devant la fenêtre openpilot : sous GNOME, une
    fenêtre plein écran qui a le focus est au même niveau qu'une fenêtre « toujours au-dessus ».
    Si c'est le cas, on bascule « au-dessus » sur openpilot, ce qui la remonte sans lui donner le
    focus (la page reste cliquable)."""
    try:
      fen = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=2).stdout.splitlines()
      ff = next((int(l.split()[0], 16) for l in fen if "conduite assist" in l), None)
      ui = next((int(l.split()[0], 16) for l in fen if l.split()[3:] == ["UI"]), None)
      pile = subprocess.run(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"], capture_output=True,
                            text=True, timeout=2).stdout
      ordre = [int(x, 16) for x in pile.split("#", 1)[1].replace(",", " ").split()] if "#" in pile else []
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
      return
    if ff in ordre and ui in ordre and ordre.index(ff) > ordre.index(ui):
      for etat_above in ("remove,above", "add,above"):
        subprocess.run(["wmctrl", "-i", "-r", hex(ui), "-b", etat_above],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)

  def preparer_trajet(self):
    """Avant chaque rejeu. modeld reste branché sur la caméra (VisionIPC) du rejeu précédent :
    sans redémarrage, il ne calcule plus rien au 2e trajet (modelV2 à 0 Hz). On le relance donc
    à chaque trajet, et on relance l'interface si sa fenêtre a été fermée."""
    ui = self.enfants.get("ui")
    if ui is None or ui.poll() is not None:
      self.lancer_ui_seule()
    if not self.args.precalcule:
      self._arreter("modeld")
      self.lancer_modele()

  def lancer_rejeu(self, tr: dict):
    if self.rejeu_proc and self.rejeu_proc.poll() is None:
      self.arreter_rejeu()
    self.preparer_trajet()
    # Le rejeu part du début de la route ; le lecteur le déplace ensuite au départ du trajet
    # (voir chercher()). On n'utilise pas `-s` : dans cette version, il compte à partir du premier
    # segment chargé, pas du début de la route.
    exe = OPENPILOT / "openpilot/tools/replay/replay"
    if self.args.precalcule:
      # copie locale où les modelV2 ont été calculés sur ce PC (demo/precalculer.py)
      cmd = (f"{shlex.quote(str(exe))} {shlex.quote(self.args.route)} --data_dir {shlex.quote(str(PRECALCUL))} "
             f"-x {self.args.vitesse} --no-loop")
    else:
      cmd = f"{shlex.quote(str(exe))} {shlex.quote(self.args.route)} -b {BLOQUES} -x {self.args.vitesse} --no-loop"
    # `script` donne un pseudo-terminal au rejeu (son interface texte en a besoin)
    self.etat.rejeu = "demarrage"
    self.rejeu_proc = self._lancer("replay", ["script", "-qfec", cmd, "/dev/null"], stdin=subprocess.PIPE)
    threading.Thread(target=self._surveiller_rejeu, args=(self.rejeu_proc,), daemon=True).start()

  def _surveiller_rejeu(self, p):
    p.wait()
    if p is self.rejeu_proc and self.etat.rejeu in ("demarrage", "en_cours", "pause"):
      self.etat.rejeu = "termine"

  def touche_rejeu(self, touche: bytes):
    p = self.rejeu_proc
    if p and p.poll() is None and p.stdin:
      try:
        p.stdin.write(touche)
        p.stdin.flush()
      except OSError:
        pass

  def chercher(self, secondes: float):
    """Saut à `secondes` depuis le début de la route (touche Entrée du rejeu, puis le nombre)."""
    print(f"[demo] déplacement du rejeu à {secondes:.0f} s")
    self.touche_rejeu(b"\n")
    time.sleep(0.3)
    self.touche_rejeu(f"{int(secondes)}\n".encode())

  def arreter_rejeu(self):
    self.etat.rejeu = "arrete"
    p = self.rejeu_proc
    if p and p.poll() is None:
      self.touche_rejeu(b"q")
      try:
        p.wait(timeout=5)
      except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM)
        try:
          p.wait(timeout=3)
        except subprocess.TimeoutExpired:
          os.killpg(p.pid, signal.SIGKILL)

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

def suivi_trajet(etat: Etat, t_route):
  """Position et progression sur le trajet choisi, au temps t_route (s depuis le début de la route)."""
  tr = etat.trajet_choisi()
  if tr is None or t_route is None:
    return None
  lat, lon, idx = T.position_au_temps(tr["points"], t_route)
  pct = 100.0 * (t_route - tr["debut_s"]) / max(1e-6, tr["fin_s"] - tr["debut_s"])
  return {"lat": lat, "lon": lon, "idx": idx, "pct": round(max(0.0, min(100.0, pct)), 1),
          "trajet_s": round(max(0.0, t_route - tr["debut_s"]), 1), "duree_s": tr["duree_s"],
          "route_s": round(t_route, 1)}


class LecteurOpenpilot(threading.Thread):
  daemon = True

  def __init__(self, etat: Etat, params: C.ParamsVehicule, proc: "Processus"):
    super().__init__()
    self.etat = etat
    self.params = params
    self.proc = proc
    self.signe = C.SigneAuto()

  def run(self):
    try:
      import cereal.messaging as messaging
    except ImportError:
      import openpilot.cereal.messaging as messaging

    sm = messaging.SubMaster(["modelV2", "carState", "vehicleParameters"])
    nb_modele, t_hz, hz = 0, time.monotonic(), 0.0
    derniere_action = None
    t_route, precedent, t_saut = None, None, 0.0
    while True:
      sm.update(50)
      etat = self.etat
      if etat.rejeu in ("arrete", "demarrage") and etat.rejeu != precedent:
        derniere_action, t_route, t_saut = None, None, 0.0   # nouveau trajet : on oublie l'ancien rejeu
      precedent = etat.rejeu
      if sm.updated["vehicleParameters"]:
        vp = sm["vehicleParameters"]
        if vp.steerRatio > 0:
          self.params.rapport_direction = vp.steerRatio
        if vp.stiffnessFactor > 0:
          self.params.facteur_rigidite = vp.stiffnessFactor
      if sm.updated["carState"] and etat.t0_ns:
        # temps d'origine du message = position dans la route (référence commune)
        t_route = (sm.logMonoTime["carState"] - etat.t0_ns) / 1e9
      tr = etat.trajet_choisi()
      au_bon_endroit = tr is not None and t_route is not None and tr["debut_s"] - 15 <= t_route <= tr["fin_s"]
      if etat.rejeu == "demarrage" and tr is not None and t_route is not None and not au_bon_endroit:
        # le rejeu tourne mais pas au bon endroit : on le déplace 5 s avant le départ (voiture arrêtée)
        if time.monotonic() - t_saut > 20:
          t_saut = time.monotonic()
          decalage = etat.manifeste["decalage_s"] if etat.manifeste else 0.0  # copie locale : temps compté depuis son 1er segment
          self.proc.chercher(max(0.0, tr["debut_s"] - 5 - decalage))
      if sm.updated["modelV2"] and etat.rejeu != "arrete" and (etat.rejeu != "demarrage" or au_bon_endroit):
        nb_modele += 1
        a = sm["modelV2"].action
        derniere_action = (a.desiredCurvature, a.desiredAcceleration, a.shouldStop, sm.logMonoTime["modelV2"])
        if etat.rejeu == "demarrage" and au_bon_endroit:
          etat.rejeu = "en_cours"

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
          "direction_pct": round(C.pourcentage_direction(angle_reel, etat.args.volant_max_deg), 1),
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
          "direction_pct": round(C.pourcentage_direction(angle, etat.args.volant_max_deg), 1),
          "accelerateur_pct": round(gaz, 1),
          "frein_pct": round(frein, 1),
          "age_s": None if etat.manifeste else round((time.monotonic_ns() - t_mono) / 1e9, 2),
        }
        mesures["signe"] = {"decide": self.signe.decide, "valeur": self.signe.signe,
                            "correlation": round(getattr(self.signe, "correlation", 0.0), 2)}
      suivi = suivi_trajet(etat, t_route) if etat.rejeu in ("en_cours", "pause", "termine") else None
      if suivi:
        suivi.update({"reel": True, "source": "GPS du journal, au temps du rejeu"})
        mesures["gps"] = suivi
        if etat.rejeu == "en_cours" and t_route >= tr["fin_s"]:
          self.proc.touche_rejeu(b" ")   # pause : l'image reste sur l'arrivée
          etat.rejeu = "termine"
          print(f"[demo] arrivée à destination (t = {t_route:.1f} s)")
      etat.publier(mesures)


class LecteurTest(threading.Thread):
  """MODE TEST seulement (--test) : données FACTICES pour mettre au point la page sans openpilot.

  Le temps avance tout seul (×1) sur le trajet de test ; la courbure est calculée à partir de la géométrie
  du trajet et l'accélération à partir de la vitesse. Tout est marqué « TEST » dans la page.
  """
  daemon = True

  def __init__(self, etat: Etat, params: C.ParamsVehicule):
    super().__init__()
    self.etat, self.params = etat, params

  def run(self):
    t, v_avant = None, 0.0
    while True:
      time.sleep(0.1)
      etat = self.etat
      tr = etat.trajet_choisi()
      if etat.rejeu == "arrete" or tr is None:
        t = None
        etat.publier({})
        continue
      if t is None:
        t = tr["debut_s"] - 3.0
      if etat.rejeu == "demarrage":
        etat.rejeu = "en_cours"
      if etat.rejeu == "en_cours":
        t += 0.1
      pts = tr["points"]
      la1, lo1, i = T.position_au_temps(pts, t)
      la0, lo0, _ = T.position_au_temps(pts, t - 0.5)
      v = T.distance_m(la0, lo0, la1, lo1) / 0.5
      accel = max(C.ACCEL_MIN, min(C.ACCEL_MAX, (v - v_avant) / 0.1)) if etat.rejeu == "en_cours" else 0.0
      v_avant = v
      j = min(i, len(pts) - 3)
      courbure = _courbure_geom(pts[j], pts[j + 1], pts[j + 2]) if len(pts) >= 3 else 0.0
      angle = C.angle_volant_deg(courbure, v, self.params, signe=1)
      gaz, frein = C.accel_vers_pedales(accel)
      suivi = suivi_trajet(etat, t)
      suivi.update({"reel": False, "source": "TEST"})
      etat.publier({
        "vitesse_kmh": round(v * 3.6, 1),
        "reel": {"angle_deg": None, "direction_pct": None, "accel": None},
        "modele": {"hz": 10.0, "actif": True},
        "params": {"rapport_direction": self.params.rapport_direction, "source": "TEST"},
        "ia": {"courbure": round(courbure, 5), "accel": round(accel, 2), "arret": False,
               "angle_deg": round(angle, 1),
               "direction_pct": round(C.pourcentage_direction(angle, etat.args.volant_max_deg), 1),
               "accelerateur_pct": round(gaz, 1), "frein_pct": round(frein, 1), "age_s": 0.0},
        "gps": suivi,
      })
      if etat.rejeu == "en_cours" and t >= tr["fin_s"]:
        etat.rejeu = "termine"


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


def route_de_test():
  """Route FACTICE pour le mode --test : 7 min avec des arrêts, près de Sherbrooke (aucune donnée réelle)."""
  arrets = [(0, 8), (95, 105), (190, 204), (300, 310), (410, 420)]
  gps, vitesses, lat, lon, cap = [], [], 45.4040, -71.8929, 0.0
  for k in range(0, 421):
    arrete = any(a <= k < b for a, b in arrets)
    prochain = min((a for a, _ in arrets if a >= k), default=420)
    dernier = max((b for _, b in arrets if b <= k), default=0)
    v = 0.0 if arrete else min(12.0, 1.5 * (k - dernier) + 0.5, 1.5 * (prochain - k) + 0.5)
    cap += 0.012 * math.sin(k / 25.0) * (v > 0)
    lat += v * math.cos(cap) / 111320
    lon += v * math.sin(cap) / (111320 * math.cos(math.radians(lat)))
    gps.append([round(lat, 6), round(lon, 6), float(k)])
    vitesses += [[float(k), v], [k + 0.5, v]]
  return {"route": "TEST", "t0_ns": None, "gps": gps, "vitesses": vitesses, "params": None,
          "source": "TEST", "duree_s": 420.0}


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
        return self._json({**etat.trajet, "trajets": etat.trajets, "choisi": etat.choisi,
                           "mode": "precalcule" if etat.manifeste else "direct", "manifeste": etat.manifeste,
                           "vitesse_rejeu": etat.args.vitesse,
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
      n = int(self.headers.get("Content-Length") or 0)
      corps = json.loads(self.rfile.read(n) or b"{}") if n else {}
      if self.path == "/api/choisir":
        if etat.rejeu in ("demarrage", "en_cours", "pause"):
          return self._json({"ok": False, "erreur": "rejeu en cours"}, 409)
        k = corps.get("id")
        if not isinstance(k, int) or not (0 <= k < len(etat.trajets)):
          return self._json({"ok": False, "erreur": "trajet inconnu"}, 400)
        etat.choisi = k
        etat.rejeu = "arrete"
        return self._json({"ok": True, "choisi": k})
      if self.path == "/api/activer":
        tr = etat.trajet_choisi()
        if tr is None:
          return self._json({"ok": False, "erreur": "aucun trajet choisi"}, 400)
        if etat.args.test:
          etat.rejeu = "arrete"
          time.sleep(0.15)
          etat.rejeu = "demarrage"
        elif proc:
          proc.lancer_rejeu(tr)
        return self._json({"ok": True, "rejeu": etat.rejeu})
      if self.path == "/api/pause":
        if etat.rejeu == "en_cours":
          etat.rejeu = "pause"
        elif etat.rejeu == "pause":
          etat.rejeu = "en_cours"
        if proc:
          proc.touche_rejeu(b" ")
        return self._json({"ok": True, "rejeu": etat.rejeu})
      if self.path == "/api/zone":
        try:
          etat.zone = (int(corps["x"]), int(corps["y"]))
        except (KeyError, TypeError, ValueError):
          return self._json({"ok": False}, 400)
        return self._json({"ok": True})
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
  ap.add_argument("--trajets", type=int, default=5, help="nombre de trajets proposés (arrêt à arrêt)")
  ap.add_argument("--vitesse", type=float, default=None,
                  help="vitesse du rejeu (défaut 0.2 en direct : le modèle traite ~toutes les images ; 1.0 en pré-calculé)")
  ap.add_argument("--precalcule", action="store_true",
                  help="rejoue la copie locale où l'IA a été calculée à l'avance sur ce PC (demo/precalculer.py), à ×1")
  ap.add_argument("--volant-max-deg", type=float, default=C.VOLANT_MAX_DEG, help="angle au volant affiché comme ±100 %%")
  ap.add_argument("--echelle-ui", type=float, default=0.5, help="SCALE de l'interface openpilot")
  ap.add_argument("--port", type=int, default=8765)
  ap.add_argument("--pas-lancer", action="store_true", help="ne pas lancer l'UI et modeld (déjà lancés à la main)")
  ap.add_argument("--pas-navigateur", action="store_true")
  ap.add_argument("--placer-fenetres", action="store_true",
                  help="pendant un trajet, poser la fenêtre openpilot sur le choix de trajet (wmctrl ; lancer_demo.sh)")
  ap.add_argument("--test", action="store_true", help="sans openpilot : données FACTICES pour tester la page")
  args = ap.parse_args()
  if args.vitesse is None:
    args.vitesse = 1.0 if args.precalcule else 0.2

  etat = Etat(args)
  params = C.ParamsVehicule()

  erreur = None
  if args.test:
    rt = route_de_test()
  else:
    print(f"[demo] lecture des journaux de la route {args.route} (téléchargés la 1re fois, puis en cache)…")
    try:
      rt = T.extraire_route(args.route)
    except Exception as e:  # pas de réseau, route introuvable…
      print(f"[demo] ERREUR lecture de la route : {e}")
      rt, erreur = {"gps": [], "vitesses": [], "params": None, "source": None, "t0_ns": None}, str(e)
  trajets = T.decouper_trajets(rt["gps"], rt["vitesses"], n=args.trajets) if rt["gps"] else []
  if rt["gps"] and not trajets:
    print("[demo] aucun trajet d'arrêt à arrêt trouvé : portions fixes (la voiture ne s'arrête pas forcément au bout)")
    trajets = T.trajets_de_secours(rt["gps"], rt.get("duree_s", 0), n=args.trajets)
  if rt.get("params"):
    p = rt["params"]
    params = C.ParamsVehicule(masse=p["masse"], empattement=p["empattement"], centre_avant=p["centre_avant"],
                              rapport_direction=p["rapport_direction"], rapport_arriere=p["rapport_arriere"],
                              rigidite_avant=p["rigidite_avant"], rigidite_arriere=p["rigidite_arriere"],
                              source=f"CarParams de la route ({p.get('voiture')})")
  if args.precalcule:
    fichier = PRECALCUL / "manifeste.json"
    if not fichier.exists():
      sys.exit("Pas de pré-calcul : lancer d'abord python demo/precalculer.py")
    etat.manifeste = json.loads(fichier.read_text())
    a, b = etat.manifeste["fenetre_s"]
    for t in trajets:
      t["num"] = t["id"] + 1   # numéro affiché : le même qu'en mode direct
    trajets = [t for t in trajets if t["debut_s"] - 5 >= a and t["fin_s"] <= b]
    for k, t in enumerate(trajets):
      t["id"] = k
    print(f"[demo] mode pré-calculé : IA calculée le {etat.manifeste['date']} sur {etat.manifeste['images']} images, "
          f"{len(trajets)} trajet(s) disponible(s)")
    if not trajets:
      sys.exit("Aucun trajet de la démo n'est couvert par le pré-calcul.")
  etat.trajets = trajets
  etat.t0_ns = rt.get("t0_ns")
  etat.trajet = {"pret": True, "route": args.route, "source": rt.get("source"), "erreur": erreur,
                 "params_source": params.source}
  for tr in trajets:
    print(f"[demo] trajet {tr['id'] + 1} : {tr['debut_s']:.0f}–{tr['fin_s']:.0f} s de la route, "
          f"{tr['longueur_m']} m, {tr['duree_s']:.0f} s, type : {tr['qualite']}")

  proc = None
  if args.test:
    LecteurTest(etat, params).start()
  else:
    proc = Processus(etat)
    if not args.pas_lancer:
      proc.lancer_ui_et_modele()
    LecteurOpenpilot(etat, params, proc).start()
    threading.Thread(target=proc.suivre_fenetre_ui, daemon=True).start()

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
