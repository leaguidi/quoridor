from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set, Tuple

from .types import Pos
from .enums import Seat
from .graph import BOARD_SIZE, is_edge_blocked

DIRS: dict[str, tuple[int, int]] = {
    "U": (0, -1),
    "D": (0,  1),
    "L": (-1, 0),
    "R": (1,  0),
}

def in_bounds(p: Pos) -> bool:
    return 0 <= p.x < BOARD_SIZE and 0 <= p.y < BOARD_SIZE

def manhattan(a: Pos, b: Pos) -> int:
    return abs(a.x - b.x) + abs(a.y - b.y)

def occupied_positions(players) -> Set[tuple[int,int]]:
    occ = set()
    for ps in players.values():
        if ps.pawn.status == "onboard" and ps.pawn.pos is not None:
            occ.add((ps.pawn.pos.x, ps.pawn.pos.y))
    return occ

def seat_positions(players) -> Dict[Seat, Pos]:
    out: Dict[Seat, Pos] = {}
    for seat, ps in players.items():
        if ps.pawn.status == "onboard" and ps.pawn.pos is not None:
            out[seat] = ps.pawn.pos
    return out

def _step(p: Pos, dx: int, dy: int) -> Pos:
    return Pos(p.x + dx, p.y + dy)

def _dir_from_to(a: Pos, b: Pos) -> Optional[tuple[int,int]]:
    dx = b.x - a.x
    dy = b.y - a.y
    if abs(dx) + abs(dy) != 1:
        return None
    return (dx, dy)

def legal_pawn_moves(
    from_pos: Pos,
    players,  # Dict[Seat, PlayerState]
    walls_set: Set[tuple[int,int,str]],
) -> List[Pos]:
    """
    Compute all legal destinations for a pawn move from from_pos,
    considering: walls + other pawns (straight jump only, no diagonals).
    """
    occ = occupied_positions(players)

    dests: List[Pos] = []

    for dx, dy in DIRS.values():
        adj = _step(from_pos, dx, dy)
        if not in_bounds(adj):
            continue
        # blocked by wall between from_pos and adj
        if is_edge_blocked(from_pos, adj, walls_set):
            continue

        if (adj.x, adj.y) not in occ:
            # normal move
            dests.append(adj)
            continue

        # Adjacent occupied => only a straight jump over it. No diagonals: if the cell
        # behind is off the board, walled off or occupied, that direction is simply closed.
        behind = _step(adj, dx, dy)
        if (
            in_bounds(behind)
            and not is_edge_blocked(adj, behind, walls_set)
            and (behind.x, behind.y) not in occ
        ):
            dests.append(behind)

    # de-dup in case same square appears via different path (rare but safe)
    uniq = []
    seen = set()
    for d in dests:
        k = (d.x, d.y)
        if k not in seen:
            seen.add(k)
            uniq.append(d)
    return uniq
