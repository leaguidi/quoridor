# Muros (motor Quoridor + sitio de juego online)

> **Nombre público provisorio: "Muros".** "Quoridor" es marca registrada de Gigamic, así que el sitio
> usa un nombre propio (variable `SITE_NAME`). El código interno conserva el nombre `quoridor`.

- `core/`: motor de reglas en Python puro (ver `RULES.md`). Sin dependencias.
- `web/`: servidor FastAPI + WebSockets, páginas con Jinja/HTMX. El único JS es el tablero (`web/quoridor_web/static/board.js`).
- `deploy/`: instalación en un VPS Ubuntu 24.04 (Caddy + systemd) y deploy con `git push`.

## Desarrollo local

```bash
python3 -m venv .venv
.venv/bin/pip install -e core -e "web[dev]"
.venv/bin/uvicorn quoridor_web.app:app --reload --port 8000
# abrir http://localhost:8000 en dos navegadores (o uno normal + uno incógnito)
```

Tests:

```bash
(cd core && ../.venv/bin/pytest -q)
(cd web && ../.venv/bin/pytest -q)
```

## Estado (MVP 2 jugadores)

- Partidas de 2, 3 o 4 jugadores por link o desde el lobby, espectadores, revancha (rotan los lugares).
- Colocación inicial simultánea y oculta (20 s, con cuenta regresiva central); si no elegís, arrancás en el centro.
- Relojes con incremento: 1+0, 3+0, 3+2, 5+0, 5+3, 10+0, 10+5.
- Abandonar, reclamar victoria si el rival se desconecta más de 30 s.
- Notación: columnas a–i, filas 1–9 desde el lado de Negro; pared = casilla al SO del centro + h/v (ej. `e3h`).

**Limitaciones conocidas:** las partidas viven en memoria (un deploy o reinicio las corta). No hay cuentas, rating ni compensación de lag todavía.

## Próximos pasos

1. Cuentas (email + contraseña) y PostgreSQL para guardar partidas.
2. Rating Glicko-2 por categoría (bullet / blitz / rápida) y emparejamiento automático por rating.
3. Historial, repetición de partidas y perfiles.
4. Compensación de lag, sonidos, premoves.
5. Rating para partidas de 3-4 jugadores.

## Deploy

Código en GitHub (`origin`). Servidor: VPS Debian 13 o Ubuntu 24.04 (p. ej. Hostinger KVM 1) con Cloudflare Tunnel.
Ver `deploy/setup-server.sh`. Resumen:

```bash
scp deploy/setup-server.sh deploy/post-receive root@IP:
ssh root@IP 'CF_TUNNEL_TOKEN=<token> SSH_PUBKEY="$(cat)" bash setup-server.sh' < ~/.ssh/id_ed25519.pub

# un solo `git push` sube a GitHub y despliega (instala, corre tests y reinicia):
git remote set-url --add --push origin git@github.com:leaguidi/quoridor.git
git remote set-url --add --push origin quoridor@IP:repo.git
git push
```

El script deja SSH solo con llave (sin contraseñas) si el administrador ya tiene una llave cargada.
