"""Extraction du trajet GPS réel et des paramètres du véhicule depuis les journaux (qlogs) de la route.

Utilise le LogReader d'openpilot. Les journaux sont téléchargés depuis les serveurs de comma
(route de démo publique) la première fois, puis gardés en cache.
"""

import bisect
import json
import math
from pathlib import Path

ROUTE_DEMO = "5beb9b58bd12b691/0000010a--a51155e496"
CACHE = Path(__file__).parent / "cache"


def distance_m(lat1, lon1, lat2, lon2) -> float:
  r = 6371000.0
  p1, p2 = math.radians(lat1), math.radians(lat2)
  dp = p2 - p1
  dl = math.radians(lon2 - lon1)
  a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
  return 2 * r * math.asin(math.sqrt(a))


def extraire_route(route: str = ROUTE_DEMO) -> dict:
  """Lit les qlogs de TOUTE la route (une fois, puis cache) : GPS, vitesse et paramètres du véhicule.

  Retourne {'t0_ns', 'gps': [[lat, lon, t_s]], 'vitesses': [[t_s, v_m_s]], 'params', 'source', 'duree_s'}.
  Les temps t_s sont comptés depuis le premier message de la route, comme le temps du rejeu (`replay -s`).
  """
  CACHE.mkdir(exist_ok=True)
  fichier = CACHE / (route.replace("/", "_").replace("|", "_") + "_complet.json")
  if fichier.exists():
    return json.loads(fichier.read_text())

  from openpilot.tools.lib.logreader import LogReader  # importé ici : seulement sur la machine openpilot

  lr = LogReader(f"{route}/q", sort_by_time=True)
  gps_ext, gps_int, vitesses, params = [], [], [], None
  t0 = None
  for msg in lr:
    w = msg.which()
    if t0 is None:
      t0 = msg.logMonoTime
    t = (msg.logMonoTime - t0) / 1e9
    if w in ("gpsLocationExternal", "gpsLocation"):
      g = getattr(msg, w)
      if g.latitude == 0.0 and g.longitude == 0.0:
        continue
      if g.horizontalAccuracy and g.horizontalAccuracy > 50:
        continue
      (gps_ext if w == "gpsLocationExternal" else gps_int).append([round(g.latitude, 6), round(g.longitude, 6), round(t, 2)])
    elif w == "carState":
      if not vitesses or t - vitesses[-1][0] >= 0.5:
        vitesses.append([round(t, 2), round(msg.carState.vEgo, 2)])
    elif w == "carParams" and params is None:
      try:
        params = lire_carparams(msg.carParams)
      except Exception as e:  # schéma inattendu : on garde les valeurs par défaut
        print("carParams illisible, valeurs par défaut :", e)

  gps = gps_ext or gps_int
  if not gps:
    raise RuntimeError("aucun point GPS valide dans les journaux de la route")
  resultat = {
    "route": route,
    "t0_ns": t0,
    "gps": gps,
    "vitesses": vitesses,
    "params": params,
    "source": "gpsLocationExternal" if gps_ext else "gpsLocation",
    "duree_s": round(max(gps[-1][2], vitesses[-1][0] if vitesses else 0), 1),
  }
  fichier.write_text(json.dumps(resultat))
  return resultat


def trouver_arrets(vitesses, v_max: float = 0.5, duree_min: float = 2.0):
  """Moments où la voiture est arrêtée (vitesse < v_max pendant au moins duree_min s) : [(debut_s, fin_s)]."""
  arrets, debut = [], None
  for t, v in vitesses:
    if v < v_max:
      if debut is None:
        debut = t
    elif debut is not None:
      if t - debut >= duree_min:
        arrets.append((debut, t))
      debut = None
  if debut is not None and vitesses and vitesses[-1][0] - debut >= duree_min:
    arrets.append((debut, vitesses[-1][0]))
  return arrets


def _longueur(points) -> float:
  return sum(distance_m(a[0], a[1], b[0], b[1]) for a, b in zip(points, points[1:]))


def _points_entre(gps, debut, fin):
  return [p for p in gps if debut <= p[2] <= fin]


# Niveaux de découpage, du plus strict au plus permissif :
# (vitesse max à l'« arrêt » m/s, durée min de l'arrêt s, durée min du trajet s, durée max s, distance min m, qualité)
NIVEAUX = [
  (0.5, 2.0, 45.0, 150.0, 300.0, "arret"),        # vrai arrêt (feu, stop), trajet de 45 s à 2 min 30
  (0.5, 1.0, 30.0, 240.0, 200.0, "arret"),        # vrai arrêt, trajets plus courts ou plus longs
  (1.5, 1.0, 30.0, 240.0, 200.0, "quasi_arret"),  # presque arrêté (< 5,4 km/h), ex. bouchon
]


def decouper_trajets(gps, vitesses, n: int = 5):
  """Découpe la route en au plus `n` trajets qui partent d'un arrêt et finissent à l'arrêt suivant.

  Un trajet commence quand la voiture repart d'un arrêt et finit quand elle s'arrête de nouveau
  (le premier arrêt qui vient au moins « durée min » plus tard ; les petits arrêts avant comptent dans le trajet).
  On prend d'abord les trajets du niveau le plus strict, puis on complète avec les niveaux plus permissifs
  (sans chevauchement). Si on en trouve plus que `n`, on en garde `n` répartis sur toute la route.
  """
  choisis = []

  def chevauche(d, f):
    return any(d < c["fin_s"] and c["debut_s"] < f for c in choisis)

  for v_max, arret_min, duree_min, duree_max, dist_min, qualite in NIVEAUX:
    arrets = trouver_arrets(vitesses, v_max=v_max, duree_min=arret_min)
    candidats = []
    for i, (_, depart) in enumerate(arrets):
      if candidats and depart < candidats[-1]["fin_s"]:
        continue
      for debut_j, _ in arrets[i + 1:]:
        if debut_j - depart >= duree_min:
          if debut_j - depart <= duree_max and not chevauche(depart, debut_j):
            pts = _points_entre(gps, depart, debut_j)
            if len(pts) >= 2 and _longueur(pts) >= dist_min:
              candidats.append({"debut_s": depart, "fin_s": debut_j, "qualite": qualite})
          break
    manque = n - len(choisis)
    if len(candidats) > manque:
      candidats = [candidats[round(k * (len(candidats) - 1) / (manque - 1))] for k in range(manque)] if manque > 1 \
        else candidats[:1]
    choisis += candidats
    if len(choisis) >= n:
      break

  choisis.sort(key=lambda c: c["debut_s"])
  trajets = []
  for k, c in enumerate(choisis):
    pts = _alleger(_points_entre(gps, c["debut_s"], c["fin_s"]), pas_m=5.0)
    trajets.append({
      "id": k,
      "debut_s": round(c["debut_s"], 1),
      "fin_s": round(c["fin_s"], 1),
      "duree_s": round(c["fin_s"] - c["debut_s"], 1),
      "longueur_m": round(_longueur(pts)),
      "points": pts,
      "arrets": True,
      "qualite": c["qualite"],
    })
  return trajets


def trajets_de_secours(gps, duree_s, n: int = 3, duree: float = 120.0):
  """Si aucun arrêt n'est trouvé : portions fixes de `duree` s (la voiture NE s'arrête PAS forcément au bout)."""
  trajets = []
  for k in range(n):
    debut = k * max(duree, (duree_s - duree) / max(1, n - 1))
    if debut + duree > duree_s:
      break
    pts = _alleger(_points_entre(gps, debut, debut + duree), pas_m=5.0)
    if len(pts) >= 2:
      trajets.append({"id": len(trajets), "debut_s": round(debut, 1), "fin_s": round(debut + duree, 1),
                      "duree_s": duree, "longueur_m": round(_longueur(pts)), "points": pts, "arrets": False,
                      "qualite": "aucun"})
  return trajets


def position_au_temps(points, t: float):
  """Position GPS interpolée au temps t (s) : (lat, lon, idx du dernier point dépassé)."""
  if t <= points[0][2]:
    return points[0][0], points[0][1], 0
  if t >= points[-1][2]:
    return points[-1][0], points[-1][1], len(points) - 1
  i = bisect.bisect_right([p[2] for p in points], t) - 1
  a, b = points[i], points[i + 1]
  f = (t - a[2]) / max(1e-6, b[2] - a[2])
  return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, i


def _champ(obj, nom, defaut=0.0):
  try:
    return float(getattr(obj, nom))
  except Exception:
    return defaut


def lire_carparams(cp) -> dict:
  """Paramètres du modèle bicyclette, compatibles avec les anciens et les nouveaux journaux.

  Dans la version testée d'openpilot, la masse est passée dans `deprecated` et la rigidité des pneus
  est stockée « par kg » (tireStiffnessFrontPerMass, même champ n° 23/24 que l'ancien tireStiffnessFront).
  - ancien journal (masse > 0) : les champs 23/24 contiennent la rigidité totale -> on divise par la masse ;
  - nouveau journal (masse = 0) : la rigidité est déjà par kg.
  Dans les deux cas on utilise une masse de 1, comme VehicleModel d'opendbc (la masse s'annule).
  """
  dep = getattr(cp, "deprecated", None)
  masse = _champ(dep, "mass") if dep is not None else _champ(cp, "mass")
  rf = _champ(cp, "tireStiffnessFrontPerMass", _champ(cp, "tireStiffnessFront"))
  rr = _champ(cp, "tireStiffnessRearPerMass", _champ(cp, "tireStiffnessRear"))
  if masse > 0:
    rf, rr = rf / masse, rr / masse
  if rf <= 0 or rr <= 0 or _champ(cp, "wheelbase") <= 0:
    raise ValueError("paramètres du véhicule incomplets")
  return {
    "voiture": str(cp.carFingerprint),
    "masse": 1.0,
    "empattement": _champ(cp, "wheelbase"),
    "centre_avant": _champ(cp, "centerToFront"),
    "rapport_direction": _champ(cp, "steerRatio", 15.0),
    "rapport_arriere": 0.0,
    "rigidite_avant": rf,
    "rigidite_arriere": rr,
  }


def _alleger(points, pas_m: float):
  """Garde un point tous les `pas_m` mètres (carte plus légère)."""
  if not points:
    return points
  garde = [points[0]]
  for p in points[1:]:
    if distance_m(garde[-1][0], garde[-1][1], p[0], p[1]) >= pas_m:
      garde.append(p)
  if garde[-1] is not points[-1]:
    garde.append(points[-1])
  return garde


class Progression:
  """Trouve la position du véhicule sur le trajet (recherche vers l'avant, pour rester monotone)."""

  def __init__(self, points):
    self.points = points
    self.idx = 0

  def mettre_a_jour(self, lat, lon) -> tuple[int, float]:
    if not self.points:
      return 0, 0.0
    debut = max(0, self.idx - 5)
    fin = min(len(self.points), self.idx + 200)
    meilleur, d_min = self.idx, float("inf")
    for i in range(debut, fin):
      d = distance_m(lat, lon, self.points[i][0], self.points[i][1])
      if d < d_min:
        meilleur, d_min = i, d
    if d_min > 150:  # perdu (ex. rejeu qui recommence) : recherche sur tout le trajet
      for i, p in enumerate(self.points):
        d = distance_m(lat, lon, p[0], p[1])
        if d < d_min:
          meilleur, d_min = i, d
    self.idx = meilleur
    return meilleur, 100.0 * meilleur / max(1, len(self.points) - 1)


if __name__ == "__main__":
  import sys
  r = extraire_route(sys.argv[1] if len(sys.argv) > 1 else ROUTE_DEMO)
  print(f"source GPS : {r['source']}, {len(r['gps'])} points, durée {r['duree_s']} s")
  print("arrêts :", [(round(a), round(b)) for a, b in trouver_arrets(r["vitesses"])])
  for tr in decouper_trajets(r["gps"], r["vitesses"]):
    print(f"trajet {tr['id']} : {tr['debut_s']}–{tr['fin_s']} s, {tr['longueur_m']} m, "
          f"{tr['points'][0][:2]} -> {tr['points'][-1][:2]}")
  print("paramètres :", r["params"])
