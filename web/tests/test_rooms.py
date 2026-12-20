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


def test_placement_timeout_places_in_center(clock):
    _, r = started(clock)
    r.act("sid-N", {"t": "place", "x": 1, "y": 0})
    clock["ms"] += rooms.PLACEMENT_MS
    assert r.check_timeouts()
    assert r.phase == "active"
    v = r.view("sid-N")
    assert v["seats"]["N"]["pawn"] == {"x": 1, "y": 0}
    assert v["seats"]["S"]["pawn"] == {"x": 4, "y": 8}  # default: center of its row
    assert v["running"] == "N"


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


def multi(clock, n, tc="3+2"):
    m = RoomManager()
    r = m.create(tc, "p0", "P0", public=True, n_players=n)
    for i in range(1, n):
        assert r.phase == "waiting"
        r.join(f"p{i}", f"P{i}")
    assert r.phase == "placing"
    by_seat = {s: p.sid for s, p in r.players.items()}
    return m, r, by_seat


def test_four_players_full_flow(clock):
    _, r, sid = multi(clock, 4)
    assert sorted(s.value for s in r.players) == ["E", "N", "S", "W"]
    clock["ms"] += rooms.PLACEMENT_MS
    r.check_timeouts()
    v = r.view(sid[Seat.E])
    assert v["phase"] == "active" and v["n"] == 4
    assert v["seats"]["E"]["pawn"] == {"x": 8, "y": 4}
    assert v["seats"]["E"]["walls_left"] == 5
    assert v["turn"] == "N"
    # N times out -> eliminated, E's clock starts
    clock["ms"] += 180_000
    r.check_timeouts()
    v = r.view(sid[Seat.E])
    assert v["phase"] == "active"
    assert v["seats"]["N"]["out"] == "timeout" and v["seats"]["N"]["pawn"] is None
    assert v["turn"] == "E" and v["running"] == "E"
    assert v["seats"]["E"]["clock_ms"] == 180_000
    # S resigns (not its turn), E keeps the turn
    r.act(sid[Seat.S], {"t": "resign"})
    assert r.view("x")["turn"] == "E"
    # E moves, then W moves, E's turn again
    r.act(sid[Seat.E], {"t": "move", "x": 7, "y": 4})
    assert r.view("x")["turn"] == "W"
    r.act(sid[Seat.W], {"t": "resign"})
    v = r.view(sid[Seat.E])
    assert v["phase"] == "finished"
    assert v["result"] == {"winner": "E", "reason": "resign"}


def test_three_players_seats_and_entry(clock):
    _, r, sid = multi(clock, 3)
    assert sorted(s.value for s in r.players) == ["E", "N", "S"]
    v = r.view(sid[Seat.E])
    assert {"x": 8, "y": 0} not in v["entry"] and len(v["entry"]) == 7
    with pytest.raises(GameError, match="esquina"):
        r.act(sid[Seat.E], {"t": "place", "x": 8, "y": 0})


def test_waiting_leaver_removed_and_cancel(clock):
    m = RoomManager()
    r = m.create("3+2", "p0", "P0", n_players=4)
    r.join("p1", "P1")
    ws = object()
    r.connect(ws, "p1")
    r.disconnect(ws)
    clock["ms"] += rooms.WAITING_LEAVE_MS
    assert r.check_timeouts()
    assert [p.sid for p in r.joined] == ["p0"]
    r.join("p2", "P2")
    r.act("p2", {"t": "leave"})
    assert len(r.joined) == 1
    r.act("p0", {"t": "cancel"})
    assert r.phase == "aborted"


def test_multi_claim_eliminates_disconnected(clock):
    _, r, sid = multi(clock, 3)
    socks = {s: object() for s in sid}
    for s, w in socks.items():
        r.connect(w, sid[s])
    clock["ms"] += rooms.PLACEMENT_MS
    r.check_timeouts()
    r.disconnect(socks[Seat.S])
    assert r.claim_in_ms(Seat.N) == rooms.GRACE_MS
    clock["ms"] += rooms.GRACE_MS
    r.clocks = {s: 10**9 for s in r.clocks}
    r.act(sid[Seat.E], {"t": "claim"})
    v = r.view("x")
    assert v["phase"] == "active" and v["seats"]["S"]["out"] == "abandon"


def test_multi_rematch_rotates(clock):
    m, r, sid = multi(clock, 3)
    for s in list(sid):
        if r.is_over:
            break
        r.act(sid[s], {"t": "resign"})
    assert r.is_over
    for s in sid:
        r.act(sid[s], {"t": "rematch"})
    new = m.get(r.rematch_id)
    assert new.seat_of(sid[Seat.N]) == Seat.E
    assert new.seat_of(sid[Seat.E]) == Seat.S
    assert new.seat_of(sid[Seat.S]) == Seat.N


def test_preview_moves_only_when_waiting(clock):
    _, r = started(clock)
    place_both(r)
    n, s_ = r.view("sid-N"), r.view("sid-S")
    assert n["legal"] and not n["preview"]          # N to move: white hints
    assert not s_["legal"] and s_["preview"]        # S waiting: grey hints on demand
    assert {"x": 4, "y": 7} in s_["preview"]
    assert not r.view("spectator")["preview"]


def test_game_ends_at_first_goal_multi(clock):
    """With 3-4 players the first one to reach the goal ends the game for everyone."""
    _, r, sid = multi(clock, 3)
    r.act(sid[Seat.N], {"t": "place", "x": 4, "y": 0})
    r.act(sid[Seat.E], {"t": "place", "x": 8, "y": 4})
    r.act(sid[Seat.S], {"t": "place", "x": 1, "y": 8})
    # S walks up column 1; N and E shuffle
    for _ in range(40):
        v = r.view("x")
        if v["phase"] != "active":
            break
        seat = Seat(v["turn"])
        p = v["seats"][seat.value]["pawn"]
        if seat == Seat.S:
            to = {"x": p["x"], "y": p["y"] - 1}
        elif seat == Seat.N:
            to = {"x": 5 if p["x"] == 4 else 4, "y": 0}
        else:
            to = {"x": 8, "y": 5 if p["y"] == 4 else 4}
        r.act(sid[seat], {"t": "move", **to})
    v = r.view("x")
    assert v["phase"] == "finished" and v["result"] == {"winner": "S", "reason": "goal"}
    for seat in (Seat.N, Seat.E):
        with pytest.raises(GameError):
            r.act(sid[seat], {"t": "wall", "x": 0, "y": 3, "o": "H"})


def test_free_game_clock_counts_up_and_never_flags(clock):
    m, r = started(clock, "libre")
    place_both(r)
    v = r.view("x")
    assert v["free"] and v["seats"]["N"]["clock_ms"] == 0
    clock["ms"] += 2 * 3600_000  # two hours thinking: no flag fall
    assert not r.check_timeouts() and r.next_deadline_ms() is None
    assert r.view("x")["seats"]["N"]["clock_ms"] == 2 * 3600_000
    r.act("sid-N", {"t": "move", "x": 4, "y": 1})
    assert r.clocks[Seat.N] == 2 * 3600_000  # time used, no increment
    clock["ms"] += 7_000
    assert r.view("x")["seats"]["S"]["clock_ms"] == 7_000
    assert r.view("x")["seats"]["N"]["clock_ms"] == 2 * 3600_000  # frozen while S thinks
    assert rooms.category("libre") == "sin reloj" and rooms.tc_label("libre") == "Libre"
