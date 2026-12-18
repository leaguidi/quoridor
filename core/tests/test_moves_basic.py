import pytest
from dataclasses import replace

from quoridor.engine import initial_state, apply_place_pawn, apply_move_pawn
from quoridor.enums import Seat, Phase
from quoridor.types import Pos, Wall
from quoridor.state import PawnState

def place_all_and_activate_2p():
    st = initial_state(2)
    st = apply_place_pawn(st, Seat.N, Pos(4,0))
    st = apply_place_pawn(st, Seat.S, Pos(4,8))
    assert st.phase == Phase.ACTIVE
    return st

def test_normal_move():
    st = place_all_and_activate_2p()
    st = apply_move_pawn(st, Seat.N, Pos(4,1))
    assert st.players[Seat.N].pawn.pos == Pos(4,1)

def test_cannot_move_out_of_turn():
    st = place_all_and_activate_2p()
    with pytest.raises(ValueError) as e:
        apply_move_pawn(st, Seat.S, Pos(4,7))
    assert str(e.value) == "not_your_turn"

def test_cannot_move_into_occupied_cell():
    st = place_all_and_activate_2p()
    # Put S adjacent in front of N (manually) to test collision
    st2 = replace(
        st,
        players={
            **st.players,
            Seat.S: replace(st.players[Seat.S], pawn=PawnState("onboard", Pos(4,1)))
        }
    )
    with pytest.raises(ValueError) as e:
        apply_move_pawn(st2, Seat.N, Pos(4,1))
    assert str(e.value) == "illegal_move"
