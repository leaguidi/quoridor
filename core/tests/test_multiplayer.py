import pytest

from quoridor.engine import (
    initial_state, apply_place_pawn, apply_move_pawn, apply_place_wall,
    auto_place_missing, eliminate, current_seat, entry_cells,
)
from quoridor.enums import Seat, Phase
from quoridor.types import Pos, Wall


def placed(n):
    st = initial_state(n)
    return auto_place_missing(st)


def test_three_player_setup():
    st = initial_state(3)
    assert st.seats == [Seat.N, Seat.E, Seat.S]
    assert all(p.walls_left == 7 for p in st.players.values())


def test_auto_place_centers_and_starts():
    st = initial_state(4)
    st = apply_place_pawn(st, Seat.E, Pos(8, 2))
    st = auto_place_missing(st)
    assert st.phase == Phase.ACTIVE
    assert st.players[Seat.N].pawn.pos == Pos(4, 0)
    assert st.players[Seat.S].pawn.pos == Pos(4, 8)
    assert st.players[Seat.W].pawn.pos == Pos(0, 4)
    assert st.players[Seat.E].pawn.pos == Pos(8, 2)  # kept its choice
    assert current_seat(st) == Seat.N


def test_auto_place_2p_center():
    st = auto_place_missing(initial_state(2))
    assert st.players[Seat.N].pawn.pos == Pos(4, 0)
    assert st.players[Seat.S].pawn.pos == Pos(4, 8)


def test_corners_forbidden_with_more_than_two():
    st = initial_state(4)
    with pytest.raises(ValueError) as e:
        apply_place_pawn(st, Seat.N, Pos(0, 0))
    assert str(e.value) == "corner_not_allowed"
    assert len(entry_cells(st, Seat.N)) == 7
    # 2 players: corners are fine
    apply_place_pawn(initial_state(2), Seat.N, Pos(0, 0))


def test_turn_order_clockwise_3p():
    st = placed(3)
    order = []
    for _ in range(4):
        seat = current_seat(st)
        order.append(seat)
        st = apply_place_wall(st, seat, Wall(len(order) * 2 - 2, 4, "H"))
    assert order == [Seat.N, Seat.E, Seat.S, Seat.N]


def test_eliminate_current_skips_turn_and_frees_cell():
    st = placed(4)
    st = eliminate(st, Seat.N, "timeout")
    assert st.phase == Phase.ACTIVE
    assert current_seat(st) == Seat.E
    assert st.players[Seat.N].pawn.status == "out"
    # E, S, W rotate; N never again
    seen = []
    for _ in range(4):
        seat = current_seat(st); seen.append(seat)
        st = apply_place_wall(st, seat, Wall(len(seen) * 2 - 2, 3, "H"))
    assert seen == [Seat.E, Seat.S, Seat.W, Seat.E]


def test_eliminate_not_current_keeps_turn():
    st = placed(3)
    st = eliminate(st, Seat.S, "resign")
    assert current_seat(st) == Seat.N
    st = apply_place_wall(st, Seat.N, Wall(0, 4, "H"))
    assert current_seat(st) == Seat.E
    st = apply_place_wall(st, Seat.E, Wall(2, 4, "H"))
    assert current_seat(st) == Seat.N


def test_last_standing_wins():
    st = placed(3)
    st = eliminate(st, Seat.N, "abandon")
    st = eliminate(st, Seat.S, "timeout")
    assert st.phase == Phase.FINISHED
    assert st.winner == Seat.E and st.end_reason == "timeout"


def test_two_player_eliminate_is_a_win_for_the_other():
    st = placed(2)
    st = eliminate(st, Seat.S, "resign")
    assert st.phase == Phase.FINISHED and st.winner == Seat.N and st.end_reason == "resign"


def test_eliminate_during_placing_starts_when_rest_placed():
    st = initial_state(3)
    st = apply_place_pawn(st, Seat.N, Pos(4, 0))
    st = apply_place_pawn(st, Seat.E, Pos(8, 4))
    st = eliminate(st, Seat.S, "abandon")
    assert st.phase == Phase.ACTIVE and current_seat(st) == Seat.N


def test_east_wins_reaching_left_edge():
    st = initial_state(4)
    st = apply_place_pawn(st, Seat.N, Pos(4, 0))
    st = apply_place_pawn(st, Seat.E, Pos(8, 1))
    st = apply_place_pawn(st, Seat.S, Pos(4, 8))
    st = apply_place_pawn(st, Seat.W, Pos(0, 7))
    for _ in range(40):
        seat = current_seat(st)
        p = st.players[seat].pawn.pos
        if seat == Seat.E:
            nxt = Pos(p.x - 1, p.y)
        elif seat in (Seat.N, Seat.S):  # shuffle along own edge
            nxt = Pos(p.x + 1 if p.x < 6 else p.x - 1, p.y)
        else:
            nxt = Pos(p.x, p.y - 1 if p.y > 5 else p.y + 1)
        st = apply_move_pawn(st, seat, nxt)
        if st.phase == Phase.FINISHED:
            break
    assert st.winner == Seat.E and st.end_reason == "goal"
