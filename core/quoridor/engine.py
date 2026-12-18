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


def initial_state(players_count: int) -> GameState:
    if players_count == 2:
        seats = [Seat.N, Seat.S]
        walls = 10
    elif players_count == 4:
        seats = [Seat.N, Seat.E, Seat.S, Seat.W]
        walls = 5
    else:
        raise ValueError("players_count must be 2 or 4")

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

def _advance_turn(state: GameState) -> GameState:
    return replace(state, turn_index=(state.turn_index + 1) % len(state.seats))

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

def _all_pawns_onboard(state: GameState) -> bool:
    return all(
        p.pawn.status == "onboard" and p.pawn.pos is not None
        for p in state.players.values()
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

    # If everyone is onboard, transition to ACTIVE; the first seat moves first.
    if _all_pawns_onboard(new_state):
        new_state = replace(new_state, phase=Phase.ACTIVE, turn_index=0)

    return new_state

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
