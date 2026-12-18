#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 VPS.
#   scp deploy/setup-server.sh deploy/post-receive root@SERVIDOR:
#   ssh root@SERVIDOR 'DOMAIN=leaco.ar SSH_PUBKEY="$(cat)" bash setup-server.sh' < ~/.ssh/id_ed25519.pub
set -euo pipefail

DOMAIN="${DOMAIN:?Falta DOMAIN, ej: DOMAIN=leaco.ar}"
SSH_PUBKEY="${SSH_PUBKEY:?Falta SSH_PUBKEY (tu clave pública)}"
SITE_NAME="${SITE_NAME:-Muros}"
APP_USER=quoridor
HOME_DIR=/srv/quoridor
REPO=$HOME_DIR/repo.git
APP_DIR=$HOME_DIR/app
VENV=$HOME_DIR/venv

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv git curl gnupg ufw debian-keyring debian-archive-keyring apt-transport-https

# Caddy (reverse proxy + HTTPS automático)
if ! command -v caddy >/dev/null; then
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

# Caddy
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

# Firewall
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo
echo "Listo. Desde tu máquina:"
echo "  git remote add server $APP_USER@<IP-DEL-SERVIDOR>:repo.git"
echo "  git push server main"
