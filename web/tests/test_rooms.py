"""Unit tests for Room logic (clocks, hidden placement, timeouts) with a fake clock."""
import pytest

from quoridor.enums import Seat
from quoridor_web import rooms
from quoridor_web.rooms import GameError, RoomManager


@pytest.fixture
def clock(monkeypatch):
    t = {"ms": 1_000_000}
    monkeypatch.setattr(rooms, "now_ms", lambda: t["ms"])
    return t


def started(clock, tc="3+2"):
    m = RoomManager()
    r = m.create(tc, "sid-N", "Ana", "N", public=True)
    r.join("sid-S", "Beto")
    return m, r


def place_both(r):
    r.act("sid-N", {"t": "place", "x": 4, "y": 0})
    r.act("sid-S", {"t": "place", "x": 4, "y": 8})


def test_join_starts_placing(clock):
    _, r = started(clock)
    assert r.phase == "placing"
    assert r.view("sid-N")["placement_ms"] == rooms.PLACEMENT_MS


def test_placement_hidden_until_both_placed(clock):
    _, r = started(clock)
    r.act("sid-S", {"t": "place", "x": 2, "y": 8})
    assert r.view("sid-S")["seats"]["S"]["pawn"] == {"x": 2, "y": 8}
    assert r.view("sid-N")["seats"]["S"]["pawn"] is None
    assert r.view("sid-N")["seats"]["S"]["placed"] is True
    assert r.view("spectator")["seats"]["S"]["pawn"] is None
    r.act("sid-N", {"t": "place", "x": 6, "y": 0})
    assert r.phase == "active"
    assert r.view("sid-N")["seats"]["S"]["pawn"] == {"x": 2, "y": 8}
    assert [h["san"] for h in r.history] == ["g9", "c1"]


def test_placement_timeout_aborts(clock):
    _, r = started(clock)
    r.act("sid-N", {"t": "place", "x": 4, "y": 0})
    clock["ms"] += rooms.PLACEMENT_MS
    assert r.check_timeouts()
    assert r.phase == "aborted"
    assert r.view("sid-N")["result"]["reason"] == "placement_timeout"


def test_clock_runs_and_increment(clock):
    _, r = started(clock, "3+2")
    place_both(r)
    assert r.view("x")["running"] == "N"
    clock["ms"] += 5_000
    assert r.view("x")["seats"]["N"]["clock_ms"] == 175_000
    r.act("sid-N", {"t": "move", "x": 4, "y": 1})
    assert r.clocks[Seat.N] == 177_000  # 180 - 5 + 2
    assert r.view("x")["running"] == "S"
    assert r.history[-1]["san"] == "e8"


def test_illegal_move_costs_no_time_and_is_reported(clock):
    _, r = started(clock)
    place_both(r)
    clock["ms"] += 1000
    with pytest.raises(GameError):
        r.act("sid-N", {"t": "move", "x": 4, "y": 3})
    with pytest.raises(GameError):
        r.act("sid-S", {"t": "move", "x": 4, "y": 7})  # not your turn
    assert r.clocks[Seat.N] == 180_000


def test_flag_fall_loses(clock):
    _, r = started(clock, "1+0")
    place_both(r)
    clock["ms"] += 60_000
    r.act("sid-N", {"t": "move", "x": 4, "y": 1})  # too late
    assert r.phase == "finished"
    v = r.view("x")
    assert v["result"] == {"winner": "S", "reason": "timeout"}
    assert v["seats"]["N"]["clock_ms"] == 0


def test_wall_and_notation(clock):
    _, r = started(clock)
    place_both(r)
    r.act("sid-N", {"t": "wall", "x": 4, "y": 4, "o": "H"})
    assert r.history[-1]["san"] == "e4h"
    assert r.view("x")["seats"]["N"]["walls_left"] == 9
    with pytest.raises(GameError, match="superpone"):
        r.act("sid-S", {"t": "wall", "x": 3, "y": 4, "o": "H"})


def test_resign_and_rematch_swaps_colors(clock):
    m, r = started(clock)
    place_both(r)
    r.act("sid-S", {"t": "resign"})
    assert r.view("x")["result"] == {"winner": "N", "reason": "resign"}
    r.act("sid-N", {"t": "rematch"})
    assert r.rematch_id is None
    r.act("sid-S", {"t": "rematch"})
    new = m.get(r.rematch_id)
    assert new.seat_of("sid-N") == Seat.S and new.seat_of("sid-S") == Seat.N
    assert new.phase == "placing"


def test_spectator_cannot_act(clock):
    _, r = started(clock)
    with pytest.raises(GameError, match="espectador"):
        r.act("nobody", {"t": "place", "x": 0, "y": 0})


def test_claim_after_disconnect_grace(clock):
    _, r = started(clock)
    ws_n, ws_s = object(), object()
    r.connect(ws_n, "sid-N"); r.connect(ws_s, "sid-S")
    place_both(r)
    r.disconnect(ws_s)
    assert r.claim_in_ms(Seat.N) == rooms.GRACE_MS
    with pytest.raises(GameError):
        r.act("sid-N", {"t": "claim"})
    clock["ms"] += rooms.GRACE_MS
    r.clocks[Seat.N] = 10**9  # keep N's clock alive for the test
    r.act("sid-N", {"t": "claim"})
    assert r.view("x")["result"] == {"winner": "N", "reason": "abandon"}


def test_category():
    assert rooms.category("1+0") == "bullet"
    assert rooms.category("3+2") == "blitz"
    assert rooms.category("5+3") == "blitz"
    assert rooms.category("10+0") == "rápida"
    assert rooms.category("10+5") == "rápida"
