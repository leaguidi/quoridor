from __future__ import annotations

from typing import Iterable, Set, Tuple

from .types import Wall

def wall_in_bounds(w: Wall) -> bool:
    # anchor is 0..7 and orientation H/V
    if w.o not in ("H", "V"):
        return False
    return 0 <= w.x <= 7 and 0 <= w.y <= 7

def wall_key(w: Wall) -> Tuple[int, int, str]:
    return (w.x, w.y, w.o)

def wall_overlaps(w: Wall, walls_set: Set[Tuple[int, int, str]]) -> bool:
    """
    Walls are 2 cells long, so a wall also overlaps the parallel walls shifted
    by one along its own axis (they would share a segment):
      H(x,y) overlaps H(x-1,y), H(x,y), H(x+1,y)
      V(x,y) overlaps V(x,y-1), V(x,y), V(x,y+1)
    """
    if w.o == "H":
        cands = ((w.x - 1, w.y), (w.x, w.y), (w.x + 1, w.y))
    else:
        cands = ((w.x, w.y - 1), (w.x, w.y), (w.x, w.y + 1))
    return any((x, y, w.o) in walls_set for x, y in cands)

def wall_crosses(w: Wall, walls_set: Set[Tuple[int, int, str]]) -> bool:
    # Cross happens only when same (x,y) but different orientation.
    other_o = "V" if w.o == "H" else "H"
    return (w.x, w.y, other_o) in walls_set

def add_wall_to_set(w: Wall, walls_set: Set[Tuple[int, int, str]]) -> Set[Tuple[int, int, str]]:
    out = set(walls_set)
    out.add(wall_key(w))
    return out
