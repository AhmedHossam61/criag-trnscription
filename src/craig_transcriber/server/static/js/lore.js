"use strict";

/* What the lore pages share: changing a note, an NPC or a place. */

/* ------------------------------------------------------------------- lore */

// What the players write: details about their own character, lore notes, and
// what we know about the NPCs. Anyone suggests; an admin or the DM accepts, and only
// then does it reach the archive (their own changes go straight in). The forms
// ask for detail, because the chats can only answer from what is written.
const loadLore = once(async () => (state.lore = await api("/api/lore")));
const loadNpcs = once(async () => (state.npcs = await api("/api/npcs")));
const reviewer = () => Boolean(state.status && state.status.lore && state.status.lore.review);
// What their role may do (the Privileges page sets it): "library", "sessions", "delete_notes", ...
const can = (key) => Boolean(state.status && state.status.can && state.status.can.includes(key));
const jsonBody = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const KIND_NAME = { character: "Character", npc: "NPC", note: "Lore note" };
const DETAIL_KEYS = ["appearance", "personality", "backstory", "goals", "bonds", "notes"];
// Names the search agent found in an anime, a game, a film or a book (the Glossary page checks them)
const loadOrigins = once(async () => (state.origins = await api("/api/origins")));
const MEDIUM = { anime: "anime", manga: "manga", game: "video game", film: "film", tv: "TV series", book: "book",
  comic: "comic", tabletop: "tabletop game", myth: "myth", other: "" };
const nameKey = (name) => name.toLowerCase().split(/\s+/).filter(Boolean).join(" ");
const LONG_FIELDS = new Set(["summary", "appearance", "personality", "backstory", "goals", "bonds", "notes", "details", "text"]);
const ROWS = { summary: 3, backstory: 7, details: 6, text: 6 };

// Each box asks questions to answer, not a label to fill: "kind.field" first, then "field".
const PROMPTS = {
  "character.title": "One line, like: Bladesinger of House Veyron",
  "character.summary": "Who they are in three or four sentences: where they come from, what they do, what they want.",
  appearance: "Height, build, face, eyes, hair, scars, clothes, how they sound, the first thing people notice.",
  personality: "How do they talk and act? What makes them laugh, angry or afraid? Their habits, ideals and flaws.",
  backstory: "Where were they born, and who raised them? What happened before they met the party? Name the people and places, and say when.",
  goals: "What do they want now, and in the long run? What would they never do, and why?",
  bonds: "Family, friends, rivals, enemies, patrons. How do they feel about each member of the party, and why?",
  "character.notes": "Secrets the party knows, items that matter, debts, promises, what they have learned.",
  name: "The name the party uses",
  aliases: "Other spellings, with commas: ثورين, Thorinn",
  "npc.summary": "Who they are in a sentence or two: race, calling, whose side they are on.",
  details: "Everything we know: where they live, who they work for, what they want, what they did with or to the party, and in which session.",
  "note.title": "The Silver Order",
  text: "What it is, where, who is involved, what happened and in which session. Name names.",
};

// A note about the last change, shown once at the top of the page.
function takeLoreNote() {
  const n = state.loreNote;
  state.loreNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

// What a name is elsewhere: "Valthorak, a dragon lord in Some Game (video game)", and the pages that say so.
// `full`: the Glossary page's list, with who checked it; on a page, only a name nobody said is wrong.
function originNote(name, full = false) {
  const o = typeof name === "string"
    ? state.origins && state.origins.names.find((x) => x.key === nameKey(name) && !x.dismissed) : name;
  if (!o) return null;
  const same = o.similar.some((s) => s.how === "same");
  return el("aside", { class: "origin-note" + (o.dismissed ? " dismissed" : "") },
    full ? null : el("span", { class: "origin-label", text: same ? "This name is used elsewhere" : "A name like this is used elsewhere" }),
    el("ul", {}, o.similar.map((s) => el("li", { dir: "auto" },
      el("strong", { text: s.name }), s.how === "same" ? "" : el("span", { class: "muted small", text: " (close)" }),
      ` in ${s.work}`, MEDIUM[s.medium] ? el("span", { class: "muted small", text: ` · ${MEDIUM[s.medium]}` }) : null,
      s.note ? el("span", { class: "origin-what", text: ` — ${s.note}` }) : null))),
    o.pages.length ? el("p", { class: "origin-pages muted small" }, "Found on ",
      ...o.pages.flatMap((p, i) => [i ? ", " : "", el("a", { href: p.url, target: "_blank", rel: "noopener noreferrer", text: p.title || "a page" })])) : null,
    full ? null : el("p", { class: "muted small" }, o.web === false ? "From what the AI knows, not checked on the web. " : "Searched online by the AI. ",
      el("a", { href: "#glossary", text: "Every name found elsewhere" })),
    full && o.web === false ? el("p", { class: "muted small", text: "From what the AI knows, not checked on the web." }) : null);
}

function detailTips(kind) {
  const about = kind === "character" ? "your character" : kind === "npc" ? "them" : "it";
  return el("aside", { class: "tips" },
    el("h4", { text: "Be as detailed as you can" }),
    el("p", { text: `The chats answer only from what is written here, so every name, place and reason you add about ${about} is something they can tell the table later.` }),
    el("ul", {}, ["Name the people and places, even small ones.", "Say when: which session, or how long before the campaign.",
      "Write why, not only what: what they wanted, felt or feared.", "Arabic or English, whichever comes easier."]
      .map((t) => el("li", { text: t }))));
}

// Counts the words written into the boxes that changed, and says whether that's enough.
function detailMeter(form) {
  const fillBar = el("i"), bar = el("span", { class: "meter-bar" }, fillBar), text = el("span", { class: "meter-text" });
  const update = () => {
    let words = 0;
    for (const box of form.querySelectorAll("textarea[data-before], input[data-before]")) {
      if (box.value.trim() !== box.dataset.before.trim()) words += box.value.trim().split(/\s+/).filter(Boolean).length;
    }
    const level = !words ? 0 : words < 25 ? 1 : words < 90 ? 2 : 3;
    fillBar.style.width = `${Math.min(100, (words / 120) * 100)}%`;
    bar.dataset.level = level;
    text.textContent = ["Change the boxes you want to; leave the rest as they are.",
      `${plural(words, "word")} so far. Add who, where, when and why.`,
      `${plural(words, "word")}. A good start: names, places and the session it happened in make it more useful.`,
      `${plural(words, "word")}. Plenty of detail, thank you.`][level];
  };
  form.addEventListener("input", update);
  requestAnimationFrame(update);
  return el("div", { class: "detail-meter", role: "status" }, bar, text);
}

// One suggestion's form. Changing something that is there, only the parts in
// `only` open (the rest wait as buttons under them), so changing one thing means
// one box; something new opens every box. Boxes start with what is there now (or,
// changing one of yours that still waits, with what you sent); only what differs
// from what is there now is sent.
// `draft`, a suggestion started elsewhere: its `source`, and a line to `append`
// to the first part opened (with no part open, it waits for one to be chosen).
// `look`, a kind of note with its own words, like a place: its `fixed` fields go in
// as they are, without a box, and its `labels` and `prompts` name the boxes.
async function suggestForm({ kind, target = "", now = {}, title, onDone, onCancel, suggestion = null, only = null, draft = null, look = null }) {
  const lore = await loadLore();
  const fixed = (look && look.fixed) || {};
  const labels = { ...lore.fields[kind], ...(look && look.labels) }, keys = Object.keys(labels).filter((k) => !(k in fixed));
  const open = new Set(suggestion ? Object.keys(suggestion.fields) : only || keys);
  const note = el("span", { class: "form-note", role: "status" });
  let quote = draft && draft.append;
  const control = (key) => {
    const before = now[key] || "", placeholder = (look && look.prompts[key]) || PROMPTS[`${kind}.${key}`] || PROMPTS[key] || "";
    let value = suggestion && key in suggestion.fields ? suggestion.fields[key] : before;
    if (quote && LONG_FIELDS.has(key)) { value = value ? `${value}\n\n${quote}` : quote; quote = null; }
    if (key === "topic") {
      return el("select", { name: key, "data-before": before },
        ["", ...lore.topics].map((t) => el("option", { value: t, selected: t === value }, t || "Choose one")));
    }
    return LONG_FIELDS.has(key)
      ? el("textarea", { name: key, rows: ROWS[key] || 4, dir: "auto", maxlength: 8000, placeholder, "data-before": before, text: value })
      : el("input", { name: key, value, dir: "auto", maxlength: key === "aliases" ? 300 : 140, placeholder, "data-before": before });
  };
  const made = {};
  const field = (key) => made[key] || (made[key] = el("label", { class: "field" }, el("span", { text: labels[key] }), control(key)));
  const boxes = el("div", { class: "form-fields" }), parts = el("div", { class: "part-chips" });
  const send = el("button", { class: "btn btn-primary", type: "submit" });
  const source = el("input", { name: "source", dir: "auto", maxlength: 300, value: suggestion ? suggestion.source : draft ? draft.source || "" : "",
    placeholder: "Session 12, my backstory notes, what the DM told us…" });
  const form = el("form", { class: "rule-form suggest-form" },
    el("h3", { text: title }),
    open.size === keys.length && !suggestion ? detailTips(kind) : el("p", { class: "form-hint", text: quote && !open.size
      ? "Choose the part it belongs in: the line is added to the end of it, to put in your own words."
      : reviewer() ? "Change only what needs it. It goes in as soon as you save."
      : "Change only what's wrong or missing. Whoever reviews it sees your words next to what's there now." }),
    boxes, parts,
    el("label", { class: "field" }, el("span", { text: "Why, or where it comes from (optional)" }), source),
    el("div", { class: "form-actions" }, send, el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel"), note));
  form.querySelector(".form-actions").before(detailMeter(form));
  const changedBoxes = () => [...form.querySelectorAll("[data-before]")].filter((b) => b.value.trim() !== b.dataset.before.trim());
  const relabel = () => {
    const n = changedBoxes().length;
    send.textContent = suggestion ? "Save the changes" : reviewer() ? (n > 1 ? `Save ${n} changes` : "Save")
      : n > 1 ? `Send ${n} changes for review` : "Send for review";
  };
  // More parts open from the buttons under the boxes, or from the pencil beside a part while the form is open.
  form.openParts = (more) => {
    more.forEach((k) => open.add(k));
    draw();
    const box = made[more[0]] && made[more[0]].querySelector("textarea, input, select");
    if (box) toEnd(box);
  };
  function draw() {
    boxes.replaceChildren(...keys.filter((k) => open.has(k)).map(field));
    const closed = keys.filter((k) => !open.has(k));
    parts.hidden = !closed.length;
    parts.replaceChildren(el("span", { class: "part-chips-label", text: open.size ? "Also change:" : "What would you like to change?" }),
      ...closed.map((k) => el("button", { class: "cat-chip", type: "button", onclick: () => form.openParts([k]) }, labels[k])));
    relabel();
  }
  draw();
  form.addEventListener("input", relabel);
  const busy = (yes) => form.querySelectorAll("button").forEach((b) => { b.disabled = yes; });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const changed = Object.fromEntries(changedBoxes().map((box) => [box.name, box.value]));
    if (!Object.keys(changed).length) {
      note.textContent = suggestion ? "That is the same as what is there now: take it back instead."
        : open.size ? "Change something first." : "Choose what to change first.";
      note.classList.add("error");
      return;
    }
    note.textContent = suggestion ? "Saving…" : reviewer() ? "Saving and indexing…" : "Sending…";
    note.classList.remove("error");
    busy(true);
    try {
      const res = suggestion
        ? await api(`/api/lore/suggestions/${encodeURIComponent(suggestion.id)}`, jsonBody("PUT", { fields: changed, source: source.value }))
        : await api("/api/lore/suggestions", jsonBody("POST", { kind, target, fields: target ? changed : { ...fixed, ...changed }, source: source.value }));
      refreshStatus();
      loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
      onDone(suggestion ? { text: "Changed. Whoever reviews it sees your new version." }
        : res.suggestion.status === "accepted"
        ? (res.indexed === false ? { text: res.note } : { text: "Saved. The chats can find it now." })
        : { text: "Sent. An admin or the DM reads it before it goes in; their answer shows on Home and under Suggestions. You can still change it until then." });
    } catch (err) {
      note.textContent = err.message;
      note.classList.add("error");
      busy(false);
    }
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); onCancel(); } });
  requestAnimationFrame(() => {
    form.scrollIntoView({ block: "start", behavior: "smooth" });
    const first = boxes.querySelector("textarea, input, select");
    if (first) toEnd(first);
    else parts.querySelector("button").focus({ preventScroll: true });
  });
  return form;
}

// Open the page a suggestion is about, with its form started: from a chat answer
// or a line of a session. (Already there: draw it again, which opens the form.)
function writeUp(draft) {
  state.draft = draft;
  const hash = draft.kind === "character" ? draft.target : draft.kind === "npc" ? `npcs/${draft.target}` : placeNote(draft.target) ? "places" : itemNote(draft.target) ? "items" : "lore";
  if (decodeURIComponent(location.hash.slice(1)) !== hash) { navigate(hash); return; }
  if (draft.kind === "character") renderProfile(draft.target);
  else if (draft.kind === "npc") renderNpc(draft.target);
  else renderLoreNotes();
}

function takeDraft(kind, target) {
  const d = state.draft;
  if (!d || d.kind !== kind || (target !== undefined && d.target !== target)) return null;
  state.draft = null;
  return d;
}

const quoteLine = (speaker, clock, text, session) => `${speaker}, in ${session} (${clock}): “${text}”`;
const normalizeName = (text) => (text || "").toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/\s+/g, " ").trim();

// Who or what a suggestion is about: the ones `text` names first, then everyone
// it can be about. Characters: your own (an admin or the DM, anyone's).
async function targetPicker({ text = "", notes = [], npcs: cited = [], characters = [], intro, onPick, onCancel }) {
  await Promise.allSettled([loadParty(), loadNpcs(), loadLore()]);
  const low = normalizeName(text);
  // where the text first names it: what comes first is most likely what it's about (only cited: after those)
  const first = (cite, ...names) => Math.min(cite ? 1e9 : Infinity,
    ...names.filter((x) => x && normalizeName(x).length > 2).map((x) => low.indexOf(normalizeName(x))).filter((i) => i >= 0));
  const mine = state.status && state.status.user && state.status.user.character;
  const chars = (state.party ? state.party.characters : []).filter((c) => reviewer() || c.id === mine);
  const npcs = state.npcs ? [...state.npcs.npcs].sort((a, b) => a.name.localeCompare(b.name)) : [];
  const allNotes = state.lore ? state.lore.notes : [];
  const opt = (value, label) => el("option", { value }, label);
  const top = [
    ...chars.map((c) => [first(characters.includes(c.id), c.name, ...(c.aliases || [])), `character:${c.id}`, c.name]),
    ...npcs.map((n) => [first(cited.includes(n.id), n.name, ...(n.aliases || [])), `npc:${n.id}`, n.name]),
    ...allNotes.map((n) => [first(notes.includes(n.note), n.title), `note:${n.note}`, `Lore note: ${n.title}`]),
  ].filter(([at]) => at < Infinity).sort((a, b) => a[0] - b[0]).map(([, value, label]) => opt(value, label));
  const pick = el("select", { "aria-label": "What it's about" },
    top.length ? el("optgroup", { label: "Named here" }, top) : null,
    chars.length ? el("optgroup", { label: chars.length > 1 ? "Characters" : "Your character" }, chars.map((c) => opt(`character:${c.id}`, c.name))) : null,
    npcs.length ? el("optgroup", { label: "NPCs" }, npcs.map((n) => opt(`npc:${n.id}`, n.name))) : null,
    el("optgroup", { label: "Lore notes" }, opt("note:", "A new lore note"), allNotes.map((n) => opt(`note:${n.note}`, n.title))));
  const go = () => {
    const [kind, target] = pick.value.split(/:(.*)/s);
    onPick({ kind, target, only: kind === "npc" ? ["details"] : kind === "note" ? (target ? ["text"] : null) : [] });
  };
  const box = el("div", { class: "picker" },
    el("p", { text: intro }),
    el("div", { class: "form-actions" }, pick,
      el("button", { class: "btn btn-primary", type: "button", onclick: go }, "Write it"),
      el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel")));
  requestAnimationFrame(() => pick.focus());
  return box;
}

// Focus a box with the cursor after what is already in it, ready to add to it.
function toEnd(box) {
  box.focus({ preventScroll: true });
  if (box.setSelectionRange && box.value) box.setSelectionRange(box.value.length, box.value.length);
}

// One of yours, still waiting: it can be changed until an admin or the DM decides.
function waitingNote(s, where, now, redraw) {
  const edit = async () => {
    if (where.querySelector(".suggest-form")) return;
    let form = null;
    form = await suggestForm({ kind: s.kind, target: s.target, now, suggestion: s, title: "Change what you sent",
      onCancel: () => form.remove(), onDone: (note) => { state.loreNote = note; redraw(); } });
    where.append(form);
  };
  return el("p", { class: "note waiting" }, `What you sent on ${s.created.slice(0, 10)} is waiting for review; you can still change it. `,
    el("button", { class: "inline-btn", type: "button", onclick: edit }, "Edit it"));
}

const PENCIL = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>';
// The parts of a character's page start folded to a line each, unless this browser chose "Open all".
const PARTS_OPEN = "lorekeeper.parts-open";
const partsOpen = () => { try { return localStorage.getItem(PARTS_OPEN) === "1"; } catch (e) { return false; } };

// On a character's page: what the players wrote, and the way to write more. Each
// part has its own pencil, so changing the looks opens just the looks.
function renderWritten(c) {
  const section = el("section", { class: "written", id: "written" });
  const fields = c.written.fields, by = c.written.by;
  const label = c.yours ? `Write about ${c.name}` : reviewer() ? "Change it" : "Suggest a change";
  const write = (only) => openWriting(c, section, only);
  const shown = DETAIL_KEYS.filter((k) => fields[k]);
  const fold = shown.length > 1 ? el("button", { class: "btn label-btn", type: "button" }) : null;
  section.append(el("h3", { class: "section-label" }, "From the players", fold,
    c.can_suggest ? el("button", { class: "btn label-btn", type: "button", onclick: () => write() }, label) : null));
  const note = takeLoreNote();
  if (note) section.append(note);
  const now = { title: c.title, summary: c.summary, ...c.written.fields };
  for (const s of c.your_waiting) section.append(waitingNote(s, section, now, () => renderProfile(c.id)));
  const others = c.waiting - c.your_waiting.length;
  if (others) section.append(othersWaiting(others, c.name));
  if (shown.length) {
    const rows = shown.map((k) => {
      const part = el("details", { class: "part" },
        el("summary", {},
          el("span", { class: "part-name" }, c.fields[k], by[k] ? el("span", { class: "by", text: `from ${by[k]}` }) : null),
          el("span", { class: "part-peek", dir: "auto", text: fields[k] })),
        el("div", { class: "part-text", dir: "auto", text: fields[k] }));
      part.open = partsOpen();
      const what = `Edit ${c.fields[k].toLowerCase()}`;
      return el("div", { class: "part-row" }, part, c.can_suggest
        ? el("button", { class: "part-edit", type: "button", html: PENCIL, title: what, "aria-label": what, onclick: () => write([k]) }) : null);
    });
    if (fold) {
      const all = rows.map((r) => r.querySelector("details"));
      const relabel = () => { fold.textContent = all.every((d) => d.open) ? "Close all" : "Open all"; };
      fold.addEventListener("click", () => {
        const opening = !all.every((d) => d.open);
        all.forEach((d) => { d.open = opening; });
        try { localStorage.setItem(PARTS_OPEN, opening ? "1" : "0"); } catch (e) {}
        relabel();
      });
      all.forEach((d) => d.addEventListener("toggle", relabel));
      relabel();
    }
    section.append(el("div", { class: "parts" }, rows));
    const missing = DETAIL_KEYS.filter((k) => !fields[k]);
    if (c.can_suggest && missing.length) {
      section.append(el("p", { class: "muted note" }, "Not written yet: ",
        missing.flatMap((k, i) => [i ? (i === missing.length - 1 ? " and " : ", ") : null,
          el("button", { class: "inline-btn", type: "button", onclick: () => write([k]) }, c.fields[k].toLowerCase())]), "."));
    }
  } else if (c.yours && c.your_waiting.length) {
    section.append(el("p", { class: "muted note", text: "Nothing is in yet: once an admin or the DM accepts what you sent, it shows here." }));
  } else if (c.yours) {
    section.append(el("div", { class: "nudge" },
      el("p", { text: `Nobody has written about ${c.name} yet, and you know them best. Tell the archive how they look, where they come from and what they want. The more detail you give, the better the chats can answer about them.` }),
      el("button", { class: "btn btn-primary", type: "button", onclick: () => write() }, label)));
  } else {
    section.append(el("p", { class: "muted note", text: c.can_suggest
      ? `Nothing is written about ${c.name} yet.`
      : `Nothing is written about ${c.name} yet. Whoever plays them can add it.` }));
  }
  section.append(historyBox("character", c.id, () => renderProfile(c.id)));
  return section;
}

// Waiting suggestions by others: reviewers review them, the rest say whether they remember it the same way.
function othersWaiting(n, name) {
  return el("p", { class: "note waiting" }, reviewer()
    ? `${plural(n, "suggestion")} about ${name} ${n === 1 ? "is" : "are"} waiting for you. `
    : `${plural(n, "suggestion")} about ${name} from the others ${n === 1 ? "is" : "are"} waiting. Say if you remember it the same way: `,
  el("a", { href: "#suggestions" }, reviewer() ? "Review them" : "see them"));
}

// Every accepted change to a page, with what it replaced; an admin or the DM can undo one.
function historyBox(kind, target, redraw) {
  const list = el("div", { class: "history-list" });
  const box = el("details", { class: "history" }, el("summary", {}, "Changes so far"), list);
  box.addEventListener("toggle", async () => {
    if (!box.open || list.dataset.loaded) return;
    list.dataset.loaded = "1";
    list.replaceChildren(el("p", { class: "muted small", text: "Opening…" }));
    let data;
    try { data = await api(`/api/lore/history?kind=${encodeURIComponent(kind)}&target=${encodeURIComponent(target)}`); }
    catch (e) { list.replaceChildren(el("p", { class: "note error", text: e.message })); return; }
    if (!data.changes.length) { list.replaceChildren(el("p", { class: "muted small", text: "No changes from the site yet." })); return; }
    list.replaceChildren(...data.changes.map((ch) => {
      const parts = Object.entries(ch.fields);
      const note = el("span", { class: "form-note", role: "status" });
      const undo = reviewer() && !ch.new && !ch.undone && parts.length
        ? confirmButton(el("button", { class: "btn", type: "button" }, "Undo"), "Undo it", async () => {
          try {
            const r = await api(`/api/lore/history/${encodeURIComponent(ch.id)}/undo`, { method: "POST" });
            state.loreNote = { text: r.indexed === false ? r.note : "Undone: what it replaced is back, and the chats read it now. The undo is in the changes too." };
            loadParty.reset(); loadNpcs.reset(); loadLore.reset();
            redraw();
          } catch (e) { note.textContent = e.message; note.classList.add("error"); }
        }) : null;
      return el("article", { class: "history-item" + (ch.undone ? " undone" : "") },
        el("div", { class: "rule-meta", text: `${ch.when}: ${ch.new ? "added" : "changed"} by ${ch.by || "someone"}`
          + `${ch.accepted_by && ch.accepted_by !== ch.by ? `, accepted by ${ch.accepted_by}` : ""}${ch.undone ? `. Undone by ${ch.undone_by} on ${ch.undone.slice(0, 10)}` : ""}` }),
        ch.why ? el("p", { class: "sugg-why", dir: "auto" }, el("span", { class: "sugg-why-label", text: "Why: " }), ch.why) : null,
        parts.map(([k, v]) => el("section", { class: "change" },
          el("div", { class: "change-head" }, el("h4", { class: "change-label", text: data.fields[k] || k })),
          diffView(v.before, v.after, k))),
        undo ? el("div", { class: "form-actions" }, undo, note) : null);
    }));
  });
  return box;
}

// `only`: the parts to open. Without it, your own character opens what's still
// unwritten (every part, the first time); anyone else's lets you choose.
async function openWriting(c, section, only, draft = null) {
  const open = section.querySelector(".suggest-form");
  if (open && !draft) { if (only) open.openParts(only); return; }
  if (open) open.remove();
  if (section.dataset.opening) return;
  const fields = c.written.fields;
  if (!only) only = !DETAIL_KEYS.some((k) => fields[k]) && c.yours ? null : c.yours ? DETAIL_KEYS.filter((k) => !fields[k]) : [];
  section.dataset.opening = "1";
  let form = null;
  try {
    form = await suggestForm({ kind: "character", target: c.id, now: { title: c.title, summary: c.summary, ...fields }, only, draft,
      title: c.yours ? `Write about ${c.name}` : `${reviewer() ? "Change" : "Suggest a change to"} ${c.name}`,
      onCancel: () => form.remove(),
      onDone: (note) => { state.loreNote = note; renderProfile(c.id); } });
  } finally { delete section.dataset.opening; }
  section.append(form);
}
