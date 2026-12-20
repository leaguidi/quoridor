from dataclasses import dataclass, replace
from typing import Dict, List, Optional
from .enums import Seat, Phase
from .types import Pos, Wall

@dataclass(frozen=True)
class PawnState:
    status: str            # "offboard" | "onboard" | "out" (eliminated)
    pos: Optional[Pos]

@dataclass(frozen=True)
class PlayerState:
    seat: Seat
    pawn: PawnState
    walls_left: int

@dataclass(frozen=True)
class GameState:
    phase: Phase
    turn_index: int
    seats: List[Seat]
    players: Dict[Seat, PlayerState]
    walls: List[Wall]
    winner: Optional[Seat] = None
    end_reason: Optional[str] = None  # goal | timeout | resign | abandon | placement_timeout
    eliminated: tuple = ()  # seats out of the game, in elimination order
