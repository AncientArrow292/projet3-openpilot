"use strict";
// Démo openpilot : navigation GPS + tableau de bord, alimentés par le serveur (demo/serveur_demo.py).

const $ = (id) => document.getElementById(id);
const SEUIL_LIEU_M = 500;  // un lieu saisi doit être à moins de 500 m du départ / de l'arrivée réels

let info = null;          // réponse de /api/trajet : {trajets: [...], ...}
let trajets = [];         // trajets d'arrêt à arrêt : {id, debut_s, fin_s, points: [[lat, lon, t]], ...}
let noms = [];            // noms[k] = {depart, arrivee}
let choisi = null;        // trajet choisi (objet)
let cumul = [];           // distance cumulée (m) à chaque point du trajet choisi
let itineraireOk = false;
let carte = null, couches = [], coucheParcouru = null, marqueurAuto = null, secours = null;
const COULEURS = ["#1f6feb", "#a371f7", "#f0883e", "#3fb950", "#db61a2"];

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
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const attendre = (ms) => new Promise((r) => setTimeout(r, ms));
const debutDe = (tr) => tr.points[0];
const num = (tr) => tr.num ?? tr.id + 1;   // numéro affiché (le même en mode direct et pré-calculé)
const finDe = (tr) => tr.points[tr.points.length - 1];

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
  const tous = trajets.flatMap((t) => t.points.map((p) => [p[0], p[1]]));
  if (window.L) {
    carte = L.map("carte", {zoomControl: true, attributionControl: true});
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "© OpenStreetMap",
    }).addTo(carte);
    carte.fitBounds(L.latLngBounds(tous), {padding: [30, 30]});
  } else {
    secours = creerCarteSecours(tous);  // pas d'Internet : tracé simple sans fond de carte
  }
  dessinerTrajets();
}

function dessinerTrajets() {
  if (carte) {
    couches.forEach((c) => carte.removeLayer(c));
    couches = [];
    marqueurAuto = null; coucheParcouru = null;
    for (const tr of trajets) {
      const sel = choisi && tr.id === choisi.id;
      if (choisi && !sel && itineraireOk) continue;  // itinéraire validé : seulement le trajet choisi
      const pts = tr.points.map((p) => [p[0], p[1]]);
      const coul = COULEURS[tr.id % COULEURS.length];
      couches.push(L.polyline(pts, {color: coul, weight: sel ? 7 : 4, opacity: sel || !choisi ? .9 : .35}).addTo(carte)
        .bindTooltip(`Trajet ${num(tr)}`).on("click", () => remplirAvec(tr)));
      couches.push(L.circleMarker(pts[0], {radius: sel ? 8 : 6, color: "#fff", fillColor: "#2ea043", fillOpacity: 1}).addTo(carte)
        .bindTooltip(`Départ ${num(tr)}`));
      couches.push(L.circleMarker(pts[pts.length - 1], {radius: sel ? 8 : 6, color: "#fff", fillColor: "#ff3b30", fillOpacity: 1}).addTo(carte)
        .bindTooltip(`Destination ${num(tr)}`));
    }
    if (choisi && itineraireOk) {
      coucheParcouru = L.polyline([], {color: "#2ea043", weight: 8}).addTo(carte);
      marqueurAuto = L.marker(debutDe(choisi).slice(0, 2), {icon: L.divIcon({className: "", html: '<div class="icone-auto"></div>', iconSize: [18, 18]})}).addTo(carte);
      couches.push(coucheParcouru, marqueurAuto);
      carte.fitBounds(L.latLngBounds(choisi.points.map((p) => [p[0], p[1]])), {padding: [30, 30]});
    }
  } else if (secours) {
    secours.dessiner(choisi && itineraireOk ? [choisi] : trajets, choisi);
  }
}

function deplacerAuto(lat, lon, idx) {
  if (carte && marqueurAuto) {
    marqueurAuto.setLatLng([lat, lon]);
    coucheParcouru.setLatLngs(choisi.points.slice(0, idx + 1).map((p) => [p[0], p[1]]).concat([[lat, lon]]));
  } else if (secours) {
    secours.auto(lat, lon, idx);
  }
}

function creerCarteSecours(tous) {
  const zone = $("carte");
  const lats = tous.map((p) => p[0]), lons = tous.map((p) => p[1]);
  const [la0, la1, lo0, lo1] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const W = 1000, H = 700, m = 40, cosl = Math.cos(la0 * Math.PI / 180);
  const k = Math.min((W - 2 * m) / (((lo1 - lo0) * cosl) || 1e-9), (H - 2 * m) / ((la1 - la0) || 1e-9));
  const xy = (la, lo) => [m + (lo - lo0) * cosl * k, H - m - (la - la0) * k];
  const ns = "http://www.w3.org/2000/svg";
  let svg, fait, auto, pts;
  const el = (nom, attrs) => { const e = document.createElementNS(ns, nom); for (const [a, v] of Object.entries(attrs)) e.setAttribute(a, v); svg.appendChild(e); return e; };
  return {
    dessiner(liste, sel) {
      zone.innerHTML = `<svg class="secours" viewBox="0 0 ${W} ${H}"><text x="16" y="28" fill="#8b949e" font-size="20">Carte hors ligne (pas de fond de carte)</text></svg>`;
      svg = zone.querySelector("svg"); auto = null;
      for (const tr of liste) {
        const p = tr.points.map((q) => xy(q[0], q[1]).join(",")).join(" ");
        el("polyline", {points: p, fill: "none", stroke: COULEURS[tr.id % COULEURS.length], "stroke-width": sel && sel.id === tr.id ? 9 : 5, "stroke-linecap": "round", opacity: !sel || sel.id === tr.id ? 1 : .4});
        for (const [q, c] of [[debutDe(tr), "#2ea043"], [finDe(tr), "#ff3b30"]]) {
          const [x, y] = xy(q[0], q[1]);
          el("circle", {cx: x, cy: y, r: 11, fill: c, stroke: "#fff", "stroke-width": 3});
        }
      }
      if (liste.length === 1) {
        pts = liste[0].points;
        fait = el("polyline", {fill: "none", stroke: "#2ea043", "stroke-width": 10, "stroke-linecap": "round"});
        const [x, y] = xy(pts[0][0], pts[0][1]);
        auto = el("circle", {cx: x, cy: y, r: 11, fill: "#1f6feb", stroke: "#fff", "stroke-width": 4});
      }
    },
    auto(la, lo, idx) {
      if (!auto) return;
      const [x, y] = xy(la, lo); auto.setAttribute("cx", x); auto.setAttribute("cy", y);
      fait.setAttribute("points", pts.slice(0, idx + 1).map((p) => xy(p[0], p[1]).join(",")).join(" ") + ` ${x},${y}`);
    },
  };
}

// ------------------------------------------------------------------ planification
async function chargerTrajet() {
  while (true) {
    try {
      const r = await fetch("/api/trajet");
      const j = await r.json();
      if (j.pret) { info = j; break; }
    } catch (e) { /* serveur pas encore prêt */ }
    await attendre(1000);
  }
  $("badge-vitesse").textContent = "×" + String(info.vitesse_rejeu).replace(".", ",");
  $("badge-test").hidden = !info.test;
  if (info.mode === "precalcule") {
    $("badge-ia").textContent = "IA : calculée À L'AVANCE sur ce PC, image par image";
    $("badge-ia").className = "badge alerte-douce";
  }
  trajets = info.trajets || [];
  if (!trajets.length) {
    $("msg-planif").textContent = "Trajet GPS indisponible : " + (info.erreur || "aucun point GPS dans les journaux.");
    $("liste-trajets").innerHTML = "";
    $("depart").placeholder = $("destination").placeholder = "Trajet indisponible";
    return;
  }
  const coord = (p) => `${p[0].toFixed(5)}, ${p[1].toFixed(5)}`;
  noms = trajets.map((tr) => ({depart: `Départ ${num(tr)} (${coord(debutDe(tr))})`, arrivee: `Arrivée ${num(tr)} (${coord(finDe(tr))})`}));
  afficherListe();
  initCarte();
  majBoutons(etatRejeu);
  if (info.choisi != null) remplirAvec(trajets[info.choisi], false);
  // Noms de rues (OpenStreetMap), un à la fois pour respecter la limite de Nominatim
  for (const tr of trajets) {
    for (const cle of ["depart", "arrivee"]) {
      let nom = await nomDuLieu(cle === "depart" ? debutDe(tr) : finDe(tr));
      if (nom && cle === "arrivee" && nom === noms[tr.id].depart) nom += ` (arrivée ${num(tr)})`;
      if (nom && noms.some((n, k) => (k !== tr.id || cle === "arrivee") && (n.depart === nom || n.arrivee === nom))) nom += ` (${cle === "depart" ? "départ" : "arrivée"} ${num(tr)})`;
      if (nom) {
        const ancien = noms[tr.id][cle];
        noms[tr.id][cle] = nom;
        for (const id of ["depart", "destination"]) if ($(id).value === ancien) $(id).value = nom;
        afficherListe();
      }
      await attendre(1100);
    }
  }
}

function afficherListe() {
  $("liste-trajets").innerHTML = "";
  for (const tr of trajets) {
    const b = document.createElement("button");
    b.className = "carte-trajet" + (choisi && choisi.id === tr.id ? " choisi" : "");
    b.innerHTML = `<span class="num" style="background:${choisi && choisi.id === tr.id ? "" : COULEURS[tr.id % COULEURS.length] + "55"}">${num(tr)}</span>
      <span class="txt"><div class="noms">${noms[tr.id].depart} → ${noms[tr.id].arrivee}</div>
      <div class="mini">${km(tr.longueur_m)} · ${mmss(tr.duree_s)} réelles (≈ ${mmss(tr.duree_s / info.vitesse_rejeu)} à ×${String(info.vitesse_rejeu).replace(".", ",")})${{arret: " · arrêt au départ et à l'arrivée", quasi_arret: " · presque arrêté au départ et à l'arrivée (< 5 km/h)",
        arret_long: " · arrêt au départ et à l'arrivée · LONG (surtout de l'autoroute)",
        quasi_arret_long: " · presque arrêté au départ et à l'arrivée · LONG"}[tr.qualite] || " · ATTENTION : ne s'arrête pas au bout"}</div></span>`;
    b.onclick = () => remplirAvec(tr);
    b.disabled = enRoute();
    $("liste-trajets").appendChild(b);
  }
  $("lieux").innerHTML = noms.flatMap((n) => [n.depart, n.arrivee]).map((n) => `<option value="${n.replace(/"/g, "&quot;")}">`).join("");
  if (trajets.length) {
    $("depart").placeholder = "Ex. : " + noms[0].depart;
    $("destination").placeholder = "Ex. : " + noms[0].arrivee;
  }
}

function remplirAvec(tr, valider = true) {
  if (enRoute()) return;
  $("depart").value = noms[tr.id].depart;
  $("destination").value = noms[tr.id].arrivee;
  if (valider) calculerItineraire();
}

async function versCoord(texte, role) {
  // nom exact d'un départ / d'une arrivée de la liste ; on cherche d'abord dans le bon rôle
  // (le départ et l'arrivée peuvent être sur la même rue, donc avoir le même nom)
  const ordre = role === "depart" ? ["depart", "arrivee"] : ["arrivee", "depart"];
  for (const cle of ordre) {
    for (const tr of trajets) {
      if (texte === noms[tr.id][cle]) return cle === "depart" ? debutDe(tr) : finDe(tr);
    }
  }
  return await geocoder(texte);
}

async function calculerItineraire() {
  const msg = $("msg-planif");
  msg.className = "msg"; msg.textContent = "Recherche…";
  const t1 = $("depart").value.trim(), t2 = $("destination").value.trim();
  if (!t1 || !t2) { msg.textContent = "Entrez un départ et une destination (ou cliquez sur un trajet de la liste)."; return; }
  const [p1, p2] = await Promise.all([versCoord(t1, "depart"), versCoord(t2, "arrivee")]);
  if (!p1) { msg.textContent = "Départ introuvable."; return; }
  if (!p2) { msg.textContent = "Destination introuvable."; return; }
  // Trajet dont le départ ET l'arrivée sont à moins de 500 m des lieux demandés
  let meilleur = null, score = Infinity;
  for (const tr of trajets) {
    const d1 = distM(p1, debutDe(tr)), d2 = distM(p2, finDe(tr));
    if (d1 <= SEUIL_LIEU_M && d2 <= SEUIL_LIEU_M && d1 + d2 < score) { meilleur = tr; score = d1 + d2; }
  }
  if (!meilleur) {
    itineraireOk = false; majBoutons("arrete");
    msg.textContent = "Aucun trajet enregistré ne va de ce départ à cette destination. La vidéo ne contient que les trajets de la liste.";
    return;
  }
  const r = await fetch("/api/choisir", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id: meilleur.id})});
  if (!r.ok) { msg.textContent = "Impossible de changer de trajet pendant le rejeu."; return; }
  choisi = meilleur;
  cumul = [0];
  for (let i = 1; i < choisi.points.length; i++) cumul.push(cumul[i - 1] + distM(choisi.points[i - 1], choisi.points[i]));
  itineraireOk = true;
  msg.className = "msg ok";
  msg.textContent = `Itinéraire prêt (trajet ${num(choisi)}). Activez openpilot pour démarrer.`;
  $("infos-trajet").hidden = false;
  $("trajet-dist").textContent = km(choisi.longueur_m);
  $("trajet-duree").textContent = mmss(choisi.duree_s);
  $("trajet-source").textContent = info.test ? "TEST (factice)" : `réel (${info.source})`;
  $("prog-rempli").style.width = "0%"; $("prog-pct").textContent = "0 %";
  $("prog-temps").textContent = `0:00 / ${mmss(choisi.duree_s)}`; $("prog-reste").textContent = "reste " + km(choisi.longueur_m);
  afficherListe();
  dessinerTrajets();
  majBoutons("arrete");
}

// ------------------------------------------------------------------ commandes
async function post(chemin) {
  try { await fetch(chemin, {method: "POST"}); } catch (e) { /* ignoré */ }
}

let etatRejeu = "arrete";
const enRoute = () => ["demarrage", "en_cours", "pause"].includes(etatRejeu);

// Fenêtre openpilot posée sur le choix de trajet pendant un trajet (lancer_demo.sh, avec wmctrl).
// La page donne seulement la zone à couvrir, en pixels d'écran : du haut du panneau Navigation
// jusqu'au bouton Activer (qui reste visible avec Pause et Arrêter). C'est le serveur qui pose ou
// retire la fenêtre selon l'état du rejeu. Il ignore la zone sans --placer-fenetres.
function envoyerZone() {
  if (document.visibilityState !== "visible") return;
  const r = $("planif").getBoundingClientRect(), b = $("btn-activer").getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  // En plein écran (F11), la page commence au coin de l'écran ; mozInnerScreenY compte encore les barres.
  const plein = window.fullScreen === true;
  const sx = plein ? 0 : (window.mozInnerScreenX ?? window.screenX);
  const sy = plein ? 0 : (window.mozInnerScreenY ?? window.screenY);
  const corps = {x: Math.round((sx + r.left) * dpr), y: Math.round((sy + r.top) * dpr),
                 w: Math.round(r.width * dpr), h: Math.round((b.top - r.top - 8) * dpr)};
  fetch("/api/zone", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(corps)}).catch(() => {});
}
window.addEventListener("resize", () => setTimeout(envoyerZone, 300));
document.addEventListener("visibilitychange", envoyerZone);

function majBoutons(etat) {
  etatRejeu = etat;
  const roule = enRoute();
  const b = $("btn-activer");
  b.disabled = !itineraireOk || roule;
  b.classList.toggle("actif", roule);
  b.textContent = etat === "demarrage" ? "Démarrage du rejeu…" : roule ? "openpilot actif" : etat === "termine" ? "Recommencer" : "Activer openpilot";
  $("btn-pause").disabled = !(etat === "en_cours" || etat === "pause");
  $("btn-pause").textContent = etat === "pause" ? "Reprendre" : "Pause";
  $("btn-arreter").disabled = !roule;
  for (const id of ["depart", "destination", "btn-itineraire"]) $(id).disabled = roule || !trajets.length;
  document.querySelectorAll(".carte-trajet").forEach((b) => { b.disabled = roule; });
  const textes = {arrete: "Arrêté", demarrage: "Chargement de la vidéo…", en_cours: "Rejeu en cours", pause: "En pause", termine: "Arrivé à destination (rejeu en pause)"};
  $("etat-rejeu").textContent = textes[etat] || etat;
  const banniere = document.querySelector(".arrivee");
  if (etat === "termine" && !banniere) {
    const d = document.createElement("div"); d.className = "arrivee"; d.textContent = "Arrivé à destination : " + (choisi ? noms[choisi.id].arrivee : "");
    $("carte").appendChild(d);
  } else if (etat !== "termine" && banniere) banniere.remove();
  envoyerZone();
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
  if (m.gps && choisi && itineraireOk) {
    deplacerAuto(m.gps.lat, m.gps.lon, m.gps.idx);
    $("prog-rempli").style.width = m.gps.pct + "%";
    $("prog-pct").textContent = Math.round(m.gps.pct) + " %";
    $("prog-temps").textContent = `${mmss(m.gps.trajet_s)} / ${mmss(m.gps.duree_s)}`;
    const fait = cumul[m.gps.idx] + distM(choisi.points[m.gps.idx], [m.gps.lat, m.gps.lon]);
    $("prog-reste").textContent = "reste " + km(Math.max(0, cumul[cumul.length - 1] - fait));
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
$("btn-itineraire").onclick = calculerItineraire;
for (const id of ["depart", "destination"]) $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") calculerItineraire(); });
$("btn-activer").onclick = () => {
  majBoutons("demarrage");
  dessinerTrajets();  // remet la voiture au départ
  post("/api/activer");
};
$("btn-pause").onclick = () => post("/api/pause");
$("btn-arreter").onclick = () => post("/api/arreter");

chargerTrajet();
connecter();
