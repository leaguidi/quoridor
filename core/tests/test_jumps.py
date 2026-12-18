import pytest
from dataclasses import replace

from quoridor.engine import initial_state, apply_place_pawn, apply_move_pawn
from quoridor.enums import Seat, Phase
from quoridor.types import Pos
from quoridor.state import PawnState

def activate_with_custom_positions(n: Pos, s: Pos):
    st = initial_state(2)
    st = apply_place_pawn(st, Seat.N, Pos(4,0))
    st = apply_place_pawn(st, Seat.S, Pos(4,8))
    st = replace(
        st,
        players={
            **st.players,
            Seat.N: replace(st.players[Seat.N], pawn=PawnState("onboard", n)),
            Seat.S: replace(st.players[Seat.S], pawn=PawnState("onboard", s)),
        },
        phase=Phase.ACTIVE,
        turn_index=0,  # N turn
        walls=[]
    )
    return st

def test_direct_jump_when_adjacent_and_free():
    # N at (4,4), S at (4,5) => N can jump to (4,6)
    st = activate_with_custom_positions(Pos(4,4), Pos(4,5))
    st2 = apply_move_pawn(st, Seat.N, Pos(4,6))
    assert st2.players[Seat.N].pawn.pos == Pos(4,6)

def test_no_jump_if_behind_occupied():
    # N at (4,4), S at (4,5), another pawn behind at (4,6) (simulate with 4p)
    st = initial_state(4)
    st = apply_place_pawn(st, Seat.N, Pos(4,0))
    st = apply_place_pawn(st, Seat.E, Pos(8,4))
    st = apply_place_pawn(st, Seat.S, Pos(4,8))
    st = apply_place_pawn(st, Seat.W, Pos(0,4))
    st = replace(
        st,
        phase=Phase.ACTIVE,
        turn_index=0,
        players={
            **st.players,
            Seat.N: replace(st.players[Seat.N], pawn=PawnState("onboard", Pos(4,4))),
            Seat.S: replace(st.players[Seat.S], pawn=PawnState("onboard", Pos(4,5))),
            Seat.E: replace(st.players[Seat.E], pawn=PawnState("onboard", Pos(4,6))),  # blocks behind
        }
    )
    with pytest.raises(ValueError) as e:
        apply_move_pawn(st, Seat.N, Pos(4,6))  # direct jump would land here but occupied
    assert str(e.value) == "illegal_move"
