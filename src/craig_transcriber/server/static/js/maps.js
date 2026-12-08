"use strict";

/* Maps: pins, roads and travel times. */

/* ------------------------------------------------------------------- maps */
// The campaign's maps (every picture in data/Maps): a pin for each place on them, and
// pins that open another map. Drag, scroll or pinch to look around, on any screen.
// The DM and editors (the "maps" privilege) add maps and drop, move and take off pins;
// everyone sees every pin.

const loadMaps = once(async () => {
  state.maps = await api("/api/maps");
  renderPartyList();
  return state.maps;
});

function takeMapNote() {
  const n = state.mapNote;
  state.mapNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

function placeIndex(lore) {
  return new Map(lore.notes.filter(isPlace).map((n) => [n.note, n]));
}

// A map's sub-maps, in the order set; "" gives the top maps.
function subMaps(data, id) { return data.maps.filter((x) => (x.parent || "") === id); }

// The maps a map is inside, the top one first.
function mapTrail(data, m) {
  const out = [];
  for (let at = data.maps.find((x) => x.id === m.parent); at && !out.includes(at); at = data.maps.find((x) => x.id === at.parent)) out.unshift(at);
  return out;
}

function mapTile(m, data, places, extra = "") {
  const kids = subMaps(data, m.id).length;
  return el("a", { class: "map-tile", href: `#maps/${m.id}` },
    el("img", { class: "map-thumb", src: sizedImage(m.url, 800), alt: "", loading: "lazy", width: m.w, height: m.h }),
    el("div", { class: "cc-body" },
      el("h3", { dir: "auto", text: m.name }),
      el("div", { class: "cc-meta", text: [m.pins.length ? plural(m.pins.length, "pin") : "no pins yet", kids ? plural(kids, "sub-map") : "",
        places.has(m.place) ? `the map of ${places.get(m.place).title}` : "", extra].filter(Boolean).join(" · ") }),
      m.about ? el("p", { dir: "auto", text: m.about }) : null));
}

async function renderMaps() {
  pageTitle("Maps");
  const box = $("#profile");
  let data, lore;
  try { [data, lore] = await Promise.all([loadMaps(), loadLore()]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "maps") return;
  const places = placeIndex(lore), tops = subMaps(data, "");
  const grid = el("div", { class: "map-grid" }, tops.map((m) => mapTile(m, data, places)));
  box.replaceChildren(el("div", { class: "profile-inner maps-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Maps" }),
      el("p", { class: "muted" }, "The world, its regions and its towns. Each pin opens its place on the ",
        el("a", { href: "#places" }, "Places"), " page; drag, scroll or pinch to look around.")),
    takeMapNote(),
    data.can_edit && tops.length > 1 ? el("div", { class: "map-arrange-row" },
      el("button", { class: "btn", type: "button", onclick: (e) => arrangeMaps(tops, grid, e.currentTarget, renderMaps) }, "Order and names")) : null,
    data.maps.length ? grid : el("p", { class: "muted note", text: "No maps yet. Put a picture in data\\Maps on the server's PC, or add one here." }),
    data.can_edit ? addMapBox(data) : null));
}

// Maps on one level (the top ones, or one map's sub-maps) in a list to put in order (↑ ↓) and rename;
// the page shows them in that order, and Previous and Next follow it. done() draws the page again.
function arrangeMaps(maps, grid, button, done) {
  const rows = maps.map((m) => ({ id: m.id, name: m.name, url: m.url }));
  const list = el("ol", { class: "map-arrange" });
  const said = el("span", { class: "form-note", role: "status" });
  const draw = (focus = null) => {
    list.replaceChildren(...rows.map((r, n) => {
      const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: r.name, "aria-label": `Name of map ${n + 1}` });
      name.addEventListener("input", () => { r.name = name.value; });
      const move = (by) => () => { rows.splice(n + by, 0, rows.splice(n, 1)[0]); draw(`${r.id}:${by}`); };
      const up = el("button", { class: "btn icon-only", type: "button", disabled: n === 0, title: "Earlier", "aria-label": `Move ${r.name} earlier`, onclick: move(-1), "data-key": `${r.id}:-1` }, "↑");
      const down = el("button", { class: "btn icon-only", type: "button", disabled: n === rows.length - 1, title: "Later", "aria-label": `Move ${r.name} later`, onclick: move(1), "data-key": `${r.id}:1` }, "↓");
      return el("li", {}, el("img", { src: sizedImage(r.url, 96), alt: "", width: 64, height: 44 }), name, up, down);
    }));
    // the button pressed keeps the focus; at the top or the bottom, the other one takes it
    const again = focus && list.querySelector(`[data-key="${CSS.escape(focus)}"]`);
    if (again) (again.disabled ? [...again.parentElement.querySelectorAll("button")].find((b) => b !== again) : again).focus();
  };
  draw();
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      state.maps = await api("/api/maps/order", jsonBody("PUT", { maps: rows.map((r) => ({ id: r.id, name: r.name })) }));
      loadMaps.reset();
      state.mapNote = { text: "The maps' order and names are saved." };
      done();
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const panel = el("div", { class: "map-add map-arrange-box" },
    el("p", { class: "muted small", text: "They show in this order, and a map's arrows go to the one before and after it." }),
    list, el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: () => done() }, "Cancel"), said));
  grid.replaceWith(panel);
  button.disabled = true;
  list.querySelector("input").focus();
}

function addMapBox(data, parent = null) {
  const file = el("input", { type: "file", accept: "image/png,image/jpeg,image/webp,.jfif", "aria-label": "The map's picture" });
  const name = el("input", { type: "text", maxlength: 80, dir: "auto", placeholder: parent ? "Its name: a region, a town, a dungeon…" : "Its name: the world, a region, a town…", "aria-label": "The map's name" });
  const said = el("span", { class: "form-note", role: "status" });
  const go = el("button", { class: "btn btn-primary", type: "button" }, "Add the map");
  go.addEventListener("click", async () => {
    const f = file.files[0];
    if (!f) { said.textContent = "Choose the map's picture first."; return; }
    if (f.size > data.max_mb * 1024 * 1024) { said.textContent = `${f.name} is larger than ${data.max_mb} MB.`; return; }
    const form = new FormData();
    form.append("file", f, f.name);
    form.append("name", name.value);
    if (parent) form.append("parent", parent.id);
    go.disabled = true;
    said.textContent = `Putting up ${f.name}…`;
    try {
      const r = await api("/api/maps", { method: "POST", body: form });
      loadMaps.reset();
      state.maps = r;
      state.mapNote = { text: parent ? `Added inside ${parent.name}. Press Edit pins, then click the map where each place is.`
        : "Added. Press Edit pins, then click the map where each place is." };
      navigate(`maps/${r.added}`);
    } catch (e) { said.textContent = `Not added: ${e.message}`; go.disabled = false; }
  });
  return el("details", { class: "map-add" }, el("summary", {}, parent ? `Add a map inside ${parent.name}` : "Add a map"),
    el("div", { class: "map-add-body" }, file, name, el("div", { class: "form-actions" }, go, said)),
    el("p", { class: "muted small", text: "A picture: PNG, JPEG or WebP. It goes in data\\Maps, so it's in the nightly backup too." }));
}

async function renderMap(id, pinId) {
  const box = $("#profile");
  let data, lore;
  try { [data, lore] = await Promise.all([loadMaps(), loadLore()]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "map" || state.view.id !== id) return;
  const m = data.maps.find((x) => x.id === id);
  if (!m) {
    pageTitle("Maps");
    box.replaceChildren(el("div", { class: "profile-inner" },
      el("p", { class: "muted note", text: "That map isn't in data\\Maps any more." }), el("a", { href: "#maps", text: "All maps" })));
    return;
  }
  pageTitle(m.name);
  const places = placeIndex(lore);
  // the maps before and after it on its level, in the order set; round from the last to the first
  const level = subMaps(data, m.parent || ""), i = level.indexOf(m), n = level.length;
  const around = n > 1 ? { prev: level[(i - 1 + n) % n], next: level[(i + 1) % n] } : null;
  const viewer = mapViewer(m, data, places, around);
  const shows = places.get(m.place);
  const title = el("h2", { dir: "auto", text: m.name });
  const heading = data.can_edit ? el("div", { class: "map-title" }, title,
    el("button", { class: "link-btn", type: "button", onclick: () => renameMap(m, heading) }, "Rename")) : title;
  box.replaceChildren(el("div", { class: "profile-inner map-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow map-trail" }, el("a", { href: "#maps", text: "Maps" }),
        mapTrail(data, m).flatMap((t) => [" › ", el("a", { href: `#maps/${t.id}`, dir: "auto", text: t.name })]), n > 1 ? ` · ${i + 1} of ${n}` : ""),
      heading,
      m.about || shows ? el("p", { class: "muted", dir: "auto" }, m.about,
        shows ? el("span", {}, m.about ? " · " : "", "the map of ", el("button", { class: "inline-btn", type: "button",
          onclick: () => { state.placeQuery = shows.title; navigate("places"); } }, shows.title)) : null) : null),
    takeMapNote(),
    viewer.node,
    mapKids(m, data, places),
    data.can_edit ? mapEditBox(m, data, places) : null));
  viewer.start(pinId);
}

// Under a map, the maps inside it: each says when no pin here opens it yet. The DM and editors add more.
function mapKids(m, data, places) {
  const kids = subMaps(data, m.id);
  if (!kids.length && !data.can_edit) return null;
  const pinned = new Set(m.pins.filter((p) => p.map).map((p) => p.map));
  const grid = el("div", { class: "map-grid" }, kids.map((k) => mapTile(k, data, places, pinned.has(k.id) ? "" : "no pin here opens it yet")));
  return el("section", { class: "map-kids" },
    kids.length ? el("div", { class: "map-kids-head" }, el("h3", { dir: "auto", text: `Maps inside ${m.name}` }),
      data.can_edit && kids.length > 1 ? el("button", { class: "btn", type: "button",
        onclick: (e) => arrangeMaps(kids, grid, e.currentTarget, () => renderMap(m.id)) }, "Order and names") : null) : null,
    kids.length ? grid : null,
    data.can_edit && kids.some((k) => !pinned.has(k.id))
      ? el("p", { class: "muted small", text: "To open one from this map: Edit pins, click where it is, and choose it under Its sub-maps." }) : null,
    data.can_edit ? addMapBox(data, m) : null);
}

// A map's name, changed where it stands.
function renameMap(m, heading) {
  const input = el("input", { type: "text", maxlength: 80, dir: "auto", value: m.name, "aria-label": "The map's name" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = async () => {
    if (!input.value.trim() || input.value.trim() === m.name) return renderMap(m.id);
    try {
      state.maps = await api(`/api/maps/${m.id}`, jsonBody("PUT", { name: input.value }));
      loadMaps.reset();
      renderPartyList();
      renderMap(m.id);
    } catch (e) { said.textContent = `Not renamed: ${e.message}`; }
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); save(); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); renderMap(m.id); }
  });
  heading.replaceChildren(input, el("button", { class: "btn btn-primary", type: "button", onclick: save }, "Save"),
    el("button", { class: "btn", type: "button", onclick: () => renderMap(m.id) }, "Cancel"), said);
  input.focus();
  input.select();
}

// The map itself: the picture and its pins on a stage that zooms and moves inside a window.
// Pins stay the same size whatever the zoom; their place is a share of the picture's size.
// around: {prev, next}, the maps the arrows on its sides open.
// what a line drawn on a map can be (maps.py KINDS), each drawn its own way
const ROAD_KINDS = { road: "road", track: "track", river: "river", sea: "sea lane", pass: "mountain pass" };

function mapViewer(m, data, places, around = null) {
  let W = m.w || 1600, H = m.h || 1000;
  let s = 1, tx = 0, ty = 0, fit = 1, fitted = true, editing = false, openId = null, gesture = null;
  const pointers = new Map();
  const img = el("img", { class: "map-img", src: sizedImage(m.url, 1600), alt: m.name, draggable: "false" });
  const layer = el("div", { class: "map-pins" });
  const stage = el("div", { class: "map-stage" }, img, layer);
  const card = el("div", { class: "map-pop", role: "region", "aria-label": "The pin", hidden: true });
  const arrow = (side, to) => el("a", { class: `map-nav ${side}`, href: `#maps/${to.id}`,
    title: `${side === "prev" ? "Previous" : "Next"} map: ${to.name}`, "aria-label": `${side === "prev" ? "Previous" : "Next"} map: ${to.name}` },
    el("span", { "aria-hidden": "true", text: side === "prev" ? "‹" : "›" }));
  const view = el("div", { class: "map-view", tabindex: "0", "aria-label": `${m.name}. Drag to move, scroll or pinch to zoom; + and − zoom, 0 shows it all${around ? "; Page Up and Page Down open the previous and next map" : ""}.` },
    stage, around ? arrow("prev", around.prev) : null, around ? arrow("next", around.next) : null, card);
  const said = el("span", { class: "form-note", role: "status" });
  const tell = (text, error = false) => { said.textContent = text; said.classList.toggle("error", error); };
  const editBtn = data.can_edit ? el("button", { class: "btn", type: "button", "aria-pressed": "false" }, "Edit pins") : null;
  const findBtn = data.can_edit ? el("button", { class: "btn", type: "button", title: "The AI reads the names written on the map and suggests pins" }, "Find the places on it") : null;
  const tools = el("div", { class: "map-tools" },
    el("button", { class: "btn icon-only", type: "button", title: "Zoom in", "aria-label": "Zoom in", onclick: () => zoomBy(1.5) }, "+"),
    el("button", { class: "btn icon-only", type: "button", title: "Zoom out", "aria-label": "Zoom out", onclick: () => zoomBy(1 / 1.5) }, "−"),
    el("button", { class: "btn", type: "button", onclick: () => fitAll() }, "Whole map"),
    editBtn, findBtn, said);

  const size = () => { stage.style.width = `${W}px`; stage.style.height = `${H}px`; };
  const rect = () => view.getBoundingClientRect();
  const most = () => Math.max(fit * 6, 2.5);
  const apply = () => {
    stage.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    stage.style.setProperty("--pin", String(1 / s));
  };
  const keepIn = () => {
    const r = rect(), w = W * s, h = H * s;
    tx = w <= r.width ? (r.width - w) / 2 : Math.min(0, Math.max(r.width - w, tx));
    ty = h <= r.height ? (r.height - h) / 2 : Math.min(0, Math.max(r.height - h, ty));
  };
  const fitAll = () => {
    const r = rect();
    if (!r.width || !r.height) return;
    fit = Math.min(r.width / W, r.height / H);
    s = fit; fitted = true;
    keepIn(); apply();
  };
  const zoomAt = (to, cx, cy) => {
    const ns = Math.min(Math.max(to, fit), most());
    tx = cx - (cx - tx) * ns / s;
    ty = cy - (cy - ty) * ns / s;
    s = ns; fitted = s === fit;
    keepIn(); apply();
  };
  const zoomBy = (k) => { const r = rect(); zoomAt(s * k, r.width / 2, r.height / 2); };
  const spot = (cx, cy) => {
    const r = rect(), clip = (v) => Math.min(1, Math.max(0, v));
    return { x: clip((cx - r.left - tx) / (s * W)), y: clip((cy - r.top - ty) / (s * H)) };
  };
  const centreOn = (p, zoom) => {
    const r = rect();
    s = Math.min(Math.max(zoom, fit), most()); fitted = false;
    tx = r.width / 2 - p.x * W * s;
    ty = r.height / 2 - p.y * H * s;
    keepIn(); apply();
  };

  // -- roads, drawn by hand between pins and forks, and the trips along them. A trip between two
  // places pinned here follows the roads when they join the two (the shortest way), else it's a dashed
  // line straight across; its time sits at its middle. Clicking a road shows the trips on it, lit end to end.
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const roads = () => m.roads || [];
  const nodeAt = (id) => m.pins.find((p) => p.id === id) || (m.forks || []).find((f) => f.id === id);
  const at = (id) => { const n = nodeAt(id); return [n.x, n.y]; };
  // a road whose shape is being changed: its bends as they're dragged, saved a moment after
  let shaping = null, shapeTimer = 0, lastTap = null;      // shaping: {road: id, points: [[x, y], ...]}
  const roadLine = (r) => [at(r.ends[0]), ...(shaping && shaping.road === r.id ? shaping.points : r.points), at(r.ends[1])];
  const far = (a, b) => Math.hypot((a[0] - b[0]) * W, (a[1] - b[1]) * H);
  const lengthOf = (line) => line.slice(1).reduce((sum, p, i) => sum + far(p, line[i]), 0);
  const pathOf = (line) => line.map((p, i) => `${i ? "L" : "M"}${(p[0] * W).toFixed(1)} ${(p[1] * H).toFixed(1)}`).join(" ");
  // the spot on a line nearest p
  const nearestOn = (line, p) => {
    let best = null;
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], dx = (b[0] - a[0]) * W, dy = (b[1] - a[1]) * H, full = dx * dx + dy * dy;
      const t = full ? Math.min(1, Math.max(0, ((p[0] - a[0]) * W * dx + (p[1] - a[1]) * H * dy) / full)) : 0;
      const q = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (!best || far(q, p) < far(best, p)) best = q;
    }
    return best;
  };
  // the place a pin stands for: its own, or that of the map it opens
  const placeOf = (id) => {
    const p = m.pins.find((x) => x.id === id);
    return !p ? "" : p.place || (data.maps.find((x) => x.id === p.map) || {}).place || "";
  };
  // the shortest way along the roads from one of `starts` to an end `goal` says yes to: {way: [road ids], ends: [first, last]}
  const along = (starts, goal, skip = null) => {
    const len = new Map(roads().map((r) => [r.id, lengthOf(roadLine(r))]));
    const dist = new Map(starts.map((id) => [id, 0])), back = new Map(), done = new Set();
    for (;;) {
      let here = null;
      for (const [id, d] of dist) if (!done.has(id) && (here === null || d < dist.get(here))) here = id;
      if (here === null) return null;
      done.add(here);
      if (goal(here)) {
        const way = [];
        let first = here;
        for (; back.has(first); first = back.get(first).from) way.unshift(back.get(first).road);
        return { way, ends: [first, here] };
      }
      for (const r of roads()) {
        const i = r.ends.indexOf(here);
        if (i < 0 || r.id === skip) continue;
        const next = r.ends[1 - i], d = dist.get(here) + len.get(r.id);
        if (!done.has(next) && !(dist.get(next) <= d)) { dist.set(next, d); back.set(next, { from: here, road: r.id }); }
      }
    }
  };
  // how long a line is, when the map says how wide it is (maps.py how_far): "about 42 miles"; "" with no scale
  const howFar = (line) => {
    if (!m.scale) return "";
    const v = lengthOf(line) / W * m.scale.across;
    return `about ${v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString()} ${m.scale.unit}`;
  };
  // the places a pin's roads reach with no other place between (forks passed through), the nearest
  // first: [[place, the line there]]
  const byRoad = (pinId) => {
    const here = placeOf(pinId), dist = new Map([[pinId, 0]]), back = new Map(), done = new Set(), found = new Map();
    for (;;) {
      let at_ = null;
      for (const [id, d] of dist) if (!done.has(id) && (at_ === null || d < dist.get(at_))) at_ = id;
      if (at_ === null) break;
      done.add(at_);
      const there = at_ !== pinId && placeOf(at_);
      if (there) {
        if (there !== here && !found.has(there)) {
          const line = [];
          for (let id = at_; id !== pinId; id = back.get(id).from) {
            const { from, road } = back.get(id), pts = roadLine(road);
            line.unshift(...(road.ends[0] === from ? pts : pts.reverse()).slice(1));
          }
          found.set(there, [at(pinId), ...line]);
        }
        continue;
      }
      for (const r of roads()) {
        const i = r.ends.indexOf(at_);
        if (i < 0) continue;
        const next = r.ends[1 - i], d = dist.get(at_) + lengthOf(roadLine(r));
        if (!done.has(next) && !(dist.get(next) <= d)) { dist.set(next, d); back.set(next, { from: at_, road: r }); }
      }
    }
    return [...found].sort((a, b) => lengthOf(a[1]) - lengthOf(b[1]));
  };
  // every trip between two places pinned here: {r, way (null: no road joins them), ends: [pin, pin]}
  const tripsHere = () => {
    const pinsOf = (place) => m.pins.filter((p) => placeOf(p.id) === place).map((p) => p.id);
    return (data.routes || []).filter((r) => pinsOf(r.from).length && pinsOf(r.to).length).map((r) =>
      ({ r, ...(along(pinsOf(r.from), (id) => placeOf(id) === r.to) || { way: null, ends: [pinsOf(r.from)[0], pinsOf(r.to)[0]] }) }));
  };
  // a trip's line from its first end to its last, and the road each stretch of it is on
  const tripLine = (t) => {
    const line = [at(t.ends[0])], of = [];
    let here = t.ends[0];
    for (const id of t.way || []) {
      const r = roads().find((x) => x.id === id), forward = r.ends[0] === here, pts = roadLine(r);
      for (const p of (forward ? pts : pts.reverse()).slice(1)) { line.push(p); of.push(id); }
      here = forward ? r.ends[1] : r.ends[0];
    }
    if (!t.way) line.push(at(t.ends[1]));
    return { line, of };
  };
  // the spot `left` along a line from its start
  const alongBy = (line, left) => {
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], d = far(a, b);
      if (d && d >= left) return [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d];
      left -= d;
    }
    return line[line.length - 1];
  };
  const middleOf = ({ line, of }) => {
    let left = lengthOf(line) / 2;
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], d = far(a, b);
      if (d && d >= left) return { spot: [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d], road: of[i - 1] };
      left -= d;
    }
    return { spot: line[0], road: of[0] };
  };
  let lit = null;                     // the road open on the card, and the trip along it: {way, ends}
  let tripOpen = null;                // the straight line open on the card: its two places, "a|b"
  const pairOf = (r) => [r.from, r.to].sort().join("|");
  const routeMarks = () => {
    if (state.hideRoutes && !drawMode) return [];
    const trips = state.hideRoutes ? [] : tripsHere(), on = new Set(lit ? lit.way : []);
    const svg = svgEl("svg", { class: "map-routes", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", "aria-hidden": "true" });
    const labels = new Map();         // one label for the trips between the same two places
    for (const t of trips) {
      const key = t.way ? pairOf(t.r) + t.way.join() : pairOf(t.r);
      if (labels.has(key)) { labels.get(key).rs.push(t.r); continue; }
      labels.set(key, { t, rs: [t.r] });
      if (!t.way) {                   // a pale edge under the dashes, so they show on any map, and a wide clear line to click
        const d = pathOf(tripLine(t).line), lit_ = tripOpen === key ? " lit" : "";
        svg.append(svgEl("path", { class: `edge${lit_}`, d }), svgEl("path", { class: `path${lit_}`, d }), svgEl("path", { class: "hit", d, "data-trip": key }));
      }
    }
    const named = [];
    for (const r of [...roads()].sort((a, b) => on.has(a.id) - on.has(b.id))) {     // the lit way on top
      const d = pathOf(roadLine(r)), lit_ = on.has(r.id) ? " lit" : "", kind = r.kind ? ` ${r.kind}` : "";
      svg.append(svgEl("path", { class: `edge${kind}${lit_}`, d }), svgEl("path", { class: `road${kind}${lit_}`, d }),
        svgEl("path", { class: "hit", d, "data-road": r.id }));
      if (r.name) named.push(r);
    }
    const title = (id) => (places.get(id) || {}).title || "?";
    return [svg, ...[...labels.values()].map(({ t, rs }) => {
      const mid = middleOf(tripLine(t)), text = rs.map(routeText).join(" · ");
      const attrs = { class: "route-label", dir: "auto", style: `left:${mid.spot[0] * 100}%;top:${mid.spot[1] * 100}%`,
        title: `${title(t.r.from)} to ${title(t.r.to)}: ${rs.map(routeText).join(", ")}` };
      return t.way ? el("button", { ...attrs, type: "button", "data-road": mid.road, "data-route": t.r.id,
        onclick: (e) => { if (e.detail === 0) openRoad(mid.road, t.r.id); } }, text)
        : el("button", { ...attrs, type: "button", "data-trip": pairOf(t.r), onclick: (e) => { if (e.detail === 0) openTrip(pairOf(t.r)); } }, text);
    }), ...named.map((r) => {      // a road's name a third of the way along, clear of the trips' times at the middle
      const line = roadLine(r), at3 = alongBy(line, lengthOf(line) / 3);
      return el("span", { class: `road-name${r.kind ? ` ${r.kind}` : ""}`, dir: "auto", "aria-hidden": "true",
        style: `left:${at3[0] * 100}%;top:${at3[1] * 100}%`, text: r.name });
    }), ...(drawMode ? (m.forks || []).map((f) => el("span", { class: "map-fork", "data-fork": f.id,
      style: `left:${f.x * 100}%;top:${f.y * 100}%`, "aria-hidden": "true" })) : [])];
  };
  const routesBtn = el("button", { class: "btn", type: "button", "aria-pressed": String(!state.hideRoutes),       // the roads on or off
    onclick: (e) => { state.hideRoutes = !state.hideRoutes; e.currentTarget.setAttribute("aria-pressed", String(!state.hideRoutes)); drawPins(); } },
    "Roads and times");
  tools.insertBefore(routesBtn, editBtn || said);

  // a road open on the card: the trips along it, each from its beginning to its end; those with
  // "Edit the travel times" add one, those with "Edit the maps" take the road off
  const endName = (id) => {
    const p = m.pins.find((x) => x.id === id);
    return p ? pinName(p) : roads().filter((r) => r.ends.includes(id)).length > 1 ? "a fork" : "the road's end";
  };
  const openRoad = (roadId, routeId = null, fresh = false) => {
    const r = roads().find((x) => x.id === roadId);
    if (!r) return;
    if (shaping && shaping.road !== roadId) stopShaping();
    openId = null; tripOpen = null;
    card.replaceChildren(...roadCard(r, routeId, fresh));
    card.hidden = false;
    drawPins();
    if (fresh) card.querySelector(".road-form input")?.focus();
  };
  const roadCard = (r, routeId, fresh) => {
    if (shaping && shaping.road === r.id) return shapeCard(r);
    const trips = tripsHere().filter((t) => t.way && t.way.includes(r.id));
    const t = trips.find((x) => x.r.id === routeId) || trips[0];
    lit = t ? { way: t.way, ends: t.ends } : { way: [r.id], ends: r.ends };
    const title = (id) => (places.get(id) || {}).title || "?";
    const long = howFar(t ? tripLine(t).line : roadLine(r));
    return [
      head(t ? `${title(t.r.from)} to ${title(t.r.to)}` : r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
      r.name || r.kind ? el("p", { class: "small road-kind", dir: "auto" },
        r.name && t ? el("b", { text: `${r.name}, ` }) : null, `a ${ROAD_KINDS[r.kind || "road"]}`,
        r.name ? "" : `, ${endName(r.ends[0])} – ${endName(r.ends[1])}`) : null,
      t ? el("p", { class: "road-time", dir: "auto", text: routeText(t.r) }) : el("p", { class: "muted small", text: "No travel time along this road yet." }),
      long ? el("p", { class: "small road-long", text: `${long[0].toUpperCase()}${long.slice(1)} along the road${t ? "" : ", end to end"}, measured on the map.` })
        : data.can_edit && !m.scale ? el("p", { class: "muted small", text: "Say how wide the map is (Change this map, under it) to see how long its roads are." }) : null,
      t && t.r.note ? el("p", { class: "muted small", dir: "auto", text: t.r.note }) : null,
      trips.length > 1 ? el("div", { class: "road-trips" }, el("p", { class: "muted small", text: "This stretch is on the way between:" }),
        el("ul", {}, trips.map((x) => el("li", {},
          el("button", { class: "link-btn", type: "button", dir: "auto", "aria-pressed": String(x === t), onclick: () => openRoad(r.id, x.r.id) },
            `${title(x.r.from)} to ${title(x.r.to)}`),
          el("span", { class: "route-time", dir: "auto", text: routeText(x.r) }))))) : null,
      data.can_routes ? tripForm(r, !t || fresh) : null,
      data.can_edit ? roadAbout(r) : null,
      data.can_edit ? el("div", { class: "map-pop-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => startShaping(r) }, "Change its shape"),
        el("button", { class: "link-btn", type: "button", onclick: () => startCutting(r) }, "Take part of it off"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take the road off" }), "Take it off the map", () => removeRoad(r)),
        el("span", { class: "muted small", text: "Draw a road onto it for a branch." })) : null,
    ].filter(Boolean);
  };

  // a road's name ("the King's Road") and what it is: a road, a track, a river, a sea lane, a mountain pass
  const roadAbout = (r) => {
    const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: r.name || "", placeholder: "the King's Road", "aria-label": "Its name" });
    const kind = el("select", { "aria-label": "What it is" },
      Object.entries(ROAD_KINDS).map(([k, label]) => el("option", { value: k, selected: k === (r.kind || "road") }, label[0].toUpperCase() + label.slice(1))));
    const save = el("button", { class: "btn", type: "submit" }, "Save");
    const form = el("form", { class: "road-about" },
      el("label", { class: "field" }, el("span", { text: "Its name" }), name),
      el("label", { class: "field" }, el("span", { text: "What it is" }), kind), save);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      save.disabled = true;
      try {
        await refresh(await api(`/api/maps/${m.id}/roads/${r.id}`, jsonBody("PUT", { name: name.value, kind: kind.value })));
        tell(name.value.trim() ? `Saved: ${name.value.trim()}, a ${ROAD_KINDS[kind.value]}.` : `Saved: a ${ROAD_KINDS[kind.value]}.`);
        openRoad(r.id);
      } catch (err) { tell(`Not saved: ${err.message}`, true); save.disabled = false; }
    });
    return form;
  };

  // -- a road's shape: drag a bend to move it, or a dot between two to bend it there; a bend tapped
  // twice goes. From the keyboard: Tab to a bend, the arrows move it, Delete takes it off. Its ends
  // stay put, so what it joins stays joined. Each change is saved a moment after.
  const startShaping = (r) => {
    shaping = { road: r.id, points: r.points.map((p) => [...p]) };
    lit = { way: [r.id], ends: r.ends };
    view.classList.add("shaping");
    card.replaceChildren(...shapeCard(r));
    drawPins();
    tell("");
  };
  const shapeCard = (r) => [
    head(`${endName(r.ends[0])} – ${endName(r.ends[1])}`),
    el("p", { class: "small", text: "Drag a bend to move it, or a white dot between two to bend the road there. Tap a bend twice to take it off. The ends stay where they are." }),
    el("p", { class: "muted small", text: "With the keys: Tab to a bend; the arrows move it (with Shift, further); Delete takes it off." }),
    el("div", { class: "form-actions" },
      el("button", { class: "btn btn-primary", type: "button", onclick: async () => { const id = r.id; await stopShaping(); openRoad(id); } }, "Done"),
      el("button", { class: "btn", type: "button", onclick: () => { shaping.points = []; drawPins(); saveSoon(0); } }, "Make it straight")),
  ];
  const shapeMarks = () => {
    const r = shaping && roads().find((x) => x.id === shaping.road);
    if (!r) return [];
    const line = roadLine(r), n = shaping.points.length;
    const adds = line.slice(1).map((b, k) => {
      const a = line[k], mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      return el("button", { class: "map-bend add", type: "button", "data-add": k, style: `left:${mid[0] * 100}%;top:${mid[1] * 100}%`,
        "aria-label": `Bend the road between ${k ? `bend ${k}` : "its start"} and ${k < n ? `bend ${k + 1}` : "its end"}`,
        onclick: (e) => { if (e.detail === 0) addBend(k, mid); } });          // Enter or Space; a drag is read from the pointer
    });
    const bends = shaping.points.map((p, i) => el("button", { class: "map-bend", type: "button", "data-bend": i,
      style: `left:${p[0] * 100}%;top:${p[1] * 100}%`, "aria-label": `Bend ${i + 1} of ${n}: the arrows move it, Delete takes it off` }));
    return [...adds, ...bends];
  };
  let saved = Promise.resolve();          // one save after another, so an older shape never lands last
  const saveShape = () => {
    clearTimeout(shapeTimer); shapeTimer = 0;
    if (!shaping) return saved;
    const road = shaping.road, points = shaping.points.map((p) => [...p]);
    saved = saved.then(async () => {
      try {
        await refresh(await api(`/api/maps/${m.id}/roads/${road}`, jsonBody("PUT", { points })));
        tell("The road's new shape is saved.");
      } catch (e) { tell(`Not saved: ${e.message}`, true); }
    });
    return saved;
  };
  const saveSoon = (wait = 700) => { clearTimeout(shapeTimer); shapeTimer = setTimeout(saveShape, wait); };
  const stopShaping = async () => {
    const saving = shapeTimer ? saveShape() : null;
    shaping = null; lastTap = null;
    view.classList.remove("shaping");
    await saving;
  };
  const addBend = (k, p) => {
    shaping.points.splice(k, 0, [...p]);
    drawPins();
    layer.querySelector(`[data-bend="${k}"]`)?.focus();
    saveSoon(0);
  };
  const dropBend = (i) => {
    shaping.points.splice(i, 1);
    drawPins();
    saveSoon(0);
  };
  // A trip along the road: from and to (the nearest places each way along it, to begin with), how
  // long or how far, and how they travel. It goes on both places' cards too.
  const tripForm = (r, open) => {
    const box = el("div", { class: "road-trip" });
    const show = () => {
      const here = [...new Set(m.pins.map((p) => placeOf(p.id)).filter(Boolean))].map((id) => places.get(id)).filter(Boolean)
        .sort((a, b) => a.title.localeCompare(b.title));
      const near = r.ends.map((end) => { const f = along([end], (id) => Boolean(placeOf(id)), r.id); return f ? placeOf(f.ends[1]) : ""; });
      const pick = (label, value) => el("select", { "aria-label": label }, el("option", { value: "", text: "Choose…" }),
        here.map((n) => el("option", { value: n.note, text: n.title, selected: n.note === value })));
      const from = pick("From", near[0]), to = pick("To", near[1] !== near[0] ? near[1] : "");
      const time = el("input", { type: "text", maxlength: 60, placeholder: "half a day, 2 days", "aria-label": "How long" });
      const distance = el("input", { type: "text", maxlength: 60, placeholder: "30 miles", "aria-label": "How far" });
      const list = `road-how-${m.id}`;
      const how = el("input", { type: "text", maxlength: 40, list, placeholder: "on foot, by cart…", "aria-label": "How they travel" });
      const said = el("span", { class: "form-note", role: "status" });
      const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
      const form = el("form", { class: "road-form" },
        el("label", { class: "field" }, el("span", { text: "From" }), from),
        el("label", { class: "field" }, el("span", { text: "To" }), to),
        el("label", { class: "field" }, el("span", { text: "How long" }), time),
        el("label", { class: "field" }, el("span", { text: "How far" }), distance),
        el("label", { class: "field wide" }, el("span", { text: "How" }), how,
          el("datalist", { id: list }, (((state.lore || {}).routes || {}).how || []).map((h) => el("option", { value: h })))),
        el("div", { class: "form-actions" }, save, said));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!from.value || !to.value || from.value === to.value) { said.textContent = "Choose the two places it's between."; return (from.value ? to : from).focus(); }
        if (!time.value.trim() && !distance.value.trim()) { said.textContent = 'Say how long or how far: "2 days", "30 miles".'; return time.focus(); }
        save.disabled = true;
        const body = { from: from.value, to: to.value, time: time.value, distance: distance.value, how: how.value };
        try {
          const before = new Set((data.routes || []).map((x) => x.id));
          const made = (await api("/api/routes", jsonBody("POST", body))).routes.find((x) => !before.has(x.id));
          loadLore.reset();
          await refresh(await api("/api/maps"));
          tell(`${places.get(body.from).title} to ${places.get(body.to).title}: ${routeText(body)}.`);
          openRoad(r.id, made && made.id);
        } catch (err) { said.textContent = err.message; save.disabled = false; }
      });
      box.replaceChildren(form);
    };
    if (open) show();
    else box.append(el("button", { class: "link-btn", type: "button", onclick: () => { show(); box.querySelector("input").focus(); } }, "Add a travel time along it"));
    return box;
  };
  // -- part of a road taken off: click where the part begins, then where it ends (on one of its ends
  // takes it off to there). What's left stays, each piece ending at the cut.
  let cutting = null;           // {road: id, from: [x, y] | null, hover: [x, y] | null}
  const posOn = (line, p) => {  // where on the line p is nearest: the stretch it's on, how far along, the spot
    let best = null;
    for (let k = 0; k + 1 < line.length; k++) {
      const [a, b] = [line[k], line[k + 1]], dx = (b[0] - a[0]) * W, dy = (b[1] - a[1]) * H, full = dx * dx + dy * dy;
      const t = full ? Math.min(1, Math.max(0, ((p[0] - a[0]) * W * dx + (p[1] - a[1]) * H * dy) / full)) : 0;
      const q = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (!best || far(q, p) < far(best.q, p)) best = { k, t, q };
    }
    return best;
  };
  const stretchOf = (line, a, b) => {  // the line between two spots on it
    let [p, q] = [posOn(line, a), posOn(line, b)];
    if (q.k + q.t < p.k + p.t) [p, q] = [q, p];
    return [p.q, ...line.slice(p.k + 1, q.k + 1), q.q];
  };
  const cutRoad = () => cutting && roads().find((x) => x.id === cutting.road);
  const cutCard = (r) => [
    head(r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
    el("p", { class: "small", text: cutting.from
      ? "Now click where the part to take off ends: on the road, or on one of its ends to take it off to there."
      : "Click the road where the part to take off begins: on the road, or on one of its ends." }),
    el("p", { class: "muted small", text: "Only that stretch goes; the rest of the road stays, ending where you cut it. Escape stops." }),
    el("div", { class: "form-actions" },
      cutting.from ? el("button", { class: "btn", type: "button", onclick: () => { cutting.from = null; card.replaceChildren(...cutCard(r)); drawDraft(); } }, "Start again") : null,
      el("button", { class: "btn", type: "button", onclick: () => { const id = r.id; stopCutting(); openRoad(id); } }, "Cancel")),
  ];
  const startCutting = (r) => {
    if (shaping) stopShaping();
    cutting = { road: r.id, from: null, hover: null };
    lit = { way: [r.id], ends: r.ends };
    view.classList.add("editing");
    card.replaceChildren(...cutCard(r));
    drawPins(); drawDraft();
    tell("");
  };
  const stopCutting = () => {
    cutting = null;
    view.classList.toggle("editing", editing || drawMode);
    snapDot.hidden = true;
    drawDraft();
  };
  const cutAt = async (cx, cy) => {
    const r = cutRoad();
    if (!r) return stopCutting();
    const free = spot(cx, cy), q = nearestOn(roadLine(r), [free.x, free.y]);
    if (far(q, [free.x, free.y]) * s > 40) return tell("Click on the road itself.", true);
    if (!cutting.from) { cutting.from = q; card.replaceChildren(...cutCard(r)); drawDraft(); return; }
    const body = { start: cutting.from, end: q };
    try {
      await refresh(await api(`/api/maps/${m.id}/roads/${r.id}/cut`, jsonBody("POST", body)));
      stopCutting(); closeCard();
      tell("That part of the road is off the map.");
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  const removeRoad = async (r) => {
    const timed = tripsHere().some((t) => t.way && t.way.includes(r.id));      // its travel times stay, drawn straight
    try {
      await refresh(await api(`/api/maps/${m.id}/roads/${r.id}`, { method: "DELETE" }));
      closeCard();
      tell(timed ? "The road is off the map. Its travel time stays, drawn straight: click the dashed line to take it off too." : "The road is off the map.");
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // A travel time with no road under it, drawn straight between its two places: what it says, and
  // for those with "Edit the travel times", taking it off. A road drawn between them carries it after.
  const openTrip = (key) => {
    const rs = tripsHere().filter((t) => !t.way && pairOf(t.r) === key).map((t) => t.r);
    if (!rs.length) return closeCard();
    if (shaping) stopShaping();
    if (cutting) stopCutting();
    openId = null; lit = null; tripOpen = key;
    const title = (id) => (places.get(id) || {}).title || "?";
    card.replaceChildren(...[
      head(`${title(rs[0].from)} to ${title(rs[0].to)}`),
      ...rs.map((r) => el("div", { class: "road-trip" },
        el("p", { class: "road-time", dir: "auto", text: routeText(r) }),
        r.note ? el("p", { class: "muted small", dir: "auto", text: r.note }) : null,
        data.can_routes ? el("div", { class: "map-pop-edit" },
          confirmButton(el("button", { class: "link-btn", type: "button", text: rs.length > 1 ? `Take "${routeText(r)}" off` : "Take this travel time off" }),
            "Take it off", () => removeTrip(r))) : null)),
      el("p", { class: "muted small", text: "No road joins them on this map, so it's drawn as a straight line."
        + (data.can_edit ? " Draw a road between them and the time goes along it." : "") }),
      data.can_routes ? el("div", { class: "map-pop-actions" },
        el("button", { class: "btn", type: "button", onclick: () => { state.placeQuery = title(rs[0].from); navigate("places"); } }, `Change it on ${title(rs[0].from)}'s card`)) : null,
    ].filter(Boolean));
    card.hidden = false;
    drawPins();
  };
  const removeTrip = async (r) => {
    const title = (id) => (places.get(id) || {}).title || "?";
    try {
      await api(`/api/routes/${r.id}`, { method: "DELETE" });
      loadLore.reset();
      await refresh(await api("/api/maps"));
      closeCard();
      tell(`The travel time from ${title(r.from)} to ${title(r.to)} is off.`);
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // -- drawing a road: click a pin, a road or anywhere to start it, along the way it goes, then a pin
  // or a road to end it (a road met is forked there), or End it here to leave it in the open
  let drawMode = false, drawing = null;   // drawing: {start: its first end, as the server takes it, line: [[x, y], ...], hover}
  const drawBtn = data.can_edit ? el("button", { class: "btn", type: "button", "aria-pressed": "false",
    title: "From a pin along the road to another pin, or onto a road drawn before: it forks there" }, "Draw a road") : null;
  // shown all the while it's on, and the hint on the map, so nothing above the map moves mid-road
  const endBtn = el("button", { class: "btn", type: "button", hidden: true, onclick: () => endInOpen() }, "End it here");
  const undoBtn = el("button", { class: "btn", type: "button", hidden: true, onclick: () => undoPoint() }, "Undo");
  const hint = el("p", { class: "map-hint", role: "status", hidden: true });
  if (drawBtn) tools.insertBefore(drawBtn, findBtn);
  tools.insertBefore(endBtn, findBtn || said);
  tools.insertBefore(undoBtn, findBtn || said);
  view.append(hint);
  const draft = svgEl("svg", { class: "map-routes", preserveAspectRatio: "none", "aria-hidden": "true" });
  const snapDot = el("span", { class: "map-snap", hidden: true, "aria-hidden": "true" });
  const drawDraft = () => {
    draft.setAttribute("viewBox", `0 0 ${W} ${H}`);
    draft.replaceChildren();
    const line = drawing ? [...drawing.line, ...(drawing.hover ? [drawing.hover] : [])] : [];
    if (line.length > 1) { const d = pathOf(line); draft.append(svgEl("path", { class: "edge", d }), svgEl("path", { class: "draft", d })); }
    const r = cutRoad();
    if (r && cutting.from) {
      const d = pathOf(stretchOf(roadLine(r), cutting.from, cutting.hover || cutting.from));
      draft.append(svgEl("path", { class: "edge", d }), svgEl("path", { class: "cut", d }));
    }
  };
  const drawTools = () => {
    endBtn.hidden = undoBtn.hidden = hint.hidden = !drawMode;
    endBtn.disabled = !(drawing && drawing.line.length > 1);
    undoBtn.disabled = !drawing;
    hint.textContent = !drawing ? "Click a place's pin, a road or anywhere to start a road."
      : "Click along the way it goes, then a pin, or a road to fork it there. Backspace undoes a click; Escape lets go.";
  };
  // what a click at (cx, cy) on `target` meets: a pin, a fork, a spot on a road, or the open map
  const hitAt = (target, cx, cy) => {
    const pin = target.closest(".map-pin[data-pin]"), fork = target.closest("[data-fork]"), road = target.closest("[data-road]");
    if (pin) { const p = nodeAt(pin.dataset.pin); return { end: { pin: p.id }, spot: [p.x, p.y] }; }
    if (fork) { const f = nodeAt(fork.dataset.fork); return { end: { fork: f.id }, spot: [f.x, f.y] }; }
    const free = spot(cx, cy), r = road && roads().find((x) => x.id === road.dataset.road);
    if (r) { const q = nearestOn(roadLine(r), [free.x, free.y]); return { end: { road: r.id, x: q[0], y: q[1] }, spot: q }; }
    return { end: { x: free.x, y: free.y }, spot: [free.x, free.y], open: true };
  };
  const drawAt = (target, cx, cy) => {
    const hit = hitAt(target, cx, cy);
    if (!drawing) { closeCard(); drawing = { start: hit.end, line: [hit.spot], hover: null }; }
    else if (!hit.open) return endRoad(hit.end, drawing.line.slice(1));
    else drawing.line.push(hit.spot);
    drawTools(); drawDraft();
  };
  const endRoad = async (end, points) => {
    try {
      const next = await api(`/api/maps/${m.id}/roads`, jsonBody("POST", { start: drawing.start, end, points }));
      drawing = null;
      await refresh(next);
      drawTools(); drawDraft();
      openRoad(next.road, null, true);
    } catch (e) { tell(`Not drawn: ${e.message}`, true); }
  };
  const endInOpen = () => {
    if (!drawing || drawing.line.length < 2) return;
    const [x, y] = drawing.line[drawing.line.length - 1];
    endRoad({ x, y }, drawing.line.slice(1, -1));
  };
  const undoPoint = () => {
    if (!drawing) return;
    drawing.line.pop();
    if (!drawing.line.length) drawing = null;
    drawTools(); drawDraft();
  };
  const hover = (e) => {
    if (e.target.closest(".map-pop, .map-nav")) { snapDot.hidden = true; return; }
    const cut = cutRoad();
    if (cut) {
      const free = spot(e.clientX, e.clientY), q = nearestOn(roadLine(cut), [free.x, free.y]);
      snapDot.hidden = false; snapDot.classList.add("joins");
      snapDot.style.left = `${q[0] * 100}%`; snapDot.style.top = `${q[1] * 100}%`;
      cutting.hover = q; drawDraft();
      return;
    }
    const hit = hitAt(e.target, e.clientX, e.clientY);
    snapDot.hidden = false;
    snapDot.classList.toggle("joins", !hit.open);
    snapDot.style.left = `${hit.spot[0] * 100}%`;
    snapDot.style.top = `${hit.spot[1] * 100}%`;
    if (drawing) { drawing.hover = hit.spot; drawDraft(); }
  };
  // Edit pins and Draw a road: one at a time
  const setMode = (mode) => {
    editing = mode === "pins"; drawMode = mode === "roads"; drawing = null;
    for (const [b, on] of [[editBtn, editing], [drawBtn, drawMode]]) {
      if (b) { b.setAttribute("aria-pressed", String(on)); b.classList.toggle("on", on); }
    }
    view.classList.toggle("editing", editing || drawMode);
    snapDot.hidden = true;
    closeCard();
    drawDraft();
    tell(editing ? "Click the map where a place is to pin it; drag a pin to move it." : "");
    drawTools();
  };
  if (drawBtn) drawBtn.addEventListener("click", () => setMode(drawMode ? "" : "roads"));

  // -- pins
  const pinName = (p) => (p.place ? (places.get(p.place) || {}).title : (data.maps.find((x) => x.id === p.map) || {}).name) || "?";
  const drawPins = () => {
    routesBtn.hidden = !roads().length && !tripsHere().length;
    const focused = layer.contains(document.activeElement) ? document.activeElement.dataset.bend : undefined;
    layer.replaceChildren(...routeMarks(), draft, ...foundMarks(), ...pinMarks(), ...shapeMarks(), snapDot);
    if (focused !== undefined) layer.querySelector(`[data-bend="${focused}"]`)?.focus({ preventScroll: true });
    drawRoadList();
  };
  // every road on the map, to open from the keyboard too (on the map, only those with a time are reachable)
  const roadList = el("details", { class: "map-roads" });
  const drawRoadList = () => {
    const all = roads();
    roadList.hidden = !all.length;
    const open = roadList.open;
    roadList.replaceChildren(el("summary", {}, `The roads on this map (${all.length})`),
      el("ul", {}, all.map((r) => {
        const long = howFar(roadLine(r));
        return el("li", {}, el("button", { class: "link-btn", type: "button", dir: "auto", onclick: () => {
          const mid = middleOf({ line: roadLine(r), of: [] }).spot;
          centreOn({ x: mid[0], y: mid[1] }, s);
          openRoad(r.id);
          card.querySelector("button")?.focus();
        } }, r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
          el("span", { class: "muted", text: [r.kind ? ROAD_KINDS[r.kind] : "", long].filter(Boolean).join(", ") }));
      })));
    roadList.open = open;
  };
  const pinMarks = () => m.pins.map((p) => el("button", {
    class: "map-pin" + (p.map ? " to-map" : "") + (p.id === openId || (lit && lit.ends.includes(p.id)) ? " on" : ""), type: "button", "data-pin": p.id,
    style: `left:${p.x * 100}%;top:${p.y * 100}%`, "aria-label": pinName(p),
    // a tap is read from the pointer (below); this is Enter or Space on the pin
    onclick: (e) => { if (e.detail === 0) openPin(p.id); } },
    el("span", { class: "pin-mark", "aria-hidden": "true" }), el("span", { class: "pin-label", dir: "auto", text: pinName(p) })));
  const closeCard = () => {
    if (shaping) stopShaping();
    if (cutting) stopCutting();
    openId = null; lit = null; tripOpen = null; card.hidden = true; card.replaceChildren();
    layer.querySelector(".map-pin.new")?.remove();
    drawPins();
    history.replaceState(null, "", `#maps/${m.id}`);
  };
  const openPin = (pinId) => {
    const p = m.pins.find((x) => x.id === pinId);
    if (!p) return;
    if (shaping) stopShaping();
    openId = pinId; lit = null; tripOpen = null;
    drawPins();
    card.replaceChildren(...pinCard(p));
    card.hidden = false;
    history.replaceState(null, "", `#maps/${m.id}/${pinId}`);
  };
  const head = (title) => el("div", { class: "map-pop-head" }, el("h3", { dir: "auto", text: title }),
    el("button", { class: "link-btn", type: "button", "aria-label": "Close", onclick: closeCard }, "Close"));
  const pinCard = (p) => {
    const n = p.place ? places.get(p.place) : null;
    const other = p.map ? data.maps.find((x) => x.id === p.map) : n ? data.maps.find((x) => x.place === n.note && x.id !== m.id) : null;
    const seen = (n && n.seen) || [];
    const about = n ? [n.kind, seen.length ? (seen.some((x) => x.been) ? "the party has been there" : "heard of, not visited yet") : ""].filter(Boolean).join(" · ")
      : "Opens another map";
    const text = n && n.text ? (n.text.length > 280 ? `${n.text.slice(0, 270).trimEnd()}…` : n.text) : "";
    const reach = n ? byRoad(p.id) : [];
    return [
      head(pinName(p)),
      about ? el("p", { class: "muted small", dir: "auto", text: about }) : null,
      text ? el("p", { class: "map-pop-text", dir: "auto", text }) : n ? el("p", { class: "muted small", text: "Nothing written about it yet." }) : null,
      seen.some((x) => x.looks) ? el("p", { class: "map-pop-text muted small", dir: "auto",
        text: [...seen].filter((x) => x.looks).sort((a, b) => (b.detail || 0) - (a.detail || 0))[0].looks }) : null,
      n && (data.routes || []).some((r) => r.from === n.note || r.to === n.note) ? el("p", { class: "small map-pop-routes" },
        el("b", { text: "Travel: " }), (data.routes || []).filter((r) => r.from === n.note || r.to === n.note)
          .map((r) => `${(places.get(r.from === n.note ? r.to : r.from) || {}).title || "?"} ${routeText(r)}`).join(" · ")) : null,
      reach.length ? el("p", { class: "small map-pop-routes" },
        el("b", { text: "By road: " }), reach.map(([id, line]) => [(places.get(id) || {}).title || "?", howFar(line)].filter(Boolean).join(" ")).join(" · ")) : null,
      el("div", { class: "map-pop-actions" },
        other ? el("a", { class: "btn btn-primary", href: `#maps/${other.id}` }, p.map ? `Open ${other.name}` : `Its map: ${other.name}`) : null,
        n ? el("button", { class: "btn", type: "button", onclick: () => { state.placeQuery = n.title; navigate("places"); } }, "Read about it") : null,
        n ? el("button", { class: "btn", type: "button", onclick: () => askFresh(`${n.title}: what do we know about it?`) }, "Ask about it") : null),
      data.can_edit ? el("div", { class: "map-pop-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => { card.replaceChildren(...pinForm(p)); card.querySelector("input").select(); } }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it off" }), "Take it off the map", () => removePin(p)),
        el("span", { class: "muted small", text: editing ? "Drag the pin to move it." : "Edit pins to move it." })) : null,
    ].filter(Boolean);
  };
  // What a pin stands on, typed: a place (suggested as you type, by any of its spellings), a map
  // ("Map: …", or its name), or a name that's none of them, which becomes a new place.
  const pinForm = (p, at = null) => {
    const used = new Set(m.pins.filter((x) => x.place && (!p || x.id !== p.id)).map((x) => x.place));
    const all = [...places.values()].sort((a, b) => a.title.localeCompare(b.title));
    const maps = data.maps.filter((x) => x.id !== m.id);
    const norm = (t) => t.toLowerCase().replace(/\s+/g, " ").trim();
    const byName = new Map();
    for (const n of all) for (const t of [n.title, ...(n.aliases || [])]) if (!byName.has(norm(t))) byName.set(norm(t), n);
    const mapNamed = new Map();
    for (const x of maps) { mapNamed.set(norm(`Map: ${x.name}`), x); if (!mapNamed.has(norm(x.name))) mapNamed.set(norm(x.name), x); }
    const list = `pin-names-${m.id}`;
    const names = el("datalist", { id: list },
      all.filter((n) => !used.has(n.note)).map((n) => el("option", { value: n.title, label: n.kind || "place" })),
      maps.filter((x) => x.parent === m.id).map((x) => el("option", { value: `Map: ${x.name}`, label: "its sub-map: the pin opens it" })),
      all.filter((n) => used.has(n.note)).map((n) => el("option", { value: n.title, label: "already on this map" })),
      maps.filter((x) => x.parent !== m.id).map((x) => el("option", { value: `Map: ${x.name}`, label: "the pin opens that map" })));
    const now = p ? (p.place ? (places.get(p.place) || {}).title : `Map: ${(data.maps.find((x) => x.id === p.map) || {}).name}`) : "";
    const pick = el("input", { type: "text", maxlength: 140, dir: "auto", list, value: now || "", autocomplete: "off",
      placeholder: "A place's name: one there is, or a new one", "aria-label": "What this pin stands on: a place's name, new or not" });
    const hint = el("p", { class: "muted small pin-hint", role: "status" });
    const target = () => {
      const v = norm(pick.value);
      if (!v) return null;
      const n = byName.get(v), x = mapNamed.get(v);
      return n && !v.startsWith("map: ") ? { place: n } : x ? { map: x } : { fresh: pick.value.trim().replace(/\s+/g, " ") };
    };
    const ok = el("button", { class: "btn btn-primary", type: "button", disabled: true }, p ? "Save" : "Pin it");
    const ready = () => {
      const t = target();
      ok.disabled = !t;
      ok.textContent = p ? "Save" : t && t.fresh ? `Add "${t.fresh}" and pin it` : "Pin it";
      hint.textContent = !t ? "Type to see the places there are; a name that isn't one yet makes a new place."
        : t.fresh ? "A new place: it goes on the Places page, to write about."
        : t.map ? `The pin opens ${t.map.name}.`
        : used.has(t.place.note) ? `${t.place.title} is pinned on this map already; this pins it again.` : "";
    };
    pick.addEventListener("input", ready);
    pick.addEventListener("keydown", (e) => { if (e.key === "Enter" && !ok.disabled) { e.preventDefault(); ok.click(); } });
    ok.addEventListener("click", async () => {
      const t = target();
      if (!t) return;
      const body = t.fresh ? { new_place: t.fresh } : t.place ? { place: t.place.note, map: "" } : { place: "", map: t.map.id };
      ok.disabled = true;
      try {
        const next = p ? await api(`/api/maps/${m.id}/pins/${p.id}`, jsonBody("PUT", body))
          : await api(`/api/maps/${m.id}/pins`, jsonBody("POST", { ...body, ...at }));
        await refresh(next, Boolean(t.fresh));
        tell(t.fresh ? `${t.fresh} is on the Places page now, to write about.` : "");
        openPin(next.pin);
      } catch (e) { tell(`Not pinned: ${e.message}`, true); ok.disabled = false; }
    });
    ready();
    return [head(p ? `Change ${pinName(p)}` : "A new pin"),
      el("div", { class: "map-pin-form" }, pick, names, hint),
      el("div", { class: "form-actions" }, ok, el("button", { class: "btn", type: "button", onclick: () => (p ? openPin(p.id) : closeCard()) }, "Cancel"))];
  };
  const newPin = (at) => {
    closeCard();
    layer.append(el("span", { class: "map-pin new", style: `left:${at.x * 100}%;top:${at.y * 100}%`, "aria-hidden": "true" },
      el("span", { class: "pin-mark" })));
    card.replaceChildren(...pinForm(null, at));
    card.hidden = false;
    card.querySelector("input").focus();
  };
  const refresh = async (next, newPlace = false) => {
    state.maps = next;
    loadMaps.reset();
    data = next;
    m = next.maps.find((x) => x.id === m.id) || m;
    if (newPlace) { loadLore.reset(); places = placeIndex(await loadLore()); }
    drawPins();
  };
  const movePin = async (pinId, at) => {
    try { await refresh(await api(`/api/maps/${m.id}/pins/${pinId}`, jsonBody("PUT", at))); tell("Moved."); }
    catch (e) { tell(`Not moved: ${e.message}`, true); drawPins(); }
  };
  const removePin = async (p) => {
    try { await refresh(await api(`/api/maps/${m.id}/pins/${p.id}`, { method: "DELETE" })); closeCard(); tell(`${pinName(p)} is off the map.`); }
    catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // -- moving around: one pointer drags (or, editing, moves a pin), two pinch
  view.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".map-pop, .map-nav") || (e.pointerType === "mouse" && e.button !== 0)) return;
    view.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1) {
      const pin = e.target.closest(".map-pin[data-pin]"), road = e.target.closest("[data-road]"), trip = e.target.closest("[data-trip]");
      const bend = shaping && e.target.closest(".map-bend");
      snapDot.hidden = true;
      // what it's on, kept now: the pointer's held by the map from here, so pointerup's target is the map
      gesture = { x: e.clientX, y: e.clientY, tx, ty, moved: 0, pin: pin ? pin.dataset.pin : null, drag: Boolean(pin && editing),
                  target: e.target, road: road ? road.dataset.road : null, route: road ? road.dataset.route : null, trip: trip ? trip.dataset.trip : null,
                  bend: !bend ? null : bend.dataset.bend !== undefined ? { i: Number(bend.dataset.bend) } : { add: Number(bend.dataset.add) } };
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()], r = rect();
      gesture = { pinch: true, d: Math.hypot(a.x - b.x, a.y - b.y) || 1, s, tx, ty,
                  mx: (a.x + b.x) / 2 - r.left, my: (a.y + b.y) / 2 - r.top, moved: Infinity };
    }
  });
  view.addEventListener("pointermove", (e) => {
    if ((drawMode || cutting) && !pointers.size && e.pointerType === "mouse") hover(e);
    if (!pointers.has(e.pointerId) || !gesture) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (gesture.pinch) {
      if (pointers.size < 2) return;
      const [a, b] = [...pointers.values()], r = rect(), g = gesture;
      const ns = Math.min(Math.max(g.s * Math.hypot(a.x - b.x, a.y - b.y) / g.d, fit), most());
      const px = (g.mx - g.tx) / g.s, py = (g.my - g.ty) / g.s;    // the point first between the fingers stays between them
      s = ns; fitted = false;
      tx = (a.x + b.x) / 2 - r.left - px * s;
      ty = (a.y + b.y) / 2 - r.top - py * s;
      keepIn(); apply();
      return;
    }
    const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
    gesture.moved = Math.max(gesture.moved, Math.hypot(dx, dy));
    if (gesture.moved < 5) return;
    if (gesture.bend && shaping) {                  // a bend dragged; a dot between two, dragged, is a new bend
      const here = spot(e.clientX, e.clientY), b = gesture.bend;
      if (b.add !== undefined) { shaping.points.splice(b.add, 0, [here.x, here.y]); gesture.bend = { i: b.add }; }
      else shaping.points[b.i] = [here.x, here.y];
      clearTimeout(shapeTimer);
      drawPins();
      return;
    }
    if (gesture.drag) {
      const at = spot(e.clientX, e.clientY), pin = layer.querySelector(`[data-pin="${gesture.pin}"]`);
      if (pin) { pin.style.left = `${at.x * 100}%`; pin.style.top = `${at.y * 100}%`; pin.classList.add("moving"); }
      gesture.at = at;
      return;
    }
    tx = gesture.tx + dx; ty = gesture.ty + dy; fitted = false;
    keepIn(); apply();
  });
  const end = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    const g = gesture;
    if (pointers.size === 1 && g && g.pinch) {      // one finger lifted: the other drags on, and it was no tap
      const [p] = [...pointers.values()];
      gesture = { x: p.x, y: p.y, tx, ty, moved: Infinity };
      return;
    }
    if (pointers.size) return;
    gesture = null;
    if (!g || e.type === "pointercancel") return;
    if (g.bend && shaping) {
      if (g.moved >= 5) return saveSoon(0);
      if (g.bend.i === undefined) return;
      const twice = lastTap && lastTap.i === g.bend.i && Date.now() - lastTap.at < 500;   // a bend tapped twice goes
      lastTap = twice ? null : { i: g.bend.i, at: Date.now() };
      return twice ? dropBend(g.bend.i) : undefined;
    }
    if (shaping && g.moved < 5 && !g.pin && !g.road) return;      // a tap beside the road: still shaping it
    if (g.drag && g.at) return movePin(g.pin, g.at);
    if (g.moved >= 5) return;
    if (cutting) return cutAt(g.x, g.y);
    if (drawMode) return drawAt(g.target, g.x, g.y);
    if (g.pin) return openPin(g.pin);
    if (editing) return newPin(spot(e.clientX, e.clientY));
    if (g.road) return openRoad(g.road, g.route);
    if (g.trip) return openTrip(g.trip);
    if (!card.hidden) closeCard();
  };
  view.addEventListener("pointerup", end);
  view.addEventListener("pointercancel", end);
  view.addEventListener("pointerleave", () => {
    snapDot.hidden = true;
    if (drawing && drawing.hover) { drawing.hover = null; drawDraft(); }
  });
  view.addEventListener("wheel", (e) => {
    if (e.target.closest(".map-pop")) return;
    e.preventDefault();
    const r = rect();
    zoomAt(s * Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  view.addEventListener("dblclick", (e) => {
    if (editing || drawMode || shaping || cutting || e.target.closest(".map-pop, .map-pin, .map-nav")) return;
    const r = rect();
    zoomAt(s * 2, e.clientX - r.left, e.clientY - r.top);
  });
  view.addEventListener("keydown", (e) => {
    if (e.target.closest(".map-pop") && e.key !== "Escape") return;
    if (shaping && e.target.dataset && e.target.dataset.bend !== undefined) {      // a bend, from the keyboard
      const i = Number(e.target.dataset.bend), step = e.shiftKey ? 0.02 : 0.004, clip = (v) => Math.min(1, Math.max(0, v));
      const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
      if (move) {
        const [x, y] = shaping.points[i];
        shaping.points[i] = [clip(x + move[0]), clip(y + move[1])];
        drawPins(); saveSoon(); e.preventDefault(); return;
      }
      if (e.key === "Delete" || e.key === "Backspace") { dropBend(i); e.preventDefault(); return; }
    }
    if (cutting && e.key === "Escape") { const id = cutting.road; stopCutting(); openRoad(id); e.preventDefault(); return; }
    if (drawMode && !e.target.closest(".map-pop, .route-label")) {     // drawing: Escape lets go of the road, then stops
      const keys = { Escape: () => (drawing ? ((drawing = null), drawTools(), drawDraft()) : setMode("")),
                     Backspace: () => undoPoint(), Enter: () => endInOpen() };
      if (keys[e.key] && (drawing || e.key === "Escape")) { keys[e.key](); e.preventDefault(); return; }
    }
    const step = 80, keys = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (e.key === "+" || e.key === "=") zoomBy(1.5);
    else if (e.key === "-" || e.key === "_") zoomBy(1 / 1.5);
    else if (e.key === "0") fitAll();
    else if (keys[e.key]) { tx += keys[e.key][0]; ty += keys[e.key][1]; fitted = false; keepIn(); apply(); }
    else if (e.key === "Escape" && !card.hidden) { closeCard(); view.focus(); }
    else if (around && (e.key === "PageUp" || e.key === "PageDown")) navigate(`maps/${(e.key === "PageUp" ? around.prev : around.next).id}`);
    else return;
    e.preventDefault();
  });
  new ResizeObserver(() => { if (fitted) fitAll(); else { keepIn(); apply(); } }).observe(view);

  // -- the places written on it, read by the AI: faded pins until kept (they're pins then) or skipped
  let found = null;
  const findBox = el("section", { class: "map-found", hidden: true, "aria-label": "Places found on the map" });
  const foundMarks = () => (found ? [...found.found, ...found.new] : []).map((f) => el("span", {
    class: "map-pin suggested" + (f === found.hot ? " on" : ""), style: `left:${f.x * 100}%;top:${f.y * 100}%`, "aria-hidden": "true" },
    el("span", { class: "pin-mark" }), el("span", { class: "pin-label", dir: "auto", text: f.name || f.text })));
  const drop = (f) => { for (const k of ["found", "new"]) found[k] = found[k].filter((x) => x !== f); };
  const keep = async (f) => {
    const body = f.place ? { place: f.place, map: "" } : f.map ? { place: "", map: f.map } : { new_place: f.text };
    const next = await api(`/api/maps/${m.id}/pins`, jsonBody("POST", { ...body, x: f.x, y: f.y }));
    drop(f);
    await refresh(next, !f.place && !f.map);
  };
  const keepOne = (f) => async (e) => {
    const button = e.currentTarget;
    button.disabled = true;
    try { await keep(f); tell(f.place || f.map ? `${f.name} is pinned.` : `${f.text} is on the Places page now, and pinned.`); }
    catch (err) { tell(`Not pinned: ${err.message}`, true); button.disabled = false; return; }
    drawFound();
  };
  const keepAll = async (e) => {
    e.currentTarget.disabled = true;
    let kept = 0;
    for (const f of [...found.found]) {
      try { await keep(f); kept += 1; } catch (err) { tell(`${f.name}: not pinned: ${err.message}`, true); break; }
    }
    if (kept) tell(`${plural(kept, "pin")} kept. Drag any that sit a little off (Edit pins).`);
    drawFound();
  };
  const drawFound = () => {
    if (!found) { findBox.hidden = true; findBox.replaceChildren(); return; }
    const row = (f) => el("li", { onmouseenter: () => { found.hot = f; drawPins(); }, onmouseleave: () => { found.hot = null; drawPins(); } },
      el("button", { class: "link-btn", type: "button", dir: "auto", title: "Show it on the map", onclick: () => { found.hot = f; centreOn(f, fit * 2.5); drawPins(); } }, f.name || f.text),
      f.map ? el("span", { class: "muted small", text: "opens that map" })
        : f.name && f.text && f.text.toLowerCase() !== f.name.toLowerCase() ? el("span", { class: "muted small", dir: "auto", text: `written "${f.text}"` }) : null,
      el("span", { class: "found-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: keepOne(f) }, f.place || f.map ? "Keep" : "Add the place and pin it"),
        el("button", { class: "btn", type: "button", onclick: () => { drop(f); drawPins(); drawFound(); } }, "Skip")));
    const none = !found.found.length && !found.new.length;
    findBox.replaceChildren(...[
      el("div", { class: "map-found-head" }, el("h3", { text: "Found on the map" }), el("span", { class: "muted small", text: `read by ${found.model}` })),
      none ? el("p", { class: "muted small", text: "Nothing left: every name it read is pinned here, or skipped." }) : null,
      found.found.length ? el("ul", { class: "found-list" }, found.found.map(row)) : null,
      found.new.length ? el("h4", { text: "Also written on it, not on the Places page yet" }) : null,
      found.new.length ? el("ul", { class: "found-list" }, found.new.map(row)) : null,
      el("p", { class: "muted small", text: "Faded pins are the AI's guesses: nothing is saved until you keep one. A kept pin can be dragged after (Edit pins)." }),
      el("div", { class: "form-actions" },
        found.found.length > 1 ? el("button", { class: "btn btn-primary", type: "button", onclick: keepAll }, `Keep all ${found.found.length}`) : null,
        el("button", { class: "btn", type: "button", onclick: () => { found = null; drawPins(); drawFound(); } }, none ? "Done" : "Skip the rest")),
    ].filter(Boolean));
    findBox.hidden = false;
  };
  if (findBtn) findBtn.addEventListener("click", async () => {
    findBtn.disabled = true;
    tell("The AI is looking at the map. It usually takes under a minute; when Google is busy, up to three.");
    try {
      found = await api(`/api/maps/${m.id}/find`, { method: "POST" });
      const n = found.found.length + found.new.length;
      tell(n ? `It found ${plural(n, "place")} not pinned here. Keep the ones in the right spot.` : "Every name it read is pinned here already.");
    } catch (e) { tell(`Couldn't read the map: ${e.message}`, true); }
    findBtn.disabled = false;
    drawPins();
    drawFound();
    if (found) findBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  if (editBtn) editBtn.addEventListener("click", () => setMode(editing ? "" : "pins"));
  if (!m.w) img.addEventListener("load", () => { W = img.naturalWidth; H = img.naturalHeight; size(); fitAll(); drawPins(); }, { once: true });
  size();
  drawPins();
  return {
    node: el("div", { class: "map-box" }, tools, view, roadList, findBox),
    start(pinId) {
      requestAnimationFrame(() => {
        fitAll();
        const p = pinId && m.pins.find((x) => x.id === pinId);
        if (p) { centreOn(p, fit * 2.5); openPin(p.id); }
      });
    },
  };
}

// For the DM and editors, under the map: its name, the line under it, the place it shows, or delete it.
function mapEditBox(m, data, places) {
  const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: m.name, "aria-label": "The map's name" });
  const about = el("input", { type: "text", maxlength: 300, dir: "auto", value: m.about, placeholder: "A line about it (optional)", "aria-label": "A line about the map" });
  const shows = el("select", { "aria-label": "The place this map shows" },
    el("option", { value: "" }, "No one place"),
    [...places.values()].sort((a, b) => a.title.localeCompare(b.title))
      .map((n) => el("option", { value: n.note, selected: n.note === m.place }, n.title)));
  // any map but this one and those inside it, as a tree
  const below = new Set(), tree = [];
  const under = (id) => { below.add(id); subMaps(data, id).forEach((k) => under(k.id)); };
  const walk = (id, depth) => subMaps(data, id).forEach((x) => { tree.push([x, depth]); walk(x.id, depth + 1); });
  under(m.id);
  walk("", 0);
  const inside = el("select", { "aria-label": "The map it's inside" },
    el("option", { value: "" }, "None: a top map"),
    tree.filter(([x]) => !below.has(x.id)).map(([x, depth]) => el("option", { value: x.id, selected: x.id === m.parent }, `${"\u2014 ".repeat(depth)}${x.name}`)));
  const across = el("input", { type: "number", min: "0", step: "any", inputmode: "decimal", value: m.scale ? m.scale.across : "",
    placeholder: "300", "aria-label": "How wide the map is, left edge to right" });
  const unit = el("select", { "aria-label": "In" }, ["miles", "km", "leagues", "feet"].map((u) =>
    el("option", { value: u, selected: u === (m.scale ? m.scale.unit : "miles") }, u)));
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      state.maps = await api(`/api/maps/${m.id}`, jsonBody("PUT", { name: name.value, about: about.value, place: shows.value, parent: inside.value,
        scale: across.value.trim() ? { across: Number(across.value), unit: unit.value } : {} }));
      loadMaps.reset();
      state.mapNote = { text: "Saved." };
      renderMap(m.id);
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const remove = confirmButton(el("button", { class: "btn", type: "button", text: "Delete the map" }), "Delete it", async () => {
    try {
      await api(`/api/maps/${m.id}`, { method: "DELETE" });
      loadMaps.reset();
      const up = data.maps.find((x) => x.id === m.parent), kids = subMaps(data, m.id).length;
      state.mapNote = { text: `${m.name} is deleted. Its picture is in data\\Maps\\deleted, to bring back by hand.`
        + (kids ? ` Its sub-maps are now ${up ? `inside ${up.name}` : "top maps"}.` : "") };
      navigate(m.parent ? `maps/${m.parent}` : "maps");
    } catch (e) { said.textContent = `Not deleted: ${e.message}`; }
  });
  return el("details", { class: "map-add" }, el("summary", {}, "Change this map"),
    el("div", { class: "map-add-body" },
      el("label", {}, "Name", name), el("label", {}, "About", about),
      el("label", {}, "The map of", shows),
      el("p", { class: "muted small", text: "A place's pin on the other maps opens this one." }),
      el("label", {}, "Inside", inside),
      el("p", { class: "muted small", text: "The bigger map this one is a part of: a town's map inside its region's. Top maps are on the Maps page." }),
      el("label", {}, "How wide", el("span", { class: "map-scale" }, across, unit)),
      el("p", { class: "muted small", text: "From the picture's left edge to its right, as far as the table reckons. Its roads then show how long they are, and the chat knows how far it is by road. Empty for none." }),
      el("div", { class: "form-actions" }, save, remove, said)));
}
