from __future__ import annotations

from .state import GameState, PlayerState, PawnState
from .types import Pos, Wall
from .enums import Seat, Phase

def pos_to_dict(p: Pos) -> dict:
    return {"x": p.x, "y": p.y}

def pos_from_dict(d: dict) -> Pos:
    return Pos(x=int(d["x"]), y=int(d["y"]))

def wall_to_dict(w: Wall) -> dict:
    return {"x": w.x, "y": w.y, "o": w.o}

def wall_from_dict(d: dict) -> Wall:
    return Wall(x=int(d["x"]), y=int(d["y"]), o=str(d["o"]))

def state_to_dict(state: GameState) -> dict:
    # Orden estable: seats, players por seat, walls en orden de inserción
    return {
        "ruleset_version": 1,
        "phase": state.phase.value,
        "turn_index": state.turn_index,
        "seats": [s.value for s in state.seats],
        "players": {
            seat.value: {
                "seat": seat.value,
                "pawn": {
                    "status": ps.pawn.status,
                    "pos": (pos_to_dict(ps.pawn.pos) if ps.pawn.pos else None),
                },
                "walls_left": ps.walls_left,
            }
            for seat, ps in sorted(state.players.items(), key=lambda kv: kv[0].value)
        },
        "walls": [wall_to_dict(w) for w in state.walls],
        "winner": state.winner.value if state.winner else None,
        "end_reason": state.end_reason,
        "eliminated": [s.value for s in state.eliminated],
    }

def state_from_dict(d: dict) -> GameState:
    seats = [Seat(s) for s in d["seats"]]
    players = {}
    for seat_str, pd in d["players"].items():
        seat = Seat(seat_str)
        pawn_pos = pd["pawn"]["pos"]
        players[seat] = PlayerState(
            seat=seat,
            pawn=PawnState(
                status=str(pd["pawn"]["status"]),
                pos=(pos_from_dict(pawn_pos) if pawn_pos else None),
            ),
            walls_left=int(pd["walls_left"]),
        )
    return GameState(
        phase=Phase(str(d["phase"])),
        turn_index=int(d["turn_index"]),
        seats=seats,
        players=players,
        walls=[wall_from_dict(w) for w in d["walls"]],
        winner=(Seat(d["winner"]) if d.get("winner") else None),
        end_reason=d.get("end_reason"),
        eliminated=tuple(Seat(s) for s in d.get("eliminated", [])),
    )
