# Deploy provisorio en hostinger-main (https://muros.leaco.ar)

1. **Cloudflare (zona leaco.ar)**
   - DNS: `A muros.leaco.ar -> 2.25.157.177`, **proxied** (nube naranja).
   - SSL/TLS: modo **Full (strict)**.
   - SSL/TLS > Origin Server > Create certificate (hostnames `leaco.ar`, `*.leaco.ar`). Guardar en el server:
     `/etc/nginx/ssl/leaco-ar.crt` y `/etc/nginx/ssl/leaco-ar.key` (root, key `chmod 600`).
2. **Publicar** (desde la máquina de desarrollo): `deploy/hostinger/publicar.sh`
3. **Instalar/actualizar** (terminal propia, pide password de sudo):
   `ssh -t hostinger-main 'sudo bash ~/quoridor-deploy/deploy/hostinger/setup.sh'`

## Qué crea
- Usuario de sistema `quoridor` (sin shell). La app no corre como root.
- `/opt/quoridor/app` (código, root, solo lectura para la app) + `/opt/quoridor/venv`. Versión anterior en `/opt/quoridor/app.old`.
- `quoridor-web.service`: uvicorn `127.0.0.1:8040`, 1 worker, `ProtectSystem=strict`, `MemoryMax=512M`.
- nginx `sites-available/muros.leaco.ar` (+ symlink en sites-enabled), log `/var/log/nginx/muros.leaco.ar.access.log`.
- No toca firewall, SSH, sudoers ni Postgres.

## Revertir
```bash
sudo systemctl disable --now quoridor-web
sudo rm /etc/nginx/sites-enabled/muros.leaco.ar && sudo nginx -t && sudo systemctl reload nginx
# opcional, borrar todo: sudo rm -rf /opt/quoridor /etc/systemd/system/quoridor-web.service /etc/nginx/sites-available/muros.leaco.ar && sudo userdel quoridor
```
