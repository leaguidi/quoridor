from dataclasses import dataclass
from typing import Optional
from .enums import Seat

@dataclass(frozen=True)
class Pos:
    x: int
    y: int

@dataclass(frozen=True)
class Wall:
    x: int
    y: int
    o: str  # "H" or "V"
