#!/usr/bin/env bash
# install.sh v1.4.0 — installateur unique (Arch Linux, Pi OS Lite / Debian).
# À lancer depuis la clé du site (le dossier system/ est à côté de site-version) :
#   sudo bash /chemin/de/la/cle/system/install.sh [options]
set -euo pipefail

SYSTEM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEY_ROOT="$(dirname "$SYSTEM_DIR")"
SITE_USER="site"
ADMIN_USER="admin"          # compte Unix du terminal admin (sudo, avec mot de passe)
MOD_USER="moderateur"       # compte Unix du terminal modérateur (aucun sudo, sauf les exceptions de sudoers)
LOGS_USER="site-logs"       # compte système du lecteur de journal (groupe systemd-journal)
BRIDGE_UNITS=(site-term-admin.service site-term-mod.service site-logs.service site-pa-push.path)
VENV="/opt/site-venv"
MOUNT="/srv/site"
RAM_DIR="/srv/site-ram"
CONF_DIR="/etc/site"
INSTALL_DIR="/usr/local/lib/site"
STATE_DIR="/var/lib/site"
JOURNAL_DROPIN="/etc/systemd/journald.conf.d/10-site-volatile.conf"

TEST_LOOP=0
RAM_MODE=auto
KEEP_SWAP=0
NO_TOOLS=0
UNINSTALL=0
PURGE=0

say()  { printf '\033[1;34m[install]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[attention]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[erreur]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage : sudo bash system/install.sh [options]

  --test-loop     autorise les périphériques loop (test avec un fichier image)
  --ram-mode      force le mode RAM (journal volatil, /tmp en RAM, swap coupé)
  --no-ram-mode   désactive le mode RAM (par défaut : actif seulement sur un Raspberry Pi)
  --keep-swap     en mode RAM, ne coupe pas le swap
  --no-tools      n'installe ni nginx ni cloudflared
  --uninstall     retire services, config et lignes fstab (garde le venv et l'utilisateur)
  --purge         comme --uninstall, et supprime aussi le venv, l'état et l'utilisateur
  -h, --help      cette aide
EOF
}

for arg in "$@"; do
  case "$arg" in
    --test-loop)   TEST_LOOP=1 ;;
    --ram-mode)    RAM_MODE=yes ;;
    --no-ram-mode) RAM_MODE=no ;;
    --keep-swap)   KEEP_SWAP=1 ;;
    --no-tools)    NO_TOOLS=1 ;;
    --uninstall)   UNINSTALL=1 ;;
    --purge)       PURGE=1; UNINSTALL=1 ;;
    -h|--help)     usage; exit 0 ;;
    *)             die "option inconnue : $arg (voir --help)" ;;
  esac
done

if [[ $EUID -ne 0 ]]; then
  exec sudo bash "$0" "$@"
fi

# ---------------------------------------------------------------------------
uninstall() {
  say "Désinstallation…"
  systemctl disable --now site-mount.service site-server.service "${BRIDGE_UNITS[@]}" >/dev/null 2>&1 || true
  mountpoint -q "$MOUNT" && umount "$MOUNT" 2>/dev/null || true
  rm -f /etc/systemd/system/site-mount.service /etc/systemd/system/site-server.service
  for u in "${BRIDGE_UNITS[@]}" site-pa-push.service; do rm -f "/etc/systemd/system/$u"; done
  rm -rf /run/site-pa
  rm -f /etc/sudoers.d/10-site-admin /etc/sudoers.d/20-site-moderateur
  rm -rf "$INSTALL_DIR" "$CONF_DIR"
  sed -i '/# site-ram$/d' /etc/fstab
  command -v git >/dev/null 2>&1 && git config --system --unset-all safe.directory "^${MOUNT}\$" >/dev/null 2>&1 || true
  mountpoint -q "$RAM_DIR" && umount "$RAM_DIR" 2>/dev/null || true
  rmdir "$RAM_DIR" 2>/dev/null || true
  if [[ -f $JOURNAL_DROPIN ]]; then
    rm -f "$JOURNAL_DROPIN"
    systemctl restart systemd-journald || true
  fi
  systemctl daemon-reload
  if (( PURGE )); then
    rm -rf "$VENV" "$STATE_DIR"
    id "$SITE_USER" >/dev/null 2>&1 && userdel "$SITE_USER" || true
    id "$LOGS_USER" >/dev/null 2>&1 && userdel "$LOGS_USER" || true
    say "Les comptes « $ADMIN_USER » et « $MOD_USER » (et leurs dossiers personnels) sont conservés : supprime-les à la main si tu veux."
  fi
  say "Terminé. (nginx, cloudflared, ffmpeg, git et les autres paquets sont conservés.)"
}

if (( UNINSTALL )); then
  uninstall
  exit 0
fi

# ---------------------------------------------------------------------------
[[ -f $KEY_ROOT/site-version ]] \
  || die "site-version introuvable dans $KEY_ROOT : lance install.sh depuis system/ sur la clé du site"
[[ -f $SYSTEM_DIR/check_usb.py ]] || die "check_usb.py introuvable dans $SYSTEM_DIR"

if command -v pacman >/dev/null 2>&1; then
  PM=pacman
elif command -v apt-get >/dev/null 2>&1; then
  PM=apt
else
  die "gestionnaire de paquets non géré (pacman ou apt requis)"
fi

# LibreOffice (conversion de documents du convertisseur) : installé sur le système, pas sur la clé.
# Les polices évitent qu'un DOCX fait avec Arial, Times, Calibri ou Cambria soit mis en page de travers.
install_office() {
  say "LibreOffice et ses polices ($PM)…"
  local pk has=0
  if command -v soffice >/dev/null 2>&1 || command -v libreoffice >/dev/null 2>&1; then has=1; fi
  if [[ $PM == pacman ]]; then
    pk=(ttf-dejavu ttf-liberation ttf-carlito ttf-caladea)
    (( has )) || pk+=(libreoffice-still)
    pacman -S --needed --noconfirm "${pk[@]}" || warn "LibreOffice non installé : les documents ne seront pas convertibles"
  else
    pk=(fonts-dejavu fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea)
    (( has )) || pk+=(libreoffice-writer-nogui)
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${pk[@]}" || warn "LibreOffice non installé : les documents ne seront pas convertibles"
  fi
}

install_packages() {
  say "Paquets système ($PM)…"
  local pk
  if [[ $PM == pacman ]]; then
    pk=(python util-linux e2fsprogs ffmpeg curl sudo git)
    (( NO_TOOLS )) || pk+=(nginx)
    pacman -S --needed --noconfirm "${pk[@]}"
  else
    pk=(python3 python3-venv python3-pip util-linux e2fsprogs ffmpeg curl ca-certificates sudo git)
    (( NO_TOOLS )) || pk+=(nginx)
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${pk[@]}"
  fi
}

# Réglages système de git (le bouton GitHub du moniteur passe ses propres réglages : ceci sert surtout aux terminaux admin/moderateur).
configure_git() {
  say "git : branche par défaut « main » et dossier de confiance $MOUNT…"
  git config --system init.defaultBranch main
  if ! git config --system --get-all safe.directory | grep -qxF "$MOUNT"; then
    git config --system --add safe.directory "$MOUNT"
  fi
}

install_cloudflared() {
  if command -v cloudflared >/dev/null 2>&1; then
    say "cloudflared déjà présent"
    return 0
  fi
  if [[ $PM == pacman ]] && pacman -S --needed --noconfirm cloudflared; then
    return 0
  fi
  local a
  case "$(uname -m)" in
    x86_64)        a=amd64 ;;
    aarch64|arm64) a=arm64 ;;
    armv7l|armv6l) a=arm ;;
    *) warn "architecture non gérée pour cloudflared : installe-le à la main"; return 0 ;;
  esac
  say "Téléchargement de cloudflared ($a)…"
  if curl -fL --retry 2 -o /usr/local/bin/cloudflared.new \
      "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$a"; then
    chmod 755 /usr/local/bin/cloudflared.new
    mv /usr/local/bin/cloudflared.new /usr/local/bin/cloudflared
  else
    rm -f /usr/local/bin/cloudflared.new
    warn "téléchargement de cloudflared impossible : installe-le à la main (voir doc-install.md)"
  fi
}

ensure_user() {
  if id "$SITE_USER" >/dev/null 2>&1; then
    say "utilisateur « $SITE_USER » déjà présent"
    return 0
  fi
  local nologin
  nologin="$(command -v nologin || echo /usr/sbin/nologin)"
  say "Création de l'utilisateur système « $SITE_USER »…"
  useradd --system --user-group --no-create-home --home-dir /nonexistent \
          --shell "$nologin" "$SITE_USER"
}

# Installe un fichier sudoers après validation par visudo (un fichier invalide casserait sudo pour tout le monde).
install_sudoers() {
  local name="$1" tmp
  tmp="$(mktemp)"
  cat > "$tmp"
  if visudo -cf "$tmp" >/dev/null; then
    mkdir -p /etc/sudoers.d
    install -m 0440 -o root -g root "$tmp" "/etc/sudoers.d/$name"
  else
    warn "sudoers « $name » invalide : non installé"
  fi
  rm -f "$tmp"
}

ensure_accounts() {
  local nologin st
  nologin="$(command -v nologin || echo /usr/sbin/nologin)"

  if ! id "$LOGS_USER" >/dev/null 2>&1; then
    say "Création du compte système « $LOGS_USER » (lecteur de journal)…"
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell "$nologin" "$LOGS_USER"
  fi

  if ! id "$MOD_USER" >/dev/null 2>&1; then
    say "Création du compte « $MOD_USER » (terminal modérateur, sans mot de passe ni sudo)…"
    useradd --create-home --user-group --shell /bin/bash "$MOD_USER"
    passwd -l "$MOD_USER" >/dev/null
  fi
  if [[ ! -f /etc/sudoers.d/20-site-moderateur ]]; then
    install_sudoers 20-site-moderateur <<EOF
# Exceptions sudo du compte « $MOD_USER » (terminal web du moniteur). Ce compte n'a AUCUN autre droit sudo.
# Format : $MOD_USER ALL=(root) NOPASSWD: /chemin/commande arguments exacts[, autre commande, ...]
# Après modification : sudo visudo -cf /etc/sudoers.d/20-site-moderateur   (ce fichier n'est jamais écrasé par install.sh)
$MOD_USER ALL=(root) NOPASSWD: /usr/bin/systemctl status site-server.service, /usr/bin/systemctl status site-mount.service
#$MOD_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart site-server.service
EOF
  fi

  if ! id "$ADMIN_USER" >/dev/null 2>&1; then
    say "Création du compte « $ADMIN_USER » (terminal admin, avec sudo)…"
    useradd --create-home --user-group --shell /bin/bash "$ADMIN_USER"
  fi
  install_sudoers 10-site-admin <<EOF
# Le compte « $ADMIN_USER » (terminal admin du moniteur) a tous les droits ; son mot de passe est demandé.
$ADMIN_USER ALL=(ALL:ALL) ALL
EOF
  st="$(passwd -S "$ADMIN_USER" 2>/dev/null | awk '{print $2}')"
  if [[ $st == L || $st == NP ]]; then
    if [[ -t 0 ]]; then
      say "Choisis le mot de passe Unix du compte « $ADMIN_USER » (il sert à sudo dans le terminal) :"
      passwd "$ADMIN_USER" || warn "mot de passe non défini : fais « sudo passwd $ADMIN_USER » plus tard"
    else
      warn "pas de terminal : définis le mot de passe de « $ADMIN_USER » avec « sudo passwd $ADMIN_USER »"
    fi
  fi
}

install_xterm() {
  local dest="$KEY_ROOT/site/services/monitor/static/vendor"
  [[ -d $KEY_ROOT/site/services/monitor ]] || return 0
  say "xterm.js (terminal du moniteur)…"
  python3 "$SYSTEM_DIR/fetch_xterm.py" --dest "$dest" \
    || warn "xterm.js non téléchargé (réseau ?) : relance install.sh, ou python3 system/fetch_xterm.py --dest $dest"
}

write_conf() {
  local loop=$(( TEST_LOOP ? 1 : 0 ))
  mkdir -p "$CONF_DIR"
  cat > "$CONF_DIR/site.conf" <<EOF
# Réglages propres à cette machine (non versionnés). Écrit par install.sh.
# ALLOW_LOOP=1 : accepte aussi les périphériques loop (tests sur un fichier image)
ALLOW_LOOP=$loop
# Intervalle (secondes) entre deux recherches de la clé
POLL_SECONDS=5
EOF
}

is_pi() {
  [[ -r /proc/device-tree/model ]] && tr -d '\0' < /proc/device-tree/model | grep -qi 'raspberry pi'
}

setup_ram() {
  local uid gid ram_on=0
  uid="$(id -u "$SITE_USER")"
  gid="$(id -g "$SITE_USER")"
  case "$RAM_MODE" in
    yes) ram_on=1 ;;
    no)  ram_on=0 ;;
    *)   if is_pi; then ram_on=1; fi ;;
  esac

  say "tmpfs du site sur $RAM_DIR (1 Go max)…"
  mkdir -p "$RAM_DIR"
  sed -i '/# site-ram$/d' /etc/fstab
  if [[ -s /etc/fstab && -n "$(tail -c1 /etc/fstab)" ]]; then echo >> /etc/fstab; fi
  echo "tmpfs $RAM_DIR tmpfs rw,nosuid,nodev,size=1G,mode=0750,uid=$uid,gid=$gid 0 0 # site-ram" >> /etc/fstab

  if (( ram_on )); then
    say "Mode RAM : journal volatil, /tmp en RAM"
    mkdir -p "$(dirname "$JOURNAL_DROPIN")"
    printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=64M\n' > "$JOURNAL_DROPIN"
    systemctl restart systemd-journald || true
    if [[ "$(findmnt -n -o FSTYPE /tmp || true)" != tmpfs ]]; then
      echo "tmpfs /tmp tmpfs rw,nosuid,nodev,size=256M,mode=1777 0 0 # site-ram" >> /etc/fstab
      say "/tmp passera en RAM au prochain redémarrage"
    fi
    if (( ! KEEP_SWAP )) && systemctl cat dphys-swapfile.service >/dev/null 2>&1; then
      say "Swap désactivé (dphys-swapfile) pour ménager la clé OS"
      systemctl disable --now dphys-swapfile.service || true
    fi
  else
    say "Mode RAM non activé (machine qui n'est pas un Raspberry Pi ; force avec --ram-mode)"
  fi

  systemctl daemon-reload
  mountpoint -q "$RAM_DIR" || mount "$RAM_DIR"
}

# ---------------------------------------------------------------------------
install_packages
install_office
configure_git
if (( ! NO_TOOLS )); then
  install_cloudflared
  # Le site lance son propre nginx (port 5000) : on coupe celui du système (port 80).
  systemctl disable --now nginx.service >/dev/null 2>&1 || true
fi
ensure_user
ensure_accounts
write_conf
mkdir -p "$MOUNT" "$STATE_DIR" "$INSTALL_DIR" /opt
setup_ram

install_xterm

say "Fichiers système, venv Python et dépendances (d'après site-version)…"
if ! python3 "$SYSTEM_DIR/check_usb.py" --sync-from "$KEY_ROOT"; then
  warn "synchronisation incomplète (réseau ?) : les dépendances seront réessayées au démarrage du service"
fi

[[ -f /etc/systemd/system/site-mount.service ]] \
  || die "site-mount.service n'a pas été installé : vérifie la section « system » de site-version"
systemctl daemon-reload
systemctl enable site-mount.service
# Terminaux et lecteur de journal : démarrent avec la machine, indépendamment de la clé
for u in "${BRIDGE_UNITS[@]}"; do
  if [[ -f /etc/systemd/system/$u ]]; then
    systemctl enable "$u" >/dev/null 2>&1 || true
    systemctl restart "$u" || warn "$u : démarrage impossible (voir journalctl -u $u)"
  else
    warn "$u n'a pas été installé : vérifie la section « system » de site-version"
  fi
done

cat <<EOF

$(printf '\033[1;32m')Installation terminée.$(printf '\033[0m')
Étapes suivantes :
  1. Démonte la clé du site (le service la montera lui-même sur $MOUNT) :
       sudo umount "$KEY_ROOT"
  2. Démarre le service (ou redémarre la machine) :
       sudo systemctl start site-mount
  3. Suis le démarrage :
       journalctl -fu site-mount -u site-server

Terminal du moniteur : comptes Unix « $ADMIN_USER » (sudo, mot de passe demandé) et « $MOD_USER » (aucun droit ; ses
exceptions sudo sont dans /etc/sudoers.d/20-site-moderateur). Journal : site-logs.service lit journalctl pour le moniteur.

Dépôt GitHub : renseigne GIT_REPO_URL et GIT_TOKEN dans site/.env (voir doc-install.md, « 7 ter »), puis utilise le bouton du
moniteur (onglet Services).
EOF
