"""Tests des calculs du tableau de bord : python3 -m unittest demo/test_controles.py"""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import controles as C  # noqa: E402
import trajet as T     # noqa: E402


class TestControles(unittest.TestCase):
  def test_ligne_droite(self):
    p = C.ParamsVehicule()
    self.assertEqual(C.angle_volant_deg(0.0, 20.0, p), 0.0)
    self.assertEqual(C.pourcentage_direction(0.0), 0.0)

  def test_formule_openpilot(self):
    # À basse vitesse, sans glissement ni direction arrière : angle = courbure * steerRatio * empattement
    p = C.ParamsVehicule(rapport_direction=15.0, empattement=2.7)
    angle = C.angle_volant_deg(0.01, 0.0, p, signe=1)
    self.assertAlmostEqual(angle, math.degrees(0.01 * 15.0 * 2.7), places=6)

  def test_signe(self):
    p = C.ParamsVehicule()
    # signe = -1 (version testée) : courbure positive -> angle négatif -> droite (+ %)
    a = C.angle_volant_deg(0.005, 10.0, p, signe=-1)
    self.assertLess(a, 0)
    self.assertGreater(C.pourcentage_direction(a), 0)

  def test_bornes_direction(self):
    self.assertEqual(C.pourcentage_direction(500.0), -100.0)
    self.assertEqual(C.pourcentage_direction(-500.0), 100.0)
    self.assertAlmostEqual(C.pourcentage_direction(-45.0, 90.0), 50.0)

  def test_pedales(self):
    self.assertEqual(C.accel_vers_pedales(0.0), (0.0, 0.0))
    self.assertEqual(C.accel_vers_pedales(1.0), (50.0, 0.0))
    self.assertEqual(C.accel_vers_pedales(5.0), (100.0, 0.0))
    self.assertEqual(C.accel_vers_pedales(-1.75), (0.0, 50.0))
    self.assertEqual(C.accel_vers_pedales(-10.0), (0.0, 100.0))

  def test_signe_auto_garde(self):
    s = C.SigneAuto(min_paires=10)
    for k in range(20):
      s.ajouter(10.0 + k, 9.0 + k)  # même signe : on garde
    self.assertTrue(s.decide)
    self.assertEqual(s.signe, -1)

  def test_signe_auto_inverse(self):
    s = C.SigneAuto(min_paires=10)
    for k in range(20):
      s.ajouter(10.0 + k, -9.0 - k)  # signe opposé : on inverse
    self.assertTrue(s.decide)
    self.assertEqual(s.signe, 1)


class TestTrajet(unittest.TestCase):
  def test_distance(self):
    # 1 degré de latitude ≈ 111,2 km
    self.assertAlmostEqual(T.distance_m(45, -71, 46, -71) / 1000, 111.2, delta=0.2)

  def test_progression_monotone(self):
    pts = [[45 + i * 1e-4, -71.0, i] for i in range(100)]
    pr = T.Progression(pts)
    idx, _ = pr.mettre_a_jour(45 + 10e-4, -71.0)
    self.assertEqual(idx, 10)
    idx, pct = pr.mettre_a_jour(45 + 99e-4, -71.0)
    self.assertEqual(idx, 99)
    self.assertAlmostEqual(pct, 100.0)

  def test_alleger(self):
    pts = [[45 + i * 1e-6, -71.0, i] for i in range(1000)]  # ~0,11 m entre les points
    self.assertLess(len(T._alleger(pts, 5.0)), 30)


  def test_carparams_ancien_et_nouveau(self):
    from types import SimpleNamespace as NS
    base = dict(carFingerprint="X", wheelbase=2.7, centerToFront=1.2, steerRatio=15.0)
    ancien = NS(**base, deprecated=NS(mass=1500.0), tireStiffnessFrontPerMass=300000.0, tireStiffnessRearPerMass=450000.0)
    nouveau = NS(**base, deprecated=NS(mass=0.0), tireStiffnessFrontPerMass=200.0, tireStiffnessRearPerMass=300.0)
    pa, pn = T.lire_carparams(ancien), T.lire_carparams(nouveau)
    self.assertAlmostEqual(pa["rigidite_avant"], 200.0)
    self.assertAlmostEqual(pn["rigidite_avant"], 200.0)
    # même véhicule physique -> même facteur de glissement qu'avec la masse et la rigidité totales
    v1 = C.ParamsVehicule(masse=1500.0, empattement=2.7, centre_avant=1.2, rigidite_avant=300000.0, rigidite_arriere=450000.0)
    v2 = C.ParamsVehicule(**{k: pa[k] for k in ("masse", "empattement", "centre_avant", "rigidite_avant", "rigidite_arriere")})
    self.assertAlmostEqual(v1.facteur_glissement(), v2.facteur_glissement())


  def test_arrets_et_trajets(self):
    # 0-10 s arrêt, 10-80 s roule, 80-90 s arrêt, 90-160 s roule, 160-170 s arrêt
    vit, gps = [], []
    for k in range(0, 171):
      arret = k < 10 or 80 <= k < 90 or k >= 160
      vit.append([float(k), 0.0 if arret else 10.0])
    x = 0.0
    for k in range(0, 171):
      x += vit[k][1]
      gps.append([45 + x / 111320, -71.0, float(k)])
    self.assertEqual(T.trouver_arrets(vit), [(0.0, 10.0), (80.0, 90.0), (160.0, 170.0)])
    trs = T.decouper_trajets(gps, vit, n=3)
    self.assertEqual([(t["debut_s"], t["fin_s"]) for t in trs], [(10.0, 80.0), (10.0, 160.0), (90.0, 160.0)])
    self.assertTrue(all(t["arrets"] for t in trs))

  def test_route_demo_reelle(self):
    # arrêts mesurés sur la route de démo : (1, 4), (689, 727), (772, 779), (820, 842), fin à 924 s
    vit, gps = [], []
    for k in range(0, 925):
      arret = 1 <= k < 4 or 689 <= k < 727 or 772 <= k < 779 or 820 <= k < 842
      vit.append([float(k), 0.0 if arret else 15.0])
      gps.append([32.8 + k * 1e-4, -117.2, float(k)])
    trs = T.decouper_trajets(gps, vit, n=5)
    paires = {(t["debut_s"], t["fin_s"]) for t in trs}
    self.assertTrue({(727.0, 772.0), (779.0, 820.0), (727.0, 820.0)} <= paires)
    courts = {(727.0, 772.0), (779.0, 820.0), (727.0, 820.0)}
    self.assertTrue(all(t["qualite"] == "arret" for t in trs if (t["debut_s"], t["fin_s"]) in courts))

  def test_position_au_temps(self):
    pts = [[45.0, -71.0, 0.0], [45.001, -71.0, 10.0]]
    lat, lon, i = T.position_au_temps(pts, 5.0)
    self.assertAlmostEqual(lat, 45.0005)
    self.assertEqual(i, 0)
    self.assertEqual(T.position_au_temps(pts, 99.0)[2], 1)


if __name__ == "__main__":
  unittest.main()
