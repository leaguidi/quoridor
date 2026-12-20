// Board UI: renders the server state, sends actions over WebSocket.
// All rules are enforced by the server; the client only previews.
(() => {
  "use strict";
  const C = 8, G = 2, P = C + G, N = 9, SIZE = N * P - G; // board units
  const NS = "http://www.w3.org/2000/svg";
  const COLS = "abcdefghi";
  const COLOR = { N: "Blanco", E: "Rojo", S: "Negro", W: "Azul" };
  // quarter turns (clockwise) so that each seat sees its own start edge at the bottom
  const TURNS = { S: 0, E: 1, N: 2, W: 3 };

  const root = document.getElementById("game");
  const gid = root.dataset.id;
  const svg = document.getElementById("board");
  const $ = (id) => document.getElementById(id);

  let S = null;          // last state from server
  let recvAt = 0;        // performance.now() when S arrived
  let prevPhase = null;
  let ws = null, retry = 0, toastTimer = null, claimSecs = null;
  let overlayDismissed = false, flash = null, flashTimer = null;
  let showPreview = false; // grey hints: your possible moves while waiting

  // ---------- svg scaffolding ----------
  const mk = (tag, attrs, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  };
  svg.setAttribute("viewBox", `-1.5 -1.5 ${SIZE + 3} ${SIZE + 3}`);
  mk("rect", { class: "b-bg", x: -1.5, y: -1.5, width: SIZE + 3, height: SIZE + 3, rx: 1.5 }, svg);
  const gCells = mk("g", {}, svg), gCoords = mk("g", {}, svg), gHints = mk("g", {}, svg),
        gWalls = mk("g", {}, svg), gPawns = mk("g", {}, svg), gPrev = mk("g", {}, svg);
  const cellEl = [];
  for (let dy = 0; dy < N; dy++) for (let dx = 0; dx < N; dx++) {
    cellEl.push(mk("rect", { class: "cell", x: dx * P, y: dy * P, width: C, height: C, rx: .8 }, gCells));
  }

  // ---------- orientation ----------
  const turns = () => (S && S.you ? TURNS[S.you] : 0);
  const inv = (k) => (4 - k) % 4;
  function rotCell(x, y, k) { for (let i = 0; i < k; i++) [x, y] = [8 - y, x]; return [x, y]; }
  function rotWall(w, k) {
    let { x, y, o } = w;
    for (let i = 0; i < k; i++) { [x, y] = [7 - y, x]; o = o === "H" ? "V" : "H"; }
    return { x, y, o };
  }
  const toDisp = (x, y) => rotCell(x, y, turns());
  const wallRect = (w) => {
    const d = rotWall(w, turns());
    return d.o === "H"
      ? { x: d.x * P, y: d.y * P + C, width: 2 * C + G, height: G }
      : { x: d.x * P + C, y: d.y * P, width: G, height: 2 * C + G };
  };
  const me = () => (S && S.you ? S.seats[S.you] : null);
  const key = (w) => `${w.x},${w.y},${w.o}`;
  const seatLabel = (s) => `${S.seats[s].name || COLOR[s]} (${COLOR[s]})`;

  // ---------- wall validity (same rules as the server, to show red before confirming) ----------
  function wallConflicts(w) {
    const set = new Set(S.walls.map(key));
    const along = w.o === "H" ? [[-1, 0], [0, 0], [1, 0]] : [[0, -1], [0, 0], [0, 1]];
    if (along.some(([a, b]) => set.has(key({ x: w.x + a, y: w.y + b, o: w.o })))) return true;
    return set.has(key({ x: w.x, y: w.y, o: w.o === "H" ? "V" : "H" }));
  }
  const GOAL = { N: (x, y) => y === 8, S: (x, y) => y === 0, E: (x, y) => x === 0, W: (x, y) => x === 8 };
  function blocked(set, x, y, nx, ny) {
    if (nx === x) { const yy = Math.min(y, ny); return set.has(`${x},${yy},H`) || set.has(`${x - 1},${yy},H`); }
    const xx = Math.min(x, nx); return set.has(`${xx},${y},V`) || set.has(`${xx},${y - 1},V`);
  }
  function hasPath(set, seat, start) {
    const seen = new Set([`${start.x},${start.y}`]), q = [[start.x, start.y]];
    while (q.length) {
      const [x, y] = q.shift();
      if (GOAL[seat](x, y)) return true;
      for (const [dx, dy] of [[0, 1], [0, -1], [1, 0], [-1, 0]]) {
        const nx = x + dx, ny = y + dy, k = `${nx},${ny}`;
        if (nx < 0 || ny < 0 || nx > 8 || ny > 8 || seen.has(k) || blocked(set, x, y, nx, ny)) continue;
        seen.add(k); q.push([nx, ny]);
      }
    }
    return false;
  }
  function wallProblem(w) {
    if (!w) return null;
    if (me() && me().walls_left <= 0) return "No te quedan paredes.";
    if (wallConflicts(w)) return "Se superpone o cruza con otra pared.";
    const set = new Set(S.walls.map(key)); set.add(key(w));
    for (const seat of S.order) {
      const p = S.seats[seat].pawn;
      if (p && !S.seats[seat].out && !hasPath(set, seat, p)) {
        return seat === S.you ? "Te encerraría: siempre tiene que quedar un camino." : `Encerraría a ${seatLabel(seat)}.`;
      }
    }
    return null;
  }

  const iAmIn = () => S && S.you && !me().out;
  const inPlay = () => S && S.phase === "active" && iAmIn();
  const myTurn = () => inPlay() && S.turn === S.you;
  const canPlace = () => S && S.phase === "placing" && iAmIn() && !me().placed;
  const isEntry = (c) => S.entry.some((m) => m.x === c.x && m.y === c.y);
  const isLegal = (c) => S && S.legal.some((m) => m.x === c.x && m.y === c.y);
  const isMyPawn = (c) => { const p = me() && me().pawn; return !!p && p.x === c.x && p.y === c.y; };
  const isTarget = (c) => isLegal(c) || (canPlace() && isEntry(c)) || (isMyPawn(c) && S.preview.length > 0);

  // ---------- wall tool: mode + orientation + armed wall waiting for confirmation ----------
  let mode = "pawn";       // "pawn" | "wall"
  let dispO = "H";         // orientation as seen on screen
  let armed = null;        // logical wall selected, waiting for "Poner pared"
  let hover = null;        // logical wall under the mouse in wall mode

  function boardPoint(ev) {
    const pt = svg.createSVGPoint();
    pt.x = ev.clientX; pt.y = ev.clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse());
  }
  const cl7 = (n) => Math.max(0, Math.min(7, n));
  // Nearest wall center (grid intersection) to the pointer, with the chosen orientation.
  function snapWall(p, o) {
    const i = cl7(Math.round((p.x + G / 2) / P) - 1), j = cl7(Math.round((p.y + G / 2) / P) - 1);
    return rotWall({ x: i, y: j, o }, inv(turns()));
  }
  // Exactly on a gap? -> wall with the gap's orientation (shortcut from pawn mode).
  function gapWall(p) {
    const i = Math.floor(p.x / P), j = Math.floor(p.y / P);
    const inV = i <= 7 && p.x - i * P > C, inH = j <= 7 && p.y - j * P > C;
    if (inH && !inV) return rotWall({ x: cl7(Math.round(p.x / P) - 1), y: j, o: "H" }, inv(turns()));
    if (inV && !inH) return rotWall({ x: i, y: cl7(Math.round(p.y / P) - 1), o: "V" }, inv(turns()));
    if (inV && inH) return rotWall({ x: i, y: j, o: dispO }, inv(turns()));
    return null;
  }
  function cellAt(p) {
    if (p.x < 0 || p.y < 0 || p.x > SIZE || p.y > SIZE) return null;
    const [x, y] = rotCell(Math.floor(p.x / P), Math.floor(p.y / P), inv(turns()));
    return { x, y };
  }
  const onBoard = (p) => p.x >= -1 && p.y >= -1 && p.x <= SIZE + 1 && p.y <= SIZE + 1;

  function setMode(m) {
    mode = m; hover = null;
    if (m === "pawn") armed = null;
    drawPreview(); drawTools();
  }
  function rotate() {
    dispO = dispO === "H" ? "V" : "H";
    const flip = (w) => w && { ...w, o: w.o === "H" ? "V" : "H" };
    armed = flip(armed); hover = flip(hover);
    drawPreview(); drawTools();
  }
  function confirmWall() {
    if (!armed) return;
    if (!myTurn()) { toast("Esperá tu turno para poner la pared."); return; }
    const why = wallProblem(armed);
    if (why) { toast(why); return; }
    send({ t: "wall", ...armed });
    armed = null; hover = null; mode = "pawn";
    drawPreview(); drawTools();
  }
  function arm(w) {
    armed = w; mode = "wall";
    dispO = rotWall(w, turns()).o;
    drawPreview(); drawTools();
  }

  svg.addEventListener("pointermove", (ev) => {
    if (ev.pointerType !== "mouse" || !S || reviewing()) return;
    const p = boardPoint(ev);
    if (mode === "wall" && inPlay()) {
      const next = onBoard(p) ? snapWall(p, rotWall({ x: 0, y: 0, o: dispO }, inv(turns())).o) : null;
      if ((next && key(next)) !== (hover && key(hover))) { hover = next; drawPreview(); }
      svg.style.cursor = "crosshair";
      return;
    }
    const c = cellAt(p), g = inPlay() && me().walls_left > 0 ? gapWall(p) : null;
    if ((g && key(g)) !== (hover && key(hover))) { hover = g; drawPreview(); }
    svg.style.cursor = (g || (c && isTarget(c))) ? "pointer" : "default";
  });
  svg.addEventListener("pointerleave", () => { if (hover) { hover = null; drawPreview(); } });
  svg.addEventListener("contextmenu", (ev) => { if (mode === "wall") { ev.preventDefault(); rotate(); } });
  svg.addEventListener("click", (ev) => {
    if (!S) return;
    if (reviewing()) { goTo(null); return; }
    const p = boardPoint(ev);
    if (canPlace()) {
      const c = cellAt(p);
      if (c && isEntry(c)) send({ t: "place", ...c });
      else toast("Elegí una casilla resaltada de tu primera fila.");
      return;
    }
    if (!inPlay()) return;
    if (mode === "wall") {
      if (!onBoard(p)) return;
      const w = snapWall(p, rotWall({ x: 0, y: 0, o: dispO }, inv(turns())).o);
      if (armed && key(armed) === key(w)) confirmWall();   // second click on the same wall
      else arm(w);
      return;
    }
    const g = me().walls_left > 0 ? gapWall(p) : null;
    if (g) { arm(g); return; }                            // click on a gap: select that wall
    const c = cellAt(p);
    if (!c) return;
    if (isLegal(c)) send({ t: "move", ...c });
    else if (isMyPawn(c) && S.preview.length) { showPreview = !showPreview; drawBoard(); }
    else if (showPreview) { showPreview = false; drawBoard(); }
  });
  document.addEventListener("keydown", (ev) => {
    if (!S || ev.target.tagName === "INPUT") return;
    const nav = { arrowleft: "prev", arrowright: "next", home: "first", end: "last", arrowup: "first", arrowdown: "last" }[ev.key.toLowerCase()];
    if (nav && plays().length) { ev.preventDefault(); navigate(nav); return; }
    if (!inPlay()) return;
    const k = ev.key.toLowerCase();
    if (k === "r") { if (mode !== "wall") setMode("wall"); else rotate(); }
    else if (k === "escape") setMode("pawn");
    else if (k === "enter" && armed) confirmWall();
  });

  // ---------- rendering ----------
  // ---------- review: look at earlier positions (rebuilt from the history) ----------
  const plays = () => S.history.filter((h) => h.kind !== "place");
  let ply = null;  // null = live; otherwise number of plays shown (0 = starting position)
  const reviewing = () => ply !== null;

  function snapshot(k) {
    const pawns = {}, walls = [];
    for (const h of S.history) if (h.kind === "place") pawns[h.seat] = { x: h.x, y: h.y };
    const list = plays().slice(0, k);
    for (const h of list) {
      if (h.kind === "move") pawns[h.seat] = { x: h.x, y: h.y };
      else if (h.kind === "wall") walls.push({ x: h.x, y: h.y, o: h.o });
      else if (h.kind === "out") delete pawns[h.seat];
    }
    const mw = list.filter((h) => h.kind === "move" || h.kind === "wall");
    return { pawns, walls, last: mw.length ? mw[mw.length - 1] : null };
  }
  function liveView() {
    const pawns = {};
    for (const seat of S.order) if (S.seats[seat].pawn) pawns[seat] = S.seats[seat].pawn;
    const mw = S.history.filter((e) => e.kind === "move" || e.kind === "wall");
    return { pawns, walls: S.walls, last: mw.length ? mw[mw.length - 1] : null };
  }
  function goTo(k) {
    const n = plays().length;
    ply = k === null || k >= n ? null : Math.max(0, k);
    if (ply !== null) { armed = null; hover = null; mode = "pawn"; showPreview = false; }
    movesStick = ply === null;
    drawBoard(); drawMoves(); drawTools(); drawNav();
  }
  function navigate(what) {
    const n = plays().length, cur = ply === null ? n : ply;
    goTo({ first: 0, prev: cur - 1, next: cur + 1, last: null }[what]);
  }
  for (const b of document.querySelectorAll("#nav [data-nav]")) b.addEventListener("click", () => navigate(b.dataset.nav));
  function drawNav() {
    const n = S ? plays().length : 0, cur = ply === null ? n : ply;
    const q = (w) => document.querySelector(`#nav [data-nav="${w}"]`);
    q("first").disabled = q("prev").disabled = cur <= 0;
    q("next").disabled = q("last").disabled = cur >= n;
    $("nav").hidden = n === 0;
    document.querySelector(".board-wrap").classList.toggle("reviewing", reviewing());
  }

  function drawBoard() {
    const V = reviewing() ? snapshot(ply) : liveView();
    const last = V.last;
    for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
      const [dx, dy] = toDisp(x, y);
      let cls = "cell";
      if (!reviewing() && canPlace() && isEntry({ x, y })) cls += " target";
      else if (last && last.kind !== "wall" && last.x === x && last.y === y) cls += " last";
      cellEl[dy * N + dx].setAttribute("class", cls);
    }
    gCoords.replaceChildren();
    const k = turns(), back = inv(k);
    for (let d = 0; d < N; d++) {
      const [bx, by] = rotCell(d, 8, back), [lx, ly] = rotCell(0, d, back);
      const bottom = k % 2 === 0 ? COLS[bx] : String(9 - by);
      const left = k % 2 === 0 ? String(9 - ly) : COLS[lx];
      mk("text", { class: "coord", x: d * P + C - .5, y: 8 * P + C - .6, "text-anchor": "end" }, gCoords).textContent = bottom;
      mk("text", { class: "coord", x: .5, y: d * P + 2.3 }, gCoords).textContent = left;
    }
    gHints.replaceChildren();
    // your turn: white dots; waiting: grey dots only after clicking your own pawn
    const ghost = !S.legal.length;
    const dots = reviewing() ? [] : ghost ? (showPreview ? S.preview : []) : S.legal;
    for (const m of dots) {
      const [dx, dy] = toDisp(m.x, m.y);
      mk("circle", { class: "hint" + (ghost ? " ghost" : ""), cx: dx * P + C / 2, cy: dy * P + C / 2, r: 1.4 }, gHints);
    }
    gWalls.replaceChildren();
    V.walls.forEach((w, i) => {
      const isLast = last && last.kind === "wall" && i === V.walls.length - 1;
      mk("rect", { class: "wall" + (isLast ? " last" : ""), rx: .5, ...wallRect(w) }, gWalls);
    });
    gPawns.replaceChildren();
    for (const seat of S.order) {
      const p = V.pawns[seat];
      if (!p) continue;
      const [dx, dy] = toDisp(p.x, p.y);
      mk("circle", { class: `pawn pawn-${seat}`, cx: dx * P + C / 2, cy: dy * P + C / 2, r: C * .34 }, gPawns);
    }
    drawPreview();
  }

  function drawPreview() {
    gPrev.replaceChildren();
    if (!S || reviewing()) return;
    if (hover && (!armed || key(hover) !== key(armed))) {
      mk("rect", { class: "wall preview" + (wallProblem(hover) ? " bad" : ""), rx: .5, ...wallRect(hover) }, gPrev);
    }
    if (armed) {
      mk("rect", { class: "wall armed" + (wallProblem(armed) ? " bad" : ""), rx: .5, ...wallRect(armed) }, gPrev);
    }
  }

  // Toolbar under the board: Peón / Pared, Girar, Poner pared, Cancelar.
  function drawTools() {
    const box = $("tools");
    if (!inPlay()) { box.hidden = true; return; }
    if (reviewing()) {
      box.hidden = false;
      const msg = document.createElement("div");
      msg.className = "tools-msg review";
      msg.textContent = `Viendo la jugada ${ply} de ${plays().length}. `;
      msg.append(button("Volver a la partida ⏭", "go", () => goTo(null)));
      box.replaceChildren(msg);
      return;
    }
    box.hidden = false;
    const left = me().walls_left;
    const seg = (label, m, title) => {
      const b = button(label, mode === m ? "seg on" : "seg", () => setMode(m), m === "wall" && left <= 0);
      b.title = title; return b;
    };
    const row = document.createElement("div");
    row.className = "tools-row";
    row.append(seg("● Peón", "pawn", "Mover el peón"), seg(`▬ Pared (${left})`, "wall", "Poner una pared (tecla R)"));
    if (mode === "wall") {
      const shown = armed ? rotWall(armed, turns()).o : dispO;
      row.append(button(shown === "H" ? "↻ Girar (─)" : "↻ Girar (│)", "ghost", rotate));
    }
    if (armed) {
      const why = wallProblem(armed);
      row.append(button("✓ Poner pared", "go", confirmWall, !!why || !myTurn()),
                 button("✕", "ghost", () => setMode("pawn")));
    }
    const msg = document.createElement("div");
    msg.className = "tools-msg";
    if (mode === "wall") {
      const why = armed && wallProblem(armed);
      msg.textContent = why ? `✕ ${why}`
        : armed ? (myTurn() ? "Confirmá con «Poner pared» o tocando de nuevo la pared. Podés girarla o moverla."
                            : "Pared lista. Vas a poder confirmarla cuando sea tu turno.")
        : "Tocá el tablero donde va la pared. Girala con el botón, la tecla R o clic derecho.";
      msg.classList.toggle("bad", !!why);
    } else {
      msg.textContent = myTurn() ? "Tocá un punto blanco para mover, o elegí «Pared»." : "";
    }
    box.replaceChildren(row, msg);
  }

  function makeBar(seat) {
    const s = S.seats[seat];
    const bar = document.createElement("div");
    bar.className = "pbar" + (S.turn === seat ? " turn" : "") + (s.out ? " out" : "");
    bar.dataset.seat = seat;
    const dot = document.createElement("span");
    dot.className = "dot" + (s.connected ? " on" : "");
    const nm = document.createElement("span");
    nm.className = "pname"; nm.title = COLOR[seat];
    const chip = document.createElement("span");
    chip.className = `chip chip-${seat}`;
    nm.append(chip, s.name || (S.phase === "waiting" ? "esperando…" : COLOR[seat]));
    const walls = document.createElement("span");
    walls.className = "pwalls";
    walls.textContent = s.out ? "fuera"
      : S.n > 2 ? `▮${s.walls_left}`
      : ("▮".repeat(s.walls_left) || "sin paredes");
    walls.title = `${s.walls_left} paredes`;
    const clock = document.createElement("span");
    clock.className = "clock";
    bar.append(dot, nm, walls, clock);
    return bar;
  }

  function drawPlayers() {
    const order = S.order;
    const bottom = S.you || (order.includes("S") ? "S" : order[0]);
    const i = order.indexOf(bottom);
    const others = order.slice(i + 1).concat(order.slice(0, i));
    if (S.phase === "waiting") {
      // seats are drawn when the game starts; show who is in
      $("opps").replaceChildren();
      $("me").replaceChildren();
      return;
    }
    $("opps").replaceChildren(...others.map(makeBar));
    $("me").replaceChildren(makeBar(bottom));
  }

  function fmt(ms) {
    ms = Math.max(0, ms);
    if (S && S.free) {  // time used, counting up: m:ss or h:mm:ss
      const t = Math.floor(ms / 1000), h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s2 = String(t % 60).padStart(2, "0");
      return h ? `${h}:${String(m).padStart(2, "0")}:${s2}` : `${m}:${s2}`;
    }
    if (ms < 10000) return (ms / 1000).toFixed(1);
    const t = Math.ceil(ms / 1000);
    return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
  }

  const placementSecs = () => Math.max(0, Math.ceil((S.placement_ms - (performance.now() - recvAt)) / 1000));

  function tick() {
    if (S) {
      const el = performance.now() - recvAt;
      for (const bar of document.querySelectorAll(".pbar[data-seat]")) {
        const seat = bar.dataset.seat, run = S.running === seat;
        const ms = S.seats[seat].clock_ms + (run ? (S.free ? el : -el) : 0);
        const c = bar.querySelector(".clock");
        c.textContent = fmt(ms);
        c.classList.toggle("run", run);
        c.classList.toggle("low", !S.free && ms < 10000);
      }
      if (S.phase === "placing") { drawStatus(); drawOverlay(); }
      if (S.claim_ms !== null && S.claim_ms > 0) {
        const secs = Math.ceil((S.claim_ms - el) / 1000);
        if (secs !== claimSecs) { claimSecs = secs; drawActions(); }
      }
    }
    requestAnimationFrame(tick);
  }

  // ---------- texts ----------
  const OUT_SELF = { timeout: "se te acabó el tiempo", resign: "abandonaste", abandon: "te desconectaste" };
  const OUT_OTHER = { timeout: "se le acabó el tiempo", resign: "abandonó", abandon: "se desconectó" };

  function playsBy(seat) {
    const own = S.history.filter((h) => h.seat === seat && (h.kind === "move" || h.kind === "wall"));
    const walls = own.filter((h) => h.kind === "wall").length;
    return { total: own.length, moves: own.length - walls, walls };
  }
  function playsText(seat) {
    const p = playsBy(seat);
    const parts = [`${p.moves} ${p.moves === 1 ? "movimiento" : "movimientos"}`];
    if (p.walls) parts.push(`${p.walls} ${p.walls === 1 ? "pared" : "paredes"}`);
    return `${p.total} ${p.total === 1 ? "jugada" : "jugadas"} (${parts.join(" y ")})`;
  }

  function resultText() {
    const r = S.result, w = r.winner, you = S.you;
    if (S.phase === "aborted") {
      return { cls: "", title: "Partida cancelada", sub: r.reason === "placement_timeout" ? "No se eligieron las casillas de salida." : "" };
    }
    const lastOut = [...S.history].reverse().find((h) => h.kind === "out");
    if (you && w === you) {
      let sub = `Llegaste a la meta en ${playsText(w)}.`;
      if (r.reason !== "goal") sub = (S.n === 2 ? `Tu rival ${OUT_OTHER[r.reason]}.` : "Sos el último en pie.") + ` Jugaste ${playsText(w)}.`;
      return { cls: "win", title: "¡Ganaste!", sub };
    }
    if (you) {
      const mine = me().out;
      let sub = mine ? `Quedaste afuera: ${OUT_SELF[mine]}.` : "";
      if (r.reason === "goal") sub += `${sub ? " " : ""}${seatLabel(w)} llegó a la meta en ${playsText(w)}.`;
      else if (!mine) sub = `Ganó ${seatLabel(w)}.`;
      else sub += ` Ganó ${seatLabel(w)}.`;
      return { cls: "lose", title: "Perdiste", sub };
    }
    let how = `llegó a la meta en ${playsText(w)}`;
    if (r.reason !== "goal") how = S.n === 2 && lastOut ? `a ${seatLabel(lastOut.seat)} ${OUT_OTHER[r.reason]}` : "quedó último en pie";
    return { cls: "", title: `Ganó ${seatLabel(w)}`, sub: how.charAt(0).toUpperCase() + how.slice(1) + "." };
  }

  function drawStatus() {
    const st = $("status");
    st.className = "status";
    const you = S.you;
    let txt = "";
    switch (S.phase) {
      case "waiting": txt = `Esperando jugadores (${S.waiting.length}/${S.n})`; break;
      case "placing": txt = `Elección de casillas de salida… ${placementSecs()}s`; break;
      case "active":
        if (you && me().out) txt = `Quedaste afuera. Turno de ${seatLabel(S.turn)}`;
        else if (you) txt = S.turn === you ? "Tu turno" : `Turno de ${seatLabel(S.turn)}`;
        else txt = `Turno de ${seatLabel(S.turn)}`;
        if (you && S.turn === you && !me().out) st.classList.add("win");
        break;
      case "finished": case "aborted": {
        const r = resultText();
        txt = /[.!]$/.test(r.title) ? `${r.title} ${r.sub}` : `${r.title}. ${r.sub}`;
        if (r.cls) st.classList.add(r.cls);
        break;
      }
    }
    st.textContent = txt;
  }

  function button(label, cls, onClick, disabled) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn small " + cls; b.textContent = label;
    b.disabled = !!disabled; b.addEventListener("click", onClick);
    return b;
  }

  function endButtons() {
    const out = [];
    if (S.you) {
      const offered = S.rematch.offered, mine = offered.includes(S.you);
      const others = offered.filter((s) => s !== S.you).length;
      const need = S.n - 1;
      let label = "Revancha";
      if (mine) label = S.n === 2 ? "Revancha ofrecida…" : `Revancha: ${offered.length}/${S.n}…`;
      else if (others) label = S.n === 2 ? "Aceptar revancha" : `Revancha (${others}/${need} la quieren)`;
      out.push(button(label, others && !mine ? "go" : "", () => send({ t: "rematch" }), mine));
    }
    const a = document.createElement("a");
    a.className = "btn small ghost"; a.href = "/"; a.textContent = "Nueva partida";
    out.push(a);
    return out;
  }

  function drawActions() {
    const box = $("actions");
    box.replaceChildren();
    const you = S.you;
    if (S.phase === "waiting" && S.joined) {
      box.append(S.creator
        ? button("Cancelar desafío", "warn", () => send({ t: "cancel" }))
        : button("Salir", "warn", () => send({ t: "leave" })));
    }
    if (you && !me().out && (S.phase === "active" || S.phase === "placing")) {
      box.append(button(S.phase === "active" ? "Abandonar" : "Cancelar", "warn", () => {
        if (confirm(S.phase === "active" ? "¿Abandonar la partida?" : "¿Salir de la partida?")) send({ t: "resign" });
      }));
      if (S.claim_ms !== null) {
        const left = Math.ceil((S.claim_ms - (performance.now() - recvAt)) / 1000);
        box.append(left <= 0
          ? button("Reclamar: rival desconectado", "go", () => send({ t: "claim" }))
          : button(`Rival desconectado… ${left}s`, "ghost", () => {}, true));
      }
    }
    if (S.phase === "finished" || S.phase === "aborted") box.append(...endButtons());
  }

  function drawOverlay() {
    const ov = $("overlay"), card = $("ov-card");
    let o = null; // {title, count, sub, cls, passive, closable, actions}
    const you = S.you;
    if (flash) o = { title: flash.title, sub: flash.sub, passive: true };
    else if (S.phase === "waiting") {
      o = { title: "Esperando jugadores", count: `${S.waiting.length}/${S.n}`,
            sub: S.joined ? "Compartí el link de la partida (está en el panel)." : S.waiting.join(", "), passive: true };
    } else if (S.phase === "placing") {
      const secs = placementSecs();
      if (canPlace()) o = { title: "Elegí tu casilla de salida", count: secs,
        sub: "Tocá una de las casillas que parpadean. Si no elegís, arrancás en el centro.", passive: true };
      else if (you && !me().out) o = { title: "¡Listo! Esperando a los demás", count: secs,
        sub: "Las posiciones se revelan cuando arranca la partida.", passive: true };
      else o = { title: "Los jugadores eligen dónde arrancar", count: secs, passive: true };
    } else if (S.phase === "active" && you && me().out && !overlayDismissed) {
      o = { title: "Quedaste afuera", sub: `${OUT_SELF[me().out].charAt(0).toUpperCase() + OUT_SELF[me().out].slice(1)}. Podés seguir mirando.`,
            cls: "lose", closable: true };
    } else if ((S.phase === "finished" || S.phase === "aborted") && !overlayDismissed) {
      const r = resultText();
      o = { title: r.title, sub: r.sub, cls: r.cls, closable: true, actions: endButtons() };
    }
    if (!o) { ov.hidden = true; return; }
    ov.hidden = false;
    card.className = "ov-card" + (o.cls ? " " + o.cls : "") + (o.passive ? " passive" : "");
    // placing card sits over the middle of the board; keep the bottom (entry) row clickable
    $("ov-title").textContent = o.title;
    $("ov-count").textContent = o.count === undefined ? "" : String(o.count);
    $("ov-sub").textContent = o.sub || "";
    $("ov-close").hidden = !o.closable;
    const acts = $("ov-actions");
    if (o.actions) acts.replaceChildren(...o.actions); else if (acts.childElementCount) acts.replaceChildren();
  }
  $("ov-close").addEventListener("click", () => { overlayDismissed = true; drawOverlay(); });

  // Move list keeps showing the latest move, unless the player scrolled up to read older ones.
  let movesStick = true;
  $("moves").addEventListener("scroll", (e) => {
    if (ply !== null) return;
    const o = e.target;
    movesStick = o.scrollHeight - o.scrollTop - o.clientHeight < 30 && o.scrollWidth - o.scrollLeft - o.clientWidth < 30;
  }, { passive: true });
  function scrollMoves() {
    const o = $("moves");
    if (movesStick) { o.scrollTop = o.scrollHeight; o.scrollLeft = o.scrollWidth; return; }
    const cur = o.querySelector(".cur");  // reviewing: keep the shown move in view
    if (cur && ply !== null) cur.scrollIntoView({ block: "nearest", inline: "center" });
  }
  new ResizeObserver(scrollMoves).observe($("moves"));
  // phones: the move strip goes right above the board, like lichess
  const narrow = window.matchMedia("(max-width: 899px)");
  const placeMovebox = () => {
    const box = $("movebox");
    if (narrow.matches) $("mslot").append(box);
    else document.querySelector(".side").insertBefore(box, document.querySelector(".side .hint-text"));
    scrollMoves();
  };
  narrow.addEventListener("change", placeMovebox);
  placeMovebox();

  function drawMoves() {
    const ol = $("moves");
    ol.replaceChildren();
    const cell = (txt) => { const s = document.createElement("span"); s.textContent = txt; return s; };
    const withChip = (h) => {
      const s = document.createElement("span");
      const chip = document.createElement("span");
      chip.className = `chip chip-${h.seat}`;
      chip.style.cssText = "display:inline-block;width:.7em;height:.7em;border-radius:50%;margin-right:.4em;border:1px solid #777";
      s.append(chip, h.kind === "out" ? `fuera (${OUT_OTHER[h.reason]})` : h.san);
      const k = plays.indexOf(h) + 1;
      if (k > 0) {
        s.className = "mv" + (k === (ply === null ? plays.length : ply) ? " cur" : "");
        s.addEventListener("click", () => goTo(k));
      }
      return s;
    };
    const plays = S.history.filter((h) => h.kind !== "place");  // (shadows plays())
    const starts = S.history.filter((h) => h.kind === "place");
    if (S.n === 2) {
      ol.classList.remove("multi");
      if (starts.length) {
        const li = document.createElement("li");
        li.append(cell("0."), cell((starts.find((h) => h.seat === "N") || {}).san || ""),
                  cell((starts.find((h) => h.seat === "S") || {}).san || ""));
        ol.append(li);
      }
      for (let i = 0; i < plays.length; i += 2) {
        const li = document.createElement("li");
        li.append(cell(`${i / 2 + 1}.`), withChip(plays[i]), plays[i + 1] ? withChip(plays[i + 1]) : cell(""));
        ol.append(li);
      }
    } else {
      ol.classList.add("multi");
      for (const h of starts) { const li = document.createElement("li"); li.append(cell("0."), withChip(h)); ol.append(li); }
      plays.forEach((h, i) => { const li = document.createElement("li"); li.append(cell(`${i + 1}.`), withChip(h)); ol.append(li); });
    }
    ol.scrollTop = ol.scrollHeight;
    scrollMoves();
  }

  function drawShare() {
    const show = S.phase === "waiting" && S.joined;
    $("share").hidden = !show;
    if (show) $("share-url").value = location.href;
    const join = $("join");
    if (join && (S.phase !== "waiting" || S.joined)) join.remove();
  }

  function render() {
    if (armed && !inPlay()) armed = null;
    if (!inPlay()) mode = "pawn";
    drawBoard(); drawPlayers(); drawStatus(); drawActions(); drawMoves(); drawShare(); drawOverlay(); drawTools(); drawNav();
  }

  function onPhaseChange(from, to) {
    overlayDismissed = false;
    if (from === "placing" && to === "active") {
      const first = S.turn;
      flash = { title: "¡Arranca la partida!", sub: S.you === first ? "Empezás vos." : `Empieza ${seatLabel(first)}.` };
      clearTimeout(flashTimer);
      flashTimer = setTimeout(() => { flash = null; drawOverlay(); }, 1800);
    }
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
  }

  $("copy-btn").addEventListener("click", () => {
    const inp = $("share-url");
    inp.select();
    (navigator.clipboard ? navigator.clipboard.writeText(inp.value) : Promise.reject())
      .catch(() => document.execCommand("copy"));
    $("copy-btn").textContent = "¡Copiado!";
  });

  // ---------- network ----------
  function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
    else toast("Sin conexión, reintentando…");
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/${gid}`);
    ws.onopen = () => { retry = 0; };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.t === "error") { toast(m.msg); return; }
      if (m.t !== "state") return;
      const youBefore = S && S.you;
      S = m; recvAt = performance.now();
      if (S.rematch && S.rematch.id) { location.href = `/g/${S.rematch.id}`; return; }
      if (S.legal.length || S.phase !== "active") showPreview = false;
      if (prevPhase !== null && prevPhase !== S.phase) onPhaseChange(prevPhase, S.phase);
      prevPhase = S.phase;
      render();
    };
    ws.onclose = (ev) => {
      if (ev.code === 4404) { $("status").textContent = "Partida no encontrada."; return; }
      $("status").textContent = "Reconectando…";
      setTimeout(connect, Math.min(5000, 300 * 2 ** retry++));
    };
  }

  setInterval(() => ws && ws.readyState === WebSocket.OPEN && ws.send('{"t":"ping"}'), 25000);
  connect();
  requestAnimationFrame(tick);
})();
