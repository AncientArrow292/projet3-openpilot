"use strict";
// Démo openpilot : navigation GPS + tableau de bord, alimentés par le serveur (demo/serveur_demo.py).

const $ = (id) => document.getElementById(id);
const SEUIL_LIEU_M = 500;  // un lieu saisi doit être à moins de 500 m du départ / de l'arrivée réels

let trajet = null;        // {points: [[lat, lon, t], ...], ...}
let cumul = [];           // distance cumulée (m) à chaque point
let noms = {depart: null, arrivee: null};
let itineraireOk = false;
let carte = null, coucheTrajet = null, coucheParcouru = null, marqueurAuto = null, secours = null;

// ------------------------------------------------------------------ utilitaires
function distM(a, b) {
  const R = 6371000, r = Math.PI / 180;
  const dp = (b[0] - a[0]) * r, dl = (b[1] - a[1]) * r;
  const h = Math.sin(dp / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}
const km = (m) => (m >= 1000 ? (m / 1000).toFixed(2).replace(".", ",") + " km" : Math.round(m) + " m");
const pct = (x) => (x == null ? "—" : Math.round(x) + " %");
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

async function nomDuLieu(p) {
  try {
    const u = `https://nominatim.openstreetmap.org/reverse?format=json&zoom=17&accept-language=fr&lat=${p[0]}&lon=${p[1]}`;
    const r = await fetch(u, {signal: AbortSignal.timeout(5000)});
    const j = await r.json();
    const a = j.address || {};
    const rue = a.road || a.pedestrian || a.highway || "";
    const ville = a.city || a.town || a.village || a.suburb || "";
    if (rue || ville) return [rue, ville].filter(Boolean).join(", ");
  } catch (e) { /* hors ligne : on garde les coordonnées */ }
  return null;
}

async function geocoder(texte) {
  const m = texte.match(/(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)/);
  if (m) return [parseFloat(m[1]), parseFloat(m[2])];
  try {
    const u = `https://nominatim.openstreetmap.org/search?format=json&limit=1&accept-language=fr&q=${encodeURIComponent(texte)}`;
    const r = await fetch(u, {signal: AbortSignal.timeout(6000)});
    const j = await r.json();
    if (j.length) return [parseFloat(j[0].lat), parseFloat(j[0].lon)];
  } catch (e) { /* hors ligne */ }
  return null;
}

// ------------------------------------------------------------------ carte
function initCarte() {
  const pts = trajet.points.map((p) => [p[0], p[1]]);
  if (window.L) {
    carte = L.map("carte", {zoomControl: true, attributionControl: true});
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "© OpenStreetMap",
    }).addTo(carte);
    carte.fitBounds(L.latLngBounds(pts), {padding: [30, 30]});
  } else {
    secours = creerCarteSecours(pts);  // pas d'Internet : tracé simple sans fond de carte
  }
}

function afficherItineraire() {
  const pts = trajet.points.map((p) => [p[0], p[1]]);
  if (carte) {
    if (coucheTrajet) carte.removeLayer(coucheTrajet);
    coucheTrajet = L.polyline(pts, {color: "#1f6feb", weight: 6, opacity: .9}).addTo(carte);
    coucheParcouru = L.polyline([], {color: "#2ea043", weight: 7}).addTo(carte);
    L.circleMarker(pts[0], {radius: 8, color: "#fff", fillColor: "#2ea043", fillOpacity: 1}).addTo(carte).bindTooltip("Départ");
    L.circleMarker(pts[pts.length - 1], {radius: 8, color: "#fff", fillColor: "#ff3b30", fillOpacity: 1}).addTo(carte).bindTooltip("Destination");
    marqueurAuto = L.marker(pts[0], {icon: L.divIcon({className: "", html: '<div class="icone-auto"></div>', iconSize: [18, 18]})}).addTo(carte);
    carte.fitBounds(coucheTrajet.getBounds(), {padding: [30, 30]});
  } else if (secours) {
    secours.afficher();
  }
}

function deplacerAuto(lat, lon, idx) {
  if (carte && marqueurAuto) {
    marqueurAuto.setLatLng([lat, lon]);
    coucheParcouru.setLatLngs(trajet.points.slice(0, idx + 1).map((p) => [p[0], p[1]]).concat([[lat, lon]]));
  } else if (secours) {
    secours.auto(lat, lon, idx);
  }
}

function creerCarteSecours(pts) {
  const zone = $("carte");
  const lats = pts.map((p) => p[0]), lons = pts.map((p) => p[1]);
  const [la0, la1, lo0, lo1] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const W = 1000, H = 700, m = 40;
  const k = Math.min((W - 2 * m) / ((lo1 - lo0) * Math.cos(la0 * Math.PI / 180) || 1e-9), (H - 2 * m) / ((la1 - la0) || 1e-9));
  const xy = (la, lo) => [m + (lo - lo0) * Math.cos(la0 * Math.PI / 180) * k, H - m - (la - la0) * k];
  zone.innerHTML = `<svg class="secours" viewBox="0 0 ${W} ${H}"><text x="16" y="28" fill="#8b949e" font-size="20">Carte hors ligne (pas de fond de carte)</text></svg>`;
  const svg = zone.querySelector("svg");
  const ns = "http://www.w3.org/2000/svg";
  const ligne = (cls, couleur, ep) => { const l = document.createElementNS(ns, "polyline"); l.setAttribute("fill", "none"); l.setAttribute("stroke", couleur); l.setAttribute("stroke-width", ep); l.setAttribute("stroke-linecap", "round"); svg.appendChild(l); return l; };
  let tout, fait, auto;
  return {
    afficher() {
      tout = ligne("", "#1f6feb", 8); fait = ligne("", "#2ea043", 9);
      tout.setAttribute("points", pts.map((p) => xy(...p).join(",")).join(" "));
      for (const [p, c] of [[pts[0], "#2ea043"], [pts[pts.length - 1], "#ff3b30"]]) {
        const c0 = document.createElementNS(ns, "circle"); const [x, y] = xy(...p);
        c0.setAttribute("cx", x); c0.setAttribute("cy", y); c0.setAttribute("r", 12); c0.setAttribute("fill", c); c0.setAttribute("stroke", "#fff"); c0.setAttribute("stroke-width", 3); svg.appendChild(c0);
      }
      auto = document.createElementNS(ns, "circle"); auto.setAttribute("r", 11); auto.setAttribute("fill", "#1f6feb"); auto.setAttribute("stroke", "#fff"); auto.setAttribute("stroke-width", 4); svg.appendChild(auto);
      const [x, y] = xy(...pts[0]); auto.setAttribute("cx", x); auto.setAttribute("cy", y);
    },
    auto(la, lo, idx) {
      if (!auto) return;
      const [x, y] = xy(la, lo); auto.setAttribute("cx", x); auto.setAttribute("cy", y);
      fait.setAttribute("points", pts.slice(0, idx + 1).map((p) => xy(...p).join(",")).join(" ") + ` ${x},${y}`);
    },
  };
}

// ------------------------------------------------------------------ planification
async function chargerTrajet() {
  while (true) {
    try {
      const r = await fetch("/api/trajet");
      const j = await r.json();
      if (j.pret) { trajet = j; break; }
    } catch (e) { /* serveur pas encore prêt */ }
    await new Promise((res) => setTimeout(res, 1000));
  }
  $("badge-vitesse").textContent = "×" + String(trajet.vitesse_rejeu).replace(".", ",");
  $("badge-test").hidden = !trajet.test;
  if (!trajet.points || trajet.points.length < 2) {
    $("msg-planif").textContent = "Trajet GPS indisponible : " + (trajet.erreur || "aucun point GPS dans les journaux.");
    $("depart").placeholder = $("destination").placeholder = "Trajet indisponible";
    return;
  }
  cumul = [0];
  for (let i = 1; i < trajet.points.length; i++) cumul.push(cumul[i - 1] + distM(trajet.points[i - 1], trajet.points[i]));
  const deb = trajet.points[0], fin = trajet.points[trajet.points.length - 1];
  const coord = (p) => `${p[0].toFixed(5)}, ${p[1].toFixed(5)}`;
  noms.depart = (await nomDuLieu(deb)) || `Départ de la vidéo (${coord(deb)})`;
  noms.arrivee = (await nomDuLieu(fin)) || `Arrivée de la vidéo (${coord(fin)})`;
  $("lieux").innerHTML = [noms.depart, noms.arrivee].map((n) => `<option value="${n.replace(/"/g, "&quot;")}">`).join("");
  $("depart").placeholder = "Ex. : " + noms.depart;
  $("destination").placeholder = "Ex. : " + noms.arrivee;
  $("btn-itineraire").disabled = false;
  $("btn-suggerer").disabled = false;
  $("trajet-dist").textContent = km(trajet.longueur_m || cumul[cumul.length - 1]);
  $("trajet-source").textContent = trajet.test ? "TEST (factice)" : `réelle (${trajet.source})`;
  initCarte();
}

async function verifierLieu(texte, cible, nomCible) {
  if (!texte.trim()) return "vide";
  if (texte === nomCible) return "ok";
  const p = await geocoder(texte);
  if (!p) return "introuvable";
  const d = distM(p, cible);
  return d <= SEUIL_LIEU_M ? "ok" : d;
}

async function calculerItineraire() {
  const msg = $("msg-planif");
  msg.className = "msg"; msg.textContent = "Recherche…";
  const deb = trajet.points[0], fin = trajet.points[trajet.points.length - 1];
  const [r1, r2] = await Promise.all([
    verifierLieu($("depart").value, deb, noms.depart),
    verifierLieu($("destination").value, fin, noms.arrivee),
  ]);
  const explique = (r, quoi) => r === "vide" ? `Entrez un ${quoi}.` : r === "introuvable" ? `${quoi[0].toUpperCase() + quoi.slice(1)} introuvable.`
    : `Ce ${quoi} est à ${km(r)} du trajet enregistré : la vidéo ne couvre que « ${noms.depart} » → « ${noms.arrivee} ».`;
  if (r1 !== "ok") { msg.textContent = explique(r1, "départ"); return; }
  if (r2 !== "ok") { msg.textContent = explique(r2, "destination"); return; }
  itineraireOk = true;
  msg.className = "msg ok";
  msg.textContent = "Itinéraire prêt. Activez openpilot pour démarrer.";
  $("infos-trajet").hidden = false;
  afficherItineraire();
  majBoutons("arrete");
}

// ------------------------------------------------------------------ commandes
async function post(chemin) {
  try { await fetch(chemin, {method: "POST"}); } catch (e) { /* ignoré */ }
}

function majBoutons(etat) {
  const roule = ["demarrage", "en_cours", "pause"].includes(etat);
  const b = $("btn-activer");
  b.disabled = !itineraireOk || roule;
  b.classList.toggle("actif", roule);
  b.textContent = etat === "demarrage" ? "Démarrage du rejeu…" : roule ? "openpilot actif" : etat === "termine" ? "Recommencer" : "Activer openpilot";
  $("btn-pause").disabled = !(etat === "en_cours" || etat === "pause");
  $("btn-pause").textContent = etat === "pause" ? "Reprendre" : "Pause";
  $("btn-arreter").disabled = !roule;
  for (const id of ["depart", "destination", "btn-itineraire", "btn-suggerer"]) $(id).disabled = roule;
  const textes = {arrete: "Arrêté", demarrage: "Chargement de la vidéo…", en_cours: "Rejeu en cours", pause: "En pause", termine: "Arrivé à destination"};
  $("etat-rejeu").textContent = textes[etat] || etat;
  const banniere = document.querySelector(".arrivee");
  if (etat === "termine" && !banniere) {
    const d = document.createElement("div"); d.className = "arrivee"; d.textContent = "Arrivé à destination : " + (noms.arrivee || "");
    $("carte").appendChild(d);
  } else if (etat !== "termine" && banniere) banniere.remove();
}

// ------------------------------------------------------------------ tableau de bord
function majTableau(m) {
  const ia = m.ia || {}, reel = m.reel || {};
  $("vitesse").textContent = m.vitesse_kmh != null ? Math.round(m.vitesse_kmh) : "0";
  $("modele-hz").textContent = m.modele && m.modele.actif ? m.modele.hz : "—";
  $("modele-age").textContent = ia.age_s != null ? ia.age_s : "—";

  // Direction : ±100 % sur ±190 px autour du centre
  const dir = ia.direction_pct ?? 0;
  $("dir-pct").textContent = (dir > 0 ? "+" : "") + Math.round(dir) + " %";
  $("dir-ia").style.transform = `translateX(${dir * 1.9}px)`;
  $("dir-reel").style.visibility = reel.direction_pct == null ? "hidden" : "visible";
  $("dir-reel").style.transform = `translateX(${(reel.direction_pct ?? 0) * 1.9}px)`;
  const angle = ia.angle_deg ?? 0;
  $("volant").style.transform = `rotate(${clamp(-angle, -540, 540)}deg)`;  // + = gauche = sens antihoraire
  $("dir-angle").textContent = `${Math.round(Math.abs(angle))}° ${angle > 0.5 ? "G" : angle < -0.5 ? "D" : ""}`;
  $("dir-angle-reel").textContent = reel.angle_deg == null ? "—" : `${Math.round(Math.abs(reel.angle_deg))}° ${reel.angle_deg > 0.5 ? "G" : reel.angle_deg < -0.5 ? "D" : ""}`;

  // Pédales : 0 % en bas (y=210), 100 % en haut (y=10)
  const gaz = ia.accelerateur_pct ?? 0, frein = ia.frein_pct ?? 0;
  $("gaz-pct").textContent = pct(gaz);
  $("frein-pct").textContent = pct(frein);
  $("gaz-ia").style.transform = `translateY(${-gaz * 2}px)`;
  $("frein-ia").style.transform = `translateY(${-frein * 2}px)`;
  $("pedale-gaz").style.transform = `translateY(${gaz * 0.12}px) scaleY(${1 - gaz * 0.0015})`;
  $("pedale-frein").style.transform = `translateY(${frein * 0.12}px) scaleY(${1 - frein * 0.0015})`;
  // Référence réelle : accélération mesurée de la voiture, même échelle que l'IA
  const a = reel.accel;
  const show = a != null;
  for (const id of ["gaz-reel", "frein-reel"]) $(id).style.visibility = show ? "visible" : "hidden";
  if (show) {
    $("gaz-reel").style.transform = `translateY(${-clamp(a / 2.0, 0, 1) * 200}px)`;
    $("frein-reel").style.transform = `translateY(${-clamp(a / -3.5, 0, 1) * 200}px)`;
  }
  $("detail-ia").textContent = ia.courbure == null ? "courbure — · accél. demandée —"
    : `courbure ${ia.courbure} 1/m · accél. demandée ${ia.accel} m/s²${ia.arret ? " · ARRÊT demandé" : ""}`;
  const sig = m.signe && m.signe.decide ? ` · signe vérifié (corr. ${m.signe.correlation})` : "";
  $("detail-params").textContent = m.params ? `rapport de direction ${m.params.rapport_direction} · ${m.params.source}${sig}` : "—";

  // GPS et progression
  if (m.gps && trajet && trajet.points && trajet.points.length > 1 && itineraireOk) {
    deplacerAuto(m.gps.lat, m.gps.lon, m.gps.idx);
    $("prog-rempli").style.width = m.gps.pct + "%";
    $("prog-pct").textContent = Math.round(m.gps.pct) + " %";
    $("prog-reste").textContent = "reste " + km(cumul[cumul.length - 1] - cumul[m.gps.idx]);
  }
}

function connecter() {
  const es = new EventSource("/api/flux");
  es.onopen = () => { $("badge-connexion").textContent = "Connecté à openpilot"; $("badge-connexion").className = "badge ok"; };
  es.onerror = () => { $("badge-connexion").textContent = "Déconnecté"; $("badge-connexion").className = "badge gris"; };
  let dernierEtat = null;
  es.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.rejeu !== dernierEtat) { dernierEtat = m.rejeu; majBoutons(m.rejeu); }
    majTableau(m);
  };
}

// ------------------------------------------------------------------ démarrage
$("btn-suggerer").onclick = () => { $("depart").value = noms.depart; $("destination").value = noms.arrivee; calculerItineraire(); };
$("btn-itineraire").onclick = calculerItineraire;
for (const id of ["depart", "destination"]) $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") calculerItineraire(); });
$("btn-activer").onclick = () => { majBoutons("demarrage"); post("/api/activer"); };
$("btn-pause").onclick = () => post("/api/pause");
$("btn-arreter").onclick = () => post("/api/arreter");

chargerTrajet();
connecter();
