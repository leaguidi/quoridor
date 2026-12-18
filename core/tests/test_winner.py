from dataclasses import replace

from quoridor.engine import initial_state, apply_move_pawn
from quoridor.enums import Phase, Seat
from quoridor.state import PawnState
from quoridor.types import Pos
from quoridor.serialize import state_to_dict, state_from_dict


def _active(n_pos, s_pos):
    st = initial_state(2)
    players = dict(st.players)
    players[Seat.N] = replace(players[Seat.N], pawn=PawnState("onboard", n_pos))
    players[Seat.S] = replace(players[Seat.S], pawn=PawnState("onboard", s_pos))
    return replace(st, phase=Phase.ACTIVE, players=players)


def test_winner_recorded_and_turn_not_advanced():
    st = _active(Pos(4, 7), Pos(0, 0))
    st = apply_move_pawn(st, Seat.N, Pos(4, 8))
    assert st.phase == Phase.FINISHED
    assert st.winner == Seat.N
    assert st.seats[st.turn_index] == Seat.N


def test_no_moves_after_finish():
    st = apply_move_pawn(_active(Pos(4, 7), Pos(0, 0)), Seat.N, Pos(4, 8))
    try:
        apply_move_pawn(st, Seat.S, Pos(0, 1))
        assert False, "expected error"
    except ValueError as e:
        assert str(e) == "phase_restriction"


def test_winner_roundtrip_serialization():
    st = apply_move_pawn(_active(Pos(4, 7), Pos(0, 0)), Seat.N, Pos(4, 8))
    d = state_to_dict(st)
    assert d["winner"] == "N"
    assert state_from_dict(d).winner == Seat.N
