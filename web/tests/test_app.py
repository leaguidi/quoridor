"""End-to-end over HTTP + WebSocket with two browsers (separate cookie jars)."""
from fastapi.testclient import TestClient

from quoridor_web.app import app


def client():
    return TestClient(app)


def recv_state(ws):
    while True:
        m = ws.receive_json()
        if m["t"] == "state":
            return m


def wait_for(ws, pred):
    """Read states until one satisfies `pred`. Both sockets get every broadcast, in an order
    that depends on thread scheduling, so never assume which message comes next."""
    while True:
        s = recv_state(ws)
        if pred(s):
            return s


def plays(s):
    return sum(1 for h in s["history"] if h["kind"] in ("move", "wall"))


def test_full_game_over_websocket():
    a, b = client(), client()
    assert a.get("/").status_code == 200
    r = a.post("/new", data={"tc": "3+2", "color": "N", "name": "Ana"}, follow_redirects=False)
    assert r.status_code == 303
    url = r.headers["location"]
    gid = url.rsplit("/", 1)[1]
    assert "Ana" in a.get("/lobby").text

    assert a.get(url).status_code == 200
    b.get("/")
    assert b.post(f"/g/{gid}/join", data={"name": "Beto"}, follow_redirects=False).status_code == 303

    # Both sockets through ONE TestClient portal = one event loop, like uvicorn in production.
    # (Separate TestClients each run their own loop in a thread, and an asyncio.Lock shared
    # across loops can miss its wake-up: the test would hang now and then.)
    with TestClient(app) as c, \
            c.websocket_connect(f"/ws/{gid}", headers={"cookie": f"qsid={a.cookies['qsid']}"}) as wa, \
            c.websocket_connect(f"/ws/{gid}", headers={"cookie": f"qsid={b.cookies['qsid']}"}) as wb:
        s = recv_state(wa)
        assert s["you"] == "N" and s["phase"] == "placing"
        wa.send_json({"t": "place", "x": 4, "y": 0})
        wb.send_json({"t": "place", "x": 4, "y": 8})
        wait_for(wa, lambda s: s["phase"] == "active")
        # N walks straight down column 4; S shuffles along its row away from N.
        st = None
        n = 0
        for i, y in enumerate(range(1, 9)):
            wa.send_json({"t": "move", "x": 4, "y": y})
            n += 1
            st = wait_for(wa, lambda s, n=n: plays(s) == n)
            if st["phase"] == "finished":
                break
            assert st["turn"] == "S", st
            wb.send_json({"t": "move", "x": 3 if i % 2 == 0 else 2, "y": 8})
            n += 1
            st = wait_for(wa, lambda s, n=n: plays(s) == n)
            assert st["turn"] == "N", st
        final = st
        assert final["phase"] == "finished"
        assert final["result"]["winner"] == "N"
        assert final["result"]["reason"] == "goal"


def test_unknown_game_404():
    assert client().get("/g/nope").status_code == 404


def test_static_urls_are_versioned():
    html = client().get("/").text
    assert "/static/site.css?v=" in html and "/static/htmx.min.js?v=" in html
    import re
    url = re.search(r'/static/site\.css\?v=\w+', html).group(0)
    assert client().get(url).status_code == 200


def test_pwa_manifest_and_service_worker():
    c = client()
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    data = m.json()
    assert data["display"] == "standalone" and data["start_url"].startswith("/")
    sizes = {i["sizes"] for i in data["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for icon in data["icons"]:
        assert c.get(icon["src"]).status_code == 200
    sw = c.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    html = c.get("/").text
    assert 'rel="manifest"' in html and "apple-touch-icon" in html and "user-scalable=no" in html
