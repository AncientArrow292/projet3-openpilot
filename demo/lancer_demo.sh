#!/bin/bash
# Lance la démo en un clic (voir docs/procedure-demo.md).
#
#   lancer_demo.sh a           partie A : IA en direct (rejeu ×0,2, ~4 Hz)
#   lancer_demo.sh b           partie B : IA calculée à l'avance (rejeu ×1, ~20 Hz)
#   lancer_demo.sh arreter     arrête tout
#   lancer_demo.sh installer   crée les icônes « Démo A », « Démo B » et « Arrêter la démo »
#                              sur le bureau et dans le menu des applications
#
# Chaque lancement arrête d'abord une démo déjà ouverte : on passe de A à B en un clic.

OPENPILOT="$HOME/openpilot"
DEPOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
SCRIPT="$DEPOT/demo/lancer_demo.sh"
PORT=8765

fin() {
  echo
  read -r -p "Appuie sur Entrée pour fermer cette fenêtre. "
}

arreter_tout() {
  # Les crochets évitent que pkill trouve sa propre ligne de commande.
  pkill -INT -f "[s]erveur_demo.py" 2>/dev/null
  sleep 2
  pkill -f "[t]ools/replay/replay" 2>/dev/null
  pkill -f "[s]elfdrive.modeld" 2>/dev/null
  pkill -f "[s]elfdrive.ui" 2>/dev/null
  pkill -f "[s]erveur_demo.py" 2>/dev/null
  for _ in $(seq 1 10); do
    ss -ltn | grep -q ":$PORT " || return 0
    sleep 1
  done
  echo "Attention : le port $PORT est encore occupé."
}

# Place les fenêtres (wmctrl) : la page en plein écran devant tout (le terminal est caché derrière).
# Pendant un trajet, le serveur (--placer-fenetres) pose la fenêtre openpilot « toujours au-dessus »
# sur le panneau Navigation, puis la remet derrière à l'arrêt ou à l'arrivée.
# Échelle 0,39 : la fenêtre (~875 × 495 + barre de titre) tient dans ce panneau en 1920 × 1080.
TITRE_TERMINAL="Demo openpilot - terminal"
placer_fenetres() {
  command -v wmctrl >/dev/null || { echo "    (wmctrl absent : placer les fenêtres à la main)"; return; }
  for _ in $(seq 1 90); do
    wmctrl -l | grep -q " UI$" && wmctrl -l | grep -q "conduite assist" && break
    sleep 1
  done
  sleep 1
  wmctrl -F -r UI -b remove,above
  wmctrl -r "conduite assist" -b remove,maximized_vert,maximized_horz
  wmctrl -r "conduite assist" -b add,fullscreen
  wmctrl -a "conduite assist"
}

installer() {
  local bureau apps
  bureau="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  apps="$HOME/.local/share/applications"
  mkdir -p "$bureau" "$apps"
  creer() {  # nom_fichier, nom affiché, argument, icône, description
    local f="$apps/$1.desktop"
    cat > "$f" <<EOF
[Desktop Entry]
Type=Application
Name=$2
Comment=$5
Exec=gnome-terminal --title="$2" -- "$SCRIPT" $3
Icon=$4
Terminal=false
Categories=Utility;
EOF
    chmod +x "$f"
    cp "$f" "$bureau/$1.desktop"
    chmod +x "$bureau/$1.desktop"
    gio set "$bureau/$1.desktop" metadata::trusted true 2>/dev/null
  }
  creer demo-openpilot "Démo openpilot" b media-playback-start "Lance la démo (IA calculée à l'avance, 20 Hz), en plein écran"
  creer demo-openpilot-a "Démo A (IA en direct)" a media-playback-start "openpilot : IA en direct sur ce PC, rejeu ×0,2"
  creer demo-openpilot-b "Démo B (fluide)" b media-seek-forward "openpilot : IA calculée à l'avance, rejeu ×1"
  creer demo-openpilot-arreter "Arrêter la démo" arreter process-stop "Arrête openpilot et la page de la démo"
  creer demo-openpilot-placer "Placer les fenêtres" placer view-restore "Page de la démo en plein écran"
  echo "Icônes créées dans $bureau et dans le menu des applications."
  echo "Si une icône du bureau affiche une croix : clic droit → « Autoriser le lancement »."
}

case "$1" in
  a)
    titre="Partie A : IA en direct (trajet 3 conseillé)"
    options=()
    ;;
  b)
    titre="Partie B : IA calculée à l'avance (trajet 4 conseillé)"
    options=(--precalcule)
    if [ ! -f "$DEPOT/demo/precalcul/manifeste.json" ]; then
      echo "Pas de pré-calcul dans demo/precalcul/."
      echo "Faire la partie A seulement, ou lancer : python $DEPOT/demo/precalculer.py (≈ 21 min)"
      fin; exit 1
    fi
    ;;
  arreter)
    echo "Arrêt de la démo…"
    arreter_tout
    echo "Démo arrêtée."
    sleep 2
    exit 0
    ;;
  installer)
    installer
    exit 0
    ;;
  placer)
    placer_fenetres
    exit 0
    ;;
  *)
    echo "Usage : $0 a | b | arreter | placer | installer"
    exit 1
    ;;
esac

printf '\033]0;%s\007' "$TITRE_TERMINAL $1"   # titre fixe, pour retrouver cette fenêtre
options+=(--echelle-ui "${ECHELLE_UI:-0.39}" --placer-fenetres)
echo "=== $titre ==="
echo "1/3 Arrêt d'une démo déjà ouverte…"
arreter_tout

echo "2/3 Vérifications…"
if [ ! -f "$OPENPILOT/.venv/bin/activate" ]; then
  echo "venv introuvable : $OPENPILOT/.venv"
  fin; exit 1
fi
if curl -s -m 5 -o /dev/null https://tile.openstreetmap.org/; then
  echo "    Internet : OK (carte OpenStreetMap)"
else
  echo "    Internet : NON. La page affichera un tracé simple, la démo marche quand même."
fi

echo "3/3 Lancement (Ctrl+C dans cette fenêtre pour tout arrêter)…"
echo "    La page passe en plein écran (F11 pour en sortir). Pendant un trajet, la fenêtre"
echo "    openpilot se pose sur le choix de trajet. Sinon : icône « Placer les fenêtres »."
echo
placer_fenetres &
cd "$OPENPILOT" || { fin; exit 1; }
# shellcheck disable=SC1091
source .venv/bin/activate
# Ctrl+C va au serveur (qui arrête lui-même ses processus) ; ce script continue après.
# Un gestionnaire vide, pas `trap '' INT` : sinon python ignorerait aussi Ctrl+C.
trap ':' INT
python "$DEPOT/demo/serveur_demo.py" "${options[@]}"
echo
# Pas de pkill ici : si cette démo a été arrêtée par le lancement d'une autre,
# on tuerait la nouvelle. Le prochain lancement nettoie les restes.
echo "Démo arrêtée. Cette fenêtre se ferme dans 10 s (Entrée pour fermer tout de suite)."
read -r -t 10
