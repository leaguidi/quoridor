#!/usr/bin/env bash
# One-time setup of a fresh Debian 12/13 or Ubuntu 22.04/24.04 server (x86_64 or ARM).
#
# Two ways to expose the site (MODE):
#   tunnel (default): Cloudflare Tunnel. No inbound ports, no certificates on the server.
#                     Works on Oracle Free Tier, a home PC, anything with outbound internet.
#                     Needs CF_TUNNEL_TOKEN (Cloudflare Zero Trust > Networks > Tunnels).
#   caddy:            classic VPS with public IP, ports 80/443 open, Caddy does HTTPS.
#
#   scp deploy/setup-server.sh deploy/post-receive root@SERVIDOR:   (Hostinger: root; Oracle: ubuntu + sudo)
#   ssh root@SERVIDOR 'CF_TUNNEL_TOKEN=eyJ... SSH_PUBKEY="$(cat)" bash setup-server.sh' < ~/.ssh/id_ed25519.pub
#   (modo caddy: sudo MODE=caddy DOMAIN=leaco.ar SSH_PUBKEY=... bash setup-server.sh)
set -euo pipefail

MODE="${MODE:-tunnel}"
if [ "$MODE" = "tunnel" ]; then
  CF_TUNNEL_TOKEN="${CF_TUNNEL_TOKEN:?Falta CF_TUNNEL_TOKEN (token del túnel de Cloudflare)}"
else
  DOMAIN="${DOMAIN:?Falta DOMAIN, ej: DOMAIN=leaco.ar}"
fi
SSH_PUBKEY="${SSH_PUBKEY:?Falta SSH_PUBKEY (tu clave pública)}"
SITE_NAME="${SITE_NAME:-Muros}"
APP_USER=quoridor
HOME_DIR=/srv/quoridor
REPO=$HOME_DIR/repo.git
APP_DIR=$HOME_DIR/app
VENV=$HOME_DIR/venv

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv git curl gnupg sudo ufw debian-keyring debian-archive-keyring

# Caddy (reverse proxy + HTTPS automático) — solo modo caddy
if [ "$MODE" = "caddy" ] && ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update && apt-get install -y caddy
fi

# Usuario de la app (también es el usuario de git: git push quoridor@SERVIDOR:repo.git)
id "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$HOME_DIR" --shell /bin/bash "$APP_USER"
install -d -m 700 -o "$APP_USER" -g "$APP_USER" "$HOME_DIR/.ssh"
grep -qxF "$SSH_PUBKEY" "$HOME_DIR/.ssh/authorized_keys" 2>/dev/null || echo "$SSH_PUBKEY" >> "$HOME_DIR/.ssh/authorized_keys"
chown "$APP_USER:$APP_USER" "$HOME_DIR/.ssh/authorized_keys"; chmod 600 "$HOME_DIR/.ssh/authorized_keys"

# Repo bare + hook de deploy
if [ ! -d "$REPO" ]; then
  sudo -u "$APP_USER" git init --bare -b main "$REPO"
fi
install -m 755 -o "$APP_USER" -g "$APP_USER" "$(dirname "$0")/post-receive" "$REPO/hooks/post-receive"
sudo -u "$APP_USER" mkdir -p "$APP_DIR"
[ -d "$VENV" ] || sudo -u "$APP_USER" python3 -m venv "$VENV"
sudo -u "$APP_USER" "$VENV/bin/pip" install -q --upgrade pip pytest httpx

# El hook puede reiniciar el servicio (y nada más)
echo "$APP_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart quoridor" > /etc/sudoers.d/quoridor
chmod 440 /etc/sudoers.d/quoridor

# Servicio systemd
cat > /etc/systemd/system/quoridor.service <<UNIT
[Unit]
Description=$SITE_NAME (servidor de juego)
After=network.target

[Service]
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$HOME_DIR
Environment=SITE_NAME=$SITE_NAME
# UN SOLO worker: las partidas viven en memoria.
ExecStart=$VENV/bin/uvicorn quoridor_web.app:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=2
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable quoridor

if [ "$MODE" = "caddy" ]; then
  cat > /etc/caddy/Caddyfile <<CADDY
$DOMAIN {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
}

www.$DOMAIN {
	redir https://$DOMAIN{uri} permanent
}
CADDY
  systemctl reload caddy || systemctl restart caddy
  ufw allow OpenSSH
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw --force enable
else
  # Cloudflare Tunnel: el servidor sale hacia Cloudflare; no se abre ningún puerto entrante.
  # El hostname público (leaco.ar -> http://localhost:8000) se configura en el panel del túnel.
  if ! command -v cloudflared >/dev/null; then
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
      > /etc/apt/sources.list.d/cloudflared.list
    apt-get update && apt-get install -y cloudflared
  fi
  systemctl is-active --quiet cloudflared || cloudflared service install "$CF_TUNNEL_TOKEN"
  # Nota Oracle Cloud: su imagen de Ubuntu trae reglas iptables propias; no activamos ufw.
fi

# SSH solo con llave (sin contraseñas). Se aplica únicamente si root ya tiene una llave
# cargada, para no dejarte afuera. 00- para ganarle a 50-cloud-init.conf (gana el primero).
if [ -s /root/.ssh/authorized_keys ] || [ -n "${SUDO_USER:-}" -a -s "$(getent passwd "${SUDO_USER:-x}" | cut -d: -f6)/.ssh/authorized_keys" ]; then
  cat > /etc/ssh/sshd_config.d/00-hardening.conf <<SSHD
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
PubkeyAuthentication yes
SSHD
  sshd -t && (systemctl reload ssh 2>/dev/null || systemctl reload sshd)
  echo "SSH: contraseñas desactivadas, solo llave."
else
  echo "AVISO: no encontré llave SSH para el administrador; NO desactivo contraseñas." >&2
fi

echo
echo "Listo. Desde tu máquina:"
echo "  # un solo 'git push' sube a GitHub y despliega en el servidor:"
echo "  git remote set-url --add --push origin git@github.com:leaguidi/quoridor.git"
echo "  git remote set-url --add --push origin $APP_USER@<IP-DEL-SERVIDOR>:repo.git"
echo "  git push"
