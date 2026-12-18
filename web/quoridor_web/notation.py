"""Algebraic notation: columns a-i (x 0..8), rows 1-9 counted from the S side (y=8 -> 1).

A wall is named by the cell south-west of its center, plus h/v (e.g. "e3h").
"""
COLS = "abcdefghi"


def square(x: int, y: int) -> str:
    return f"{COLS[x]}{9 - y}"


def wall(x: int, y: int, o: str) -> str:
    return f"{COLS[x]}{8 - y}{o.lower()}"
