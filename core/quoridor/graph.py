from __future__ import annotations

from collections import deque
from typing import Iterable, Set, Tuple

from .types import Pos, Wall
from .enums import Seat

BOARD_SIZE = 9

def _in_bounds(p: Pos) -> bool:
    return 0 <= p.x < BOARD_SIZE and 0 <= p.y < BOARD_SIZE

def _wall_key(w: Wall) -> Tuple[int, int, str]:
    return (w.x, w.y, w.o)

def walls_to_set(walls: Iterable[Wall]) -> Set[Tuple[int, int, str]]:
    """Convert list[Wall] into a hashable set for fast lookups."""
    return {_wall_key(w) for w in walls}

def is_edge_blocked(a: Pos, b: Pos, walls_set: Set[Tuple[int, int, str]]) -> bool:
    """
    True if movement between orthogonally-adjacent cells a <-> b is blocked by any wall.
    Assumes a and b are in-bounds and adjacent (Manhattan distance == 1).
    """
    dx = b.x - a.x
    dy = b.y - a.y

    # Moving vertically: y changes, wall must be horizontal "H"
    if dx == 0 and abs(dy) == 1:
        x = a.x
        y = min(a.y, b.y)  # crossing between y and y+1
        # This vertical edge is blocked by H wall anchored at (x,y) or (x-1,y)
        if (x, y, "H") in walls_set:
            return True
        if x - 1 >= 0 and (x - 1, y, "H") in walls_set:
            return True
        return False

    # Moving horizontally: x changes, wall must be vertical "V"
    if dy == 0 and abs(dx) == 1:
        x = min(a.x, b.x)  # crossing between x and x+1
        y = a.y
        # This horizontal edge is blocked by V wall anchored at (x,y) or (x,y-1)
        if (x, y, "V") in walls_set:
            return True
        if y - 1 >= 0 and (x, y - 1, "V") in walls_set:
            return True
        return False

    raise ValueError("a and b must be orthogonally adjacent")

def neighbors(p: Pos, walls_set: Set[Tuple[int, int, str]]) -> list[Pos]:
    """Return orthogonal neighbors reachable from p considering walls only."""
    cand = [
        Pos(p.x, p.y - 1),
        Pos(p.x, p.y + 1),
        Pos(p.x - 1, p.y),
        Pos(p.x + 1, p.y),
    ]
    out: list[Pos] = []
    for q in cand:
        if not _in_bounds(q):
            continue
        if not is_edge_blocked(p, q, walls_set):
            out.append(q)
    return out

def _is_goal(p: Pos, seat: Seat) -> bool:
    if seat == Seat.N:
        return p.y == 8
    if seat == Seat.S:
        return p.y == 0
    if seat == Seat.E:
        return p.x == 0
    if seat == Seat.W:
        return p.x == 8
    raise ValueError("invalid seat")

def has_path_to_goal(start: Pos, seat: Seat, walls_set: Set[Tuple[int, int, str]]) -> bool:
    """BFS ignoring pawn occupancy. Used for validating wall placements."""
    if not _in_bounds(start):
        return False

    q = deque([start])
    seen = { (start.x, start.y) }

    while q:
        cur = q.popleft()
        if _is_goal(cur, seat):
            return True
        for nxt in neighbors(cur, walls_set):
            key = (nxt.x, nxt.y)
            if key in seen:
                continue
            seen.add(key)
            q.append(nxt)

    return False
