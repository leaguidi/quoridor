#!/usr/bin/env bash
# Instala / actualiza el juego en hostinger-main. Idempotente. Correr con sudo:
#   sudo bash ~/quoridor-deploy/deploy/hostinger/setup.sh
#
# - Usuario de sistema `quoridor` (sin shell). La app NO corre como root.
# - Código en /opt/quoridor/app (dueño root, solo lectura para la app), venv en /opt/quoridor/venv.
# - systemd: quoridor-web.service, uvicorn en 127.0.0.1:8040, UN solo worker (partidas en memoria).
# - nginx: sites-available/leaco.ar (leaco.ar + www) con websocket, cert Cloudflare Origin en /etc/nginx/ssl/leaco-ar.*
# Revertir: ver deploy/hostinger/README.md
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Correr con sudo." >&2; exit 1; }

SRC="$(cd "$(dirname "$0")/../.." && pwd)"
DOMAIN=leaco.ar
PORT=8040
APP_USER=quoridor
BASE=/opt/quoridor
APP=$BASE/app
VENV=$BASE/venv
UNIT=/etc/systemd/system/quoridor-web.service
VHOST=/etc/nginx/sites-available/$DOMAIN
CRT=/etc/nginx/ssl/leaco-ar.crt
KEY=/etc/nginx/ssl/leaco-ar.key
SITE_NAME="${SITE_NAME:-Muros}"
STAMP="$(date +%Y%m%d_%H%M%S)"

echo "==> Código desde $SRC (revisión $(cat "$SRC/REVISION" 2>/dev/null || echo '?'))"
[ -f "$SRC/core/pyproject.toml" ] && [ -f "$SRC/web/pyproject.toml" ] || { echo "No encuentro core/ y web/ en $SRC" >&2; exit 1; }

# 1. Usuario de sistema
if ! id "$APP_USER" >/dev/null 2>&1; then
  echo "==> Creando usuario de sistema $APP_USER"
  useradd --system --no-create-home --home-dir "$BASE" --shell /usr/sbin/nologin "$APP_USER"
fi

# 2. Código (root:root, 755/644) — la app solo lo lee
install -d -m 755 -o root -g root "$BASE"
rm -rf "$APP.new"
install -d -m 755 -o root -g root "$APP.new"
cp -a "$SRC/core" "$SRC/web" "$SRC/RULES.md" "$APP.new/"
[ -f "$SRC/REVISION" ] && cp "$SRC/REVISION" "$APP.new/"
chown -R root:root "$APP.new"; chmod -R u=rwX,go=rX "$APP.new"

# 3. venv + dependencias
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q "$APP.new/core" "$APP.new/web" pytest httpx

# 4. Tests (como el usuario de la app, sobre el código nuevo). Si fallan, no se toca lo que está corriendo.
echo "==> Tests"
TEST_OK=1
( cd "$APP.new/core" && sudo -u "$APP_USER" "$VENV/bin/python" -m pytest -q -p no:cacheprovider ) || TEST_OK=0
( cd "$APP.new/web"  && sudo -u "$APP_USER" "$VENV/bin/python" -m pytest -q -p no:cacheprovider -W ignore ) || TEST_OK=0
if [ "$TEST_OK" != 1 ]; then
  echo "!!! Tests fallaron: no se reinicia nada. (El venv ya tiene el paquete nuevo; se reinstala el anterior)" >&2
  [ -d "$APP" ] && "$VENV/bin/pip" install -q --force-reinstall --no-deps "$APP/core" "$APP/web"
  rm -rf "$APP.new"; exit 1
fi
rm -rf "$APP.old"; [ -d "$APP" ] && mv "$APP" "$APP.old"; mv "$APP.new" "$APP"

# 5. systemd
cat > "$UNIT.tmp" <<UNITEOF
[Unit]
Description=Juego de paredes ($SITE_NAME) - FastAPI/uvicorn, leaco.ar
After=network.target

[Service]
Type=simple
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP
Environment=SITE_NAME=$SITE_NAME
# UN solo worker: las partidas viven en memoria.
ExecStart=$VENV/bin/uvicorn quoridor_web.app:app --host 127.0.0.1 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
MemoryMax=512M

[Install]
WantedBy=multi-user.target
UNITEOF
if ! cmp -s "$UNIT.tmp" "$UNIT" 2>/dev/null; then
  [ -f "$UNIT" ] && cp "$UNIT" "$UNIT.bak-$STAMP"
  mv "$UNIT.tmp" "$UNIT"; systemctl daemon-reload
else
  rm -f "$UNIT.tmp"
fi
systemctl enable -q quoridor-web
echo "==> Reiniciando quoridor-web (las partidas en curso se cortan)"
systemctl restart quoridor-web
for i in $(seq 1 20); do
  curl -fsS -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.5
done
curl -fsS -o /dev/null "http://127.0.0.1:$PORT/" && echo "    app OK en :$PORT" || { echo "!!! la app no responde en :$PORT" >&2; journalctl -u quoridor-web -n 30 --no-pager; exit 1; }

# 6. nginx (solo si está el certificado de origen de Cloudflare para leaco.ar)
if [ ! -s "$CRT" ] || [ ! -s "$KEY" ]; then
  echo
  echo "AVISO: falta el certificado $CRT / $KEY: nginx NO se configura todavía."
  echo "  Crealo en Cloudflare (leaco.ar > SSL/TLS > Origin Server > Create certificate, hostnames leaco.ar y *.leaco.ar),"
  echo "  pegalo en esos dos archivos (root, chmod 600 la key) y volvé a correr este script."
  exit 0
fi
chmod 600 "$KEY"
cat > "$VHOST.tmp" <<NGX
server {
    listen 80;
    server_name $DOMAIN www.$DOMAIN;
    return 301 https://$DOMAIN\$request_uri;
}

server {
    listen 443 ssl;
    server_name www.$DOMAIN;
    ssl_certificate     $CRT;
    ssl_certificate_key $KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    return 301 https://$DOMAIN\$request_uri;
}

server {
    listen 443 ssl;
    server_name $DOMAIN;
    access_log /var/log/nginx/$DOMAIN.access.log;
    ssl_certificate     $CRT;
    ssl_certificate_key $KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    gzip on;
    gzip_types text/css application/javascript image/svg+xml;
    client_max_body_size 64k;

    location /static/ {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_set_header Host \$host;
        expires 1h;
    }

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        # websocket (partidas en vivo)
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 3600s;
    }
}
NGX
if ! cmp -s "$VHOST.tmp" "$VHOST" 2>/dev/null; then
  [ -f "$VHOST" ] && cp "$VHOST" "/root/nginx-$DOMAIN.bak-$STAMP"
  mv "$VHOST.tmp" "$VHOST"
  ln -sf "$VHOST" "/etc/nginx/sites-enabled/$DOMAIN"
  if nginx -t; then
    systemctl reload nginx
    echo "==> nginx recargado"
  else
    echo "!!! nginx -t falló: deshabilito el sitio $DOMAIN" >&2
    rm -f "/etc/nginx/sites-enabled/$DOMAIN"
    nginx -t && systemctl reload nginx
    exit 1
  fi
else
  rm -f "$VHOST.tmp"
fi
sleep 1
curl -fsSk -o /dev/null --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/" && echo "==> OK: https://$DOMAIN responde en el server"
