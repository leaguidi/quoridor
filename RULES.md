# Quoridor Online (2p / 3p / 4p) — Ruleset v1

## Board
- Grid: 9x9
- Coordinates: `(x,y)` with `x=0..8` left→right and `y=0..8` top→bottom.

## Players / Seats
- 2 players: `N`, `S`
- 3 players: `N`, `E`, `S`
- 4 players: `N`, `E`, `S`, `W`
- Turn order (clockwise): `N → E → S → W`, skipping seats not in the game or eliminated.
- Colors in the UI: `N` white (moves first), `E` red, `S` black, `W` blue.
- With 2 players the creator may pick a color; with 3-4 seats are drawn at random.

## Goals
- `N` wins by reaching any cell with `y=8`
- `S` wins by reaching any cell with `y=0`
- `E` wins by reaching any cell with `x=0`
- `W` wins by reaching any cell with `x=8`

## Initial walls
- 2p: 10 per player
- 3p: 7 per player
- 4p: 5 per player

## Game phases
- `waiting`: game created, not enough players joined yet
- `placing`: enough players joined; pawns are offboard; placement timer running
- `active`: all pawns placed; normal play
- `finished`: someone reached their goal edge
- `aborted`: game cancelled (timeouts / disconnect rules)

Transitions:
- `waiting → placing` when the game reaches the required number of players (2 or 4).
- `placing → active` when all players have placed their pawn on-board.
- `* → finished` when a player reaches their goal.
- `* → aborted` on placement timeout, or 4p disconnect timeout.

## Initial placement (placing phase)
- At the start of `placing`, all pawns are `offboard`.
- Placement is **simultaneous and hidden**: every player places their pawn at the same time, in any order, on any cell of their entry edge:
  - `N`: any cell with `y=0`
  - `S`: any cell with `y=8`
  - `W`: any cell with `x=0`
  - `E`: any cell with `x=8`
- Until everyone has placed, each player only sees their own pawn (others only see *that* a pawn was placed, not where).
- When the last pawn is placed, all positions are revealed, the phase becomes `active` and the first seat (`N`) moves first.
- Global placement timer: 20 seconds from the start of `placing`.
- If the timer expires, every pawn still offboard starts at the **center of its entry edge** (`N` (4,0), `S` (4,8), `E` (8,4), `W` (0,4)); the game then starts normally.
- With 3-4 players the corner cells are not valid start cells (they belong to two entry edges and placement is hidden).

## Clocks
- Each player has a clock with a base time plus an increment per move (Fischer), e.g. `3+2` = 3 minutes + 2 s per move.
- Available: `1+0`, `3+0`, `3+2`, `5+0`, `5+3`, `10+0`, `10+5`.
- `libre` (free game): no time limit. Each clock counts **up** the time that player has used; nobody loses on time (resigning and disconnect claims still apply).
- Categories by estimated duration `base + 40 × increment`: < 3 min bullet, < 8 min blitz, otherwise rapid.
- The clock starts when the phase becomes `active`. The server's clock is authoritative.
- If a player's clock reaches 0 on their turn, they lose (`timeout`). An illegal action costs no time.
- No increment is added on the winning move.

## Actions
On your turn you may do exactly one:
1) Move pawn
2) Place a wall (if you have walls remaining)
During `placing`, the only legal action is `place_pawn` for a player whose pawn is offboard.

## Pawn movement
A normal move is to an orthogonally adjacent cell if:
- within bounds
- not blocked by a wall
- destination cell is not occupied

### Jumps
If there is an adjacent pawn in the intended direction:
- If the cell directly behind that pawn in the same direction exists, is not blocked, and is unoccupied, you may jump to it.
- Jumps are only in a straight line. If the cell behind is off the board, separated by a wall, or occupied, you cannot jump in that direction (there are **no diagonal moves**): move another way or place a wall.

## Walls
Walls are placed between cells and block movement edges.

Rules:
- Must be within bounds.
- Must not overlap an existing wall.
- Must not cross a perpendicular wall at the same anchor.
- Must not leave any player without at least one path to their goal edge.

After tentatively placing a wall, verify for every player a path exists to their goal edge (BFS/DFS).

## Wall representation (canonical)
Wall = `{ x: 0..7, y: 0..7, o: "H"|"V" }`

- `H` blocks vertical movement between:
  - (x,y) ↔ (x,y+1)
  - (x+1,y) ↔ (x+1,y+1)
- `V` blocks horizontal movement between:
  - (x,y) ↔ (x+1,y)
  - (x,y+1) ↔ (x+1,y+1)

Overlap: walls are 2 cells long, so a wall overlaps any parallel wall sharing a segment:
`H(x,y)` overlaps `H(x-1,y)`, `H(x,y)`, `H(x+1,y)`; `V(x,y)` overlaps `V(x,y-1)`, `V(x,y)`, `V(x,y+1)`.
Cross: `H(x,y)` crosses `V(x,y)`.

## End of game
A player wins immediately upon moving onto any cell of their goal edge.

## Elimination (3-4 players)
- A player whose clock runs out, who resigns, or who is claimed after disconnecting is **eliminated**: their pawn leaves the board, their walls stay, and their turns are skipped.
- The first player to reach their goal edge wins. If only one player remains, that player wins.
- With 2 players, elimination is simply a loss.

## End reasons
`goal`, `timeout`, `resign`, `abandon` (claimed after disconnect), `placement_timeout` (aborted).

## Disconnects
There is a disconnect grace timer `GRACE_MS` (currently 30s).
- If a player's grace expires, any other player still in the game may claim: the disconnected player is eliminated (`abandon`).

## Spectators
Spectators may watch any public game (read-only).
They receive state updates but cannot make moves.
