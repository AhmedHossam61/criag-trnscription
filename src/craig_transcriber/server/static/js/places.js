"use strict";

/* Places, items and lore notes. */

/* ---------------------------------------------- places, items and lore notes */
// A place is a lore note under Place, an item one under Item: the Places and Items pages have
// those, Lore notes the rest. All are written, reviewed, indexed and undone the same way.

const AS_PLACE = { fixed: { topic: "Place" }, labels: { title: "Name", text: "What it's like" },
  prompts: { title: "Solania", text: "Where it is, what it looks like, who lives or rules there, and what the party did there and in which session. Name names." } };

const AS_ITEM = { fixed: { topic: "Item" }, labels: { title: "Name", text: "What it is" },
  prompts: { title: "The Moonlit Blade", text: "What it is and what it does, what it looks like, who has it now, and where and in which session the party got it." } };

function isPlace(note) { return note.topic === "Place"; }
function isItem(note) { return note.topic === "Item"; }
const shelfOf = (note) => (isPlace(note) ? "places" : isItem(note) ? "items" : "lore");

function placeNote(id) { return Boolean(id && state.lore && state.lore.notes.some((n) => n.note === id && isPlace(n))); }
function itemNote(id) { return Boolean(id && state.lore && state.lore.notes.some((n) => n.note === id && isItem(n))); }

const ITEM_GOT = [["", "All"], ["bought", "Bought"], ["found", "Found"]];
// who has an item, or where it lies ("in the crypt")
const hasIt = (who) => (/^(in|at|on|under|inside|near|by|with)\s/i.test(who) ? who : `${who} has it`);

// The words for each of the three pages.
const SHELVES = {
  lore: { title: "Lore notes", one: "note", query: "noteQuery", look: null },
  places: { title: "Places", one: "place", query: "placeQuery", look: AS_PLACE },
  items: { title: "Items", one: "item", query: "itemQuery", look: AS_ITEM },
};

async function renderLoreNotes() {
  const kind = state.view.kind, places = kind === "places", items = kind === "items", shelf = SHELVES[kind], query = shelf.query;
  pageTitle(shelf.title);
  const box = $("#profile");
  let lore;
  try { loadLore.reset(); [lore] = await Promise.all([loadLore(), loadOrigins().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== kind) return;
  renderPartyList();
  const draft = takeDraft("note");
  if (draft && draft.target) { state[query] = ""; state.noteTopic = ""; }     // so its card shows
  const notes = lore.notes.filter((n) => shelfOf(n) === kind);
  const slot = el("div"), list = el("div", { class: "rule-list" }), chips = el("div", { class: "cat-row" });
  // the chips: the notes' topics; on Items, who has them
  const chipOf = items ? (n) => (n.holder ? n.holder.who : "") : (n) => n.topic, picked = items ? "itemHolder" : "noteTopic";
  const topics = places ? [] : [...new Set(notes.map(chipOf).filter(Boolean))].sort();
  if (!topics.includes(state[picked])) state[picked] = "";
  const fill = () => {
    const words = state[query].toLowerCase().split(/\s+/).filter(Boolean);
    chips.replaceChildren(...["", ...topics].map((t) => el("button", { class: "cat-chip" + (state[picked] === t ? " on" : ""), type: "button",
      "aria-pressed": String(state[picked] === t), onclick: () => { state[picked] = t; fill(); } }, t || (items ? "Everyone's" : "All"))));
    const shown = notes.filter((n) => (!state[picked] || chipOf(n) === state[picked]) && (!items || !state.itemGot || n.got === state.itemGot)
      && words.every((w) => `${n.title} ${n.text} ${n.kind || ""} ${n.holder ? n.holder.who : ""}`.toLowerCase().includes(w)));
    if (NOTE_ORDER[state.noteSort]) shown.sort(NOTE_ORDER[state.noteSort]);     // else newest first, as they come
    list.replaceChildren(...(shown.length ? shown.map(noteCard) : [el("p", { class: "muted note", text: notes.length
      ? `No ${shelf.one} matches that.`
      : places ? "No places yet. Add the first one: a town, a temple, a road the party took."
      : items ? "No items yet. Add the first one: a sword with a name, a key, a letter the party carries."
      : "No notes yet. Write the first one: a faction you met, a legend someone told, something that happened." })]));
  };
  const write = async (from = null) => {
    if (slot.firstChild) return;
    slot.append(await suggestForm({ kind: "note", look: shelf.look, draft: from,
      title: kind === "lore" ? (reviewer() ? "Write a lore note" : "Write a lore note for review")
        : reviewer() ? `Add ${places ? "a place" : "an item"}` : `Add ${places ? "a place" : "an item"} for review`,
      onCancel: () => slot.replaceChildren(), onDone: (note) => { state.loreNote = note; renderLoreNotes(); } }));
  };
  const search = el("input", { type: "search", class: "rule-search-input", value: state[query], dir: "auto",
    "aria-label": `Search the ${shelf.one}s`, placeholder: items ? "Search the items, or who has them…" : `Search the ${shelf.one}s…` });
  search.addEventListener("input", () => { state[query] = search.value; fill(); });
  fill();
  const finder = places ? lore.places : items ? lore.items : null;
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: shelf.title }),
      places ? el("p", { class: "muted", text: "Where the party has been or heard of, and what they know of each place: found in the sessions, or written by the players and checked by an admin or the DM. Both chats answer from them." })
        : items ? el("p", { class: "muted", text: "What the party has found, been given, used or lost: what each is, how it looks, and who has it now. Found in the sessions, or written by the players and checked by an admin or the DM. Both chats answer from them." })
        : el("p", { class: "muted" }, "Factions, legends and events worth remembering, written by the players and checked by an admin or the DM. Both chats answer from them. Places and items have ",
          el("a", { href: "#places" }, "pages"), " ", el("a", { href: "#items" }, "of their own"), ".")),
    takeLoreNote(),
    el("div", { class: "rule-tools" }, el("div", { class: "rule-search" }, search),
      items ? el("fieldset", { class: "segmented", "aria-label": "Bought or found" }, ITEM_GOT.map(([value, label]) =>
        el("label", {}, el("input", { type: "radio", name: "item-got", value, checked: state.itemGot === value,
          onchange: () => { state.itemGot = value; fill(); } }), el("span", { text: label })))) : null,
      notes.length > 1 ? toolPick("Sort", kind === "lore" ? NOTE_SORTS : PLACE_SORTS, state.noteSort, (v) => { state.noteSort = v; keepSort("notes", v); fill(); }) : null,
      el("button", { class: "btn", type: "button", onclick: () => write() }, places ? "Add a place" : items ? "Add an item" : "Write a note")),
    slot,
    topics.length > 1 ? chips : null,
    list,
    // finding them is the DM's and editors' job, after the list everyone came for
    finder && finder.can_find ? placeFindBox(finder, kind) : null,
    finder && finder.can_find ? removedNamesBox(kind, renderLoreNotes) : null));
  if (draft && draft.target) {
    const card = list.querySelector(`[data-note="${CSS.escape(draft.target)}"]`);
    if (card) { card.suggest(draft); card.scrollIntoView({ block: "start" }); }
  } else if (draft) write(draft);
  else if (state.openNote) { state.openNote = false; write(); }
}

const NOTE_SORTS = [["newest", "Newest"], ["updated", "Last updated"], ["title", "Title"]];
const PLACE_SORTS = [["newest", "Newest"], ["updated", "Last updated"], ["title", "Name"], ["described", "Most described"]];
const NOTE_ORDER = {
  described: (a, b) => byDetail(a, b) || a.title.localeCompare(b.title),
  updated: (a, b) => (b.updated || "").localeCompare(a.updated || ""),
  title: (a, b) => a.title.localeCompare(b.title),
};

function noteCard(note) {
  const meta = [note.by ? `from ${note.by}` : "found in the sessions", note.added];
  if (note.edited_by) meta.push(`changed by ${note.edited_by}`);
  const place = isPlace(note), item = isItem(note), seen = note.seen || [], one = place ? "place" : item ? "item" : "note";
  const finder = (place || item) && Boolean(state.lore && state.lore[place ? "places" : "items"] && state.lore[place ? "places" : "items"].can_find);
  const card = el("article", { class: "rule-card note-card", "data-note": note.note });
  card.suggest = async (draft = null) => {
    if (card.querySelector(".suggest-form")) return;
    let form = null;
    form = await suggestForm({ kind: "note", look: place ? AS_PLACE : item ? AS_ITEM : null, target: note.note, now: note, only: ["text"], draft,
      title: `${reviewer() ? "Change" : "Suggest a change to"} this ${one}`,
      onCancel: () => form.remove(), onDone: (n) => { state.loreNote = n; renderLoreNotes(); } });
    card.append(form);
  };
  const actions = [
    el("button", { type: "button", onclick: () => askFresh(`${note.title}: what do we know about it?`) }, "Ask about this"),
    el("button", { type: "button", onclick: () => card.suggest() }, reviewer() ? "Change it" : "Suggest a change")];
  if (finder && state.lore.notes.filter((n) => n.topic === note.topic).length > 1) {
    actions.push(el("button", { type: "button", onclick: () => samePlace(card, note) }, `Same ${one} as…`));
  }
  if (place || item) {
    actions.push(el("button", { type: "button", onclick: () => navigate(`connections/${place ? "place" : "item"}:${note.note}`) }, "Connections"));
  }
  const found = (place || item) && seen.length > 0;
  if (item && finder) {        // bought or found: the AI's guess, or nobody's yet, set right here
    for (const got of note.got ? [note.got === "bought" ? "found" : "bought"] : ["bought", "found"]) {
      actions.push(el("button", { type: "button", onclick: async () => {
        try { await api(`/api/lore/notes/${encodeURIComponent(note.note)}/got`, jsonBody("PUT", { got })); state.loreNote = { text: `${note.title}: ${got}.` }; }
        catch (e) { state.loreNote = { text: e.message, error: true }; }
        loadLore.reset(); renderLoreNotes();
      } }, `Mark it ${got}`));
    }
  }
  if (can("delete_notes") || (finder && note.found)) {
    // a place or item found in the sessions is remembered as not one there, so reading them again doesn't bring it back
    actions.push(confirmButton(el("button", { type: "button", text: found ? `Not ${place ? "a place" : "an item"}` : "Delete" }), found ? "Take it off" : "Delete it", async () => {
      try { await api(`/api/lore/notes/${encodeURIComponent(note.note)}`, { method: "DELETE" }); state.loreNote = { text: found ? `${note.title} is off the ${place ? "Places" : "Items"} page.` : "Deleted." }; }
      catch (e) { state.loreNote = { text: `Could not delete: ${e.message}`, error: true }; }
      loadLore.reset(); loadFocusOptions.reset(); loadMaps.reset();     // its pins came off the maps
      renderLoreNotes();
    }));
  }
  const been = seen.some((m) => m.been);
  const about = [note.kind, place && found ? (been ? "the party has been there" : "heard of, not visited yet") : "",
    item && note.got ? note.got : "", item && note.holder ? hasIt(note.holder.who) : "",
    note.detail >= DETAILED ? "described in detail" : ""].filter(Boolean).join(" · ");
  card.append(...[
    place || item ? null : el("div", { class: "rule-head" }, el("span", { class: "rule-kind house", text: note.topic || "Other" })),
    el("h3", { dir: "auto", text: note.title }),
    about || (note.aliases && note.aliases.length)
      ? el("p", { class: "place-about muted small", dir: "auto" }, about, note.aliases && note.aliases.length ? `${about ? " · " : ""}also written ${note.aliases.join(", ")}` : "")
      : null,
    note.text ? el("p", { class: "rule-text", dir: "auto", text: note.text }) : null,
    place || item ? originNote(note.title) : null,
    (place || item) && seen.some((m) => m.looks) ? el("div", { class: "place-looks" }, el("h4", { text: "How it looks" }), looksList(seen, false)) : null,
    place ? placeMaps(note) : null,
    place ? placeRoutes(note) : null,
    found ? placeMoments(note, seen) : null,
    el("div", { class: "rule-foot" }, el("span", { class: "rule-meta", text: meta.join(", ") }), el("span", { class: "rule-actions" }, actions)),
  ].filter(Boolean));
  return card;
}

// Where a place is on the maps: each pin opens its map there; a place with a map of its own links it too.
function placeMaps(note) {
  const on = note.maps || [];
  if (!on.length && !note.own_map) return null;
  const links = on.map((x) => el("a", { href: `#maps/${x.map}/${x.pin}`, text: x.name }));
  return el("p", { class: "place-maps small" },
    on.length ? ["On the map: ", ...links.flatMap((a, i) => (i ? [", ", a] : [a]))] : null,
    note.own_map ? [on.length ? " · " : "", el("a", { href: `#maps/${note.own_map}` }, "Its own map")] : null);
}

// How far a place is from the others: "Klifra · half a day". Those with "Edit the travel times" add,
// change and remove them; a route goes both ways, so it shows on both places' cards.
function routeText(r) { return [[r.time, r.distance].filter(Boolean).join(", "), r.how].filter(Boolean).join(" "); }

function placeRoutes(note) {
  const R = state.lore && state.lore.routes, routes = note.routes || [], edit = Boolean(R && R.can_edit);
  if (!routes.length && !edit) return null;
  const titles = new Map(state.lore.notes.filter(isPlace).map((n) => [n.note, n.title]));
  const box = el("div", { class: "place-routes" });
  const changed = (text) => { state.loreNote = { text }; loadLore.reset(); loadMaps.reset(); renderLoreNotes(); };
  const open = (other) => (e) => { e.preventDefault(); state.placeQuery = titles.get(other) || ""; renderLoreNotes(); };
  const draw = () => box.replaceChildren(...[
    routes.length ? el("h4", { text: "Travel times" }) : null,
    routes.length ? el("ul", { class: "route-list" }, routes.map((r) => el("li", {},
      el("a", { href: "#places", dir: "auto", onclick: open(r.other) }, titles.get(r.other) || r.other),
      el("span", { class: "route-time", text: routeText(r) }),
      r.note ? el("span", { class: "muted small", dir: "auto", text: r.note }) : null,
      edit ? el("span", { class: "route-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => box.replaceChildren(routeForm(note, r, titles, changed, draw)) }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Remove" }), "Remove it", async () => {
          try { await api(`/api/routes/${r.id}`, { method: "DELETE" }); changed(`The way to ${titles.get(r.other)} is off.`); }
          catch (e) { state.loreNote = { text: e.message, error: true }; renderLoreNotes(); }
        })) : null))) : null,
    edit ? el("button", { class: "link-btn route-add", type: "button",
      onclick: () => box.replaceChildren(routeForm(note, null, titles, changed, draw)) }, routes.length ? "Add another" : "Add how far it is from another place") : null,
  ].filter(Boolean));
  draw();
  return box;
}

function routeForm(note, r, titles, changed, back) {
  const others = [...titles].filter(([id]) => id !== note.note).sort((a, b) => a[1].localeCompare(b[1]));
  const to = el("select", { "aria-label": "To which place" }, el("option", { value: "", text: "Choose a place…" }),
    others.map(([id, title]) => el("option", { value: id, text: title, selected: r && r.other === id })));
  const time = el("input", { type: "text", maxlength: 60, placeholder: "half a day, 2 days", value: r ? r.time : "", "aria-label": "How long" });
  const distance = el("input", { type: "text", maxlength: 60, placeholder: "30 miles", value: r ? r.distance || "" : "", "aria-label": "How far" });
  const list = `route-how-${note.note}`;
  const how = el("input", { type: "text", maxlength: 40, list, placeholder: "on foot, by boat…", value: r ? r.how : "", "aria-label": "How they travel" });
  const what = el("input", { type: "text", maxlength: 300, placeholder: "A note: the river road, dangerous at night…", value: r ? r.note : "", "aria-label": "A note" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const form = el("form", { class: "route-form" },
    el("label", { class: "field" }, el("span", { text: `From ${note.title} to` }), to),
    el("label", { class: "field" }, el("span", { text: "How long" }), time),
    el("label", { class: "field" }, el("span", { text: "How far" }), distance),
    el("label", { class: "field" }, el("span", { text: "How" }), how,
      el("datalist", { id: list }, ((state.lore.routes || {}).how || []).map((h) => el("option", { value: h })))),
    el("label", { class: "field wide" }, el("span", { text: "Note" }), what),
    el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!to.value) { said.textContent = "Choose the other place."; return to.focus(); }
    if (!time.value.trim() && !distance.value.trim()) { said.textContent = 'Say how long or how far: "half a day", "30 miles".'; return time.focus(); }
    save.disabled = true;
    const body = { from: note.note, to: to.value, time: time.value, distance: distance.value, how: how.value, note: what.value };
    try {
      await api(r ? `/api/routes/${r.id}` : "/api/routes", jsonBody(r ? "PUT" : "POST", body));
      changed(`${note.title} to ${titles.get(to.value)}: ${routeText(body)}.`);
    } catch (err) { said.textContent = err.message; save.disabled = false; }
  });
  setTimeout(() => (r ? time : to).focus(), 0);
  return form;
}

// Where a place comes up in the sessions, as on an NPC's page; folded away, so the list stays short.
function placeMoments(note, seen) {
  const groups = new Map();
  for (const m of seen) groups.set(m.session_title, [...(groups.get(m.session_title) || []), m]);
  return el("details", { class: "place-moments" },
    el("summary", {}, `In the sessions · ${plural(seen.length, "moment")}`),
    [...groups].map(([title, items]) => el("div", { class: "moment-group" }, el("h4", { text: title }),
      el("ol", { class: "moments" }, items.map((m) => el("li", {},
        el("span", { class: "clock" + (m.notes ? " from-notes" : ""), text: momentWhen(m) }),
        el("div", { class: "moment-body" },
          m.what ? el("p", { dir: "auto", text: m.what }) : null,
          m.holder ? el("p", { class: "muted small", dir: "auto", text: hasIt(m.holder) }) : null,
          m.quote ? el("blockquote", { class: "rule-quote", dir: "auto", text: m.quote }) : null,
          el("div", { class: "moment-actions" }, momentLink(m, note.title)))))))));
}

// One place (or item) found under two names: this one goes into the one chosen, moments, spellings and all.
function samePlace(card, note) {
  if (card.querySelector(".same-place")) return;
  const one = isItem(note) ? "item" : "place";
  const others = state.lore.notes.filter((n) => n.topic === note.topic && n.note !== note.note).sort((a, b) => a.title.localeCompare(b.title));
  const into = el("select", { "aria-label": `Which ${one} ${note.title} really is` },
    el("option", { value: "" }, `Choose the same ${one}…`), others.map((n) => el("option", { value: n.note }, n.title)));
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: true }, "Merge them");
  const said = el("span", { class: "form-note", role: "status" });
  into.addEventListener("change", () => {
    go.disabled = !into.value;
    const other = others.find((n) => n.note === into.value);
    said.textContent = other ? `${note.title} becomes another spelling of ${other.title}, with its moments and what was written.` : "";
  });
  const box = el("div", { class: "same-place form-actions" }, into, go,
    el("button", { class: "btn", type: "button", onclick: () => box.remove() }, "Cancel"), said);
  go.addEventListener("click", async () => {
    go.disabled = true;
    try {
      await api(`/api/lore/notes/${encodeURIComponent(note.note)}/merge`, jsonBody("POST", { into: into.value }));
      state.loreNote = { text: `Merged ${note.title} into ${others.find((n) => n.note === into.value).title}.` };
    } catch (e) { state.loreNote = { text: `Could not merge: ${e.message}`, error: true }; }
    loadLore.reset(); loadFocusOptions.reset(); loadMaps.reset();     // its pins now stand for the place kept
    renderLoreNotes();
  });
  card.append(box);
  into.focus();
}

// Finding places (or items) in the sessions, like the NPCs: one LLM call per part of a session.
const FIND_WORDS = {
  places: { one: "place", button: "Find the places in them",
    about: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down every place the party goes to or hears of, with the moments it comes up and how it looks. Places written by hand get those moments too, and keep what was written." },
  items: { one: "item", button: "Find the items in them",
    about: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down every item the party finds, buys, is given, uses or loses: what it is, whether it was bought or found, how it looks, who has it, and how fully the DM describes it. Items written by hand get those moments too, and keep what was written." },
};

function placeFindBox(data, what = "places") {
  const x = data.extraction || {}, unread = data.sessions - data.sessions_read, w = FIND_WORDS[what];
  const box = el("div", { class: "extract-box", id: "place-find" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.new || 0, `new ${w.one}`)} so far` }));
    pollPlaceFind(what);
    return box;
  }
  box.append(el("div", { class: "extract-line" }, el("span", { class: "dot" + (unread ? "" : " ok") }),
    !data.sessions ? "No sessions to read yet." : unread ? `${plural(unread, "session")} not read for ${what} yet.` : `Every session has been read for ${what}.`));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  if (x.missed) box.append(el("p", { class: "note", text: x.missed }));
  else if (!x.error && x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, `new ${w.one}`)}.` }));
  if (unread) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, w.button);
    start.addEventListener("click", () => confirmPlaceFind(start, what));
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: w.about }));
  return box;
}

// It spends the day's LLM calls, so say how many first.
async function confirmPlaceFind(button, what = "places") {
  button.disabled = true;
  let plan;
  try { plan = await api(`/api/${what}/find`, jsonBody("POST", { dry_run: true })); }
  catch (e) { button.disabled = false; button.after(el("p", { class: "note error", text: e.message })); return; }
  const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
  button.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
    el("button", { class: "btn", type: "button", onclick: () => renderLoreNotes() }, "Cancel"),
    el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` })));
  go.addEventListener("click", async () => {
    go.disabled = true;
    try { await api(`/api/${what}/find`, jsonBody("POST", {})); }
    catch (e) { state.loreNote = { text: e.message, error: true }; }
    renderLoreNotes();
  });
}

let placeFindTimer = null;
function pollPlaceFind(what = "places") {
  clearTimeout(placeFindTimer);
  placeFindTimer = setTimeout(async () => {
    let x;
    try { x = await api(`/api/${what}/find`); } catch (e) { pollPlaceFind(what); return; }
    const here = state.view.kind === what;
    if (x.running) {
      if (here && $("#place-find") && state.lore && state.lore[what]) {
        state.lore[what].extraction = x;
        $("#place-find").replaceWith(placeFindBox(state.lore[what], what));
      } else pollPlaceFind(what);
    } else if (here) renderLoreNotes();        // what it found, and how far it got
  }, 3000);
}
