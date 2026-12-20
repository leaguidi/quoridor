from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
from pathlib import Path

from fastapi import FastAPI, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .rooms import PLAYER_COUNTS, TIME_CONTROLS, GameError, RoomManager, category, tc_label

log = logging.getLogger("quoridor_web")

SITE_NAME = os.environ.get("SITE_NAME", "Muros")
BASE = Path(__file__).parent
SID_COOKIE = "qsid"
NAME_COOKIE = "qname"
SID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
NAME_RE = re.compile(r"[^\w .\-áéíóúüñÁÉÍÓÚÜÑ]")
MAX_MSG_BYTES = 1024

manager = RoomManager()


async def _cleanup_loop() -> None:
    while True:
        await asyncio.sleep(300)
        n = manager.cleanup()
        if n:
            log.info("cleanup: %d rooms removed", n)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(_cleanup_loop())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
_static_versions: dict[str, str] = {}


def static_url(path: str) -> str:
    """/static/<path>?v=<content hash>: a new deploy changes the URL, so Cloudflare and
    browsers never serve a stale board.js / site.css."""
    v = _static_versions.get(path)
    if v is None:
        v = hashlib.sha1((BASE / "static" / path).read_bytes()).hexdigest()[:10]
        _static_versions[path] = v
    return f"/static/{path}?v={v}"


templates.env.globals.update(site_name=SITE_NAME, category=category, tc_label=tc_label, static_url=static_url)


def clean_name(raw: str | None) -> str:
    name = NAME_RE.sub("", (raw or "").strip())[:20].strip()
    return name or "Anónimo"


def valid_sid(sid: str | None) -> bool:
    return bool(sid and SID_RE.match(sid))


@app.middleware("http")
async def session_cookie(request: Request, call_next):
    sid = request.cookies.get(SID_COOKIE)
    new = not valid_sid(sid)
    if new:
        sid = secrets.token_urlsafe(24)
    request.state.sid = sid
    response = await call_next(request)
    if new:
        response.set_cookie(
            SID_COOKIE, sid, max_age=10 * 365 * 86400, httponly=True, samesite="lax",
            secure=request.url.scheme == "https",
        )
    return response


def _remember_name(response, request: Request, name: str) -> None:
    response.set_cookie(NAME_COOKIE, name, max_age=365 * 86400, samesite="lax",
                        secure=request.url.scheme == "https")


# ---------- installable app (PWA) ----------
@app.get("/manifest.webmanifest")
async def manifest():
    return JSONResponse({
        "name": f"{SITE_NAME}: estrategia con paredes",
        "short_name": SITE_NAME,
        "description": "Juego de estrategia con paredes. Partidas online de 2 a 4 jugadores con reloj.",
        "lang": "es",
        "start_url": "/?app=1",
        "scope": "/",
        "display": "standalone",
        "background_color": "#14181c",
        "theme_color": "#1e242b",
        "icons": [
            {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json")


SW_JS = """// Minimal service worker: makes the site installable. It does NOT cache the game
// (always fresh from the network); offline it shows a small page instead of an error.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => new Response(
    '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<body style="background:#14181c;color:#e6e8ea;font-family:system-ui;display:grid;place-items:center;height:100vh;margin:0;text-align:center">' +
    '<div><h2>Sin conexión</h2><p>Para jugar hace falta internet.</p><button onclick="location.reload()" ' +
    'style="padding:.6rem 1.2rem;border:0;border-radius:6px;background:#4ba3f2;font-weight:600">Reintentar</button></div>',
    { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
"""


@app.get("/sw.js")
async def service_worker():
    return Response(SW_JS, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "time_controls": list(TIME_CONTROLS),
        "name": clean_name(request.cookies.get(NAME_COOKIE)),
        "manager": manager,
        "sid": request.state.sid,
    })


@app.get("/lobby", response_class=HTMLResponse)
async def lobby(request: Request):
    return templates.TemplateResponse(request, "_lobby.html", {
        "manager": manager, "sid": request.state.sid,
    })


@app.post("/new")
async def new_game(request: Request, tc: str = Form(...), color: str = Form("random"),
                   private: str | None = Form(None), name: str = Form(""), players: int = Form(2)):
    if tc not in TIME_CONTROLS or players not in PLAYER_COUNTS:
        return RedirectResponse("/", status_code=303)
    nm = clean_name(name)
    room = manager.create(tc, request.state.sid, nm, color, public=private is None, n_players=players)
    resp = RedirectResponse(f"/g/{room.id}", status_code=303)
    _remember_name(resp, request, nm)
    return resp


@app.get("/g/{rid}", response_class=HTMLResponse)
async def game_page(request: Request, rid: str):
    room = manager.get(rid)
    if room is None:
        return templates.TemplateResponse(request, "404.html", {}, status_code=404)
    sid = request.state.sid
    return templates.TemplateResponse(request, "game.html", {
        "room": room,
        "can_join": room.phase == "waiting" and not room.has_joined(sid) and len(room.joined) < room.n,
        "name": clean_name(request.cookies.get(NAME_COOKIE)),
    })


@app.post("/g/{rid}/join")
async def join_game(request: Request, rid: str, name: str = Form("")):
    room = manager.get(rid)
    if room is None:
        return RedirectResponse("/", status_code=303)
    nm = clean_name(name or request.cookies.get(NAME_COOKIE))
    async with room.lock:
        try:
            room.join(request.state.sid, nm)
        except GameError:
            pass  # page will show the current state (spectator)
        await room.broadcast()
        room.reschedule()
    resp = RedirectResponse(f"/g/{rid}", status_code=303)
    _remember_name(resp, request, nm)
    return resp


@app.websocket("/ws/{rid}")
async def game_ws(ws: WebSocket, rid: str):
    room = manager.get(rid)
    sid = ws.cookies.get(SID_COOKIE)
    if room is None or not valid_sid(sid):
        await ws.close(code=4404)
        return
    await ws.accept()
    async with room.lock:
        room.connect(ws, sid)
        room.check_timeouts()
        await room.broadcast()
        room.reschedule()
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > MAX_MSG_BYTES:
                continue
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise ValueError
            except ValueError:
                continue
            if msg.get("t") == "ping":
                await ws.send_json({"t": "pong"})
                continue
            async with room.lock:
                try:
                    room.act(sid, msg)
                except GameError as e:
                    await ws.send_json({"t": "error", "msg": str(e)})
                    await ws.send_json(room.view(sid))
                    continue
                await room.broadcast()
                room.reschedule()
    except WebSocketDisconnect:
        pass
    finally:
        async with room.lock:
            room.disconnect(ws)
            await room.broadcast()
            room.reschedule()
