import pytest
from dataclasses import replace

from quoridor.engine import initial_state, apply_place_pawn
from quoridor.enums import Seat, Phase
from quoridor.types import Pos
from quoridor.state import PawnState  # <-- faltaba esto


def test_place_pawn_valid_entry_2p():
    state = initial_state(2)
    state = apply_place_pawn(state, Seat.N, Pos(4, 0))
    assert state.players[Seat.N].pawn.status == "onboard"
    assert state.players[Seat.N].pawn.pos == Pos(4, 0)
    assert state.phase == Phase.PLACING


def test_place_pawn_invalid_edge_rejected():
    state = initial_state(2)
    with pytest.raises(ValueError) as e:
        apply_place_pawn(state, Seat.N, Pos(4, 1))
    assert str(e.value) == "invalid_entry_edge"


def test_place_pawn_turn_order_enforced():
    state = initial_state(2)
    with pytest.raises(ValueError) as e:
        apply_place_pawn(state, Seat.S, Pos(4, 8))
    assert str(e.value) == "not_your_turn"


def test_place_pawn_cannot_place_twice():
    state = initial_state(2)
    state = apply_place_pawn(state, Seat.N, Pos(4, 0))
    # Force turn back to N just to test the validator deterministically
    state = replace(state, turn_index=0)
    with pytest.raises(ValueError) as e:
        apply_place_pawn(state, Seat.N, Pos(3, 0))
    assert str(e.value) == "pawn_already_placed"


def test_transition_to_active_after_all_placed_2p():
    state = initial_state(2)
    state = apply_place_pawn(state, Seat.N, Pos(4, 0))
    state = apply_place_pawn(state, Seat.S, Pos(4, 8))
    assert state.phase == Phase.ACTIVE


def test_transition_to_active_after_all_placed_4p():
    state = initial_state(4)
    state = apply_place_pawn(state, Seat.N, Pos(4, 0))
    state = apply_place_pawn(state, Seat.E, Pos(8, 4))
    state = apply_place_pawn(state, Seat.S, Pos(4, 8))
    state = apply_place_pawn(state, Seat.W, Pos(0, 4))
    assert state.phase == Phase.ACTIVE


def test_place_pawn_rejects_occupied_cell_even_if_state_is_corrupt():
    state = initial_state(2)
    state = replace(
        state,
        players={
            **state.players,
            Seat.N: replace(state.players[Seat.N], pawn=PawnState("onboard", Pos(4, 8)))
        },
        turn_index=1,  # <-- fuerza turno de S
    )
    with pytest.raises(ValueError) as e:
        apply_place_pawn(state, Seat.S, Pos(4, 8))
    assert str(e.value) == "cell_occupied"

