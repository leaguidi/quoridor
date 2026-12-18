from dataclasses import replace

from quoridor.engine import initial_state, apply_place_wall
from quoridor.enums import Phase, Seat
from quoridor.types import Pos, Wall
from quoridor.state import PawnState

def _activate_with_pawns(state):
    # helper: put pawns onboard and set phase ACTIVE
    players = dict(state.players)
    # standard starts just to test paths; your real game uses placement action
    if Seat.N in state.seats:
        p = players[Seat.N]
        players[Seat.N] = replace(p, pawn=PawnState(status="onboard", pos=Pos(4,0)))
    if Seat.S in state.seats:
        p = players[Seat.S]
        players[Seat.S] = replace(p, pawn=PawnState(status="onboard", pos=Pos(4,8)))
    if Seat.E in state.seats:
        p = players[Seat.E]
        players[Seat.E] = replace(p, pawn=PawnState(status="onboard", pos=Pos(8,4)))
    if Seat.W in state.seats:
        p = players[Seat.W]
        players[Seat.W] = replace(p, pawn=PawnState(status="onboard", pos=Pos(0,4)))
    return replace(state, phase=Phase.ACTIVE, players=players)

def test_cannot_place_wall_in_placing():
    state = initial_state(2)
    try:
        apply_place_wall(state, Seat.N, Wall(0,0,"H"))
        assert False, "expected error"
    except ValueError as e:
        assert str(e) == "phase_restriction"

def test_wall_overlap_rejected():
    state = _activate_with_pawns(initial_state(2))
    state2 = apply_place_wall(state, Seat.N, Wall(3,3,"H"))
    try:
        apply_place_wall(state2, Seat.S, Wall(3,3,"H"))
        assert False, "expected error"
    except ValueError as e:
        assert str(e) == "wall_overlap"

def test_wall_cross_rejected():
    state = _activate_with_pawns(initial_state(2))
    state2 = apply_place_wall(state, Seat.N, Wall(3,3,"H"))
    try:
        apply_place_wall(state2, Seat.S, Wall(3,3,"V"))
        assert False, "expected error"
    except ValueError as e:
        assert str(e) == "wall_cross"

def _expect(state, seat, wall, reason):
    try:
        apply_place_wall(state, seat, wall)
        assert False, "expected error"
    except ValueError as e:
        assert str(e) == reason

def test_horizontal_walls_sharing_a_segment_overlap():
    state = apply_place_wall(_activate_with_pawns(initial_state(2)), Seat.N, Wall(3,3,"H"))
    _expect(state, Seat.S, Wall(2,3,"H"), "wall_overlap")
    _expect(state, Seat.S, Wall(4,3,"H"), "wall_overlap")

def test_vertical_walls_sharing_a_segment_overlap():
    state = apply_place_wall(_activate_with_pawns(initial_state(2)), Seat.N, Wall(3,3,"V"))
    _expect(state, Seat.S, Wall(3,2,"V"), "wall_overlap")
    _expect(state, Seat.S, Wall(3,4,"V"), "wall_overlap")

def test_adjacent_non_overlapping_walls_allowed():
    state = apply_place_wall(_activate_with_pawns(initial_state(2)), Seat.N, Wall(3,3,"H"))
    state = apply_place_wall(state, Seat.S, Wall(5,3,"H"))  # touches end to end, ok
    state = apply_place_wall(state, Seat.N, Wall(3,4,"H"))  # parallel row below, ok
    assert len(state.walls) == 3
