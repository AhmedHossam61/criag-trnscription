"use strict";

/* Connections: the links and their graph. */

/* ------------------------------------------------------------ connections */
// The links between the party, the NPCs, the places and the items (rag/links.py), drawn as a graph,
// like Obsidian's: the things float apart, each link pulls its two together, so what belongs together
// gathers by itself. Hovering one lights its links and fades the rest; a tap opens its card. Its own
// small physics on a canvas, so there is nothing to download, and a list of every link under it for
// the keyboard and screen readers.

const loadLinks = once(async () => (state.links = await api("/api/links")));
const LINK_KINDS = [["pc", "The party"], ["npc", "NPCs"], ["place", "Places"], ["item", "Items"]];
const THING_KIND = { pc: "One of the party", npc: "NPC", place: "Place", item: "Item" };

// a thing's own page: a character's, an NPC's, or its card on Places or Items
function openNode(n) {
  if (n.kind === "pc") return navigate(n.id);
  if (n.kind === "npc") return navigate(`npcs/${n.id}`);
  if (n.kind === "place") { state.placeQuery = n.name; return navigate("places"); }
  state.itemQuery = n.name; state.itemHolder = ""; navigate("items");
}

function graphColors() {
  const s = getComputedStyle(document.documentElement), v = (name) => s.getPropertyValue(name).trim();
  return { pc: v("--brass"), npc: v("--accent"), place: v("--ok"), item: v("--mist"), boss: v("--ember"),
    ink: v("--ink"), faint: v("--ink-3"), rule: v("--rule"), halo: v("--surface"), hot: v("--ember"), font: v("--font-ui") };
}

// The graph in `host`: data {nodes: [{ref, kind, name, rank}], links: [{from, to, says, found, kept}]}.
// opts: focus (a ref, lit from the start), onPick(node or null), label. Returns {pick(ref), fit()}.
function forceGraph(host, data, opts = {}) {
  const canvas = el("canvas", { class: "graph-canvas", tabindex: "0", role: "img",
    "aria-label": opts.label || "The links between things, drawn as a graph. The list below has them all." });
  host.replaceChildren(canvas);
  const ctx = canvas.getContext("2d");
  const N = data.nodes.map((n, i) => ({ ...n, i, x: 0, y: 0, vx: 0, vy: 0, deg: 0, fx: null, fy: null }));
  const byRef = new Map(N.map((n) => [n.ref, n]));
  const L = data.links.filter((k) => byRef.has(k.from) && byRef.has(k.to)).map((k) => ({ ...k, a: byRef.get(k.from), b: byRef.get(k.to) }));
  const near = new Map(N.map((n) => [n.ref, new Set()]));
  for (const e of L) { e.a.deg++; e.b.deg++; near.get(e.a.ref).add(e.b.ref); near.get(e.b.ref).add(e.a.ref); }
  // a spiral to start from, the most linked in the middle (the focus first), so it settles the same way each time
  const first = (n) => (n.ref === opts.focus ? -1 : -n.deg);
  [...N].sort((p, q) => first(p) - first(q)).forEach((n, j) => { const r = 14 * Math.sqrt(j), t = j * 2.39996; n.x = r * Math.cos(t); n.y = r * Math.sin(t); });
  const radius = (n) => (n.kind === "pc" ? 9 : 5) + Math.min(9, Math.sqrt(n.deg) * 1.7) + (n.rank === "boss" ? 3 : n.rank ? 1.5 : 0);
  const famous = new Set([...N].sort((p, q) => q.deg - p.deg).slice(0, Math.max(6, Math.round(N.length * 0.08))).filter((n) => n.deg).map((n) => n.ref));
  const faces = new Map();      // the party's portraits, drawn in their circles once loaded
  for (const n of N) {
    if (n.kind !== "pc" || !n.portrait) continue;
    const img = new Image();
    img.onload = () => { faces.set(n.ref, img); redraw(); };
    img.src = sizedImage(n.portrait, 96);
  }

  // follow: the view keeps the whole drawing in sight as it settles, until someone moves it themselves
  let alpha = 1, target = 0, k = 1, tx = 0, ty = 0, w = 0, h = 0, running = false, fitted = false, follow = true;
  let hover = null, picked = opts.focus ? byRef.get(opts.focus) || null : null;
  const CELL = 110, REPEL = 1400, LONG = 70, SPRING = 0.07, PULL = 0.015, KEEP = 0.6;
  const tick = () => {
    // things near each other push apart: by a grid, so a thousand of them stay quick
    const grid = new Map();
    for (const n of N) {
      const key = `${Math.floor(n.x / CELL)},${Math.floor(n.y / CELL)}`;
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(n);
    }
    for (const n of N) {
      const cx = Math.floor(n.x / CELL), cy = Math.floor(n.y / CELL);
      for (let gx = cx - 1; gx <= cx + 1; gx++) for (let gy = cy - 1; gy <= cy + 1; gy++) {
        for (const m of grid.get(`${gx},${gy}`) || []) {
          if (m.i <= n.i) continue;
          let dx = n.x - m.x, dy = n.y - m.y, d2 = dx * dx + dy * dy;
          if (d2 > CELL * CELL) continue;
          if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
          const f = (REPEL * alpha) / (d2 * Math.sqrt(d2));
          n.vx += dx * f; n.vy += dy * f; m.vx -= dx * f; m.vy -= dy * f;
        }
      }
    }
    // each link pulls its two to a set length; the less linked end moves more
    for (const e of L) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, d = Math.hypot(dx, dy) || 1, f = ((d - LONG) / d) * SPRING * alpha;
      const share = e.b.deg / (e.a.deg + e.b.deg);
      e.a.vx += dx * f * share; e.a.vy += dy * f * share; e.b.vx -= dx * f * (1 - share); e.b.vy -= dy * f * (1 - share);
    }
    for (const n of N) {
      n.vx -= n.x * PULL * alpha; n.vy -= n.y * PULL * alpha;       // and all of it stays near the middle
      if (n.fx != null) { n.x = n.fx; n.y = n.fy; n.vx = n.vy = 0; continue; }
      n.vx = Math.max(-40, Math.min(40, n.vx * KEEP)); n.vy = Math.max(-40, Math.min(40, n.vy * KEEP));
      n.x += n.vx; n.y += n.vy;
    }
    alpha += (target - alpha) * 0.025;
  };

  const fit = (ease = 1) => {
    if (!N.length || !w) return;
    const xs = N.map((n) => n.x), ys = N.map((n) => n.y);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const k2 = Math.max(0.15, Math.min(2.2, (w - 60) / (x1 - x0 + 60), (h - 60) / (y1 - y0 + 60)));
    k += (k2 - k) * ease;
    tx += (-((x0 + x1) / 2) * k - tx) * ease; ty += (-((y0 + y1) / 2) * k - ty) * ease;
    fitted = true;
  };

  const draw = () => {
    if (!w || !canvas.isConnected) return;
    const c = graphColors(), dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.translate(w / 2 + tx, h / 2 + ty);
    ctx.scale(k, k);
    const lit = hover || picked, around = lit ? near.get(lit.ref) : null;
    const shown = (n) => !lit || n === lit || around.has(n.ref);
    const line = 1 / Math.sqrt(k);
    // the links; those of the thing lit on top, with an arrow and what they say
    const hot = [];
    for (const e of L) {
      if (lit && (e.a === lit || e.b === lit)) { hot.push(e); continue; }
      ctx.globalAlpha = lit ? 0.18 : 0.75;
      ctx.strokeStyle = c.faint;
      ctx.lineWidth = 1.1 * line;
      ctx.setLineDash(e.found && !e.kept ? [4 * line, 3 * line] : []);       // found by the AI, nobody checked it yet
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    for (const e of hot) {
      ctx.strokeStyle = c.hot; ctx.fillStyle = c.hot; ctx.lineWidth = 2 * line;
      ctx.setLineDash(e.found && !e.kept ? [5 * line, 3 * line] : []);
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
      const d = Math.hypot(e.b.x - e.a.x, e.b.y - e.a.y) || 1, ux = (e.b.x - e.a.x) / d, uy = (e.b.y - e.a.y) / d;
      const tipX = e.b.x - ux * (radius(e.b) + 2), tipY = e.b.y - uy * (radius(e.b) + 2), s = 7 * line;
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(tipX, tipY); ctx.lineTo(tipX - ux * s - uy * s * 0.6, tipY - uy * s + ux * s * 0.6);
      ctx.lineTo(tipX - ux * s + uy * s * 0.6, tipY - uy * s - ux * s * 0.6); ctx.closePath(); ctx.fill();
    }
    ctx.setLineDash([]);
    // the things
    for (const n of N) {
      const r = radius(n);
      ctx.globalAlpha = shown(n) ? 1 : 0.2;
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
      ctx.fillStyle = c[n.kind] || c.faint; ctx.fill();
      const face = faces.get(n.ref);
      if (face) {
        ctx.save(); ctx.beginPath(); ctx.arc(n.x, n.y, r - 1.5, 0, Math.PI * 2); ctx.clip();
        ctx.drawImage(face, n.x - r, n.y - r, r * 2, r * 2); ctx.restore();
      }
      if (n.rank) { ctx.strokeStyle = c.boss; ctx.lineWidth = (n.rank === "boss" ? 3 : 2) * line; ctx.beginPath(); ctx.arc(n.x, n.y, r + 2.5 * line, 0, Math.PI * 2); ctx.stroke(); }
      if (n === picked) { ctx.strokeStyle = c.ink; ctx.lineWidth = 2 * line; ctx.beginPath(); ctx.arc(n.x, n.y, r + 5 * line, 0, Math.PI * 2); ctx.stroke(); }
    }
    // names: the most linked, the party, and what's lit; all of them once close enough
    const size = 12 / k;
    ctx.font = `500 ${size}px ${c.font}`;
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.lineJoin = "round";
    for (const n of N) {
      if (!(k > 1.3 || n.kind === "pc" || famous.has(n.ref) || (lit && shown(n)))) continue;
      if (lit && !shown(n)) continue;
      ctx.globalAlpha = 1;
      const y = n.y + radius(n) + 3 / k;
      ctx.strokeStyle = c.halo; ctx.lineWidth = 3.5 / k; ctx.strokeText(n.name, n.x, y);
      ctx.fillStyle = c.ink; ctx.fillText(n.name, n.x, y);
    }
    // what the lit links say, at their middles
    ctx.font = `italic 500 ${11 / k}px ${c.font}`; ctx.textBaseline = "middle";
    for (const e of hot) {
      const mx = (e.a.x + e.b.x) / 2, my = (e.a.y + e.b.y) / 2;
      ctx.strokeStyle = c.halo; ctx.lineWidth = 3.5 / k; ctx.strokeText(e.says, mx, my);
      ctx.fillStyle = c.hot; ctx.fillText(e.says, mx, my);
    }
    ctx.globalAlpha = 1;
  };

  const loop = () => {
    if (!canvas.isConnected) { running = false; sizer.disconnect(); return; }
    tick(); tick();                 // two steps a frame: it settles in a couple of seconds
    if (!fitted) fit();
    else if (follow) fit(0.15);
    draw();
    if (alpha > 0.004 || target) requestAnimationFrame(loop); else running = false;
  };
  const go = (a = 0.3) => { alpha = Math.max(alpha, a); if (!running) { running = true; requestAnimationFrame(loop); } };
  let pending = false;
  const redraw = () => { if (running || pending) return; pending = true; requestAnimationFrame(() => { pending = false; draw(); }); };

  const sizer = new ResizeObserver(() => {
    const dpr = window.devicePixelRatio || 1;
    w = host.clientWidth; h = host.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    canvas.style.width = `${w}px`; canvas.style.height = `${h}px`;
    if (!fitted) fit();
    redraw();
  });
  sizer.observe(host);

  // -- looking around: drag a thing to move it, the rest to pan; scroll or pinch to zoom
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const toGraph = ([px, py]) => [(px - w / 2 - tx) / k, (py - h / 2 - ty) / k];
  const hit = (p) => {
    const [x, y] = toGraph(p);
    let best = null, bd = Infinity;
    for (const n of N) { const d = Math.hypot(n.x - x, n.y - y); if (d < radius(n) + 6 / k && d < bd) { best = n; bd = d; } }
    return best;
  };
  const zoomAt = ([px, py], factor) => {
    follow = false;
    const [gx, gy] = toGraph([px, py]);
    k = Math.max(0.1, Math.min(6, k * factor));
    tx = px - w / 2 - gx * k; ty = py - h / 2 - gy * k;
    redraw();
  };
  const pointers = new Map();
  let gesture = null;
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, at(e));
    if (pointers.size === 1) {
      const n = hit(at(e));
      gesture = { start: at(e), moved: 0, node: n, tx, ty };
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      gesture = { pinch: true, d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, k, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], moved: Infinity };
      if (gesture.node) gesture.node.fx = null;
    }
  });
  canvas.addEventListener("pointermove", (e) => {
    const p = at(e);
    if (!pointers.size && e.pointerType === "mouse") {          // hovering lights a thing's links
      const n = hit(p);
      if (n !== hover) { hover = n; canvas.style.cursor = n ? "pointer" : "grab"; redraw(); }
      return;
    }
    if (!pointers.has(e.pointerId) || !gesture) return;
    pointers.set(e.pointerId, p);
    if (gesture.pinch) {
      if (pointers.size < 2) return;
      const [a, b] = [...pointers.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      zoomAt(gesture.mid, (gesture.k * d) / gesture.d / k);
      return;
    }
    gesture.moved = Math.max(gesture.moved, Math.hypot(p[0] - gesture.start[0], p[1] - gesture.start[1]));
    if (gesture.moved < 4) return;
    if (gesture.node) {             // a thing dragged: it stays where it's put while held, the rest follow
      const [x, y] = toGraph(p);
      gesture.node.fx = x; gesture.node.fy = y; target = 0.25; follow = false; go(0.25);
      return;
    }
    tx = gesture.tx + p[0] - gesture.start[0]; ty = gesture.ty + p[1] - gesture.start[1];
    follow = false;
    canvas.style.cursor = "grabbing";
    redraw();
  });
  const end = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    const g = gesture;
    if (pointers.size) { if (g && g.pinch) gesture = null; return; }
    gesture = null; target = 0;
    canvas.style.cursor = hover ? "pointer" : "grab";
    if (!g || g.pinch || e.type === "pointercancel") return;
    if (g.node) { g.node.fx = g.node.fy = null; if (g.moved >= 4) return; }
    if (g.moved >= 4) return;
    pick(g.node ? g.node.ref : null);
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("pointerleave", () => { if (hover) { hover = null; redraw(); } });
  canvas.addEventListener("dblclick", (e) => { const n = hit(at(e)); if (n && opts.onOpen) opts.onOpen(n); });
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoomAt(at(e), Math.exp(-e.deltaY * 0.0015)); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
    if (step) { tx += step[0]; ty += step[1]; follow = false; redraw(); e.preventDefault(); }
    else if (e.key === "+" || e.key === "=") { zoomAt([w / 2, h / 2], 1.25); e.preventDefault(); }
    else if (e.key === "-") { zoomAt([w / 2, h / 2], 0.8); e.preventDefault(); }
  });

  const pick = (ref) => {
    picked = ref ? byRef.get(ref) || null : null;
    redraw();
    if (opts.onPick) opts.onPick(picked);
  };
  if (calm()) { for (let i = 0; i < 300; i++) tick(); alpha = 0; fitted = false; redraw(); }
  else { for (let i = 0; i < 60; i++) tick(); go(alpha); }
  return { pick, fit: () => { follow = true; fit(); redraw(); }, zoom: (f) => zoomAt([w / 2, h / 2], f) };
}

// What a graph shows: every thing, or those `steps` links from one; only some kinds; only what the
// party knew by a session; only links someone checked; and, unless asked, nothing without a link.
function graphPart(data, f) {
  const asOf = f.asOf === "" ? Infinity : Number(f.asOf);
  let links = data.links.filter((k) => k.first <= asOf && (!f.checked || !k.found || k.kept));
  const kinds = new Set(f.kinds);
  let nodes = data.nodes.filter((n) => kinds.has(n.kind) && n.first <= asOf);
  let keep = new Set(nodes.map((n) => n.ref));
  links = links.filter((k) => keep.has(k.from) && keep.has(k.to));
  if (f.focus && keep.has(f.focus)) {
    const near = new Map();
    for (const k of links) {
      if (!near.has(k.from)) near.set(k.from, new Set());
      if (!near.has(k.to)) near.set(k.to, new Set());
      near.get(k.from).add(k.to); near.get(k.to).add(k.from);
    }
    let seen = new Set([f.focus]), edge = new Set([f.focus]);
    for (let s = 0; s < f.steps; s++) {
      edge = new Set([...edge].flatMap((r) => [...(near.get(r) || [])]).filter((r) => !seen.has(r)));
      edge.forEach((r) => seen.add(r));
    }
    keep = seen;
    links = links.filter((k) => keep.has(k.from) && keep.has(k.to));
  }
  const linked = new Set(links.flatMap((k) => [k.from, k.to]));
  nodes = nodes.filter((n) => keep.has(n.ref) && (f.lonely || linked.has(n.ref) || n.ref === f.focus));
  return { nodes, links };
}

// "Kael carries the iron key · Session 3", for a thing's card and the list.
function linkLine(k, names, from = null) {
  const other = from && k.from !== from;
  const when = [...new Set(k.seen.map((s) => s.session_title).filter(Boolean))];
  return { text: other ? `${names.get(k.from)} ${k.says} ${names.get(from)}` : `${names.get(k.from)} ${k.says} ${names.get(k.to)}`,
    when: when.length ? when.slice(0, 3).join(", ") + (when.length > 3 ? ` and ${when.length - 3} more` : "")
      : k.party ? "the party" : k.by ? `added by ${k.by}` : "" };
}

async function renderConnections(focus = "") {
  pageTitle("Connections");
  const box = $("#profile");
  if (!box.querySelector(".connections-page")) box.replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted", text: "Drawing the connections…" })));
  let data;
  try { [data] = await Promise.all([loadLinks(), loadParty().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "connections") return;
  const portraits = new Map(((state.party && state.party.characters) || []).map((c) => [`pc:${c.id}`, c.portrait]));
  data.nodes.forEach((n) => { if (portraits.get(n.ref)) n.portrait = portraits.get(n.ref); });
  const names = new Map(data.nodes.map((n) => [n.ref, n.name])), byRef = new Map(data.nodes.map((n) => [n.ref, n]));
  const f = state.graph || (state.graph = { kinds: LINK_KINDS.map(([k]) => k), steps: 2, asOf: "", checked: false, lonely: false, focus: "" });
  if (focus !== undefined && focus !== null) f.focus = byRef.has(focus) ? focus : "";
  const redraw = () => renderConnections(f.focus);
  const changed = (text, error = false) => { state.loreNote = { text, error }; loadLinks.reset(); redraw(); };

  // -- what to show
  const list = `graph-names`;
  const find = el("input", { type: "search", list, placeholder: "Start from…", dir: "auto", "aria-label": "Start from one of them",
    value: f.focus ? names.get(f.focus) : "" });
  const pickByName = () => {
    const v = find.value.trim().toLowerCase(), n = data.nodes.find((x) => x.name.toLowerCase() === v);
    if (n) { f.focus = n.ref; history.replaceState(null, "", `#connections/${n.ref}`); redraw(); }
    else if (!v && f.focus) { f.focus = ""; history.replaceState(null, "", "#connections"); redraw(); }
  };
  find.addEventListener("change", pickByName);
  find.addEventListener("search", pickByName);
  const kinds = el("fieldset", { class: "graph-kinds", "aria-label": "What to show" }, LINK_KINDS.map(([k, label]) =>
    el("label", { class: `graph-kind ${k}` }, el("input", { type: "checkbox", checked: f.kinds.includes(k),
      onchange: (e) => { f.kinds = e.target.checked ? [...f.kinds, k] : f.kinds.filter((x) => x !== k); redraw(); } }),
      el("i", { "aria-hidden": "true" }), label)));
  const steps = f.focus ? toolPick("Steps", [["2", "Two steps"], ["1", "One step"], ["3", "Three steps"], ["9", "Everything joined"]], String(f.steps),
    (v) => { f.steps = Number(v); redraw(); }) : null;
  const asOf = data.sessions.length ? toolPick("As of", [["", "Every session"], ...data.sessions.map((s, i) => [String(i), s.title])], f.asOf,
    (v) => { f.asOf = v; redraw(); }) : null;
  const toggles = el("div", { class: "graph-toggles" },
    el("label", {}, el("input", { type: "checkbox", checked: f.checked, onchange: (e) => { f.checked = e.target.checked; redraw(); } }), "Only links someone checked"),
    el("label", {}, el("input", { type: "checkbox", checked: f.lonely, onchange: (e) => { f.lonely = e.target.checked; redraw(); } }), "Show things with no links"));

  const part = graphPart(data, f);
  const stage = el("div", { class: "graph-stage" });
  const card = el("aside", { class: "graph-card", "aria-live": "polite" });
  const cardFor = (n) => {
    if (!n) {
      card.replaceChildren(el("p", { class: "muted small", text: part.links.length
        ? "Tap a dot to see its links; drag one to move it; drag the rest, scroll or pinch to look around. Double-click a dot to open its page."
        : "" }));
      card.hidden = !part.links.length;
      return;
    }
    const mine = data.links.filter((k) => k.from === n.ref || k.to === n.ref);
    card.hidden = false;
    card.replaceChildren(
      el("div", { class: "graph-card-head" },
        el("span", { class: `graph-dot ${n.kind}`, "aria-hidden": "true" }),
        el("div", {}, el("h3", { dir: "auto", text: n.name }),
          el("p", { class: "muted small", text: [n.rank ? rankName(n.rank) : THING_KIND[n.kind], n.about].filter(Boolean).join(" · ") })),
        el("button", { class: "link-btn", type: "button", "aria-label": "Close", onclick: () => graph.pick(null) }, "Close")),
      el("div", { class: "form-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: () => openNode(n) }, "Open its page"),
        f.focus === n.ref ? null : el("button", { class: "btn", type: "button", onclick: () => { f.focus = n.ref; history.replaceState(null, "", `#connections/${n.ref}`); redraw(); } }, "Start from it"),
        el("button", { class: "btn", type: "button", onclick: () => askFresh(`${n.name}: who and what are they linked to, and how?`) }, "Ask about it")),
      mine.length ? el("ul", { class: "graph-links" }, mine.map((k) => linkItem(k, n.ref))) : el("p", { class: "muted small", text: "No links yet." }),
      data.can_edit ? addLinkForm(n) : null);
  };
  // one link, with what the DM and editors can do to it
  const linkItem = (k, from) => {
    const said = linkLine(k, names, from);
    const li = el("li", { class: k.found && !k.kept ? "unchecked" : "" },
      el("span", { dir: "auto", text: said.text }), said.when ? el("span", { class: "muted small", text: ` · ${said.when}` }) : null,
      k.found && !k.kept ? el("span", { class: "chip small", text: "not checked yet" }) : null);
    if (k.seen.length && k.seen[0].what) li.append(el("p", { class: "muted small", dir: "auto", text: k.seen[0].what }));
    if (data.can_edit && !k.party) {        // the party's own come from party.toml, not a session
      const act = async (call, text) => { try { await call(); changed(text); } catch (e) { changed(e.message, true); } };
      li.append(el("span", { class: "link-acts" },
        k.found && !k.kept ? el("button", { class: "link-btn", type: "button", onclick: () => act(() => api(`/api/links/${k.id}`, jsonBody("PUT", { kept: true })), `Kept: ${said.text}.`) }, "It's right") : null,
        el("button", { class: "link-btn", type: "button", onclick: () => {
          const says = el("input", { type: "text", maxlength: 40, value: k.says, "aria-label": "What the link says" });
          const form = el("form", { class: "link-edit" }, el("span", { text: names.get(k.from) }), says, el("span", { text: names.get(k.to) }),
            el("button", { class: "btn btn-primary", type: "submit" }, "Save"),
            el("button", { class: "btn", type: "button", onclick: () => form.replaceWith(li) }, "Cancel"));
          form.addEventListener("submit", (e) => { e.preventDefault(); act(() => api(`/api/links/${k.id}`, jsonBody("PUT", { says: says.value })), `Changed: ${names.get(k.from)} ${says.value.trim()} ${names.get(k.to)}.`); });
          li.replaceWith(form); says.select();
        } }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it off" }), "Take it off",
          () => act(() => api(`/api/links/${k.id}`, { method: "DELETE" }), `Off: ${said.text}. Reading the sessions again won't bring it back.`))));
    }
    return li;
  };
  const addLinkForm = (n) => {
    const says = el("input", { type: "text", maxlength: 40, placeholder: "carries, guards, serves…", "aria-label": `What ${n.name}'s link says` });
    const to = el("input", { type: "text", list, placeholder: "Who or what", dir: "auto", "aria-label": "Linked to" });
    const said = el("span", { class: "form-note", role: "status" });
    const form = el("form", { class: "link-add" }, el("h4", { text: `Add a link from ${n.name}` }),
      el("div", { class: "link-add-row" }, says, to, el("button", { class: "btn", type: "submit" }, "Add")), said);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const other = data.nodes.find((x) => x.name.toLowerCase() === to.value.trim().toLowerCase());
      if (!other) { said.textContent = "Choose who or what from the list."; return to.focus(); }
      if (!says.value.trim()) { said.textContent = 'Say what the link is: "carries", "guards".'; return says.focus(); }
      try { await api("/api/links", jsonBody("POST", { from: n.ref, to: other.ref, says: says.value })); changed(`Added: ${n.name} ${says.value.trim()} ${other.name}.`); }
      catch (err) { said.textContent = err.message; }
    });
    return form;
  };

  // -- the whole list, for the keyboard and for reading
  const listed = el("details", { class: "graph-list" },
    el("summary", {}, `All the links shown, as a list (${part.links.length})`),
    el("ul", { class: "graph-links" }, [...part.links].sort((a, b) => names.get(a.from).localeCompare(names.get(b.from))).map((k) => linkItem(k, null))));

  const legend = el("p", { class: "graph-legend muted small" }, LINK_KINDS.map(([k, label]) => el("span", {}, el("i", { class: `graph-dot ${k}`, "aria-hidden": "true" }), label)),
    el("span", {}, el("i", { class: "graph-dot boss", "aria-hidden": "true" }), "A boss"),
    el("span", {}, el("i", { class: "graph-dash", "aria-hidden": "true" }), "Found by the AI, not checked yet"));
  const none = !data.links.length;
  box.replaceChildren(el("div", { class: "profile-inner connections-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Connections" }),
      el("p", { class: "muted", text: "Who carries, guards, serves or belongs to what: the party, the NPCs, the places and the items, and how they're linked, read from the sessions. Each line says how, and in which session." })),
    takeLoreNote(),
    el("div", { class: "rule-tools graph-tools" }, el("div", { class: "rule-search" }, find), steps, asOf,
      f.focus ? el("button", { class: "btn", type: "button", onclick: () => { f.focus = ""; history.replaceState(null, "", "#connections"); redraw(); } }, "Show everything") : null),
    el("datalist", { id: list }, data.nodes.map((n) => el("option", { value: n.name, label: THING_KIND[n.kind] }))),
    el("div", { class: "graph-filters" }, kinds, toggles),
    none ? el("p", { class: "muted note", text: data.can_edit
      ? "No links yet. Find them in the sessions below: the language model reads each session for who carries, guards, serves or belongs to what, between the NPCs, places and items already found."
      : "No links yet. The DM or an editor finds them in the sessions." })
      : part.nodes.length ? el("div", { class: "graph-wrap" }, stage, card) : el("p", { class: "muted note", text: "Nothing to show with these choices." }),
    none ? null : legend,
    none ? null : listed,
    data.can_edit ? linkFindBox(data) : null,
    data.can_edit && data.removed ? removedLinksBox(data.removed, redraw) : null));
  if (!part.nodes.length || none) return;
  const graph = forceGraph(stage, part, { focus: f.focus, onPick: cardFor, onOpen: openNode });
  cardFor(f.focus ? byRef.get(f.focus) : null);
}

// A thing's links on its own page, with a small graph around it (one step), and a way to the whole.
function linksSection(ref, name) {
  const section = el("section", { class: "npc-links" }, el("h3", { class: "section-label" }, "Connections"));
  loadLinks().then((data) => {
    const mine = data.links.filter((k) => k.from === ref || k.to === ref);
    const names = new Map(data.nodes.map((n) => [n.ref, n.name]));
    if (!mine.length) {
      section.append(el("p", { class: "muted note" }, `No links for ${name} yet. `, el("a", { href: `#connections/${ref}` }, "The connections"), " show what's found."));
      return;
    }
    const stage = el("div", { class: "graph-stage small" });
    section.append(stage,
      el("ul", { class: "graph-links" }, mine.map((k) => {
        const said = linkLine(k, names, ref);
        return el("li", {}, el("span", { dir: "auto", text: said.text }), said.when ? el("span", { class: "muted small", text: ` · ${said.when}` }) : null);
      })),
      el("p", {}, el("a", { href: `#connections/${ref}` }, "See them in the connections")));
    const portraits = new Map(((state.party && state.party.characters) || []).map((c) => [`pc:${c.id}`, c.portrait]));
    const part = graphPart(data, { kinds: LINK_KINDS.map(([k]) => k), steps: 1, asOf: "", checked: false, lonely: false, focus: ref });
    part.nodes = part.nodes.map((n) => (portraits.get(n.ref) ? { ...n, portrait: portraits.get(n.ref) } : n));
    forceGraph(stage, part, { focus: ref, onOpen: openNode, onPick: (n) => { if (n && n.ref !== ref) openNode(n); },
      label: `${name}'s links, drawn as a graph. The list below has them.` });
  }).catch(() => section.append(el("p", { class: "muted small", text: "The connections couldn't be read." })));
  return section;
}

// Finding the links: one LLM call per part of a session, as for the items; say how many first.
function linkFindBox(data) {
  const x = data.extraction || {}, unread = data.sessions_all - data.sessions_read;
  const box = el("div", { class: "extract-box", id: "link-find" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.new || 0, "new link")} so far` }));
    pollLinkFind();
    return box;
  }
  box.append(el("div", { class: "extract-line" }, el("span", { class: "dot" + (unread ? "" : " ok") }),
    !data.sessions_all ? "No sessions to read yet." : unread ? `${plural(unread, "session")} not read for links yet.` : "Every session has been read for links."));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  if (x.missed) box.append(el("p", { class: "note", text: x.missed }));
  else if (!x.error && x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, "new link")}.` }));
  if (unread) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, "Find the links in them");
    start.addEventListener("click", async () => {
      start.disabled = true;
      let plan;
      try { plan = await api("/api/links/find", jsonBody("POST", { dry_run: true })); }
      catch (e) { start.disabled = false; start.after(el("p", { class: "note error", text: e.message })); return; }
      const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
      start.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
        el("button", { class: "btn", type: "button", onclick: () => renderConnections(state.graph && state.graph.focus) }, "Cancel"),
        el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` })));
      go.addEventListener("click", async () => {
        go.disabled = true;
        try { await api("/api/links/find", jsonBody("POST", {})); }
        catch (e) { state.loreNote = { text: e.message, error: true }; }
        loadLinks.reset();
        renderConnections(state.graph && state.graph.focus);
      });
    });
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down how the party, the NPCs, the places and the items already found are linked: who carries, guards, rules, serves or belongs to what, with the moment it comes up. Best after finding the NPCs, places and items. A link you took off, or changed, isn't brought back." }));
  return box;
}

let linkFindTimer = null;
function pollLinkFind() {
  clearTimeout(linkFindTimer);
  linkFindTimer = setTimeout(async () => {
    let x;
    try { x = await api("/api/links/find"); } catch (e) { pollLinkFind(); return; }
    if (state.view.kind !== "connections") return;
    if (x.running && state.links) { state.links.extraction = x; const b = $("#link-find"); if (b) b.replaceWith(linkFindBox(state.links)); else pollLinkFind(); }
    else if (!x.running) { loadLinks.reset(); renderConnections(state.graph && state.graph.focus); }
  }, 3000);
}

function removedLinksBox(count, redraw) {
  const box = el("details", { class: "removed-box" }, el("summary", {}, `Links taken off (${count})`));
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    let r;
    try { r = await api("/api/links/removed"); } catch (e) { box.append(el("p", { class: "note error", text: e.message })); return; }
    box.append(el("p", { class: "muted small", text: "Reading the sessions again doesn't bring these back. Let one back, and the next reading may find it again." }),
      el("ul", { class: "removed-list" }, r.removed.map((x) => el("li", {},
        el("span", { dir: "auto", text: `${x.from_name} ${x.says} ${x.to_name}` }), el("span", { class: "muted small", text: ` · ${x.date}${x.by ? `, by ${x.by}` : ""}` }),
        el("button", { class: "link-btn", type: "button", onclick: async () => {
          try { await api(`/api/links/removed/${x.n}`, jsonBody("POST", { from: x.from, to: x.to })); state.loreNote = { text: `${x.from_name} ${x.says} ${x.to_name} may be found again.` }; }
          catch (e) { state.loreNote = { text: e.message, error: true }; }
          loadLinks.reset(); redraw();
        } }, "Let it back")))));
  });
  return box;
}

// The names taken off the NPCs, places or items: reading any session again leaves them off.
function removedNamesBox(what, redraw) {
  const label = { npcs: "NPCs", places: "places", items: "items" }[what];
  const box = el("details", { class: "removed-box" }, el("summary", {}, `Names taken off the ${label}`));
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    let r;
    try { r = await api(`/api/lore/removed/${what}`); } catch (e) { box.append(el("p", { class: "note error", text: e.message })); return; }
    if (!r.removed.length) { box.append(el("p", { class: "muted small", text: "None yet." })); return; }
    box.append(el("p", { class: "muted small", text: "Reading the sessions again, any of them, doesn't bring these back, under any of their spellings. Let one back, and the next reading may find it again." }),
      el("ul", { class: "removed-list" }, r.removed.map((x) => el("li", {},
        el("bdi", { text: x.name }), x.aliases && x.aliases.length ? el("span", { class: "muted small", dir: "auto", text: ` (${x.aliases.join(", ")})` }) : null,
        el("span", { class: "muted small", text: ` · ${x.character ? "one of the party, " : ""}${x.date || ""}${x.by ? `, by ${x.by}` : ""}` }),
        el("button", { class: "link-btn", type: "button", onclick: async () => {
          try { await api(`/api/lore/removed/${what}/${x.n}`, jsonBody("POST", { name: x.name })); state.loreNote = { text: `${x.name} may be found again.` }; }
          catch (e) { state.loreNote = { text: e.message, error: true }; }
          redraw();
        } }, "Let it back")))));
  });
  return box;
}
