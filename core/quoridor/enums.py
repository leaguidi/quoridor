from enum import Enum

class Seat(str, Enum):
    N = "N"
    E = "E"
    S = "S"
    W = "W"

class Phase(str, Enum):
    WAITING = "waiting"
    PLACING = "placing"
    ACTIVE = "active"
    FINISHED = "finished"
    ABORTED = "aborted"

class ActionType(str, Enum):
    PLACE_PAWN = "place_pawn"
    MOVE_PAWN = "move_pawn"
    PLACE_WALL = "place_wall"
