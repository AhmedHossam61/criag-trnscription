"use strict";

/* Writing on a comic's pages (#comics/<id>/write/<n>): speech bubbles, narration and sound effects put on a
   picture by hand. The page is drawn on a canvas, the same way on the screen and when it's saved, so what
   they see is what everyone reads. The server keeps the picture without the words (server/comics.py), and
   the words apart from it, to change them later.

   An item's place and sizes are in thousandths of the page's width, whatever the picture's own size. */

/* ----------------------------------------------------------- the lettering */

const LETTERS = {
  comic: { label: "Comic", weight: 700, line: 1.12, css: '"Comic Neue", "Baloo Bhaijaan 2", "Comic Sans MS", sans-serif' },
  hand: { label: "Handwritten", weight: 400, line: 1.1, css: '"Patrick Hand", "Baloo Bhaijaan 2", "Segoe Print", sans-serif' },
  story: { label: "Storybook", weight: 500, line: 1.18, css: '"Alegreya", "Noto Naskh Arabic", Georgia, serif' },
  old: { label: "Ancient", weight: 400, line: 1.18, css: '"MedievalSharp", "Noto Naskh Arabic", Georgia, serif' },
  loud: { label: "Loud", weight: 400, line: 1.02, css: '"Bangers", "Lalezar", Impact, sans-serif' },
};
const LETTERS_FROM = "https://fonts.googleapis.com/css2?family=Baloo+Bhaijaan+2:wght@700&family=Bangers&family=Comic+Neue:wght@700"
  + "&family=Lalezar&family=MedievalSharp&family=Patrick+Hand&display=swap";

// fx, fy: how much of the shape its words may fill; ratio: how tall it is for its width when it fits itself to them
const KINDS = {
  speech: { label: "Speech", fx: .78, fy: .7, ratio: .62, tail: true, looks: "bubble" },
  thought: { label: "Thought", fx: .72, fy: .62, ratio: .68, tail: true, looks: "bubble" },
  shout: { label: "Shout", fx: .66, fy: .58, ratio: .7, tail: true, looks: "bubble", font: "loud", size: 44 },
  whisper: { label: "Whisper", fx: .74, fy: .64, ratio: .62, tail: true, looks: "bubble", size: 28 },
  caption: { label: "Narration", fx: 1, fy: 1, pad: .55, ratio: .42, looks: "bubble", font: "story", fill: "#e9d9b0", ink: "#2a1c0c" },
  sound: { label: "Sound effect", fx: 1, fy: 1, looks: "sound", font: "loud", size: 110, tilt: -8, ink: "#ffd23f", fill: "#141214" },
};
// Pairs of colours that read well: [name, the letters', the bubble's (or a sound effect's edge)]
const LOOKS = {
  bubble: [["Paper", "#141214", "#f4f0e6"], ["White", "#000000", "#ffffff"], ["Parchment", "#2a1c0c", "#e9d9b0"],
    ["Night", "#efe6d2", "#17151c"], ["Blood", "#ffd9c9", "#4a0f12"], ["Arcane", "#bcd4ff", "#12204a"]],
  sound: [["Gold", "#ffd23f", "#141214"], ["Red", "#ff4a2e", "#141214"], ["Ice", "#c9ecff", "#10254a"],
    ["White", "#ffffff", "#141214"], ["Black", "#141214", "#f4f0e6"]],
};
const PAGE_W = 1000;      // the width every length is a part of

let lettersCome = null;
// The letters these items use, there before they're measured or drawn. False when they couldn't be fetched.
async function lettersReady(items) {
  lettersCome ||= new Promise((done) => {
    const link = el("link", { rel: "stylesheet", href: LETTERS_FROM });
    link.addEventListener("load", () => done(true));
    link.addEventListener("error", () => { lettersCome = null; link.remove(); done(false); });
    document.head.append(link);
  });
  const soon = (promise) => Promise.race([promise, new Promise((r) => setTimeout(r, 8000, false))]);
  const fetched = await soon(lettersCome);
  const loads = items.map((i) => document.fonts.load(lettersOf(i), i.text || "A"));
  const faces = await soon(Promise.all(loads).catch(() => false));
  return Boolean(fetched && faces);
}

const lettersOf = (i) => `${LETTERS[i.font].weight} ${i.size}px ${LETTERS[i.font].css}`;
const isRtl = (text) => /^[^A-Za-z\u0590-\u08ff]*[\u0590-\u08ff\ufb1d-\ufefc]/.test(text);

/* ------------------------------------------------------------- the shapes */

const measuring = document.createElement("canvas").getContext("2d");

function linesIn(text, width) {
  const out = [];
  for (const part of text.split("\n")) {
    let line = "";
    for (const word of part.split(/\s+/).filter(Boolean)) {
      const next = line ? `${line} ${word}` : word;
      if (line && measuring.measureText(next).width > width) { out.push(line); line = word; } else line = next;
    }
    out.push(line);
  }
  return out;
}

// The words in as few lines as the width allows, those about as long as each other (no word left alone at the end)
function evenLines(text, width) {
  const lines = linesIn(text, width);
  if (lines.length < 2) return lines;
  let low = width / 3, high = width;
  for (let n = 0; n < 7; n++) {
    const mid = (low + high) / 2;
    if (linesIn(text, mid).length <= lines.length) high = mid; else low = mid;
  }
  return linesIn(text, high);
}

// How big an item is and how its words break: never smaller than they need, so none are cut off.
function sizeUp(i) {
  const K = KINDS[i.kind], lineH = i.size * LETTERS[i.font].line, pad = (K.pad || 0) * i.size, text = i.text.trim();
  measuring.font = lettersOf(i);
  const wide = (words) => Math.max(0, ...words.map((w) => measuring.measureText(w).width));
  if (i.kind === "sound") {
    const lines = text.split("\n");
    return { w: Math.max(wide(lines), i.size) + i.size * .3, h: lines.length * lineH, lines, lineH };
  }
  const longest = wide(text.split(/\s+/));
  const around = (w) => {
    const lines = evenLines(text, Math.max(w * K.fx - 2 * pad, longest));
    return { w: Math.max(w, wide(lines) / K.fx + 2 * pad), h: lines.length * lineH / K.fy + 2 * pad, lines, lineH };
  };
  if (!i.auto) {
    const need = around(i.w);
    return { ...need, h: Math.max(i.h, need.h) };
  }
  let fit;
  for (let w = 90; w <= 640; w += 14) { fit = around(w); if (fit.h <= fit.w * K.ratio) break; }
  const w = Math.max(i.kind === "caption" ? 60 : 110, wide(fit.lines) / K.fx + 2 * pad);
  return { ...fit, w, h: Math.max(fit.h, K.pad ? 0 : w * .42) };
}

// The same small unevenness every time an item is drawn, a different one for each
function handOf(id) {
  let seed = 7;
  for (const c of id) seed = (seed * 31 + c.charCodeAt(0)) >>> 0;
  return () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
}

function shapeOf(i, w, h) {
  const path = new Path2D(), a = w / 2, b = h / 2, hand = handOf(i.id);
  if (i.kind === "caption") { path.rect(-a, -b, w, h); return path; }
  if (i.kind === "shout") {
    const spikes = 2 * Math.round(8 + Math.min(8, (w + h) / 130));
    for (let n = 0; n < spikes; n++) {
      const turn = (n + (hand() - .5) * .35) / spikes * 2 * Math.PI, far = n % 2 ? .83 : 1.02 + hand() * .16;
      path.lineTo(Math.cos(turn) * a * far, Math.sin(turn) * b * far);
    }
    path.closePath();
    return path;
  }
  if (i.kind === "thought") {
    // puffs as long as each other all the way round, however stretched it is
    const N = 240, A = a * .93, B = b * .93, along = [0];
    const at = (n) => { const t = n / N * 2 * Math.PI; return [Math.cos(t) * A, Math.sin(t) * B]; };
    for (let n = 1; n <= N; n++) along.push(along[n - 1] + Math.hypot(at(n)[0] - at(n - 1)[0], at(n)[1] - at(n - 1)[1]));
    const puffs = Math.max(8, Math.round(along[N] / (i.size * 1.35 + 12))), each = along[N] / puffs;
    const after = (length) => { const n = along.findIndex((l) => l >= length); return at(n < 0 ? N : n); };
    path.moveTo(...at(0));
    for (let n = 0; n < puffs; n++) {
      const [x, y] = after((n + .5) * each), nx = x / A ** 2, ny = y / B ** 2, out = each * (.5 + hand() * .16) / Math.hypot(nx, ny);
      path.quadraticCurveTo(x + nx * out, y + ny * out, ...(n === puffs - 1 ? at(0) : after((n + 1) * each)));
    }
    path.closePath();
    return path;
  }
  // a rounded shape between a circle and a box, drawn a little by hand
  const p1 = hand() * 6.3, p2 = hand() * 6.3, p3 = hand() * 6.3, points = [], N = 72, round = 2 / 2.5;
  for (let n = 0; n < N; n++) {
    const t = n / N * 2 * Math.PI, c = Math.cos(t), s = Math.sin(t);
    const far = 1 + .012 * Math.sin(2 * t + p1) + .012 * Math.sin(3 * t + p2) + .005 * Math.sin(7 * t + p3);
    points.push([Math.sign(c) * Math.abs(c) ** round * a * far, Math.sign(s) * Math.abs(s) ** round * b * far]);
  }
  const mid = (p, q) => [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
  path.moveTo(...mid(points[N - 1], points[0]));
  points.forEach((p, n) => path.quadraticCurveTo(...p, ...mid(p, points[(n + 1) % N])));
  path.closePath();
  return path;
}

// The tail, from inside the bubble to where it points (or a thought's trail of puffs), in the bubble's own axes
function tailOf(i, w, h) {
  if (!i.tail || !KINDS[i.kind].tail) return null;
  const turn = -i.tilt * Math.PI / 180, dx = i.tail[0] - i.x, dy = i.tail[1] - i.y;
  const x = dx * Math.cos(turn) - dy * Math.sin(turn), y = dx * Math.sin(turn) + dy * Math.cos(turn), far = Math.hypot(x, y);
  const edge = 1 / Math.hypot(x / far / (w / 2), y / far / (h / 2));        // from the middle to the edge, that way
  if (!far || far < edge * 1.04) return null;
  const ux = x / far, uy = y / far, path = new Path2D();
  if (i.kind === "thought") {
    const gap = far - edge, big = Math.min(i.size * .5, gap * .24);
    for (const [part, r] of [[.24, big], [.6, big * .66], [.92, big * .4]]) {
      const at = edge * 1.06 + (gap - edge * .06) * part;
      path.moveTo(ux * at + r, uy * at);
      path.arc(ux * at, uy * at, r, 0, 2 * Math.PI);
    }
    return path;
  }
  const from = edge * .72, half = Math.min(Math.min(w, h) * .17, i.size * .6);
  const bend = Math.min(far - from, 160) * .14 * (x < 0 ? 1 : -1), bx = ux * (from + far) / 2 - uy * bend, by = uy * (from + far) / 2 + ux * bend;
  path.moveTo(ux * from - uy * half, uy * from + ux * half);
  path.quadraticCurveTo(bx - uy * half * .35, by + ux * half * .35, x, y);
  path.quadraticCurveTo(bx + uy * half * .35, by - ux * half * .35, ux * from + uy * half, uy * from - ux * half);
  path.closePath();
  return path;
}

const lightness = (hex) => [1, 3, 5].reduce((sum, at, n) => sum + parseInt(hex.slice(at, at + 2), 16) * [.299, .587, .114][n], 0) / 255;

function drawItem(ctx, i) {
  const { w, h, lines, lineH } = sizeUp(i), sound = i.kind === "sound";
  ctx.save();
  ctx.translate(i.x, i.y);
  ctx.rotate(i.tilt * Math.PI / 180);
  ctx.lineJoin = ctx.lineCap = "round";
  if (!sound) {
    const shape = shapeOf(i, w, h), tail = tailOf(i, w, h), line = Math.min(7, Math.max(3, i.size * .11));
    // both outlines first, then both insides over them: one shape, with no line where the tail joins it
    ctx.strokeStyle = lightness(i.fill) > .35 ? "#141214" : i.ink;
    ctx.lineWidth = 2 * line;
    ctx.stroke(shape);
    if (tail) ctx.stroke(tail);
    ctx.fillStyle = i.fill;
    ctx.fill(shape);
    if (tail) ctx.fill(tail);
    if (i.kind === "whisper") {          // a broken line inside its edge, where dark art can't hide it
      const by = line * 2;
      ctx.save();
      ctx.scale(1 - 2 * by / w, 1 - 2 * by / h);
      ctx.strokeStyle = i.ink;
      ctx.lineWidth = line * .55;
      ctx.setLineDash([line * 2, line * 2.4]);
      ctx.stroke(shape);
      ctx.restore();
    }
  }
  ctx.font = lettersOf(i);
  const rtl = isRtl(i.text), left = i.kind === "caption" && lines.length > 1;
  ctx.direction = rtl ? "rtl" : "ltr";
  ctx.textAlign = left ? "start" : "center";
  const tall = ctx.measureText("H").actualBoundingBoxAscent;
  const edge = left ? (rtl ? 1 : -1) * Math.max(...lines.map((l) => ctx.measureText(l).width)) / 2 : 0;
  lines.forEach((words, n) => {
    const y = (n - (lines.length - 1) / 2) * lineH + tall / 2;
    if (sound) { ctx.strokeStyle = i.fill; ctx.lineWidth = i.size * .2; ctx.strokeText(words, edge, y); }
    ctx.fillStyle = i.ink;
    ctx.fillText(words, edge, y);
  });
  ctx.restore();
}

function drawPage(canvas, picture, items) {
  const ctx = canvas.getContext("2d"), k = canvas.width / PAGE_W;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = "#fff";                              // under a picture with see-through parts
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(picture, 0, 0, canvas.width, canvas.height);
  ctx.setTransform(k, 0, 0, k, 0, 0);
  for (const i of items) drawItem(ctx, i);
}

// The finished page as a file: at the picture's own size, or bigger when it's small, so the letters stay sharp.
// Phones refuse a canvas of more than 16 million pixels.
async function pagePicture(picture, items) {
  const w = picture.naturalWidth, h = picture.naturalHeight;
  const k = Math.min(Math.max(1, 1600 / w), Math.sqrt(16e6 / (w * h)), 16000 / h);
  const canvas = el("canvas");
  canvas.width = Math.round(w * k);
  canvas.height = Math.round(h * k);
  drawPage(canvas, picture, items);
  const file = await new Promise((done) => canvas.toBlob(done, "image/jpeg", .92));
  canvas.width = canvas.height = 0;                    // gives a phone its memory back now
  if (!file) throw new Error("this browser couldn't draw the page");
  return file;
}

/* ------------------------------------------------------------ the page */

const WRITER_ICONS = {
  speech: '<path d="M12 5c5 0 8.5 2.6 8.5 6s-3.5 6-8.5 6c-.9 0-1.800-.1-2.600-.3L5 20l1-4.200C4.400 14.700 3.500 13 3.500 11 3.500 7.600 7 5 12 5z"/>',
  thought: '<path d="M7.500 15.500a3.500 3.500 0 0 1-1-6.800 4.500 4.500 0 0 1 8.300-2 3.800 3.800 0 0 1 4.700 3.800 3.500 3.500 0 0 1-3.500 5z"/><circle cx="7" cy="18.300" r="1.300"/><circle cx="4.300" cy="20.600" r=".7"/>',
  shout: '<path d="m12 3 2 4 4.500-1.800-1 4.300L21.500 11l-3.500 2.500 1.500 4-4.500-.8L12 20.500l-2.500-3.800-4.700 1 1.500-4.200L2.500 11l4-1.500-1-4.300L10 7z"/>',
  whisper: '<path stroke-dasharray="2.600 2.600" d="M12 5c5 0 8.500 2.600 8.500 6s-3.500 6-8.500 6c-.9 0-1.800-.1-2.600-.3L5 20l1-4.200C4.400 14.700 3.500 13 3.500 11 3.500 7.600 7 5 12 5z"/>',
  caption: '<path d="M3.500 7h17v10h-17z"/><path d="M6.500 10.500h11M6.500 13.500h7"/>',
  sound: '<path d="M4 15.500 6 8l3 5 2.500-7 2 7.500L17 7l3 8.500"/><path d="M4 19h16"/>',
};
let writer = null;       // the page being written on: what route(), leaving and the shortcuts ask

// Asked by unsaved() (core.js) before the page is left
function writerUnsaved() { return Boolean(writer && writer.root.isConnected && writer.dirty()); }

const wordsKey = (id, rev) => `lorekeeper.words${SIGNED_IN ? `:${SIGNED_IN}` : ""}:${id}:${rev}`;

async function renderWriter(id, number) {
  const comic = (state.comics || []).find((m) => m.id === id), here = state.here;
  if (!comic || !can("write_comics")) {
    if (!state.status) { setTimeout(() => { if (state.here === here) renderWriter(id, number); }, 300); return; }
    return renderComic(id);
  }
  const n = Math.min(Math.max(1, Number(number) || 1), comic.pages.length);
  $("#chat-title").textContent = `Writing on “${comic.title}”`;
  document.title = `Writing on “${comic.title}” · ${partyName()} Lore`;
  const root = el("div", { class: "profile-inner writer" }), body = el("div", { class: "w-body" }, el("p", { class: "muted", text: "Opening the page…" }));
  root.append(el("header", { class: "page-head" },
    el("a", { class: "eyebrow", href: `#comics/${id}` }, "← ", comic.title),
    el("h2", { text: comic.pages.length > 1 ? `Write on page ${n}` : "Write on the page" })), body);
  $("#profile").replaceChildren(root);
  $("#appearances").replaceChildren();
  let pages;
  const picture = new Image();
  try {
    ({ pages } = await api(`/api/comics/${id}/words`));
    picture.src = pages[n - 1].clean;
    await picture.decode();
  } catch (e) {
    if (state.here === here) body.replaceChildren(el("p", { class: "note error", text: `The page didn't open: ${e.message}` }));
    return;
  }
  if (state.here !== here || !root.isConnected) return;
  openWriter(root, body, comic, pages[n - 1], picture, n);
}

function openWriter(root, body, comic, page, picture, n) {
  const pageH = PAGE_W * picture.naturalHeight / picture.naturalWidth;
  const copy = (x) => JSON.parse(JSON.stringify(x));
  let items = copy(page.items), saved = JSON.stringify(items), chosen = null, saving = false;
  const now = () => JSON.stringify(items);
  const dirty = () => now() !== saved;
  const picked = () => items.find((i) => i.id === chosen) || null;

  /* what they did, to undo it */
  const past = [], ahead = [];
  let before = now(), typing = 0;
  const kept = () => wordsKey(comic.id, page.rev);
  // A change made: `soon` for ones that come in a stream (typing, a slider), kept as one step
  function changed(soon = false) {
    clearTimeout(typing);
    if (picked()) loosen(picked());
    if (soon) typing = setTimeout(step, 700); else step();
    draw();
    keepCopy();
    showState();
  }
  function step() {
    clearTimeout(typing);
    typing = 0;
    if (now() === before) return;
    past.push(before);
    if (past.length > 100) past.shift();
    ahead.length = 0;
    before = now();
    showState();
  }
  function goTo(from, to) {
    step();
    if (!from.length) return;
    to.push(before);
    before = from.pop();
    items = JSON.parse(before);
    if (!picked()) chosen = null;
    layOut(); draw(); showPanel(); keepCopy(); showState();
  }
  // In this browser until it's saved: a closed tab or a dropped connection loses nothing
  let copying = 0;
  function keepCopy() {
    clearTimeout(copying);
    copying = setTimeout(() => {
      if (dirty()) storage.set(kept(), items); else dropCopy();
    }, 400);
  }
  function dropCopy(key = kept()) { clearTimeout(copying); try { localStorage.removeItem(key); } catch (e) {} }

  /* the picture, and a button over each item: what's pressed, dragged and reached with the keys */
  const canvas = el("canvas", { "aria-hidden": "true" });
  const layer = el("div", { class: "w-layer" });
  const sizer = el("button", { class: "w-handle w-size", type: "button", title: "Drag to resize", "aria-label": "Resize: drag, or use the arrow keys" });
  const pointer = el("button", { class: "w-handle w-tail", type: "button", title: "Drag to whoever says it", "aria-label": "Where it points: drag, or use the arrow keys" });
  const stage = el("div", { class: "w-stage", style: `--w: ${picture.naturalWidth}; --h: ${picture.naturalHeight}` }, canvas, layer);
  const boxes = new Map();
  const unit = () => stage.clientWidth / PAGE_W;       // screen pixels in a thousandth of the page
  const percent = (x, y) => [`${x / PAGE_W * 100}%`, `${y / pageH * 100}%`];

  let waiting = 0;
  function draw() {
    if (waiting) return;
    waiting = requestAnimationFrame(() => {
      waiting = 0;
      const w = Math.round(stage.clientWidth * Math.min(2, devicePixelRatio || 1));
      if (!w) return;
      if (canvas.width !== w) { canvas.width = w; canvas.height = Math.round(w * pageH / PAGE_W); }
      drawPage(canvas, picture, items);
      place();
    });
  }
  function place() {
    for (const i of items) {
      const box = boxes.get(i.id);
      if (!box) continue;
      const { w, h } = sizeUp(i), [left, top] = percent(i.x, i.y);
      Object.assign(box.style, { left, top, width: `${w / PAGE_W * 100}%`, height: `${h / pageH * 100}%`,
        transform: `translate(-50%, -50%) rotate(${i.tilt}deg)` });
      box.setAttribute("aria-label", `${KINDS[i.kind].label}: ${i.text.trim() || "nothing yet"}`);
    }
    const i = picked();
    sizer.hidden = !i;
    pointer.hidden = !i || !i.tail || !KINDS[i.kind].tail;
    if (!i) return;
    const { w, h } = sizeUp(i), turn = i.tilt * Math.PI / 180, x = w / 2, y = h / 2;
    [sizer.style.left, sizer.style.top] = percent(i.x + x * Math.cos(turn) - y * Math.sin(turn), i.y + x * Math.sin(turn) + y * Math.cos(turn));
    if (!pointer.hidden) [pointer.style.left, pointer.style.top] = percent(...i.tail);
  }
  // A button for each item, in their order (the last is on top); the ones there already are kept, focus and all
  function layOut() {
    for (const [id, box] of boxes) if (!items.some((i) => i.id === id)) { box.remove(); boxes.delete(id); }
    for (const i of items) {
      let box = boxes.get(i.id);
      if (!box) {
        box = el("button", { class: "w-item", type: "button", "data-id": i.id });
        boxes.set(i.id, box);
        dragged(box, () => items.find((x) => x.id === box.dataset.id), move, { pick: true });
        box.addEventListener("focus", () => pick(box.dataset.id));
        box.addEventListener("dblclick", write);
        box.addEventListener("keydown", itemKeys);
      }
      box.classList.toggle("round", i.kind !== "caption" && i.kind !== "sound");
      box.classList.toggle("on", i.id === chosen);
    }
    const order = [...items.map((i) => boxes.get(i.id)), sizer, pointer];
    if (order.some((node, k) => layer.children[k] !== node)) layer.replaceChildren(...order);
    place();
  }

  const inside = (v, most) => Math.min(Math.max(v, 0), most);
  function move(i, dx, dy, from) {
    i.x = inside(from.x + dx, PAGE_W);
    i.y = inside(from.y + dy, pageH);
    loosen(i);
  }
  // A tail nobody has pointed yet stays with its bubble, under it (or over it, at the foot of the page)
  // however big its words make it; one that points at someone stays on them.
  function loosen(i) {
    if (!i.tail || i.tail_set) return;
    const far = sizeUp(i).h / 2 + 62;
    i.tail = [inside(i.x - 60, PAGE_W), i.y + far < pageH - 6 ? i.y + far : inside(i.y - far, pageH)];
  }
  function point(i, dx, dy, from) {
    i.tail = [inside(from.tail[0] + dx, PAGE_W), inside(from.tail[1] + dy, pageH)];
    i.tail_set = true;
  }
  function resize(i, dx, dy, from) {
    const turn = -i.tilt * Math.PI / 180, x = dx * Math.cos(turn) - dy * Math.sin(turn), y = dx * Math.sin(turn) + dy * Math.cos(turn);
    const { w, h } = from.box;
    if (i.kind === "sound") { i.size = inside(Math.round(from.size * Math.max(.1, (w + 2 * x) / w)), 400) || 8; i.size = Math.max(12, i.size); return; }
    i.auto = false;
    i.w = Math.min(Math.max(50, w + 2 * x), 2 * PAGE_W);
    i.h = Math.min(Math.max(30, h + 2 * y), 2 * pageH);
  }
  // Dragging `node` changes what `which` gives with `how`; the pointer is held, so it can leave the node
  function dragged(node, which, how, { pick: choose = false } = {}) {
    node.addEventListener("pointerdown", (e) => {
      if (e.button || !which()) return;
      e.preventDefault();
      node.focus({ preventScroll: true });
      if (choose) pick(which().id);
      const i = which(), from = { ...copy(i), box: sizeUp(i) }, k = unit(), sx = e.clientX, sy = e.clientY;
      let far = false;
      node.setPointerCapture(e.pointerId);
      const go = (m) => {
        const dx = (m.clientX - sx) / k, dy = (m.clientY - sy) / k;
        if (!far && Math.hypot(m.clientX - sx, m.clientY - sy) < 4) return;      // a press that shook isn't a drag
        far = true;
        how(i, dx, dy, from);
        draw();
      };
      const end = () => {
        for (const [kind, f] of [["pointermove", go], ["pointerup", end], ["pointercancel", end]]) node.removeEventListener(kind, f);
        if (far) { changed(); showPanel(); }
      };
      node.addEventListener("pointermove", go);
      node.addEventListener("pointerup", end);
      node.addEventListener("pointercancel", end);
    });
  }
  const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  function nudged(e, how) {
    const i = picked(), by = ARROWS[e.key];
    if (!by || !i || e.altKey || e.ctrlKey || e.metaKey) return false;
    e.preventDefault();
    const far = e.shiftKey ? 25 : 4;
    how(i, by[0] * far, by[1] * far, { ...copy(i), box: sizeUp(i) });
    changed(true);
    return true;
  }
  function itemKeys(e) {
    if (nudged(e, move)) return;
    if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); remove(); }
    else if (e.key === "Enter") { e.preventDefault(); write(); }
    else if (e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey) write();   // the letter lands in the box
  }
  dragged(sizer, picked, resize);
  dragged(pointer, picked, point);
  sizer.addEventListener("keydown", (e) => nudged(e, resize));
  pointer.addEventListener("keydown", (e) => nudged(e, point));
  stage.addEventListener("pointerdown", (e) => { if (e.target === layer || e.target === canvas) pick(null); });

  function pick(id) {
    if (id === chosen) return;
    step();
    chosen = id;
    layOut();
    showPanel();
  }
  // To the box where its words are typed
  function write() {
    const box = $("textarea", panel);
    if (!box) return;
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
  }

  const newId = () => Math.random().toString(36).slice(2, 10);
  function add(kind) {
    const K = KINDS[kind], view = $("#profile").getBoundingClientRect(), box = stage.getBoundingClientRect();
    // in the middle of the part of the page that's on the screen, each a little lower than the last
    const top = Math.max(view.top, box.top), bottom = Math.min(view.bottom, box.bottom);
    let y = box.height ? inside(((top + Math.max(top, bottom)) / 2 - box.top) / unit(), pageH) : pageH / 2, x = PAGE_W / 2;
    while (items.some((i) => Math.hypot(i.x - x, i.y - y) < 30)) { x += 40; y += 50; }
    x = inside(x, PAGE_W - 80); y = inside(y, pageH - 40);
    const i = { id: newId(), kind, text: kind === "sound" ? "BOOM!" : "", x, y, w: 0, h: 0, auto: true,
      tail: K.tail ? [x, y] : null, tail_set: false, font: K.font || "comic", size: K.size || 34,
      tilt: K.tilt || 0, ink: K.ink || "#141214", fill: K.fill || "#f4f0e6" };
    items.push(i);
    chosen = i.id;
    layOut(); changed(); showPanel();
    write();
    requestAnimationFrame(inSight);
    if (kind === "sound") $("textarea", panel).select();
    lettersReady([i]).then(draw);
  }
  function remove() {
    if (!picked()) return;
    items = items.filter((i) => i.id !== chosen);
    chosen = null;
    layOut(); changed(); showPanel();
  }
  function twin() {
    const i = { ...copy(picked()), id: newId() };
    i.x = inside(i.x + 40, PAGE_W); i.y = inside(i.y + 50, pageH);
    if (i.tail) i.tail = [inside(i.tail[0] + 40, PAGE_W), inside(i.tail[1] + 50, pageH)];
    items.push(i);
    chosen = i.id;
    layOut(); changed(); showPanel();
  }
  function restack(top) {
    const i = picked();
    items = items.filter((x) => x !== i);
    if (top) items.push(i); else items.unshift(i);
    layOut(); changed();
  }

  /* the panel beside the page: the item picked, or what to do */
  let howOpen = null;
  const panel = el("section", { class: "w-panel", "aria-label": "What's picked", "data-own-save": "" });
  function showPanel() {
    const i = picked();
    panel.classList.toggle("empty", !i);
    if (!i) {
      panel.replaceChildren(el("h3", { text: items.length ? "Press a bubble to change it" : "Nothing written yet" }),
        el("p", { class: "muted small", text: items.length ? "Drag one to move it. Drag its round handle to resize it, and the pointed one to whoever is talking."
          : "Add a bubble, a narration box or a sound effect above, type its words, and drag it where it goes." }),
        items.length ? confirmButton(el("button", { class: "btn", type: "button" }, "Take all the words off"), "Take them off", () => {
          items = [];
          layOut(); changed(); showPanel();
        }) : "");
      return;
    }
    const K = KINDS[i.kind], sound = i.kind === "sound";
    const words = el("textarea", { rows: 3, dir: "auto", maxlength: 600, "aria-label": "What it says",
      placeholder: { caption: "Later that night…", sound: "BOOM!", thought: "What they think" }[i.kind] || "What they say" });
    words.value = i.text;
    words.addEventListener("input", () => { i.text = words.value; changed(true); lettersReady([i]).then(draw); });
    words.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); boxes.get(i.id).focus({ preventScroll: true }); } });
    const kind = el("select", { "aria-label": "Kind" }, Object.entries(KINDS).map(([key, k]) => el("option", { value: key, selected: key === i.kind }, k.label)));
    kind.addEventListener("change", () => {
      const to = KINDS[kind.value], was = KINDS[i.kind];
      // what they left as it came changes with the kind; what they chose stays
      if (i.font === (was.font || "comic")) i.font = to.font || "comic";
      if (i.size === (was.size || 34)) i.size = to.size || 34;
      if (i.tilt === (was.tilt || 0)) i.tilt = to.tilt || 0;
      if (i.ink === (was.ink || "#141214") && i.fill === (was.fill || "#f4f0e6")) { i.ink = to.ink || "#141214"; i.fill = to.fill || "#f4f0e6"; }
      i.kind = kind.value;
      i.tail = to.tail ? i.tail || [i.x, i.y] : null;
      if (!i.tail) i.tail_set = false;
      layOut(); changed(); showPanel(); lettersReady([i]).then(draw);
    });
    const font = el("select", { "aria-label": "Letters" }, Object.entries(LETTERS).map(([key, f]) => el("option", { value: key, selected: key === i.font }, f.label)));
    font.addEventListener("change", () => { i.font = font.value; changed(); lettersReady([i]).then(draw); });
    const slider = (label, key, min, max) => {
      const input = el("input", { type: "range", min, max, value: Math.round(i[key]), "aria-label": label });
      input.addEventListener("input", () => { i[key] = Number(input.value); changed(true); });
      return el("label", { class: "field" }, el("span", { text: label }), input);
    };
    const colour = (label, key) => {
      const input = el("input", { type: "color", value: i[key], "aria-label": label });
      input.addEventListener("input", () => { i[key] = input.value; changed(true); });
      return el("label", { class: "w-colour" }, input, label);
    };
    const looks = el("div", { class: "w-looks", role: "group", "aria-label": "Colours" }, LOOKS[K.looks].map(([name, ink, fill]) =>
      el("button", { type: "button", title: name, "aria-label": name, style: `background: ${fill}; color: ${ink}`,
        "aria-pressed": String(i.ink === ink && i.fill === fill),
        onclick: () => { Object.assign(i, { ink, fill }); changed(); showPanel(); } }, "Aa")));
    const act = (label, does) => el("button", { class: "btn", type: "button", onclick: does }, label);
    const tail = el("input", { type: "checkbox", checked: Boolean(i.tail) });
    tail.addEventListener("change", () => { i.tail = tail.checked ? [i.x, i.y] : null; i.tail_set = false; changed(); });
    // folded on a phone, so the page stays in sight; as they left it from then on
    const how = el("details", { class: "w-how", open: howOpen ?? !matchMedia("(max-width: 900px)").matches }, el("summary", {}, "How it looks"),
      el("div", { class: "w-pair" }, el("label", { class: "field" }, el("span", { text: "Kind" }), kind), el("label", { class: "field" }, el("span", { text: "Letters" }), font)),
      el("div", { class: "w-pair" }, slider("Letter size", "size", 14, sound ? 300 : 90), slider("Tilt", "tilt", -45, 45)),
      looks,
      el("div", { class: "w-pair" }, colour("Letters", "ink"), colour(sound ? "Edge" : i.kind === "caption" ? "Box" : "Bubble", "fill")),
      K.tail ? el("label", { class: "check-chip" }, tail, "Points at whoever says it") : null,
      el("div", { class: "form-actions" }, act("To the front", () => restack(true)), act("To the back", () => restack(false)),
        sound || i.auto ? null : act("Fit to the words", () => { i.auto = true; changed(); showPanel(); })));
    $("summary", how).addEventListener("click", () => { howOpen = !how.open; });
    panel.replaceChildren(el("label", { class: "field w-words" }, el("span", { text: "What it says" }), words), how,
      el("div", { class: "form-actions" }, act("Copy it", twin), el("button", { class: "btn btn-danger", type: "button", onclick: remove }, "Delete")));
  }
  // On a phone the panel lies over the foot of the screen: what's picked is brought above it
  function inSight() {
    const i = picked(), view = $("#profile");
    if (!i || !matchMedia("(max-width: 900px)").matches) return;
    const box = boxes.get(i.id).getBoundingClientRect(), top = view.getBoundingClientRect().top + 8, foot = panel.getBoundingClientRect().top - 24;
    if (box.bottom > foot) view.scrollTop += Math.min(box.bottom - foot, box.top - top);
    else if (box.top < top) view.scrollTop -= top - box.top;
  }

  /* saving */
  const said = el("span", { class: "form-note", role: "status" });
  const saveBtn = el("button", { class: "btn btn-primary", type: "button", onclick: () => save() }, "Save");
  const undoBtn = el("button", { class: "btn icon-only", type: "button", title: "Undo (Ctrl+Z)", "aria-label": "Undo", onclick: () => goTo(past, ahead) }, "↶");
  const redoBtn = el("button", { class: "btn icon-only", type: "button", title: "Redo (Ctrl+Y)", "aria-label": "Redo", onclick: () => goTo(ahead, past) }, "↷");
  function showState(note = null, error = false) {
    undoBtn.disabled = !past.length && now() === before;
    redoBtn.disabled = !ahead.length;
    saveBtn.disabled = saving || !dirty();
    if (note !== null) { said.textContent = note; said.classList.toggle("error", error); }
    else if (!saving && dirty()) { said.textContent = "Not saved yet"; said.classList.remove("error"); }
    else if (!saving && said.textContent === "Not saved yet") said.textContent = "";
  }
  // True once what's on the page is on the site
  async function save() {
    step();
    if (saving) return false;
    if (!dirty()) return true;
    saving = true;
    const sent = copy(items), old = kept();
    showState("Saving…");
    try {
      const lettered = await lettersReady(sent), form = new FormData();
      form.append("words", JSON.stringify({ items: sent.map((i) => { const { w, h } = sizeUp(i); return { ...i, w, h }; }) }));
      form.append("rev", page.rev);
      if (sent.length) form.append("picture", await pagePicture(picture, sent), "page.jpg");
      const r = await api(`/api/comics/${comic.id}/pages/${n}/words`, { method: "POST", body: form });
      takeComics(r);
      page = r.page;
      saved = JSON.stringify(sent);
      saving = false;
      dropCopy(old);
      keepCopy();
      strip.refresh();
      const fresh = state.comics.find((m) => m.id === comic.id);
      showState(dirty() ? "Not saved yet" : !lettered ? "Saved, but the comic letters didn't load, so a plain font was used. Save again when they do."
        : fresh && fresh.draft ? "Saved in the draft" : "Saved: everyone sees it", !dirty() && !lettered);
      return !dirty();
    } catch (e) {
      saving = false;
      showState(`Not saved: ${e.message}`, true);
      if (e.status === 409) clash();
      return false;
    }
  }
  // Someone saved this page while they were writing on it
  async function clash() {
    const theirs = await api(`/api/comics/${comic.id}/words`).then((r) => r.pages[n - 1], () => null);
    if (!theirs || !root.isConnected) return;
    const old = kept(), over = (mine) => {
      bar.remove();
      page = theirs;
      saved = JSON.stringify(theirs.items);
      dropCopy(old);
      if (mine) { save(); return; }
      items = copy(theirs.items);
      chosen = null;
      layOut(); changed(); showPanel(); lettersReady(items).then(draw); showState("");
    };
    const bar = el("div", { class: "w-clash", role: "alert" },
      el("p", { text: `${theirs.by || "Someone else"} saved this page while you were writing on it.` }),
      el("div", { class: "form-actions" }, el("button", { class: "btn", type: "button", onclick: () => over(false) }, "Take theirs"),
        el("button", { class: "btn", type: "button", onclick: () => over(true) }, "Save mine over it")));
    $(".w-clash", body)?.remove();
    top.after(bar);
  }

  /* the comic's pages, to move between them; leaving one saves it */
  async function openPage(to) {
    if (to === n) return;
    if (dirty() && !(await save())) return;
    navigate(`comics/${comic.id}/write/${to}`);
  }
  const strip = el("nav", { class: "w-strip", "aria-label": "Pages" });
  strip.refresh = () => {
    const m = state.comics.find((x) => x.id === comic.id) || comic;
    strip.replaceChildren(...m.pages.map((src, k) => el("button", { class: "comic-thumb", type: "button", "aria-label": `Page ${k + 1}`,
      "aria-current": k + 1 === n ? "page" : null, onclick: () => openPage(k + 1) },
      el("img", { src: sizedImage(src, 192), alt: "" }), el("span", { text: k + 1 }))), can("comics") ? more : "");
  };
  const file = el("input", { type: "file", multiple: true, class: "visually-hidden", tabindex: "-1", accept: "image/png,image/jpeg,image/webp,application/pdf,.pdf", "aria-label": "More pictures" });
  const more = el("button", { class: "comic-thumb w-more", type: "button", title: "Add pictures as the next pages", onclick: () => file.click() }, "+ Pictures");
  file.addEventListener("change", async () => {
    const files = [...file.files].sort((a, b) => natural(a.name, b.name)), big = tooBig(files);
    file.value = "";
    if (!files.length) return;
    if (big) { showState(`${big.name} is larger than ${state.comicsMax} MB.`, true); return; }
    if (dirty() && !(await save())) return;
    const form = new FormData(), first = strip.querySelectorAll("img").length + 1;
    for (const f of files) form.append("files", f, f.name);
    more.disabled = true;
    showState(`Putting up ${plural(files.length, "file")}…`);
    try {
      takeComics(await api(`/api/comics/${comic.id}/pages`, { method: "POST", body: form }));
      navigate(`comics/${comic.id}/write/${first}`);
    } catch (e) { showState(`Not added: ${e.message}`, true); }
    more.disabled = false;
  });

  /* the bar over the page */
  const adds = el("div", { class: "w-adds", role: "group", "aria-label": "Add to the page" }, Object.entries(KINDS).map(([key, k]) =>
    el("button", { class: "btn", type: "button", "data-kind": key, onclick: () => add(key) },
      el("span", { html: `<svg viewBox="0 0 24 24" aria-hidden="true">${WRITER_ICONS[key]}</svg>` }), k.label)));
  const big = el("button", { class: "btn w-big", type: "button", "aria-pressed": "false", onclick: () => {
    const on = root.classList.toggle("larger");
    big.setAttribute("aria-pressed", String(on));
    storage.set("lorekeeper.writer", { larger: on });
  } }, "Larger");
  if (storage.get("lorekeeper.writer", {}).larger) { root.classList.add("larger"); big.setAttribute("aria-pressed", "true"); }
  const top = el("div", { class: "w-bar" }, adds, el("div", { class: "w-acts" }, undoBtn, redoBtn, big, saveBtn, said));
  const done = el("button", { class: "btn", type: "button", onclick: async () => { if (await save()) navigate(`comics/${comic.id}`); } }, "Done: see the comic");

  body.replaceChildren(strip, file, top, el("div", { class: "w-work" }, el("div", { class: "w-scroll" }, stage), panel),
    el("div", { class: "form-actions" }, done, el("span", { class: "muted small", text: "The picture without the words is always kept, so they can be changed or taken off any time." })));
  writer = { root, dirty, save, undo: () => goTo(past, ahead), redo: () => goTo(ahead, past) };

  // words from an earlier visit that never reached the site
  const lost = storage.get(kept(), null);
  if (Array.isArray(lost) && JSON.stringify(lost) !== saved) {
    items = lost;
    const back = el("button", { class: "link-btn", type: "button", onclick: () => {
      note.remove(); items = copy(page.items); chosen = null; layOut(); changed(); showPanel();
    } }, "Go back to the saved page");
    const note = el("p", { class: "note w-lost" }, "What you wrote here last time wasn't saved. It's back, so save it to keep it. ", back);
    top.after(note);
  }
  strip.refresh(); layOut(); showPanel(); showState(); draw();
  new ResizeObserver(draw).observe(stage);
  lettersReady(items).then(draw);
}

document.addEventListener("keydown", (e) => {
  if (!writer || !writer.root.isConnected || !(e.ctrlKey || e.metaKey) || e.altKey) return;
  const key = e.key.toLowerCase(), typing = e.target.matches && e.target.matches("textarea, input[type=text], input[type=search]");
  if (key === "s") { e.preventDefault(); writer.save(); }
  else if (typing) return;                                       // the box undoes its own typing
  else if (key === "z") { e.preventDefault(); if (e.shiftKey) writer.redo(); else writer.undo(); }
  else if (key === "y") { e.preventDefault(); writer.redo(); }
});
