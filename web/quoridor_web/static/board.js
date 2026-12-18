// Board UI: renders the server state, sends actions over WebSocket.
// All rules are enforced by the server; the client only previews.
(() => {
  "use strict";
  const C = 8, G = 2, P = C + G, N = 9, SIZE = N * P - G; // board units
  const NS = "http://www.w3.org/2000/svg";
  const COLS = "abcdefghi";
  const SEAT_NAME = { N: "Blanco", S: "Negro" };
  const REASON = {
    goal: "llegó a la meta",
    timeout: "por tiempo",
    resign: "por abandono del rival",
    abandon: "porque el rival se desconectó",
  };

  const root = document.getElementById("game");
  const gid = root.dataset.id;
  const svg = document.getElementById("board");
  const $ = (id) => document.getElementById(id);

  let S = null;          // last state from server
  let recvAt = 0;        // performance.now() when S arrived
  let preview = null;    // {x,y,o} logical wall being previewed
  let touchArmed = null; // key of wall armed by first tap (touch)
  let ws = null, retry = 0, toastTimer = null, claimSecs = null;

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

  // ---------- orientation: each player sees their own start row at the bottom ----------
  const flipped = () => !!S && S.you === "N";
  const cellD = (x, y) => flipped() ? [8 - x, 8 - y] : [x, y];          // logical <-> display (involution)
  const wallD = (w) => flipped() ? { x: 7 - w.x, y: 7 - w.y, o: w.o } : { ...w };
  const wallRect = (w) => {
    const d = wallD(w);
    return d.o === "H"
      ? { x: d.x * P, y: d.y * P + C, width: 2 * C + G, height: G }
      : { x: d.x * P + C, y: d.y * P, width: G, height: 2 * C + G };
  };
  const me = () => S && S.you ? S.seats[S.you] : null;
  const entryRow = (seat) => seat === "N" ? 0 : 8;
  const key = (w) => `${w.x},${w.y},${w.o}`;

  // ---------- local wall sanity (overlap / cross); path check is server-side ----------
  function wallConflicts(w) {
    const set = new Set(S.walls.map(key));
    const along = w.o === "H" ? [[-1, 0], [0, 0], [1, 0]] : [[0, -1], [0, 0], [0, 1]];
    if (along.some(([a, b]) => set.has(key({ x: w.x + a, y: w.y + b, o: w.o })))) return true;
    return set.has(key({ x: w.x, y: w.y, o: w.o === "H" ? "V" : "H" }));
  }
  const canWall = () => S && S.phase === "active" && S.you && S.turn === S.you && me().walls_left > 0;
  const canPlace = () => S && S.phase === "placing" && S.you && !me().placed;

  // ---------- pointer -> board ----------
  function boardPoint(ev) {
    const pt = svg.createSVGPoint();
    pt.x = ev.clientX; pt.y = ev.clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse());
  }
  let lastO = "H";
  function hitTest(p) {
    if (p.x < 0 || p.y < 0 || p.x > SIZE || p.y > SIZE) return null;
    const i = Math.floor(p.x / P), j = Math.floor(p.y / P);
    const inVGap = i <= 7 && p.x - i * P > C;
    const inHGap = j <= 7 && p.y - j * P > C;
    const cl = (n) => Math.max(0, Math.min(7, n));
    let d = null;
    if (inHGap && inVGap) d = { x: i, y: j, o: lastO };
    else if (inHGap) d = { x: cl(Math.round(p.x / P) - 1), y: j, o: "H" };
    else if (inVGap) d = { x: i, y: cl(Math.round(p.y / P) - 1), o: "V" };
    if (d) { lastO = d.o; return { wall: wallD(d) }; } // wallD is its own inverse
    const [x, y] = cellD(i, j);
    return { cell: { x, y } };
  }

  svg.addEventListener("pointermove", (ev) => {
    if (ev.pointerType !== "mouse") return;
    const h = hitTest(boardPoint(ev));
    const next = h && h.wall && canWall() ? h.wall : null;
    if ((next && key(next)) !== (preview && key(preview))) { preview = next; drawPreview(); }
    svg.style.cursor = (h && ((h.wall && canWall()) || (h.cell && isTarget(h.cell)))) ? "pointer" : "default";
  });
  svg.addEventListener("pointerleave", () => { if (preview && !touchArmed) { preview = null; drawPreview(); } });
  svg.addEventListener("click", (ev) => {
    const h = hitTest(boardPoint(ev));
    if (!h || !S) return;
    if (h.cell) {
      touchArmed = null; preview = null; drawPreview();
      if (canPlace() && h.cell.y === entryRow(S.you)) send({ t: "place", ...h.cell });
      else if (isLegal(h.cell)) send({ t: "move", ...h.cell });
      return;
    }
    if (!canWall()) return;
    const touch = ev.pointerType && ev.pointerType !== "mouse";
    if (touch && touchArmed !== key(h.wall)) {      // first tap: preview only
      touchArmed = key(h.wall); preview = h.wall; drawPreview(); return;
    }
    if (wallConflicts(h.wall)) { toast("Esa pared se superpone o cruza otra."); return; }
    touchArmed = null; preview = null; drawPreview();
    send({ t: "wall", ...h.wall });
  });

  const isLegal = (c) => S && S.legal.some((m) => m.x === c.x && m.y === c.y);
  const isTarget = (c) => isLegal(c) || (canPlace() && c.y === entryRow(S.you));

  // ---------- rendering ----------
  function lastEntry() {
    const h = S.history;
    return h.length ? h[h.length - 1] : null;
  }

  function drawBoard() {
    const last = lastEntry();
    for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
      const [dx, dy] = cellD(x, y);
      const el = cellEl[dy * N + dx];
      let cls = "cell";
      if (canPlace() && y === entryRow(S.you)) cls += " target";
      else if (last && last.kind !== "wall" && last.x === x && last.y === y) cls += " last";
      el.setAttribute("class", cls);
    }
    gCoords.replaceChildren();
    for (let d = 0; d < N; d++) {
      const [lx] = cellD(d, 0), [, ly] = cellD(0, d);
      mk("text", { class: "coord", x: d * P + C - .5, y: 8 * P + C - .6, "text-anchor": "end" }, gCoords).textContent = COLS[lx];
      mk("text", { class: "coord", x: .5, y: d * P + 2.3 }, gCoords).textContent = 9 - ly;
    }
    gHints.replaceChildren();
    for (const m of S.legal) {
      const [dx, dy] = cellD(m.x, m.y);
      mk("circle", { class: "hint", cx: dx * P + C / 2, cy: dy * P + C / 2, r: 1.4 }, gHints);
    }
    gWalls.replaceChildren();
    S.walls.forEach((w, i) => {
      const isLast = last && last.kind === "wall" && i === S.walls.length - 1;
      mk("rect", { class: "wall" + (isLast ? " last" : ""), rx: .5, ...wallRect(w) }, gWalls);
    });
    gPawns.replaceChildren();
    for (const seat of ["N", "S"]) {
      const p = S.seats[seat].pawn;
      if (!p) continue;
      const [dx, dy] = cellD(p.x, p.y);
      mk("circle", { class: `pawn pawn-${seat}`, cx: dx * P + C / 2, cy: dy * P + C / 2, r: C * .34 }, gPawns);
    }
    drawPreview();
  }

  function drawPreview() {
    gPrev.replaceChildren();
    if (!preview || !S) return;
    mk("rect", { class: "wall preview" + (wallConflicts(preview) ? " bad" : ""), rx: .5, ...wallRect(preview) }, gPrev);
  }

  function seatsBottomTop() {
    const bottom = S.you || "S";
    return [bottom, bottom === "N" ? "S" : "N"];
  }

  function drawPlayers() {
    const [bottom, top] = seatsBottomTop();
    for (const [seat, id] of [[bottom, "p-bottom"], [top, "p-top"]]) {
      const box = $(id), s = S.seats[seat];
      box.dataset.seat = seat;
      box.querySelector(".dot").classList.toggle("on", s.connected);
      const nm = box.querySelector(".pname");
      nm.replaceChildren();
      const chip = document.createElement("span");
      chip.className = `chip chip-${seat}`;
      nm.append(chip, s.name ? s.name : "esperando…");
      nm.title = SEAT_NAME[seat];
      box.querySelector(".pwalls").textContent = "▮".repeat(s.walls_left) + (s.walls_left ? "" : "sin paredes");
    }
  }

  function fmt(ms) {
    ms = Math.max(0, ms);
    if (ms < 10000) return (ms / 1000).toFixed(1);
    const t = Math.ceil(ms / 1000);
    return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
  }

  function tick() {
    if (S) {
      const el = performance.now() - recvAt;
      for (const id of ["p-top", "p-bottom"]) {
        const box = $(id), seat = box.dataset.seat;
        if (!seat) continue;
        const run = S.running === seat;
        const ms = S.seats[seat].clock_ms - (run ? el : 0);
        const c = box.querySelector(".clock");
        c.textContent = fmt(ms);
        c.classList.toggle("run", run);
        c.classList.toggle("low", ms < 10000);
      }
      if (S.phase === "placing") drawStatus();
      if (S.claim_ms !== null && S.claim_ms > 0) {
        const secs = Math.ceil((S.claim_ms - el) / 1000);
        if (secs !== claimSecs) { claimSecs = secs; drawActions(); }
      }
    }
    requestAnimationFrame(tick);
  }

  function drawStatus() {
    const st = $("status");
    st.className = "status";
    const you = S.you, el = performance.now() - recvAt;
    let txt = "";
    switch (S.phase) {
      case "waiting":
        txt = you ? "Esperando rival…" : "Desafío abierto";
        break;
      case "placing": {
        const secs = Math.max(0, Math.ceil((S.placement_ms - el) / 1000));
        if (!you) txt = `Los jugadores eligen su casilla de salida… ${secs}s`;
        else if (!me().placed) txt = `Elegí tu casilla de salida en tu primera fila (${secs}s)`;
        else txt = `Esperando que el rival elija… ${secs}s`;
        break;
      }
      case "active":
        if (you) txt = S.turn === you ? "Tu turno" : "Turno del rival";
        else txt = `Turno de ${SEAT_NAME[S.turn]}`;
        break;
      case "finished": {
        const r = S.result, w = r.winner;
        const why = REASON[r.reason] || "";
        if (you) {
          txt = (w === you ? "¡Ganaste! " : "Perdiste. ") + (r.reason === "goal" ? (w === you ? "Llegaste a la meta." : "El rival llegó a la meta.") : (w === you ? why : (r.reason === "timeout" ? "Se te acabó el tiempo." : r.reason === "resign" ? "Abandonaste." : why)));
          st.classList.add(w === you ? "win" : "lose");
        } else {
          txt = `Ganó ${SEAT_NAME[w]} ${why}`;
        }
        break;
      }
      case "aborted":
        txt = S.result && S.result.reason === "placement_timeout"
          ? "Partida anulada: no se eligió la casilla de salida a tiempo."
          : "Partida cancelada.";
        break;
    }
    st.textContent = txt;
  }

  function button(label, cls, onClick, disabled) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn small " + cls; b.textContent = label;
    b.disabled = !!disabled; b.addEventListener("click", onClick);
    return b;
  }

  function drawActions() {
    const box = $("actions");
    box.replaceChildren();
    const you = S.you;
    if (you && S.phase === "waiting") {
      box.append(button("Cancelar desafío", "warn", () => send({ t: "cancel" })));
    }
    if (you && (S.phase === "active" || S.phase === "placing")) {
      box.append(button(S.phase === "active" ? "Abandonar" : "Cancelar", "warn", () => {
        if (confirm(S.phase === "active" ? "¿Abandonar la partida?" : "¿Cancelar la partida?")) send({ t: "resign" });
      }));
      if (S.claim_ms !== null) {
        const left = Math.ceil((S.claim_ms - (performance.now() - recvAt)) / 1000);
        box.append(left <= 0
          ? button("Reclamar victoria (rival desconectado)", "go", () => send({ t: "claim" }))
          : button(`Rival desconectado… ${left}s`, "ghost", () => {}, true));
      }
    }
    if (you && (S.phase === "finished" || S.phase === "aborted")) {
      const offered = S.rematch.offered, mine = offered.includes(you), theirs = offered.some((s) => s !== you);
      box.append(button(mine ? "Revancha ofrecida…" : theirs ? "Aceptar revancha" : "Revancha", theirs && !mine ? "go" : "", () => send({ t: "rematch" }), mine));
    }
    if (S.phase === "finished" || S.phase === "aborted") {
      const a = document.createElement("a");
      a.className = "btn small ghost"; a.href = "/"; a.textContent = "Nueva partida";
      box.append(a);
    }
  }

  function drawMoves() {
    const ol = $("moves");
    ol.replaceChildren();
    const moves = S.history.filter((h) => h.kind !== "place");
    const start = S.history.filter((h) => h.kind === "place");
    if (start.length) {
      const li = document.createElement("li");
      const n = document.createElement("span"); n.textContent = "0.";
      const a = document.createElement("span"); a.textContent = (start.find((h) => h.seat === "N") || {}).san || "";
      const b = document.createElement("span"); b.textContent = (start.find((h) => h.seat === "S") || {}).san || "";
      li.append(n, a, b); ol.append(li);
    }
    for (let i = 0; i < moves.length; i += 2) {
      const li = document.createElement("li");
      const n = document.createElement("span"); n.textContent = `${i / 2 + 1}.`;
      const a = document.createElement("span"); a.textContent = moves[i].san;
      const b = document.createElement("span"); b.textContent = moves[i + 1] ? moves[i + 1].san : "";
      li.append(n, a, b); ol.append(li);
    }
    ol.scrollTop = ol.scrollHeight;
  }

  function drawShare() {
    const show = S.phase === "waiting" && !!S.you;
    $("share").hidden = !show;
    if (show) $("share-url").value = location.href;
    const join = $("join");
    if (join && S.phase !== "waiting") join.remove();
  }

  function render() {
    drawBoard(); drawPlayers(); drawStatus(); drawActions(); drawMoves(); drawShare();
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
      const firstOrientation = !S;
      S = m; recvAt = performance.now();
      if (S.rematch && S.rematch.id) { location.href = `/g/${S.rematch.id}`; return; }
      if (firstOrientation) preview = null;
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
