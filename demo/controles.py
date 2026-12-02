"""Calcul des commandes affichées dans le tableau de bord, à partir des sorties du modèle openpilot.

Aucune valeur n'est inventée : tout part de deux sorties réelles du modèle (`modelV2.action`) :
  - desiredCurvature   : courbure de trajectoire demandée par le modèle (1/m)
  - desiredAcceleration: accélération demandée par le modèle (m/s²)

Approximations (documentées dans demo/README.md) :
  1. Volant : la courbure est convertie en angle de volant avec le modèle bicyclette d'openpilot
     (opendbc/car/vehicle_model.py, get_steer_from_curvature), sans compensation du dévers (roll = 0).
  2. Accélérateur / frein : ils représentent l'accélération DEMANDÉE, pas la position réelle des pédales.
     100 % accélérateur = ACCEL_MAX (+2,0 m/s²), 100 % frein = ACCEL_MIN (-3,5 m/s²), les limites
     longitudinales d'openpilot (opendbc/car/interfaces.py).
  3. Échelle du volant : ±100 % = ±VOLANT_MAX_DEG au volant (échelle d'affichage, réglable).
"""

import math
from dataclasses import dataclass

ACCEL_MAX = 2.0    # m/s², opendbc/car/interfaces.py
ACCEL_MIN = -3.5   # m/s², opendbc/car/interfaces.py
VOLANT_MAX_DEG = 90.0


@dataclass
class ParamsVehicule:
  """Paramètres du modèle bicyclette (CarParams + vehicleParameters d'openpilot)."""
  masse: float = 1500.0              # kg
  empattement: float = 2.7           # m (wheelbase)
  centre_avant: float = 1.1          # m (centerToFront)
  rapport_direction: float = 15.0    # steerRatio
  rapport_arriere: float = 0.0       # steerRatioRear (chi)
  rigidite_avant: float = 200000.0   # N/rad (tireStiffnessFront)
  rigidite_arriere: float = 250000.0 # N/rad (tireStiffnessRear)
  facteur_rigidite: float = 1.0      # stiffnessFactor (vehicleParameters)
  source: str = "valeurs par défaut (approximatives)"

  def facteur_glissement(self) -> float:
    """calc_slip_factor d'openpilot."""
    l = self.empattement
    a_f = self.centre_avant
    a_r = l - a_f
    c_f = self.rigidite_avant * self.facteur_rigidite
    c_r = self.rigidite_arriere * self.facteur_rigidite
    return self.masse * (c_f * a_f - c_r * a_r) / (l ** 2 * c_f * c_r)

  def facteur_courbure(self, vitesse: float) -> float:
    """curvature_factor d'openpilot : courbure par radian d'angle de roue."""
    sf = self.facteur_glissement()
    return (1.0 - self.rapport_arriere) / (1.0 - sf * vitesse ** 2) / self.empattement


def angle_volant_deg(courbure: float, vitesse: float, p: ParamsVehicule, signe: int = -1) -> float:
  """Angle du volant (degrés, + = gauche comme dans carState) pour une courbure donnée.

  get_steer_from_curvature d'openpilot : angle = courbure * steerRatio / curvature_factor(v).
  Dans la version testée, controlsd compare desiredCurvature à -VM.calc_curvature(angle) :
  le signe de la courbure est donc inversé par rapport à l'angle du volant (signe = -1).
  Le serveur vérifie ce signe en direct contre l'angle réel enregistré (voir SigneAuto).
  """
  angle_rad = courbure * p.rapport_direction / p.facteur_courbure(vitesse)
  return signe * math.degrees(angle_rad)


def pourcentage_direction(angle_deg: float, max_deg: float = VOLANT_MAX_DEG) -> float:
  """-100 % = gauche max, +100 % = droite max. Dans carState, un angle positif = gauche."""
  return _borner(-angle_deg / max_deg * 100.0, -100.0, 100.0)


def accel_vers_pedales(accel: float) -> tuple[float, float]:
  """Accélération demandée (m/s²) -> (accélérateur %, frein %)."""
  if accel >= 0:
    return _borner(accel / ACCEL_MAX * 100.0, 0.0, 100.0), 0.0
  return 0.0, _borner(accel / ACCEL_MIN * 100.0, 0.0, 100.0)


def _borner(x: float, bas: float, haut: float) -> float:
  return max(bas, min(haut, x))


class SigneAuto:
  """Vérifie le signe volant/courbure en comparant l'angle calculé à l'angle réel enregistré.

  On accumule des paires (angle calculé avec signe=-1, angle réel) quand l'angle réel dépasse 3°.
  Si, après 40 paires, la corrélation est clairement négative, on inverse le signe.
  """

  def __init__(self, seuil_deg: float = 3.0, min_paires: int = 40):
    self.seuil = seuil_deg
    self.min_paires = min_paires
    self.somme_xy = 0.0
    self.somme_xx = 0.0
    self.somme_yy = 0.0
    self.n = 0
    self.signe = -1
    self.decide = False

  def ajouter(self, calcule_deg: float, reel_deg: float):
    if self.decide or abs(reel_deg) < self.seuil:
      return
    self.somme_xy += calcule_deg * reel_deg
    self.somme_xx += calcule_deg ** 2
    self.somme_yy += reel_deg ** 2
    self.n += 1
    if self.n >= self.min_paires and self.somme_xx > 0 and self.somme_yy > 0:
      corr = self.somme_xy / math.sqrt(self.somme_xx * self.somme_yy)
      if corr < -0.3:
        self.signe = -self.signe
      self.decide = True
      self.correlation = corr
