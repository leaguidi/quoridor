from __future__ import annotations
from dataclasses import dataclass
from typing import Literal, Union

from .types import Pos, Wall

@dataclass(frozen=True)
class PlacePawn:
    type: Literal["place_pawn"]
    to: Pos

@dataclass(frozen=True)
class MovePawn:
    type: Literal["move_pawn"]
    to: Pos

@dataclass(frozen=True)
class PlaceWall:
    type: Literal["place_wall"]
    wall: Wall

Action = Union[PlacePawn, MovePawn, PlaceWall]
