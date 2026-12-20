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

    with a.websocket_connect(f"/ws/{gid}") as wa, b.websocket_connect(f"/ws/{gid}") as wb:
        s = recv_state(wa)
        assert s["you"] == "N" and s["phase"] == "placing"
        wa.send_json({"t": "place", "x": 4, "y": 0})
        wb.send_json({"t": "place", "x": 4, "y": 8})
        # drain until active
        while recv_state(wa)["phase"] != "active":
            pass
        # N walks straight down column 4; S shuffles along its row away from N.
        st = None
        for i, y in enumerate(range(1, 9)):
            wa.send_json({"t": "move", "x": 4, "y": y})
            st = recv_state(wa)
            if st["phase"] == "finished":
                break
            wb.send_json({"t": "move", "x": 3 if i % 2 == 0 else 2, "y": 8})
            st = recv_state(wa)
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
