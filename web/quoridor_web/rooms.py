"""Live game rooms (2, 3 or 4 players): seats, server-authoritative clocks, timers, broadcasting.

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
    SETUPS,
    abort_game,
    active_seats,
    apply_move_pawn,
    apply_place_pawn,
    apply_place_wall,
    auto_place_missing,
    current_seat,
    eliminate,
    entry_cells,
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
    "libre": (0, 0),  # no limit: each clock counts UP (time used), nobody loses on time
}
FREE_TC = "libre"
PLAYER_COUNTS = (2, 3, 4)


def tc_label(tc: str) -> str:
    return "Libre" if tc == FREE_TC else tc


def category(tc: str) -> str:
    if tc == FREE_TC:
        return "sin reloj"
    base, inc = TIME_CONTROLS[tc]
    est = base + 40 * inc  # lichess-style estimated duration
    if est < 180:
        return "bullet"
    if est < 480:
        return "blitz"
    return "rápida"


PLACEMENT_MS = 20_000  # global placement timer (RULES.md); then pawns start at the center
GRACE_MS = 30_000  # disconnected this long -> the others may claim
WAITING_LEAVE_MS = 15_000  # a joined player gone this long before the start is removed
ENDED_TTL_S = 2 * 3600
WAITING_TTL_S = 2 * 3600


def now_ms() -> int:
    return int(time.monotonic() * 1000)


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
    "corner_not_allowed": "Con más de 2 jugadores no se puede arrancar en una esquina.",
    "pawn_already_placed": "Ya colocaste tu peón.",
    "cell_occupied": "Casilla ocupada.",
    "phase_restriction": "Esa acción no está permitida ahora.",
    "game_over": "La partida terminó.",
    "already_eliminated": "Ya estás fuera de la partida.",
    "pawn_not_onboard": "Ya estás fuera de la partida.",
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
        n_players: int,
        public: bool,
        on_rematch: Callable[["Room"], "Room"],
        creator_color: str = "random",
    ) -> None:
        if n_players not in PLAYER_COUNTS:
            raise GameError("Cantidad de jugadores inválida.")
        self.id = rid
        self.tc = tc
        self.n = n_players
        self.seats: list[Seat] = list(SETUPS[n_players][0])
        self.walls_each = SETUPS[n_players][1]
        base, inc = TIME_CONTROLS[tc]
        self.base_ms = base * 1000
        self.inc_ms = inc * 1000
        self.free = tc == FREE_TC  # clocks hold time USED and only go up
        self.public = public
        self.creator_color = creator_color
        self.created_at = time.time()
        self.ended_at: Optional[float] = None
        self.cancelled = False

        self.joined: list[Player] = []  # join order, before seats are assigned
        self.players: dict[Seat, Player] = {}
        self.state: Optional[GameState] = None
        self.clocks: dict[Seat, int] = {s: self.base_ms for s in self.seats}
        self.turn_started_ms: Optional[int] = None
        self.placement_deadline_ms: Optional[int] = None
        self.history: list[dict[str, Any]] = []
        self.out_reasons: dict[Seat, str] = {}

        self.sockets: dict[Any, str] = {}  # websocket -> session id
        self.gone_since: dict[str, int] = {}  # sid -> when its last socket closed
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

    def seat_of(self, sid: Optional[str]) -> Optional[Seat]:
        for seat, p in self.players.items():
            if p.sid == sid:
                return seat
        return None

    def has_joined(self, sid: Optional[str]) -> bool:
        return any(p.sid == sid for p in self.joined)

    def names(self) -> list[str]:
        if self.players:
            return [self.players[s].name for s in self.seats if s in self.players]
        return [p.name for p in self.joined]

    def sid_connected(self, sid: str) -> bool:
        return sid in self.sockets.values()

    def is_connected(self, seat: Seat) -> bool:
        p = self.players.get(seat)
        return p is not None and self.sid_connected(p.sid)

    def _is_out(self, seat: Seat) -> bool:
        return self.state is not None and seat in self.state.eliminated

    def _running_seat(self) -> Optional[Seat]:
        if self.state is not None and self.state.phase == Phase.ACTIVE and self.turn_started_ms is not None:
            return current_seat(self.state)
        return None

    def clock_now(self, seat: Seat, t: Optional[int] = None) -> int:
        t = now_ms() if t is None else t
        ms = self.clocks[seat]
        if self._running_seat() == seat:
            ms += (t - self.turn_started_ms) if self.free else -(t - self.turn_started_ms)
        return max(0, ms)

    # ---------- lifecycle ----------
    def join(self, sid: str, name: str) -> None:
        if self.cancelled or self.state is not None:
            raise GameError("La partida ya empezó.")
        if self.has_joined(sid):
            raise GameError("Ya estás en esta partida.")
        if len(self.joined) >= self.n:
            raise GameError("La partida está completa.")
        self.joined.append(Player(sid=sid, name=name))
        self.gone_since.pop(sid, None)
        if len(self.joined) == self.n:
            self._assign_seats()
            self._start_placing()

    def _assign_seats(self) -> None:
        if self.n == 2 and self.creator_color in ("N", "S"):
            first = Seat(self.creator_color)
            second = Seat.S if first == Seat.N else Seat.N
            self.players = {first: self.joined[0], second: self.joined[1]}
        else:
            order = list(self.seats)
            random.shuffle(order)
            self.players = dict(zip(order, self.joined))

    def _start_placing(self) -> None:
        self.state = initial_state(self.n)
        self.placement_deadline_ms = now_ms() + PLACEMENT_MS

    def _on_start(self, t: int) -> None:
        """Placement done: positions are revealed and recorded; first clock starts."""
        for s in self.seats:
            ps = self.state.players[s]
            if ps.pawn.status == "onboard" and ps.pawn.pos:
                p = ps.pawn.pos
                self.history.append({"seat": s.value, "kind": "place", "x": p.x, "y": p.y,
                                     "san": notation.square(p.x, p.y)})
        self.placement_deadline_ms = None
        self.turn_started_ms = t

    def _end(self) -> None:
        self.turn_started_ms = None
        self.placement_deadline_ms = None
        self.ended_at = time.time()

    def _eliminate(self, seat: Seat, reason: str, t: Optional[int] = None) -> None:
        t = now_ms() if t is None else t
        running = self._running_seat()
        if running is not None:  # freeze the running clock at t
            self.clocks[running] = self.clock_now(running, t)
        was_placing = self.state.phase == Phase.PLACING
        self.state = eliminate(self.state, seat, reason)
        self.out_reasons[seat] = reason
        self.history.append({"seat": seat.value, "kind": "out", "reason": reason, "san": "✕"})
        if self.is_over:
            self._end()
        elif self.state.phase == Phase.ACTIVE:
            if was_placing:
                self._on_start(t)
            else:
                self.turn_started_ms = t  # whoever is to move now (re)starts at t

    def check_timeouts(self) -> bool:
        """Apply placement timeout / flag fall / waiting leavers. Returns True if state changed."""
        t = now_ms()
        if self.state is None:
            if self.cancelled:
                return False
            gone = [p for p in self.joined[1:]
                    if not self.sid_connected(p.sid)
                    and p.sid in self.gone_since and t - self.gone_since[p.sid] >= WAITING_LEAVE_MS]
            for p in gone:
                self.joined.remove(p)
            return bool(gone)
        if self.is_over:
            return False
        if self.state.phase == Phase.PLACING and self.placement_deadline_ms is not None:
            if t >= self.placement_deadline_ms:
                self.state = auto_place_missing(self.state)
                self._on_start(t)
                return True
        running = self._running_seat()
        if running is not None and not self.free and self.clock_now(running, t) <= 0:
            self._eliminate(running, "timeout", t)
            self.clocks[running] = 0
            return True
        return False

    def next_deadline_ms(self) -> Optional[int]:
        """Next instant at which something may change without player input."""
        cands = []
        if self.state is None:
            if not self.cancelled:
                for p in self.joined[1:]:
                    if p.sid in self.gone_since and not self.sid_connected(p.sid):
                        cands.append(self.gone_since[p.sid] + WAITING_LEAVE_MS)
            return min(cands) if cands else None
        if self.is_over:
            return None
        if self.state.phase == Phase.PLACING and self.placement_deadline_ms is not None:
            cands.append(self.placement_deadline_ms)
        running = self._running_seat()
        if running is not None and not self.free:
            cands.append(self.turn_started_ms + self.clocks[running])
        t = now_ms()
        for seat, p in self.players.items():
            since = self.gone_since.get(p.sid)
            if since is not None and not self._is_out(seat) and t < since + GRACE_MS:
                cands.append(since + GRACE_MS)  # so "claim" shows up on time
        return min(cands) if cands else None

    # ---------- player actions ----------
    def act(self, sid: str, msg: dict[str, Any]) -> None:
        if self.check_timeouts():
            return
        kind = msg.get("t")

        if self.state is None:
            if kind == "cancel" and self.joined and self.joined[0].sid == sid and not self.cancelled:
                self.cancelled = True
                self.ended_at = time.time()
                return
            if kind == "leave" and self.has_joined(sid) and self.joined[0].sid != sid:
                self.joined = [p for p in self.joined if p.sid != sid]
                return
            raise GameError("Esperando jugadores." if self.has_joined(sid) else "No estás en esta partida.")

        seat = self.seat_of(sid)
        if seat is None:
            raise GameError("Estás mirando la partida como espectador.")

        if kind == "rematch":
            self._rematch(seat)
            return
        if self.is_over:
            raise GameError("La partida terminó.")
        if kind == "resign":
            self._resign(seat)
            return
        if kind == "claim":
            self._claim(seat)
            return

        try:
            if kind == "place":
                self.state = apply_place_pawn(self.state, seat, _pos(msg))
                if self.state.phase == Phase.ACTIVE:
                    self._on_start(now_ms())
            elif kind == "move":
                to = _pos(msg)
                self._move_or_wall(seat, lambda st: apply_move_pawn(st, seat, to),
                                   {"kind": "move", "x": to.x, "y": to.y, "san": notation.square(to.x, to.y)})
            elif kind == "wall":
                w = _wall(msg)
                self._move_or_wall(seat, lambda st: apply_place_wall(st, seat, w),
                                   {"kind": "wall", "x": w.x, "y": w.y, "o": w.o,
                                    "san": notation.wall(w.x, w.y, w.o)})
            else:
                raise GameError("Acción desconocida.")
        except ValueError as e:
            raise GameError(ENGINE_ERRORS.get(str(e), "Acción inválida.")) from None

    def _move_or_wall(self, seat: Seat, apply: Callable[[GameState], GameState], entry: dict) -> None:
        if self.state.phase != Phase.ACTIVE:
            raise ValueError("phase_restriction")
        if current_seat(self.state) != seat:
            raise ValueError("not_your_turn")
        t = now_ms()
        left = self.clock_now(seat, t)
        if left <= 0 and not self.free:
            self.check_timeouts()
            return
        new_state = apply(self.state)  # raises ValueError if illegal: no time charged
        self.state = new_state
        finished = new_state.phase == Phase.FINISHED
        self.clocks[seat] = left if finished else left + self.inc_ms  # no increment on the winning move
        self.history.append({**entry, "seat": seat.value, "clock_ms": self.clocks[seat]})
        if finished:
            self._end()
        else:
            self.turn_started_ms = t

    def _resign(self, seat: Seat) -> None:
        if self.n == 2 and self.state.phase == Phase.PLACING:
            self.state = abort_game(self.state, "cancelled")  # nothing was played yet
            self._end()
            return
        try:
            self._eliminate(seat, "resign")
        except ValueError as e:
            raise GameError(ENGINE_ERRORS.get(str(e), "No se puede abandonar.")) from None

    def _claimable(self, seat: Seat, t: int) -> list[tuple[Seat, int]]:
        """(opponent, ms left until claimable) for every active opponent who is disconnected."""
        out = []
        for opp, p in self.players.items():
            if opp == seat or self._is_out(opp) or self.sid_connected(p.sid):
                continue
            since = self.gone_since.get(p.sid)
            if since is not None:
                out.append((opp, max(0, since + GRACE_MS - t)))
        return out

    def claim_in_ms(self, seat: Optional[Seat]) -> Optional[int]:
        """Ms until `seat` may claim over disconnected opponents (None = nothing to claim)."""
        if seat is None or self.state is None or self.is_over or self._is_out(seat):
            return None
        c = self._claimable(seat, now_ms())
        return min(ms for _, ms in c) if c else None

    def _claim(self, seat: Seat) -> None:
        if self._is_out(seat):
            raise GameError("Ya estás fuera de la partida.")
        t = now_ms()
        ready = [opp for opp, ms in self._claimable(seat, t) if ms == 0]
        if not ready:
            raise GameError("Todavía no se puede reclamar.")
        for opp in ready:
            if self.is_over:
                break
            self._eliminate(opp, "abandon", t)

    def _rematch(self, seat: Seat) -> None:
        if not self.is_over or self.cancelled:
            raise GameError("La revancha se ofrece al terminar la partida.")
        if self.rematch_id is not None:
            return
        self.rematch_offers.add(seat)
        if len(self.rematch_offers) == len(self.players):
            self.rematch_id = self._on_rematch(self).id

    # ---------- connections ----------
    def connect(self, ws: Any, sid: str) -> None:
        self.sockets[ws] = sid
        self.gone_since.pop(sid, None)

    def disconnect(self, ws: Any) -> None:
        sid = self.sockets.pop(ws, None)
        if sid and not self.sid_connected(sid) and (self.seat_of(sid) or self.has_joined(sid)):
            self.gone_since[sid] = now_ms()

    # ---------- views ----------
    def view(self, sid: str) -> dict[str, Any]:
        t = now_ms()
        you = self.seat_of(sid)
        st = self.state
        seats: dict[str, Any] = {}
        for s in self.seats:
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
                "walls_left": ps.walls_left if ps else self.walls_each,
                "pawn": pawn,
                "placed": placed,
                "out": self.out_reasons.get(s),
                "clock_ms": self.clock_now(s, t),
            }

        turn = None
        legal: list[dict[str, int]] = []
        preview_moves: list[dict[str, int]] = []
        entry: list[dict[str, int]] = []
        if st is not None and st.phase == Phase.ACTIVE:
            turn = current_seat(st).value
            me = st.players[you].pawn.pos if you is not None else None
            if me is not None:
                mine = [{"x": p.x, "y": p.y}
                        for p in legal_pawn_moves(me, st.players, walls_to_set(st.walls))]
                if current_seat(st) == you:
                    legal = mine
                else:
                    preview_moves = mine  # shown in grey when you click your pawn while waiting
        if st is not None and st.phase == Phase.PLACING and you is not None \
                and st.players[you].pawn.status == "offboard":
            entry = [{"x": c.x, "y": c.y} for c in entry_cells(st, you)]

        result = None
        if self.is_over:
            result = {
                "winner": st.winner.value if st is not None and st.winner else None,
                "reason": "cancelled" if self.cancelled else (st.end_reason if st else None),
            }

        running = self._running_seat()
        return {
            "t": "state",
            "id": self.id,
            "tc": self.tc,
            "free": self.free,
            "category": category(self.tc),
            "n": self.n,
            "order": [s.value for s in self.seats],
            "phase": self.phase,
            "you": you.value if you else None,
            "joined": self.has_joined(sid),
            "creator": bool(self.joined) and self.joined[0].sid == sid,
            "waiting": [p.name for p in self.joined] if st is None else None,
            "seats": seats,
            "turn": turn,
            "running": running.value if running else None,
            "walls": [{"x": w.x, "y": w.y, "o": w.o} for w in (st.walls if st else [])],
            "legal": legal,
            "preview": preview_moves,
            "entry": entry,
            "placement_ms": (max(0, self.placement_deadline_ms - t)
                             if self.placement_deadline_ms is not None and not self.is_over else None),
            "claim_ms": self.claim_in_ms(you),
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

    def create(self, tc: str, sid: str, name: str, color: str = "random", public: bool = True,
               n_players: int = 2) -> Room:
        if tc not in TIME_CONTROLS:
            raise GameError("Ritmo inválido.")
        room = Room(self._new_id(), tc, n_players, public, self._rematch, creator_color=color)
        room.join(sid, name)
        self.rooms[room.id] = room
        return room

    def _rematch(self, old: Room) -> Room:
        """Same players; everyone moves one seat clockwise (2 players: colors swap)."""
        room = Room(self._new_id(), old.tc, old.n, old.public, self._rematch)
        seats = old.seats
        room.joined = [old.players[s] for s in seats]
        room.players = {seats[(i + 1) % len(seats)]: old.players[s] for i, s in enumerate(seats)}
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
