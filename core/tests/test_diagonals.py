import pytest
from dataclasses import replace

from quoridor.engine import initial_state, apply_place_pawn, apply_move_pawn, apply_place_wall
from quoridor.enums import Seat, Phase
from quoridor.types import Pos, Wall
from quoridor.state import PawnState

def setup_diagonal_case(block_direct_jump: bool):
    # We'll use 2p and place pawns manually:
    # N at (4,4), S at (4,5) adjacent. If direct jump blocked, diagonals may be allowed.
    st = initial_state(2)
    st = apply_place_pawn(st, Seat.N, Pos(4,0))
    st = apply_place_pawn(st, Seat.S, Pos(4,8))
    st = replace(
        st,
        phase=Phase.ACTIVE,
        turn_index=0,
        players={
            **st.players,
            Seat.N: replace(st.players[Seat.N], pawn=PawnState("onboard", Pos(4,4))),
            Seat.S: replace(st.players[Seat.S], pawn=PawnState("onboard", Pos(4,5))),
        },
        walls=[]
    )
    if block_direct_jump:
        # Block edge between (4,5) and (4,6) using H wall at (4,5) or (3,5)
        # Vertical move from y=5 to y=6 at x=4 is blocked by H(4,5) or H(3,5)
        # We'll place H(4,5).
        st = apply_place_wall(st, Seat.N, Wall(4,5,"H"))  # uses up N wall and advances turn
        # After placing wall, it's S's turn. Put it back to N for this test.
        st = replace(st, turn_index=0)
    return st

def test_diagonal_allowed_when_direct_jump_blocked():
    st = setup_diagonal_case(block_direct_jump=True)
    # Now N should be able to go diagonally to (3,5) or (5,5) depending on walls (none besides jump block)
    st2 = apply_move_pawn(st, Seat.N, Pos(3,5))
    assert st2.players[Seat.N].pawn.pos == Pos(3,5)

def test_diagonal_not_allowed_when_direct_jump_available():
    st = setup_diagonal_case(block_direct_jump=False)
    # diagonal should be illegal when direct jump exists
    with pytest.raises(ValueError) as e:
        apply_move_pawn(st, Seat.N, Pos(3,5))
    assert str(e.value) == "illegal_move"
