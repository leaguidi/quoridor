from quoridor.engine import initial_state, apply_action
from quoridor.actions import PlacePawn, MovePawn
from quoridor.enums import Seat, Phase
from quoridor.types import Pos

def test_apply_action_routing_place_then_move():
    st = initial_state(2)
    st = apply_action(st, Seat.N, PlacePawn(type="place_pawn", to=Pos(4,0)))
    st = apply_action(st, Seat.S, PlacePawn(type="place_pawn", to=Pos(4,8)))
    assert st.phase == Phase.ACTIVE

    st = apply_action(st, Seat.N, MovePawn(type="move_pawn", to=Pos(4,1)))
    assert st.players[Seat.N].pawn.pos == Pos(4,1)
