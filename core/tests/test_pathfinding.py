from quoridor.types import Pos, Wall
from quoridor.enums import Seat
from quoridor.graph import walls_to_set, has_path_to_goal

def test_has_path_empty_board_2p():
    ws = walls_to_set([])
    assert has_path_to_goal(Pos(4, 0), Seat.N, ws)
    assert has_path_to_goal(Pos(4, 8), Seat.S, ws)

def test_has_path_empty_board_4p():
    ws = walls_to_set([])
    assert has_path_to_goal(Pos(4, 0), Seat.N, ws)
    assert has_path_to_goal(Pos(8, 4), Seat.E, ws)
    assert has_path_to_goal(Pos(4, 8), Seat.S, ws)
    assert has_path_to_goal(Pos(0, 4), Seat.W, ws)

def test_wall_blocks_some_edges_but_path_still_exists():
    # A single wall should never fully block a player on 9x9
    ws = walls_to_set([Wall(x=4, y=0, o="H")])
    assert has_path_to_goal(Pos(4, 0), Seat.N, ws)
