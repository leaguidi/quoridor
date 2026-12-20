from __future__ import annotations

from dataclasses import replace

from .moves import legal_pawn_moves
from .graph import _in_bounds
from .enums import Phase, Seat
from .types import Pos, Wall
from .state import GameState, PawnState, PlayerState
from .graph import walls_to_set, has_path_to_goal
from .walls import wall_in_bounds, wall_overlaps, wall_crosses, add_wall_to_set
from .actions import Action, PlacePawn, MovePawn, PlaceWall


# players_count -> (seats in turn order, walls per player). Turn order is clockwise.
SETUPS: dict[int, tuple[list[Seat], int]] = {
    2: ([Seat.N, Seat.S], 10),
    3: ([Seat.N, Seat.E, Seat.S], 7),
    4: ([Seat.N, Seat.E, Seat.S, Seat.W], 5),
}

# Default start cell (center of the entry edge), used when placement times out.
CENTER_START: dict[Seat, Pos] = {
    Seat.N: Pos(4, 0),
    Seat.S: Pos(4, 8),
    Seat.E: Pos(8, 4),
    Seat.W: Pos(0, 4),
}


def initial_state(players_count: int) -> GameState:
    if players_count not in SETUPS:
        raise ValueError("players_count must be 2, 3 or 4")
    seats, walls = SETUPS[players_count]
    seats = list(seats)

    players = {
        seat: PlayerState(
            seat=seat,
            pawn=PawnState(status="offboard", pos=None),
            walls_left=walls,
        )
        for seat in seats
    }

    return GameState(
        phase=Phase.PLACING,
        turn_index=0,
        seats=seats,
        players=players,
        walls=[],
    )

def current_seat(state: GameState) -> Seat:
    return state.seats[state.turn_index]

def active_seats(state: GameState) -> list[Seat]:
    """Seats still in the game, in turn order."""
    return [s for s in state.seats if s not in state.eliminated]

def _advance_turn(state: GameState) -> GameState:
    n = len(state.seats)
    i = state.turn_index
    for _ in range(n):
        i = (i + 1) % n
        if state.seats[i] not in state.eliminated:
            return replace(state, turn_index=i)
    return state

def _first_active_index(state: GameState) -> int:
    for i, s in enumerate(state.seats):
        if s not in state.eliminated:
            return i
    return 0

def validate_place_wall(state: GameState, seat: Seat, wall: Wall) -> None:
    """
    Raises ValueError with a reason string if invalid.
    Only valid in ACTIVE phase.
    """
    if state.phase != Phase.ACTIVE:
        raise ValueError("phase_restriction")

    if seat != current_seat(state):
        raise ValueError("not_your_turn")

    player = state.players[seat]
    if player.walls_left <= 0:
        raise ValueError("no_walls_left")

    if not wall_in_bounds(wall):
        raise ValueError("wall_out_of_bounds")

    ws = walls_to_set(state.walls)

    if wall_overlaps(wall, ws):
        raise ValueError("wall_overlap")

    if wall_crosses(wall, ws):
        raise ValueError("wall_cross")

    ws2 = add_wall_to_set(wall, ws)

    # Must preserve at least one path for every onboard player
    for p in state.players.values():
        if p.pawn.status != "onboard" or p.pawn.pos is None:
            # In ACTIVE, this shouldn't happen, but keep it safe.
            continue
        if not has_path_to_goal(p.pawn.pos, p.seat, ws2):
            raise ValueError("wall_blocks_path")

def apply_place_wall(state: GameState, seat: Seat, wall: Wall) -> GameState:
    validate_place_wall(state, seat, wall)

    player = state.players[seat]
    new_player = replace(player, walls_left=player.walls_left - 1)

    new_players = dict(state.players)
    new_players[seat] = new_player

    new_walls = list(state.walls)
    new_walls.append(wall)

    return _advance_turn(
        replace(state, players=new_players, walls=new_walls)
    )

def _is_entry_edge(seat: Seat, pos: Pos) -> bool:
    if seat == Seat.N:
        return pos.y == 0
    if seat == Seat.S:
        return pos.y == 8
    if seat == Seat.W:
        return pos.x == 0
    if seat == Seat.E:
        return pos.x == 8
    return False

def _is_corner(pos: Pos) -> bool:
    return pos.x in (0, 8) and pos.y in (0, 8)

def entry_cells(state: GameState, seat: Seat) -> list[Pos]:
    """Cells where `seat` may start. With 3-4 players corners are excluded
    (they belong to two entry edges and placement is hidden)."""
    cells = [Pos(x, y) for y in range(9) for x in range(9) if _is_entry_edge(seat, Pos(x, y))]
    if len(state.seats) > 2:
        cells = [c for c in cells if not _is_corner(c)]
    return cells

def _all_pawns_onboard(state: GameState) -> bool:
    return all(
        p.pawn.status == "onboard" and p.pawn.pos is not None
        for s, p in state.players.items() if s not in state.eliminated
    )

def _occupied_positions(state: GameState) -> set[tuple[int, int]]:
    occ = set()
    for p in state.players.values():
        if p.pawn.status == "onboard" and p.pawn.pos:
            occ.add((p.pawn.pos.x, p.pawn.pos.y))
    return occ

def validate_place_pawn(state: GameState, seat: Seat, pos: Pos) -> None:
    # Placement is simultaneous: no turn check, every offboard pawn may place.
    if state.phase != Phase.PLACING:
        raise ValueError("phase_restriction")

    if seat not in state.players:
        raise ValueError("unknown_seat")

    player = state.players[seat]
    if player.pawn.status != "offboard":
        raise ValueError("pawn_already_placed")

    if not _in_bounds(pos):
        raise ValueError("out_of_bounds")

    if not _is_entry_edge(seat, pos):
        raise ValueError("invalid_entry_edge")

    if len(state.seats) > 2 and _is_corner(pos):
        raise ValueError("corner_not_allowed")

    if (pos.x, pos.y) in _occupied_positions(state):
        raise ValueError("cell_occupied")

def apply_place_pawn(state: GameState, seat: Seat, pos: Pos) -> GameState:
    validate_place_pawn(state, seat, pos)

    player = state.players[seat]
    new_player = replace(
        player,
        pawn=PawnState(status="onboard", pos=pos),
    )

    new_players = dict(state.players)
    new_players[seat] = new_player

    new_state = replace(state, players=new_players)

    return _maybe_start(new_state)

def _maybe_start(state: GameState) -> GameState:
    # If everyone is onboard, transition to ACTIVE; the first (active) seat moves first.
    if state.phase == Phase.PLACING and _all_pawns_onboard(state):
        return replace(state, phase=Phase.ACTIVE, turn_index=_first_active_index(state))
    return state

def default_start(state: GameState, seat: Seat) -> Pos:
    """Center of the entry edge, or the free entry cell closest to it."""
    occ = _occupied_positions(state)
    center = CENTER_START[seat]
    cells = sorted(entry_cells(state, seat), key=lambda c: abs(c.x - center.x) + abs(c.y - center.y))
    for c in cells:
        if (c.x, c.y) not in occ:
            return c
    raise ValueError("no_free_entry_cell")

def auto_place_missing(state: GameState) -> GameState:
    """Placement timer expired: every pawn still offboard starts at the center of its edge."""
    if state.phase != Phase.PLACING:
        raise ValueError("phase_restriction")
    for seat in state.seats:
        p = state.players[seat]
        if seat in state.eliminated or p.pawn.status != "offboard":
            continue
        state = apply_place_pawn(state, seat, default_start(state, seat))
    return state

def validate_move_pawn(state: GameState, seat: Seat, to: Pos) -> None:
    if state.phase != Phase.ACTIVE:
        raise ValueError("phase_restriction")

    if seat != current_seat(state):
        raise ValueError("not_your_turn")

    player = state.players[seat]
    if player.pawn.status != "onboard" or player.pawn.pos is None:
        raise ValueError("pawn_not_onboard")

    ws = walls_to_set(state.walls)
    legal = legal_pawn_moves(player.pawn.pos, state.players, ws)

    if not any(d.x == to.x and d.y == to.y for d in legal):
        raise ValueError("illegal_move")

def _check_winner_seat(state: GameState) -> Seat | None:
    # winner if pawn on goal edge
    for seat, p in state.players.items():
        if p.pawn.status != "onboard" or p.pawn.pos is None:
            continue
        pos = p.pawn.pos
        if seat == Seat.N and pos.y == 8:
            return seat
        if seat == Seat.S and pos.y == 0:
            return seat
        if seat == Seat.E and pos.x == 0:
            return seat
        if seat == Seat.W and pos.x == 8:
            return seat
    return None

def apply_move_pawn(state: GameState, seat: Seat, to: Pos) -> GameState:
    validate_move_pawn(state, seat, to)

    player = state.players[seat]
    new_player = replace(player, pawn=PawnState(status="onboard", pos=to))

    new_players = dict(state.players)
    new_players[seat] = new_player

    new_state = replace(state, players=new_players)

    winner = _check_winner_seat(new_state)
    if winner is not None:
        # Game over: record the winner and keep the turn on the winning seat.
        return replace(new_state, phase=Phase.FINISHED, winner=winner, end_reason="goal")

    return _advance_turn(new_state)

def _assert_not_over(state: GameState) -> None:
    if state.phase in (Phase.FINISHED, Phase.ABORTED):
        raise ValueError("game_over")

def eliminate(state: GameState, seat: Seat, reason: str) -> GameState:
    """Take `seat` out of the game (timeout, resign, abandon). Its pawn leaves the
    board; its walls stay. If only one player remains, that player wins with `reason`."""
    _assert_not_over(state)
    if seat not in state.players:
        raise ValueError("unknown_seat")
    if seat in state.eliminated:
        raise ValueError("already_eliminated")
    was_turn = state.phase == Phase.ACTIVE and current_seat(state) == seat
    players = dict(state.players)
    players[seat] = replace(players[seat], pawn=PawnState(status="out", pos=None))
    state = replace(state, players=players, eliminated=tuple(state.eliminated) + (seat,))
    remaining = active_seats(state)
    if len(remaining) == 1:
        return replace(state, phase=Phase.FINISHED, winner=remaining[0], end_reason=reason)
    if state.phase == Phase.PLACING:
        return _maybe_start(state)
    if was_turn:
        state = _advance_turn(state)
    return state

def finish_game(state: GameState, winner: Seat, reason: str) -> GameState:
    """End the game with a winner for a non-board reason (timeout, resign, abandon)."""
    _assert_not_over(state)
    if winner not in state.players:
        raise ValueError("unknown_seat")
    return replace(state, phase=Phase.FINISHED, winner=winner, end_reason=reason)

def abort_game(state: GameState, reason: str) -> GameState:
    """Cancel the game without a winner (e.g. placement_timeout)."""
    _assert_not_over(state)
    return replace(state, phase=Phase.ABORTED, winner=None, end_reason=reason)

def apply_action(state: GameState, seat: Seat, action: Action) -> GameState:
    if isinstance(action, PlacePawn):
        return apply_place_pawn(state, seat, action.to)
    if isinstance(action, MovePawn):
        return apply_move_pawn(state, seat, action.to)
    if isinstance(action, PlaceWall):
        return apply_place_wall(state, seat, action.wall)
    raise ValueError("unknown_action")
