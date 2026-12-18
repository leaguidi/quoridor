from quoridor.engine import initial_state, apply_place_pawn
from quoridor.enums import Seat
from quoridor.types import Pos
from quoridor.serialize import state_to_dict, state_from_dict

def test_roundtrip_state_serialization():
    st = initial_state(2)
    st = apply_place_pawn(st, Seat.N, Pos(4,0))
    d = state_to_dict(st)
    st2 = state_from_dict(d)
    assert state_to_dict(st2) == d
