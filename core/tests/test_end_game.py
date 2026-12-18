import pytest

from quoridor.engine import initial_state, apply_place_pawn, finish_game, abort_game, apply_move_pawn
from quoridor.enums import Seat, Phase
from quoridor.types import Pos


def _active():
    st = initial_state(2)
    st = apply_place_pawn(st, Seat.N, Pos(4, 0))
    return apply_place_pawn(st, Seat.S, Pos(4, 8))


def test_finish_by_timeout():
    st = finish_game(_active(), Seat.S, "timeout")
    assert st.phase == Phase.FINISHED and st.winner == Seat.S and st.end_reason == "timeout"
    with pytest.raises(ValueError):
        apply_move_pawn(st, Seat.N, Pos(4, 1))


def test_abort_placement_timeout():
    st = abort_game(initial_state(2), "placement_timeout")
    assert st.phase == Phase.ABORTED and st.winner is None


def test_cannot_end_twice():
    st = finish_game(_active(), Seat.N, "resign")
    with pytest.raises(ValueError) as e:
        abort_game(st, "x")
    assert str(e.value) == "game_over"
