"""Live game rooms: seats, server-authoritative clocks, timers and broadcasting.

Everything lives in memory in a single process (run uvicorn with ONE worker).
Persistence (Postgres) comes with accounts and ratings.
"""
from __future__ import annotations

import asyncio
import logging
import random
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from quoridor.engine import (
    abort_game,
    apply_move_pawn,
    apply_place_pawn,
    apply_place_wall,
    current_seat,
    finish_game,
    initial_state,
)
from quoridor.enums import Phase, Seat
from quoridor.graph import walls_to_set
from quoridor.moves import legal_pawn_moves
from quoridor.state import GameState
from quoridor.types import Pos, Wall

from . import notation

log = logging.getLogger(__name__)

# key -> (base seconds, increment seconds), same spirit as lichess
TIME_CONTROLS: dict[str, tuple[int, int]] = {
    "1+0": (60, 0),
    "3+0": (180, 0),
    "3+2": (180, 2),
    "5+0": (300, 0),
    "5+3": (300, 3),
    "10+0": (600, 0),
    "10+5": (600, 5),
}


def category(tc: str) -> str:
    base, inc = TIME_CONTROLS[tc]
    est = base + 40 * inc  # lichess-style estimated duration
    if est < 180:
        return "bullet"
    if est < 480:
        return "blitz"
    return "rápida"


PLACEMENT_MS = 20_000  # global placement timer (RULES.md)
GRACE_MS = 30_000  # disconnected this long -> opponent may claim the win
SEATS = (Seat.N, Seat.S)  # 2-player MVP
ENDED_TTL_S = 2 * 3600
WAITING_TTL_S = 2 * 3600


def now_ms() -> int:
    return int(time.monotonic() * 1000)


def other(seat: Seat) -> Seat:
    return Seat.S if seat == Seat.N else Seat.N


class GameError(Exception):
    """Message shown to the player (Spanish)."""


ENGINE_ERRORS = {
    "not_your_turn": "No es tu turno.",
    "illegal_move": "Movimiento ilegal.",
    "no_walls_left": "No te quedan paredes.",
    "wall_out_of_bounds": "Pared fuera del tablero.",
    "wall_overlap": "Esa pared se superpone con otra.",
    "wall_cross": "Esa pared cruza otra.",
    "wall_blocks_path": "Esa pared encierra a un jugador: siempre tiene que quedar un camino.",
    "invalid_entry_edge": "Tenés que colocar el peón en tu primera fila.",
    "pawn_already_placed": "Ya colocaste tu peón.",
    "cell_occupied": "Casilla ocupada.",
    "phase_restriction": "Esa acción no está permitida ahora.",
    "game_over": "La partida terminó.",
}


@dataclass
class Player:
    sid: str
    name: str


class Room:
    def __init__(
        self,
        rid: str,
        tc: str,
        public: bool,
        on_rematch: Callable[["Room"], "Room"],
    ) -> None:
        self.id = rid
        self.tc = tc
        base, inc = TIME_CONTROLS[tc]
        self.base_ms = base * 1000
        self.inc_ms = inc * 1000
        self.public = public
        self.created_at = time.time()
        self.ended_at: Optional[float] = None
        self.cancelled = False

        self.players: dict[Seat, Player] = {}
        self.state: Optional[GameState] = None
        self.clocks: dict[Seat, int] = {s: self.base_ms for s in SEATS}
        self.turn_started_ms: Optional[int] = None
        self.placement_deadline_ms: Optional[int] = None
        self.history: list[dict[str, Any]] = []

        self.sockets: dict[Any, str] = {}  # websocket -> session id
        self.disconnected_since: dict[Seat, Optional[int]] = {s: None for s in SEATS}
        self.rematch_offers: set[Seat] = set()
        self.rematch_id: Optional[str] = None
        self._on_rematch = on_rematch

        self.lock = asyncio.Lock()
        self._timer: Optional[asyncio.Task] = None

    # ---------- basic queries ----------
    @property
    def phase(self) -> str:
        if self.cancelled:
            return "aborted"
        if self.state is None:
            return "waiting"
        return self.state.phase.value

    @property
    def is_over(self) -> bool:
        return self.phase in ("finished", "aborted")

    def seat_of(self, sid: str) -> Optional[Seat]:
        for seat, p in self.players.items():
            if p.sid == sid:
                return seat
        return None

    def is_connected(self, seat: Seat) -> bool:
        p = self.players.get(seat)
        return p is not None and p.sid in self.sockets.values()

    def _running_seat(self) -> Optional[Seat]:
        if self.state is not None and self.state.phase == Phase.ACTIVE and self.turn_started_ms is not None:
            return current_seat(self.state)
        return None

    def clock_now(self, seat: Seat, t: Optional[int] = None) -> int:
        t = now_ms() if t is None else t
        ms = self.clocks[seat]
        if self._running_seat() == seat:
            ms -= t - self.turn_started_ms
        return max(0, ms)

    # ---------- lifecycle ----------
    def add_player(self, seat: Seat, sid: str, name: str) -> None:
        self.players[seat] = Player(sid=sid, name=name)

    def join(self, sid: str, name: str) -> Seat:
        if self.cancelled or self.state is not None:
            raise GameError("La partida ya empezó.")
        if self.seat_of(sid) is not None:
            raise GameError("Ya estás en esta partida.")
        free = [s for s in SEATS if s not in self.players]
        if not free:
            raise GameError("La partida está completa.")
        seat = free[0]
        self.add_player(seat, sid, name)
        if len(self.players) == len(SEATS):
            self._start_placing()
        return seat

    def _start_placing(self) -> None:
        self.state = initial_state(len(SEATS))
        self.placement_deadline_ms = now_ms() + PLACEMENT_MS

    def _end(self) -> None:
        """Freeze clocks once the game is over."""
        t = now_ms()
        running = self._running_seat()
        if running is not None:
            self.clocks[running] = self.clock_now(running, t)
        self.turn_started_ms = None
        self.placement_deadline_ms = None
        self.ended_at = time.time()

    def check_timeouts(self) -> bool:
        """Apply placement timeout / flag fall. Returns True if state changed."""
        if self.state is None or self.is_over:
            return False
        t = now_ms()
        if self.state.phase == Phase.PLACING and self.placement_deadline_ms is not None:
            if t >= self.placement_deadline_ms:
                self.state = abort_game(self.state, "placement_timeout")
                self._end()
                return True
        running = self._running_seat()
        if running is not None and self.clock_now(running, t) <= 0:
            self.clocks[running] = 0
            self.turn_started_ms = None
            self.state = finish_game(self.state, other(running), "timeout")
            self._end()
            return True
        return False

    def next_deadline_ms(self) -> Optional[int]:
        """Next instant at which something may change without player input."""
        if self.state is None or self.is_over:
            return None
        cands = []
        if self.state.phase == Phase.PLACING and self.placement_deadline_ms is not None:
            cands.append(self.placement_deadline_ms)
        running = self._running_seat()
        if running is not None:
            cands.append(self.turn_started_ms + self.clocks[running])
        for since in self.disconnected_since.values():
            if since is not None and now_ms() < since + GRACE_MS:
                cands.append(since + GRACE_MS)  # so "claim win" shows up on time
        return min(cands) if cands else None

    # ---------- player actions ----------
    def act(self, sid: str, msg: dict[str, Any]) -> None:
        if self.check_timeouts():
            return
        kind = msg.get("t")
        seat = self.seat_of(sid)

        if kind == "cancel":
            if seat is None or self.state is not None or self.cancelled:
                raise GameError("No se puede cancelar.")
            self.cancelled = True
            self.ended_at = time.time()
            return

        if seat is None:
            raise GameError("Estás mirando la partida como espectador.")

        if kind == "rematch":
            self._rematch(seat)
            return
        if kind == "resign":
            self._resign(seat)
            return
        if kind == "claim":
            self._claim(seat)
            return

        if self.state is None:
            raise GameError("Esperando rival.")
        if self.is_over:
            raise GameError("La partida terminó.")

        try:
            if kind == "place":
                self._place(seat, _pos(msg))
            elif kind == "move":
                self._move_or_wall(seat, lambda st: apply_move_pawn(st, seat, _pos(msg)),
                                   lambda: {"kind": "move", "x": msg["x"], "y": msg["y"],
                                            "san": notation.square(int(msg["x"]), int(msg["y"]))})
            elif kind == "wall":
                w = _wall(msg)
                self._move_or_wall(seat, lambda st: apply_place_wall(st, seat, w),
                                   lambda: {"kind": "wall", "x": w.x, "y": w.y, "o": w.o,
                                            "san": notation.wall(w.x, w.y, w.o)})
            else:
                raise GameError("Acción desconocida.")
        except ValueError as e:
            raise GameError(ENGINE_ERRORS.get(str(e), "Acción inválida.")) from None

    def _place(self, seat: Seat, pos: Pos) -> None:
        self.state = apply_place_pawn(self.state, seat, pos)
        if self.state.phase == Phase.ACTIVE:
            # Positions are revealed now; record both placements in order.
            for s in SEATS:
                p = self.state.players[s].pawn.pos
                self.history.append({"seat": s.value, "kind": "place", "x": p.x, "y": p.y,
                                     "san": notation.square(p.x, p.y)})
            self.placement_deadline_ms = None
            self.turn_started_ms = now_ms()

    def _move_or_wall(self, seat: Seat, apply: Callable[[GameState], GameState],
                      entry: Callable[[], dict]) -> None:
        if self.state.phase != Phase.ACTIVE:
            raise ValueError("phase_restriction")
        if current_seat(self.state) != seat:
            raise ValueError("not_your_turn")
        t = now_ms()
        left = self.clock_now(seat, t)
        if left <= 0:
            self.check_timeouts()
            return
        new_state = apply(self.state)  # raises ValueError if illegal: no time charged
        self.state = new_state
        finished = new_state.phase == Phase.FINISHED
        self.clocks[seat] = left if finished else left + self.inc_ms  # no increment on the winning move
        e = entry()
        e.update(seat=seat.value, clock_ms=self.clocks[seat])
        self.history.append(e)
        if finished:
            self.turn_started_ms = None
            self._end()
        else:
            self.turn_started_ms = t

    def _resign(self, seat: Seat) -> None:
        if self.state is None or self.is_over:
            raise GameError("No hay partida en curso.")
        if self.state.phase == Phase.PLACING:
            self.state = abort_game(self.state, "cancelled")
        else:
            self.state = finish_game(self.state, other(seat), "resign")
        self._end()

    def claim_in_ms(self, seat: Seat) -> Optional[int]:
        """Ms until `seat` may claim the win over a disconnected opponent (None = n/a)."""
        if self.state is None or self.is_over:
            return None
        opp = other(seat)
        since = self.disconnected_since.get(opp)
        if since is None or self.is_connected(opp):
            return None
        return max(0, since + GRACE_MS - now_ms())

    def _claim(self, seat: Seat) -> None:
        left = self.claim_in_ms(seat)
        if left is None or left > 0:
            raise GameError("Todavía no podés reclamar la victoria.")
        if self.state.phase == Phase.PLACING:
            self.state = abort_game(self.state, "abandon")
        else:
            self.state = finish_game(self.state, seat, "abandon")
        self._end()

    def _rematch(self, seat: Seat) -> None:
        if not self.is_over or self.cancelled:
            raise GameError("La revancha se ofrece al terminar la partida.")
        if self.rematch_id is not None:
            return
        self.rematch_offers.add(seat)
        if len(self.rematch_offers) == len(SEATS):
            self.rematch_id = self._on_rematch(self).id

    # ---------- connections ----------
    def connect(self, ws: Any, sid: str) -> None:
        self.sockets[ws] = sid
        seat = self.seat_of(sid)
        if seat is not None:
            self.disconnected_since[seat] = None

    def disconnect(self, ws: Any) -> None:
        sid = self.sockets.pop(ws, None)
        seat = self.seat_of(sid) if sid else None
        if seat is not None and not self.is_connected(seat):
            self.disconnected_since[seat] = now_ms()

    # ---------- views ----------
    def view(self, sid: str) -> dict[str, Any]:
        t = now_ms()
        you = self.seat_of(sid)
        st = self.state
        seats: dict[str, Any] = {}
        for s in SEATS:
            pl = self.players.get(s)
            ps = st.players[s] if st else None
            placed = bool(ps and ps.pawn.status == "onboard" and ps.pawn.pos)
            pawn = None
            # During simultaneous placement only your own pawn is visible.
            if placed and (st.phase != Phase.PLACING or s == you):
                pawn = {"x": ps.pawn.pos.x, "y": ps.pawn.pos.y}
            seats[s.value] = {
                "name": pl.name if pl else None,
                "connected": self.is_connected(s),
                "walls_left": ps.walls_left if ps else (10 if len(SEATS) == 2 else 5),
                "pawn": pawn,
                "placed": placed,
                "clock_ms": self.clock_now(s, t),
            }

        turn = None
        legal: list[dict[str, int]] = []
        if st is not None and st.phase == Phase.ACTIVE:
            turn = current_seat(st).value
            if you is not None and current_seat(st) == you:
                me = st.players[you].pawn.pos
                legal = [{"x": p.x, "y": p.y}
                         for p in legal_pawn_moves(me, st.players, walls_to_set(st.walls))]

        result = None
        if self.phase in ("finished", "aborted"):
            result = {
                "winner": st.winner.value if st is not None and st.winner else None,
                "reason": "cancelled" if self.cancelled else (st.end_reason if st else None),
            }

        return {
            "t": "state",
            "id": self.id,
            "tc": self.tc,
            "category": category(self.tc),
            "phase": self.phase,
            "you": you.value if you else None,
            "seats": seats,
            "turn": turn,
            "running": (self._running_seat().value if self._running_seat() else None),
            "walls": [{"x": w.x, "y": w.y, "o": w.o} for w in (st.walls if st else [])],
            "legal": legal,
            "placement_ms": (max(0, self.placement_deadline_ms - t)
                             if self.placement_deadline_ms is not None and not self.is_over else None),
            "claim_ms": self.claim_in_ms(you) if you else None,
            "history": self.history,
            "result": result,
            "rematch": {"offered": sorted(s.value for s in self.rematch_offers), "id": self.rematch_id},
        }

    # ---------- broadcasting & timers ----------
    async def broadcast(self) -> None:
        for ws, sid in list(self.sockets.items()):
            try:
                await ws.send_json(self.view(sid))
            except Exception:  # dead socket; its handler will clean up
                self.sockets.pop(ws, None)

    def reschedule(self) -> None:
        if self._timer is not None and not self._timer.done():
            self._timer.cancel()
        self._timer = None
        deadline = self.next_deadline_ms()
        if deadline is None:
            return
        delay = max(0.0, (deadline - now_ms()) / 1000) + 0.01
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no loop (unit tests); timers are checked lazily on act()
            return
        self._timer = loop.create_task(self._fire(delay))

    async def _fire(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        async with self.lock:
            self._timer = None  # we are the timer; don't let reschedule cancel us
            self.check_timeouts()
            await self.broadcast()
            self.reschedule()


def _pos(msg: dict) -> Pos:
    try:
        x, y = int(msg["x"]), int(msg["y"])
    except (KeyError, TypeError, ValueError):
        raise GameError("Coordenadas inválidas.") from None
    if not (0 <= x <= 8 and 0 <= y <= 8):
        raise GameError("Fuera del tablero.")
    return Pos(x, y)


def _wall(msg: dict) -> Wall:
    try:
        x, y, o = int(msg["x"]), int(msg["y"]), str(msg["o"])
    except (KeyError, TypeError, ValueError):
        raise GameError("Pared inválida.") from None
    if o not in ("H", "V"):
        raise GameError("Pared inválida.")
    return Wall(x, y, o)


class RoomManager:
    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}

    def _new_id(self) -> str:
        while True:
            rid = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")
            if rid not in self.rooms:
                return rid

    def create(self, tc: str, sid: str, name: str, color: str, public: bool) -> Room:
        if tc not in TIME_CONTROLS:
            raise GameError("Ritmo inválido.")
        room = Room(self._new_id(), tc, public, self._rematch)
        seat = {"N": Seat.N, "S": Seat.S}.get(color) or random.choice(SEATS)
        room.add_player(seat, sid, name)
        self.rooms[room.id] = room
        return room

    def _rematch(self, old: Room) -> Room:
        room = Room(self._new_id(), old.tc, old.public, self._rematch)
        for seat, p in old.players.items():
            room.add_player(other(seat), p.sid, p.name)  # swap colors
        room._start_placing()
        self.rooms[room.id] = room
        room.reschedule()
        return room

    def get(self, rid: str) -> Optional[Room]:
        return self.rooms.get(rid)

    def open_challenges(self) -> list[Room]:
        return sorted(
            (r for r in self.rooms.values() if r.public and r.phase == "waiting"),
            key=lambda r: r.created_at, reverse=True,
        )

    def live_games(self) -> list[Room]:
        return sorted(
            (r for r in self.rooms.values() if r.phase in ("placing", "active")),
            key=lambda r: r.created_at, reverse=True,
        )

    def cleanup(self) -> int:
        t = time.time()
        dead = [
            rid for rid, r in self.rooms.items()
            if not r.sockets and (
                (r.ended_at is not None and t - r.ended_at > ENDED_TTL_S)
                or (r.phase == "waiting" and t - r.created_at > WAITING_TTL_S)
            )
        ]
        for rid in dead:
            del self.rooms[rid]
        return len(dead)
