"""Extraction du trajet GPS réel et des paramètres du véhicule depuis les journaux (qlogs) de la route.

Utilise le LogReader d'openpilot. Les journaux sont téléchargés depuis les serveurs de comma
(route de démo publique) la première fois, puis gardés en cache.
"""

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


def extraire(route: str = ROUTE_DEMO, segments: str = "0:2") -> dict:
  """Retourne {'points': [[lat, lon, t_s], ...], 'params': {...}, 'source': ...}. Mis en cache.

  `segments` suit la notation Python « début:fin » (fin exclue) : "0:2" = segments 0 et 1 (2 minutes).
  """
  CACHE.mkdir(exist_ok=True)
  nom = f"{route}_{segments}".replace("/", "_").replace("|", "_").replace(":", "-")
  fichier = CACHE / (nom + ".json")
  if fichier.exists():
    return json.loads(fichier.read_text())

  from openpilot.tools.lib.logreader import LogReader  # importé ici : seulement sur la machine openpilot

  lr = LogReader(f"{route}/{segments}/q", sort_by_time=True)
  points_ext, points_int, params = [], [], None
  t0 = None
  for msg in lr:
    w = msg.which()
    if t0 is None:
      t0 = msg.logMonoTime
    if w in ("gpsLocationExternal", "gpsLocation"):
      g = getattr(msg, w)
      if g.latitude == 0.0 and g.longitude == 0.0:
        continue
      if g.horizontalAccuracy and g.horizontalAccuracy > 50:
        continue
      pt = [round(g.latitude, 6), round(g.longitude, 6), round((msg.logMonoTime - t0) / 1e9, 1)]
      (points_ext if w == "gpsLocationExternal" else points_int).append(pt)
    elif w == "carParams" and params is None:
      try:
        params = lire_carparams(msg.carParams)
      except Exception as e:  # schéma inattendu : on garde les valeurs par défaut
        print("carParams illisible, valeurs par défaut :", e)

  points = points_ext or points_int
  if not points:
    raise RuntimeError("aucun point GPS valide dans les journaux de cette portion de route")
  points = _alleger(points, pas_m=5.0)
  resultat = {
    "route": route,
    "segments": segments,
    "points": points,
    "params": params,
    "source": "gpsLocationExternal" if points_ext else ("gpsLocation" if points_int else None),
    "longueur_m": round(sum(distance_m(a[0], a[1], b[0], b[1]) for a, b in zip(points, points[1:]))),
  }
  fichier.write_text(json.dumps(resultat))
  return resultat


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
  r = extraire(sys.argv[1] if len(sys.argv) > 1 else ROUTE_DEMO, sys.argv[2] if len(sys.argv) > 2 else "0:2")
  print(f"source GPS : {r['source']}, {len(r['points'])} points, {r['longueur_m']} m")
  if r["points"]:
    print("départ :", r["points"][0][:2], " arrivée :", r["points"][-1][:2])
  print("paramètres :", r["params"])
