"use strict";

/* Sessions, and settling their notes. */

/* --------------------------------------------------------------- sessions */

// The campaign as it happened, newest first: each session's number, name and date, who was at
// the table, the notes written about it, the NPCs met and the rulings made. Asking about one is
// a button of its own. The DM and admins set each one's number, date, time and name here.
let litSession = null;    // the session to come back to after a change redraws the page
let openDays = null;      // the session whose new days stay open after a moment is marked
async function renderSessions() {
  pageTitle("Sessions");
  const box = $("#profile");
  loadSessions.reset();
  loadSettled.reset();
  loadDays.reset();
  loadReset.reset();
  loadStale.reset();
  loadDetailed.reset();
  loadFixesWaiting.reset();
  let all;
  try { [all] = await Promise.all([loadSessions(), loadParty().catch(() => null), loadNpcs().catch(() => null), loadLevels().catch(() => null), loadRecaps().catch(() => null), loadDetailed().catch(() => null), loadSettled().catch(() => null), loadDays().catch(() => null), loadReset().catch(() => null), loadStale().catch(() => null), loadFixesWaiting().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "sessions") return;
  renderPartyList();
  const was = $(".sessions-page #library-note");   // what a change said stays through the redraw
  const entries = chronicle(all);
  const unnumbered = entries.filter((d) => d.kind === "recording" && !d.number).length;
  const top = Math.max(0, ...entries.map((d) => d.number || 0));
  box.replaceChildren(el("div", { class: "profile-inner sessions-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Chronicle" }),
      el("h2", { text: "Sessions" }),
      el("p", { class: "muted", text: state.canNumber
        ? `The campaign so far, newest first. Give each session its number, when it was played and a name${top ? `; the next one is session ${top + 1}` : ""}.`
          + (unnumbered ? ` ${plural(unnumbered, "session")} still ${unnumbered === 1 ? "has" : "have"} no number.` : "")
        : "The campaign so far, newest first." })),
    el("p", { class: "library-note" + (was && was.classList.contains("error") ? " error" : ""), id: "library-note", role: "status", text: was ? was.textContent : "" }),
    settleWaiting(),
    summaryPanel(entries),
    resetBar(),
    daysBar(),
    entries.length ? el("ol", { class: "chronicle" }, newestFirst(entries).map((d) => el("li", {}, sessionCard(d, top))))
      : el("p", { class: "muted note", text: state.canEdit ? "No sessions yet. Transcribe a recording, then re-index in the Library." : "No sessions yet." })));
  refillSettled();
  const key = litSession || state.view.id;
  litSession = null;
  // a link can name any part of a session: its card is under the first part's name
  const entry = key && entries.find((d) => d.parts.some((x) => sessionKey(x) === key));
  const at = entry && document.getElementById(`session-${sessionKey(entry)}`);
  if (at) { at.scrollIntoView({ block: "start" }); if (state.view.id === key) lightUp(at); }
}

function sessionCard(d, top) {
  const key = sessionKey(d), when = sessionWhen(d), parts = d.parts || [d];
  const card = el("article", { class: "session-card" + (d.number ? "" : " unnumbered"), id: `session-${key}` });
  const characters = state.party ? state.party.characters : [], npcs = state.npcs ? state.npcs.npcs : [];
  // someone at the table who isn't in the party (a player who left, a villain with a voice of their own):
  // their seat opens their NPC page
  const table = d.speakers.map((name) => {
    const c = characters.find((x) => sameName(x.name, name)), n = !c && npcs.find((x) => sameName(x.name, name));
    return c ? el("a", { class: "seat", href: `#${c.id}` }, avatar(c, "sm"), el("span", { text: c.name }))
      : n ? el("a", { class: "seat", href: `#npcs/${n.id}`, dir: "auto" }, el("span", { text: n.name }))
      : el("span", { class: "seat", dir: "auto" }, el("span", { text: name }));
  });
  // the names it keeps coming back to, then the NPCs met in it that the count missed
  const met = npcs.filter((n) => parts.some((x) => x.session && (n.session_ids || []).includes(x.session)));
  const named = [...d.talked_about, ...met.filter((n) => !d.talked_about.some((t) => t.npc === n.id)).map((n) => ({ name: n.name, npc: n.id }))];
  // an unnumbered one already has its date as its heading
  const facts = [d.number || d.name ? when.text : "Not numbered yet", d.length_s ? hoursOf(d.length_s) : "",
    d.kind === "recording" && parts.length > 1 ? plural(parts.length, "recording") : "",
    d.kind === "notes" ? "From the notes: no recording" : ""].filter(Boolean).join(" · ");
  const ask = el("button", { class: "btn", type: "button", disabled: !d.indexed, onclick: () => askAboutSession(d),
    title: d.indexed ? "Ask the story chat, searching only this session" : "The chats can't search it yet" }, "Ask about this session");
  let reader = null;
  const read = d.kind === "recording" ? el("button", { class: "btn", type: "button", "aria-expanded": "false", onclick: () => {
    if (reader) reader.hidden = !reader.hidden;
    else reader = card.appendChild(sessionReader(d));
    read.setAttribute("aria-expanded", String(!reader.hidden));
    read.textContent = reader.hidden ? "Read the transcript" : "Hide the transcript";
  } }, "Read the transcript") : null;
  const actions = el("div", { class: "form-actions session-actions" }, ask, read, summaryButton(key),
    mayKnow() ? el("a", { class: "btn", href: `#knowledge/${encodeURIComponent(key)}`, title: "What the AI found in it, asks, and would record", text: "Knowledge" }) : null,
    !d.indexed ? el("span", { class: "muted small", text: state.canEdit ? "Not in the archive yet: re-index it in the Library." : "The chats can't search it yet." }) : null,
    state.canNumber && d.kind === "recording"
      ? el("button", { class: "btn", type: "button", onclick: () => card.replaceChildren(sessionForm(d, top, () => card.replaceWith(sessionCard(d, top)))) },
        d.number ? "Edit details" : "Number it")
      : state.canNumber && d.notes.length === 1 && d.notes[0].path.includes("/sessions/")
        ? el("button", { class: "btn", type: "button", onclick: () => card.replaceChildren(notesForm(d.notes[0], top, () => card.replaceWith(sessionCard(d, top)))) },
          "Edit details") : null,
    state.canReset ? resetButton(d) : null,
    state.canDelete ? confirmButton(el("button", { class: "btn session-delete", type: "button", text: "Delete what was found",
      title: "Take off the NPCs, places, items and links found in it, its recap, settled facts and rulings; its recordings and notes stay (kept in data\\.deleted\\sessions)" }),
      "Delete all that was found in it?", () => deleteSession(d)) : null);
  // notes with no recording, more than one file saying it's this session: one of them may be another
  const clash = d.kind === "notes" && d.notes.length > 1;
  const rows = [
    clash ? el("p", { class: "session-clash", role: "note", text: `${d.notes.length} files say they're Session ${d.number}. `
      + (state.canNumber ? "If one of them is another session, give it its number with “Change its number” under it." : "The DM can give each its own number.") }) : null,
    ...d.notes.map((n) => sessionNotes(n, state.canNumber && (d.kind === "recording" || clash) ? top : null, key)),
    settleBox(d),
    !d.notes.length && state.canEdit && d.number
      ? el("p", { class: "muted small", text: `No notes for it yet. A file in data/documents/sessions named “Session ${d.number}” shows here.` }) : null,
    table.length ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "At the table" }), el("div", { class: "seats" }, table)) : null,
    named.length ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Comes up" }), comesUp(named)) : null,
    staleRow(d),
    fixesRow(d),
    sessionRecap(d),
    sessionDays(d),
    sessionLevels(d),
    d.rulings ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Rulings" }),
      el("a", { href: "#rules/sessions", onclick: () => { state.nextRuleSession = d.session; } }, plural(d.rulings, "ruling"))) : null,
  ];
  card.append(
    el("header", { class: "session-head" },
      el("span", { class: "ledger-no" + (d.number ? "" : " none"), "aria-hidden": "true", text: d.number ?? "–" }),
      el("div", { class: "session-title" },
        el("h3", { dir: "auto", text: sessionHeading(d) }),
        el("p", { class: "session-facts", text: facts }))),
    ...rows.filter(Boolean),    // append() would write a null out as the word "null"
    actions);
  return card;
}

// The names a session keeps coming back to, most telling first; the rest on a click.
function comesUp(named) {
  const name = (t) => (t.npc ? el("a", { href: `#npcs/${t.npc}`, dir: "auto", title: t.lines ? `Named in ${plural(t.lines, "line")}` : "Met in it" }, t.name)
    : el("span", { dir: "auto", title: `Named in ${plural(t.lines, "line")}` }, t.name));
  const list = (items) => items.flatMap((t, i) => [i ? ", " : "", name(t)]);
  const box = el("p", { class: "session-npcs" }, list(named.slice(0, 10)));
  if (named.length > 10) {
    box.append(" and ", el("button", { class: "link-btn", type: "button",
      onclick: () => box.replaceChildren(...list(named)) }, `${named.length - 10} more`));
  }
  return box;
}

// What was said, ten minutes at a time, from the start or from anywhere on the slider:
// reading a stretch of it is the surest way to tell which session it was.
const READ_SPAN = 600;
const clockOf = (s) => [s / 3600, (s % 3600) / 60, s % 60].map((n) => String(Math.floor(n)).padStart(2, "0")).join(":");

// Where each player stopped reading each session, on this browser: the reader opens there again.
const READING_KEY = `lorekeeper.reading${SIGNED_IN ? `:${SIGNED_IN}` : ""}`;
const readingSpot = (d) => storage.get(READING_KEY, {})[sessionKey(d)] || null;
const keepReadingSpot = (d, spot) => storage.set(READING_KEY, { ...storage.get(READING_KEY, {}), [sessionKey(d)]: spot });

function sessionReader(d, start = null) {
  const parts = d.parts || [d];
  // not sent to a moment: where they stopped last time, if they'd read past the start
  const kept = start ? null : readingSpot(d);
  if (kept && kept.at > 0) start = { part: parts.find((x) => x.session === kept.part), at: kept.at, kept: true };
  if (start && !start.part) start = null;              // a recording since moved to another session
  let part = (start && start.part) || parts[0], from = 0, until = 0, length = part.length_s;
  const list = el("ol", { class: "mentions reader-lines", tabindex: "0", "aria-label": "The transcript" });
  const status = el("span", { class: "muted small", role: "status" });
  const later = el("button", { class: "btn", type: "button", onclick: () => load(until, true) }, "Next 10 minutes");
  const clock = el("output", { class: "clock reader-clock", text: clockOf(0) });
  const slider = el("input", { type: "range", min: 0, max: Math.max(0, length - 60), step: 60, value: 0, "aria-label": "Where in the recording" });
  slider.addEventListener("input", () => { clock.textContent = clockOf(Number(slider.value)); });
  slider.addEventListener("change", () => load(Number(slider.value)));
  const pick = parts.length > 1 ? el("div", { class: "segmented reader-parts", role: "group", "aria-label": "Recording" },
    parts.map((x, i) => el("button", { type: "button", "aria-pressed": String(x === part), onclick: (e) => {
      for (const b of pick.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      part = x; length = x.length_s; slider.max = Math.max(0, length - 60);
      load(0);
    } }, `Part ${i + 1} · ${hoursOf(x.length_s)}`))) : null;

  // what players said a line should be, waiting for the DM: beside the line, with Approve and Decline for them
  let fixes = { fixes: [], can_approve: false };
  const lineItem = (line) => {
    const li = el("li", { class: "mention" },
      el("span", { class: "clock", text: line.clock }),
      el("div", {}, el("span", { class: "speaker", dir: "auto", text: line.speaker }), el("span", { class: "line", dir: "auto", text: line.text })));
    const said = li.lastElementChild;               // the speaker and the line: what's under it goes in here too
    const redraw = () => li.replaceWith(lineItem(line));
    for (const f of fixes.fixes.filter((x) => x.key === line.key && x.status === "waiting")) {
      const decide = async (approve, button) => {
        button.disabled = true;
        try { fixes = await api(`/api/fixes/${f.id}`, jsonBody("POST", { approve })); loadFixesWaiting.reset(); }
        catch (e) { button.disabled = false; button.after(el("span", { class: "error", text: ` ${e.message}` })); return; }
        if (approve) load(from); else redraw();       // approved: the transcript reads it now
      };
      said.append(el("p", { class: "line-fix", dir: "auto" },
        el("span", { class: "muted small", text: `${f.by} suggests: ` }), el("q", { text: f.text }),
        f.why ? el("span", { class: "muted small", text: ` (${f.why})` }) : null,
        fixes.can_approve ? el("button", { class: "inline-btn", type: "button", onclick: (e) => decide(true, e.currentTarget) }, "Approve") : null,
        fixes.can_approve ? el("button", { class: "inline-btn", type: "button", onclick: (e) => decide(false, e.currentTarget) }, "Decline")
          : el("span", { class: "muted small", text: " · waiting for the DM" })));
    }
    if (line.key) {
      const open = el("button", { class: "link-btn line-fix-btn", type: "button", title: "Say what was really said: the DM approves it" }, "Suggest a correction");
      open.addEventListener("click", () => {
        const text = el("textarea", { rows: 2, dir: "auto", "aria-label": "The line as it was said" });
        text.value = line.text;                           // the line as it reads, to change what's wrong
        const why = el("input", { type: "text", dir: "auto", placeholder: "Why, if you like (a name in the glossary, I was there…)", "aria-label": "Why" });
        const note = el("span", { class: "form-note", role: "status" });
        const form = el("form", { class: "line-fix-form", onsubmit: async (e) => {
          e.preventDefault();
          try { fixes = await api(`/api/sessions/${encodeURIComponent(part.session)}/fixes`, jsonBody("POST", { key: line.key, text: text.value, why: why.value })); redraw(); }
          catch (err) { note.textContent = err.message; note.classList.add("error"); }
        } }, text, why, el("div", { class: "form-actions" },
          el("button", { class: "btn btn-primary", type: "submit" }, "Send to the DM"),
          el("button", { class: "btn", type: "button", onclick: redraw }, "Cancel"), note));
        open.replaceWith(form);
        text.focus();
      });
      said.append(open);
    }
    return li;
  };

  async function load(at, more = false) {
    later.disabled = true;
    status.textContent = "Opening…";
    let r;
    try {
      [r, fixes] = await Promise.all([api(`/api/sessions/${encodeURIComponent(part.session)}/lines?at=${at}&span=${READ_SPAN}`),
        api(`/api/sessions/${encodeURIComponent(part.session)}/fixes`).catch(() => fixes)]);
    }
    catch (e) { status.textContent = e.message; later.disabled = false; return; }
    until = r.until;
    if (!more) from = at;
    keepReadingSpot(d, { part: part.session, at: more ? at : from });
    const lines = r.lines.map(lineItem);
    if (more) list.append(...lines);
    else {
      list.replaceChildren(...lines);
      list.scrollTop = 0;
      slider.value = at;
      clock.textContent = clockOf(at);
    }
    if (!list.childElementCount) list.append(el("li", { class: "muted small", text: "Nobody speaks in these ten minutes." }));
    status.textContent = `${clockOf(from)} to ${clockOf(until)}, of ${clockOf(r.length_s)}`;
    if (start && start.kept && !more && at === Math.floor(start.at)) {
      status.textContent = `Where you stopped: ${status.textContent}`;
      status.after(el("button", { class: "link-btn", type: "button", onclick: (e) => { e.currentTarget.remove(); start = null; load(0); } }, "From the start"));
    }
    later.hidden = until >= r.length_s;
    later.disabled = false;
  }
  const box = el("section", { class: "session-reader" },
    pick,
    el("div", { class: "reader-seek" }, el("span", { class: "meet-label", text: "Jump to" }), slider, clock),
    list,
    el("div", { class: "form-actions" }, later, status));
  load(start ? Math.floor(start.at) : 0);
  return box;
}

/* ---------------------------------------------------------- settling notes */
// A note added for a session the site has already is compared with its recap, its other notes and
// what was said at the table (settle.py). Each point is new, or the note and the site disagree;
// those with "Settle session notes" settle it. What's settled is the session's final word: the chats
// search it before the transcripts and trust it over them.
const loadSettled = once(async () => (state.settled = await api("/api/settled")));
const settleBoxes = new Map();          // each card's box, to fill again when something changes
let settlePoll = 0;

function settledFor(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  return state.settled && state.settled.sessions.find((s) => keys.has(s.session) || s.parts.some((p) => keys.has(p))) || null;
}

function settleBox(d) {
  const box = el("div", { class: "settle-box" });
  settleBoxes.set(box, d);
  fillSettle(box, d);
  return box;
}

function refillSettled(r, from) {
  if (r) state.settled = r;
  let kept = false;
  for (const [box, d] of settleBoxes) {
    // a "Write our own" being typed stays as it is (unless it's the one just sent); redrawn once it's left
    if (box.isConnected && box !== from && unsaved(box)) { kept = true; continue; }
    if (box.isConnected) fillSettle(box, d);
    else settleBoxes.delete(box);
  }
  const waiting = $("#settle-waiting");
  if (waiting) waiting.replaceWith(settleWaiting());
  // a comparison still going, or a box kept: look again in a moment
  clearTimeout(settlePoll);
  if (state.view.kind === "sessions" && state.settled && (kept || state.settled.sessions.some((s) => s.compares.some((c) => c.status === "running")))) {
    settlePoll = setTimeout(async () => { loadSettled.reset(); try { refillSettled(await loadSettled()); } catch (e) {} }, 3000);
  }
}

function settleWaiting() {
  const n = state.settled && state.settled.can_settle ? state.settled.waiting : 0;
  return el("p", { class: "settle-waiting", id: "settle-waiting", hidden: !n, role: "status" },
    n ? `${plural(n, "point")} from the session notes ${n === 1 ? "waits" : "wait"} to be settled, below.` : "");
}

function fillSettle(box, d) {
  const s = settledFor(d), can = state.settled && state.settled.can_settle;
  if (!s) { box.replaceChildren(); return; }
  const send = async (method, url, body) => {
    try { refillSettled(await api(url, body ? jsonBody(method, body) : { method }), box); }
    catch (e) { box.prepend(el("p", { class: "form-note error", role: "alert", text: e.message })); }
  };
  const facts = s.facts.length ? el("div", { class: "session-row settled-facts" },
    el("span", { class: "meet-label", text: "Settled" }),
    el("ul", {}, s.facts.map((f) => el("li", {},
      el("span", { dir: "auto", text: f.text }),
      el("span", { class: "muted small", text: ` ${f.note ? `from ${f.note}` : ""}${f.by ? `, by ${f.by}` : ""}` }),
      can ? confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it back" }), "Take it back",
        () => send("DELETE", `/api/settled/${encodeURIComponent(s.session)}/facts/${f.id}`)) : null)))) : null;
  box.replaceChildren(...[facts, ...s.compares.map((c) => compareBlock(d, s, c, can, send))].filter(Boolean));
}

const BACKS = { note: "backs the note", site: "backs the site", neither: "backs neither" };
const TABLE_SAYS = { note: "What was said at the table backs the note.", site: "What was said at the table backs what the site says.",
  neither: "What was said at the table backs neither.", unclear: "What was said at the table doesn't settle it." };

function compareBlock(d, s, c, can, send) {
  if (c.status === "running") {
    return el("p", { class: "settle-running muted small", role: "status" },
      `Comparing ${c.title} with the session${c.of ? `: the transcript, part ${c.done} of ${c.of}` : ""}…`);
  }
  if (c.status === "failed") {
    return el("div", { class: "settle-failed small" }, el("span", { text: `${c.title} couldn't be compared: ${c.error}` }),
      can ? el("button", { class: "link-btn", type: "button", onclick: () => compareNote(c.note) }, "Compare it again") : null);
  }
  const open = c.points.filter((p) => !p.answer);
  const fresh = c.points.filter((p) => p.kind === "new").length, apart = c.points.length - fresh;
  const head = c.points.length
    ? `${c.title} compared with the session: ${[fresh ? `${fresh} new` : "", apart ? `${apart} where they disagree` : ""].filter(Boolean).join(", ")}`
      + (open.length ? ` · ${open.length} to settle` : " · all settled")
    : `${c.title} compared with the session: nothing new, and nothing it disagrees with.`;
  const url = `/api/settled/${encodeURIComponent(s.session)}/${c.id}`;
  const details = el("details", { class: "settle-compare", open: Boolean(open.length && can) },
    el("summary", { text: head }),
    el("ol", { class: "settle-points" }, c.points.map((p) => el("li", { class: `settle-point ${p.kind}${p.answer ? " done" : ""}` },
      el("div", { class: "settle-topic" }, el("span", { class: `settle-kind ${p.kind}`, text: p.kind === "new" ? "New" : "They disagree" }),
        el("b", { dir: "auto", text: p.topic })),
      el("p", { class: "settle-says" }, el("span", { class: "meet-label", text: "The note" }), el("span", { dir: "auto", text: p.note })),
      p.kind === "conflict" ? el("p", { class: "settle-says" }, el("span", { class: "meet-label", text: "The site" }), el("span", { dir: "auto", text: p.site })) : null,
      p.heard.length ? el("div", { class: "settle-heard" },
        el("span", { class: "meet-label", text: "At the table" }),
        el("ul", {}, p.heard.map((h) => el("li", {},
          el("button", { class: "link-btn clock", type: "button", title: "Read the transcript from here",
            onclick: (e) => openReaderAt(d, h, e.currentTarget) }, h.at),
          el("span", { class: "speaker", dir: "auto", text: ` ${h.speaker}: ` }),
          el("span", { class: "line", dir: "auto", text: h.quote }),
          el("span", { class: `settle-backs ${h.backs}`, text: BACKS[h.backs] })))),
        p.table ? el("p", { class: "muted small", text: TABLE_SAYS[p.table] }) : null) : null,
      p.answer ? el("p", { class: "settle-answer small" },
        el("span", { text: p.answer.choice === "skip" ? `Left out, by ${p.answer.by}.` : `Settled by ${p.answer.by}: ` }),
        p.answer.choice === "skip" ? null : el("span", { dir: "auto", text: p.answer.text }),
        can ? el("button", { class: "link-btn", type: "button", onclick: () => send("DELETE", `${url}/${p.id}`) }, "Undo") : null)
        : can ? settleChoices(p, `${url}/${p.id}`, send) : null))),
    can ? el("p", { class: "muted small" }, `${c.model ? `By ${c.model}, ` : ""}${plural(c.calls, "AI call")}. `,
      el("button", { class: "link-btn", type: "button", onclick: () => compareNote(c.note) }, "Compare it again")) : null);
  return details;
}

// The ways to settle one point; "Write our own" opens a box with the note's words to start from.
function settleChoices(p, url, send) {
  const row = el("div", { class: "settle-choices" });
  const own = () => {
    const text = el("textarea", { rows: 2, maxlength: 600, dir: "auto", "aria-label": "What really happened" }, p.note);
    text.value = p.note;
    const save = el("button", { class: "btn btn-primary", type: "button", text: "Settle it" });
    save.addEventListener("click", () => { save.disabled = true; send("POST", url, { choice: "own", text: text.value }); });
    row.replaceChildren(el("label", { class: "settle-own" }, el("span", { class: "small", text: "What really happened" }), text),
      el("div", { class: "settle-buttons" }, save, el("button", { class: "link-btn", type: "button", onclick: () => row.replaceWith(settleChoices(p, url, send)) }, "Cancel")));
    text.focus();
  };
  const pick = (label, choice, primary = false) => el("button", { class: primary ? "btn btn-primary" : "btn", type: "button",
    onclick: (e) => { e.currentTarget.disabled = true; send("POST", url, { choice }); } }, label);
  row.append(el("div", { class: "settle-buttons" }, ...(p.kind === "conflict"
    ? [pick("The note is right", "note", p.table === "note"), pick("The site is right", "site", p.table === "site")]
    : [pick("Add it", "note", true), pick("Leave it out", "skip")]),
    el("button", { class: "btn", type: "button", onclick: own }, "Write our own")));
  return row;
}

async function compareNote(path) {
  const note = $(".sessions-page #library-note");
  try {
    const r = await api("/api/settled/compare", jsonBody("POST", { note: path }));
    if (note) note.textContent = r.started ? `Comparing it with the session: ${plural(r.calls, "AI call")}. It shows here when it's done.` : r.why;
    loadSettled.reset();
    refillSettled(await loadSettled());
  } catch (e) { if (note) { note.textContent = e.message; note.classList.add("error"); } }
}

// The transcript, opened at the line a point was heard in.
function openReaderAt(d, h, from) {
  const card = from.closest(".session-card");
  const parts = d.parts || [d];
  card.querySelector(".session-reader")?.remove();
  const reader = card.appendChild(sessionReader(d, { part: parts.find((x) => x.session === h.part) || parts[0], at: Math.max(0, (h.s || 0) - 30) }));
  reader.scrollIntoView({ block: "nearest" });
}

// Notes about a session: the start of them, and the rest on a click. Whoever numbers the sessions
// can change their words; with `top` (the highest number so far), give the file another number or day.
// `key`: the session's card, to come back to after a change.
function sessionNotes(n, top = null, key = "") {
  const SHORT = 360;
  const long = n.text.length > SHORT;
  const text = el("div", { class: "session-recap-text", dir: "auto", text: long ? `${n.text.slice(0, SHORT).replace(/\s+\S*$/, "")}…` : n.text });
  const more = long ? el("button", { class: "link-btn", type: "button", onclick: () => { text.textContent = n.text; more.remove(); } }, "Read all the notes") : null;
  const compare = state.settled && state.settled.can_settle && n.path.includes("/sessions/")
    ? el("button", { class: "link-btn", type: "button", title: "Compare these notes with the session's recap, other notes and transcript",
      onclick: () => compareNote(n.path) }, "Compare with the session") : null;
  const section = el("section", { class: "session-recap" },
    el("span", { class: "meet-label", dir: "auto", text: top === null ? "Notes" : `Notes · ${n.title}` }), text, more);
  const renumber = top !== null && n.path.includes("/sessions/")
    ? el("button", { class: "link-btn", type: "button", title: "Give this file another session's number, or the day it was played",
      onclick: () => { const form = notesForm(n, top, () => form.replaceWith(sessionNotes(n, top))); section.replaceWith(form); } }, "Change its number") : null;
  const edit = state.canNumber && n.path.includes("/sessions/")
    ? el("button", { class: "link-btn", type: "button", onclick: () => {
      const form = notesEditor(n, key, () => form.replaceWith(sessionNotes(n, top, key))); section.replaceWith(form); } }, "Edit the text") : null;
  if (compare || edit || renumber) section.append(el("div", { class: "recap-links" }, edit, compare, renumber));
  return section;
}

// The words of a session's notes, changed here. A text file is saved over; the site can't write into a
// PDF or Word file, so its words become a text file by its name, and the original is kept in
// data\documents\.deleted.
function notesEditor(n, key, cancel) {
  const fileName = (path) => path.split("/").pop();
  const text = el("textarea", { class: "notes-edit", rows: 14, dir: "auto", maxlength: 200000, "aria-label": `The notes in ${n.title}` });
  const hint = el("p", { class: "muted small", hidden: true });
  const note = el("span", { class: "form-note", role: "status", text: "Opening the notes…" });
  const save = el("button", { class: "btn btn-primary", type: "submit", disabled: true }, "Save");
  const form = el("form", { class: "rule-form session-form", onsubmit: async (e) => {
    e.preventDefault();
    save.disabled = true;
    note.classList.remove("error");
    note.textContent = "Saving…";
    try {
      const r = await api("/api/session-notes", jsonBody("PUT", { path: n.path, text: text.value }));
      litSession = key || null;
      setNote(r.replaced ? `Saved as ${fileName(r.saved)}; the old ${fileName(r.replaced)} is kept in data\\documents\\.deleted.`
        : `Saved the changes to ${fileName(r.saved)}.`);
      filesChanged();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); save.disabled = false; }
  } },
  el("h3", { dir: "auto", text: `The notes in ${n.title}` }), text, hint,
  el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: cancel }, "Cancel"), note));
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } });
  api(`/api/session-notes?path=${encodeURIComponent(n.path)}`).then((r) => {
    if (!form.isConnected) return;
    text.value = r.text;
    if (!r.as_is) {
      hint.textContent = `This is a ${fileName(n.path).split(".").pop().toUpperCase()} file, which the site can't write into: saving keeps its words as ${fileName(r.becomes)}, and the original goes to data\\documents\\.deleted.`;
      hint.hidden = false;
    }
    note.textContent = "";
    save.disabled = false;
    text.focus();
  }, (err) => { note.textContent = err.message; note.classList.add("error"); });
  return form;
}

// What was found in a session taken off, the session staying; the server keeps it in data\.deleted\sessions.
async function deleteSession(d) {
  try {
    const r = await api("/api/sessions/delete", jsonBody("POST", sessionFiles(d)));
    const g = r.pages_gone, pages = [plural(g.npcs, "NPC"), plural(g.places, "place"), plural(g.items, "item")].join(", ");
    setNote(`Deleted what was found in ${r.deleted} (its recordings and notes stay): its moments on the pages, and ${pages} only it had. `
      + `It's kept in ${r.kept.replace(/\//g, "\\")}, to bring back by hand; reading the session again finds it all anew.`);

    loadRecaps.reset(); loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset();
    filesChanged();
  } catch (e) { setNote(`Not deleted: ${e.message}`, true); }
}

// A session reset: what was found in it taken off (as a delete), then read again in the background,
// one reading after another; the bar at the top says which, and the page redraws when it's done.
const loadReset = once(async () => (state.reset = await api("/api/sessions/reset")));

// Reset asks first, and says what it costs: the first press finds out how many AI calls reading it again takes.
function resetButton(d) {
  const ask = "Delete what was found and read it again?";
  const button = confirmButton(el("button", { class: "btn", type: "button", text: "Reset",
    title: "Delete what was found in it, then have the AI read it again from the start: its NPCs, places, items, links, days, rulings and recap (what was there is kept in data\\.deleted\\sessions)" }),
    ask, () => resetSession(d));
  let said = null;
  button.addEventListener("click", async () => {
    if (button.textContent !== ask) return;          // the second press: it's going
    if (!said) {
      try { said = `${ask} About ${plural((await api("/api/sessions/reset/cost", jsonBody("POST", sessionFiles(d)))).calls, "AI call")}.`; }
      catch (e) { return; }
    }
    if (button.textContent === ask) button.textContent = said;
  });
  return button;
}

// The files a session is: its recordings, and its notes.
function sessionFiles(d) {
  return { recordings: (d.parts || [d]).filter((x) => x.kind === "recording").map((x) => x.session),
           notes: d.notes.filter((n) => n.path.includes("/sessions/")).map((n) => n.path) };
}

async function resetSession(d) {
  try {
    const r = await api("/api/sessions/reset", jsonBody("POST", sessionFiles(d)));
    setNote(`Resetting ${r.deleted}: what was found in it is taken off (kept in ${r.kept.replace(/\//g, "\\")}), and the AI reads it again now.`);
    state.reset = r.reset;
    loadRecaps.reset(); loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset();
    filesChanged();
  } catch (e) { setNote(`Not reset: ${e.message}`, true); }
}

let resetPoll = null;     // one look at a time, however often the page is drawn

// Corrections players suggested for its lines, waiting: for whoever approves them, opened in the transcript.
const loadFixesWaiting = once(async () => (state.fixesWaiting = await api("/api/fixes")));

function fixesRow(d) {
  const W = state.fixesWaiting;
  const n = W ? (d.parts || [d]).reduce((sum, x) => sum + (W.waiting[x.session] || 0), 0) : 0;
  if (!n) return null;
  return el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Corrections" }),
    el("p", { class: "session-npcs", text: `${plural(n, "line")} players say ${n === 1 ? "is" : "are"} wrong, waiting for you: open the transcript to approve or decline.` }));
}

// Read from older lines: its transcript corrected (or its notes changed) since these were read from it,
// and the way to read just those again (nothing else is taken off).
const loadStale = once(async () => (state.stale = await api("/api/sessions/stale")));

function staleRow(d) {
  const S = state.stale;
  if (!S) return null;
  const keys = (d.parts || [d]).map(sessionKey);
  if (d.kind !== "recording" && d.number == null && d.date) keys.push(`notes-${d.date}`);
  const what = [...new Set(keys.flatMap((k) => S.stale[k] || []))];
  if (!what.length) return null;
  const go = S.can_read && what.some((w) => !w.includes("by hand")) ? el("button", { class: "inline-btn", type: "button" }, "Read those again") : null;
  if (go) go.addEventListener("click", async () => {
    go.disabled = true;
    try {
      const r = await api("/api/sessions/reread", jsonBody("POST", sessionFiles(d)));
      state.reset = r.reset;
      setNote(`Reading ${r.reset.title} again: ${r.reread.join(", ")}.`);
      filesChanged();
    } catch (e) { go.disabled = false; setNote(`Not read again: ${e.message}`, true); }
  });
  return el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Read from older lines" }),
    el("p", { class: "session-npcs", text: `Its lines have changed since these were read from them: ${what.join(", ")}.` }), go);
}

function resetBar() {
  const R = state.reset;
  if (!R || !R.running) return null;
  clearTimeout(resetPoll);
  resetPoll = setTimeout(() => state.view.kind === "sessions" && refreshReset(), 4000);
  return el("div", { class: "days-bar", id: "reset-bar", role: "status" },
    el("span", { text: `Reading ${R.title} again${R.step ? `: ${R.step}…` : "…"}` }),
    R.done.length ? el("span", { class: "muted small", text: `Done: ${R.done.join(", ")}.` }) : null);
}

async function refreshReset() {
  loadReset.reset();
  try { await loadReset(); }
  catch {           // the server didn't answer this time (a restart, a dropped connection): look again in a while
    clearTimeout(resetPoll);
    resetPoll = setTimeout(() => state.view.kind === "sessions" && refreshReset(), 8000);
    return;
  }
  if (state.view.kind !== "sessions") return;
  const R = state.reset;
  if (!R.running) {
    setNote(R.error ? `${R.title} wasn't read again all the way: ${R.error}` : `${R.title} is read again: ${R.done.join(", ")}.`, !!R.error);
    loadRecaps.reset(); loadRules.reset(); loadRuleSessions.reset(); loadNpcs.reset();
    filesChanged();
    return;
  }
  const bar = $("#reset-bar"), now = resetBar();
  if (bar && now) bar.replaceWith(now);
}

// A session's notes file given another number or day: it's renamed for it ("Session 5 - 2026-06-20.pdf"),
// which is all that says which session it is. A file there by that name already, with other contents,
// is replaced (put aside in data\documents\.deleted) or both are kept, as whoever numbers them says.
function notesForm(n, top, cancel) {
  const stem = n.path.split("/").pop().replace(/\.[^.]+$/, "");
  const number = el("input", { type: "number", min: 1, max: 9999, step: 1, inputmode: "numeric", required: true,
    value: (stem.match(SESSION_IN_NAME) || [])[1] || "", placeholder: String(top ? top + 1 : 19) });
  const date = el("input", { type: "date", value: (stem.match(DATE_IN_NAME) || [])[1] || "" });
  const note = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const fileName = (path) => path.split("/").pop();
  const choices = el("div", { class: "form-actions", hidden: true },
    el("button", { class: "btn btn-primary", type: "button", onclick: () => send("replace") }, "Replace it"),
    el("button", { class: "btn", type: "button", onclick: () => send("keep") }, "Keep both"),
    el("button", { class: "link-btn", type: "button", onclick: () => { choices.hidden = true; note.textContent = ""; } }, "Choose another number"));
  const send = async (sameName) => {
    save.disabled = true;
    choices.hidden = true;
    note.classList.remove("error");
    note.textContent = "Saving…";
    try {
      const n2 = Number(number.value);
      const r = await api("/api/documents/kind", jsonBody("POST", { path: n.path, kind: "session", session: n2,
        ...(date.value ? { date: date.value } : {}), same_name: sameName }));
      if (r.same) {
        note.textContent = `There's ${fileName(r.same)} already, with other notes. Replace it with this one (the old one is kept in data\\documents\\.deleted), or keep both?`;
        choices.hidden = false;
        save.disabled = false;
        return;
      }
      if (r.moved === n.path) { cancel(); return; }
      const rec = recordings().find((x) => x.number === n2);
      litSession = rec ? rec.session : `notes-${n2}`;
      setNote([r.duplicate ? `${fileName(r.moved)} has the same notes already: this copy is kept in data\\documents\\.deleted.`
        : `Renamed to ${fileName(r.moved)}: it's Session ${n2} now.`,
        r.replaced ? `The old ${fileName(r.replaced)} is kept in data\\documents\\.deleted.` : "",
        ...(r.compared || []).map((c) => (c.started ? "Comparing it with its session: it shows under it when it's done." : c.why))].filter(Boolean).join(" "));
      filesChanged();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); save.disabled = false; }
  };
  const form = el("form", { class: "rule-form session-form", onsubmit: (e) => { e.preventDefault(); send("ask"); } },
    el("h3", { dir: "auto", text: n.title }),
    el("div", { class: "form-row" },
      el("label", { class: "field field-num" }, el("span", { text: "Session" }), number),
      el("label", { class: "field" }, el("span", { text: "Played on" }), date)),
    el("p", { class: "muted small", text: "The file is renamed for its session, which is how the site knows which one it's about. "
      + "A file for a session with a recording shows under it; one for a session with none is a session of its own." }),
    el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: cancel }, "Cancel"), note),
    choices);
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } });
  requestAnimationFrame(() => number.focus());
  return form;
}

// Its number, the day and time it was played, and a name. Only what changed is sent. A session
// recorded in parts gets them on every part, but for the time, which is when the first began.
function sessionForm(d, top, cancel) {
  const when = sessionWhen(d), parts = d.parts || [d];
  const number = el("input", { type: "number", min: 1, max: 9999, step: 1, inputmode: "numeric", value: d.number ?? "", placeholder: String(top ? top + 1 : 19) });
  const date = el("input", { type: "date", value: when.date });
  const time = el("input", { type: "time", value: when.time });
  const name = el("input", { type: "text", maxlength: 120, dir: "auto", value: d.name || "", placeholder: "The siege of Dawn" });
  const note = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const started = d.start && d.start.includes("T") ? new Date(d.start) : null;
  const form = el("form", { class: "rule-form session-form", onsubmit: async (e) => {
    e.preventDefault();
    const body = {};
    if (number.value !== String(d.number ?? "")) body.number = number.value.trim() ? Number(number.value) : null;
    if (date.value !== when.date || time.value !== when.time) { body.date = date.value; body.time = time.value; }  // the two go together
    if (name.value.trim() !== (d.name || "")) body.name = name.value;
    if (!Object.keys(body).length) { cancel(); return; }
    save.disabled = true;
    note.textContent = "Saving…";
    try {
      let r;
      for (const [i, x] of parts.entries()) {
        const mine = i ? Object.fromEntries(Object.entries(body).filter(([k]) => k !== "time")) : body;
        const got = Object.keys(mine).length ? await api(`/api/sessions/${encodeURIComponent(x.session)}`, jsonBody("PUT", mine)) : null;
        r = r || got;
      }
      litSession = sessionKey(d);
      setNote(r.indexed === false ? r.note : `Saved: ${r.number ? `Session ${r.number}` : "the session"}${r.name ? `, “${r.name}”` : ""}. The chats call it ${r.title}.`);
      loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset(); loadNpcs.reset();
      loadFocusOptions().then(renameFocus, () => {});
      filesChanged();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); save.disabled = false; }
  } },
  el("h3", { text: d.number ? `Session ${d.number}` : "A session" }),
  el("div", { class: "form-row" },
    el("label", { class: "field field-num" }, el("span", { text: "Number" }), number),
    el("label", { class: "field" }, el("span", { text: "Played on" }), date),
    el("label", { class: "field" }, el("span", { text: "Started at" }), time)),
  el("label", { class: "field" }, el("span", { text: "Name (optional)" }), name),
  el("p", { class: "muted small", text: [parts.length > 1 ? `Recorded in ${parts.length} parts, from ${parts.map((x) => x.session).join(" and ")}` : `Recording ${d.session}`,
    started && !Number.isNaN(started.getTime())
      ? `Craig started it at ${started.toTimeString().slice(0, 5)} on ${longDate(isoDay(started))}, on this computer's clock` : "",
    "Recordings with the same number are one session, shown as its parts"].filter(Boolean).join(". ") + "." }),
  el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: cancel }, "Cancel"), note));
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } });
  requestAnimationFrame(() => (d.number ? name : number).focus());
  return form;
}

/* -------------------------------------------------------------------- days */

// The days the story covers (rag/days.py): how many each session is played on, and the story's
// day it reaches, counted from the first session.
const loadDays = once(async () => (state.days = await api("/api/days")));

function daysOf(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  if (d.kind !== "recording" && d.number == null && d.date) keys.add(`notes-${d.date}`);   // notes with a day, no number
  return state.days ? state.days.sessions.filter((s) => keys.has(s.id)) : [];
}

const dayRange = (first, last) => (first === last ? `day ${first}` : `days ${first}–${last}`);

// Above the list: the day the story is on, and counting the sessions not counted yet.
function daysBar() {
  const D = state.days;
  if (!D || !D.sessions.length) return null;
  const x = D.status || {}, gaps = D.gaps || [];         // (a site not restarted since the gaps came sends none)
  const parts = [el("span", { text: D.sessions.some((s) => s.counted)
    ? `The story is on ${gaps.some((g) => g.days == null) ? "at least " : D.about ? "about " : ""}day ${D.day}.` : "The days the story covers haven't been counted yet." })];
  if (x.running) {
    parts.push(el("span", { class: "muted small", text: `Counting the days… ${x.calls_done || 0} of ${plural(x.calls || 0, "AI call")}${x.session ? `, in ${x.session}` : ""}` }));
    setTimeout(() => state.view.kind === "sessions" && refreshDays(), 4000);
  } else {
    if (x.error) parts.push(el("span", { class: "small error", text: x.error }));
    if (D.can_count && D.left) {
      const go = el("button", { class: "btn", type: "button" }, `Count the days in ${plural(D.left, "session")}`);
      go.addEventListener("click", async () => {
        go.disabled = true;
        try {
          const r = await api("/api/days/find", jsonBody("POST", {}));
          setNote(r.started ? `Counting the days: ${plural(r.calls, "AI call")} for ${plural(r.sessions, "session")}.` : "Nothing left to count.");
          refreshDays();
        } catch (e) { go.disabled = false; setNote(`Not counted: ${e.message}`, true); }
      });
      parts.push(go);
    }
  }
  if (gaps.length && D.can_count) parts.push(dayGaps(D));
  return el("div", { class: "days-bar", id: "days-bar" }, ...parts);
}

// The sessions with no recording and no notes: only the table knows how many days passed in them.
let gapsOpen = false;
function dayGaps(D) {
  const left = D.gaps.filter((g) => g.days == null).length;
  return el("details", { class: "day-gaps", open: gapsOpen, ontoggle: (e) => { if (e.target.isConnected) gapsOpen = e.target.open; } },
    el("summary", { text: left ? `Days are missing: ${plural(left, "gap")} with no recording or notes` : "Days in the sessions with no recording or notes" }),
    el("p", { class: "muted small", text: "How many days of the story passed in them? 0 if it was still the same day." }),
    el("ul", {}, D.gaps.map((g) => {
      const num = el("input", { type: "number", min: 0, max: 365, step: 1, inputmode: "numeric", class: "days-input", value: g.days ?? "",
        "aria-label": `Days that passed in ${g.title}` });
      const save = async (days) => {
        try {
          state.days = await api(`/api/days/${g.id}`, jsonBody("PUT", { days }));
          gapsOpen = true; renderSessions();
        } catch (e) { setNote(`Not saved: ${e.message}`, true); }
      };
      return el("li", {}, el("form", { class: "days-set", onsubmit: (e) => { e.preventDefault(); if (num.value !== "") save(Number(num.value)); } },
        el("span", { class: "day-gap-name", text: g.title }), num, el("span", { class: "muted small", text: "days passed" }),
        el("button", { class: "inline-btn", type: "submit" }, "Save"),
        g.days != null ? el("button", { class: "inline-btn", type: "button", onclick: () => save(null) }, "Not known") : null));
    })));
}

async function refreshDays() {
  const was = state.days && state.days.status && state.days.status.running;
  loadDays.reset();
  try { await loadDays(); } catch { return; }
  if (state.view.kind !== "sessions") return;
  if (was && !state.days.status.running) { renderSessions(); return; }     // done: every card has its days
  const bar = $("#days-bar"), now = daysBar();
  if (bar && now) bar.replaceWith(now);
}

// A card's days: how many, which of the story's, and each moment the day changes.
function sessionDays(d) {
  const mine = daysOf(d);
  if (!mine.length) return null;
  const counted = mine.every((s) => s.counted), can = state.days.can_count;
  if (!counted && !can) return null;
  const first = mine[0].first, last = mine[mine.length - 1].last, about = mine[0].about ? "about " : "";
  const moments = mine.flatMap((s) => s.moments);
  const row = el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Days" }));
  const text = counted ? `${plural(last - first + 1, "day")}: ${about}${dayRange(first, last)} of the story` : "Not counted yet";
  row.append(el("p", { class: "session-npcs", text: text + (mine.some((s) => s.set) ? ` (set by hand${mine[0].set_by ? `, ${mine[0].set_by}` : ""})` : "") }));
  // its days counted again by the AI, this session alone, every part of it (a count set by hand stays)
  const again = state.days.can_count ? el("button", { class: "inline-btn", type: "button",
    title: "Have the AI count this session's days again from the start" }, counted ? "Count again" : "Count it") : null;
  if (again) again.addEventListener("click", async () => {
    again.disabled = true;
    try {
      const r = await api("/api/days/find", jsonBody("POST", { sessions: mine.map((s) => s.id), redo: true }));
      setNote(r.started ? `Counting the days in ${d.number ? `Session ${d.number}` : mine[0].title} again.` : "Nothing in it to count.");
      refreshDays();
    } catch (e) { again.disabled = false; setNote(`Not counted: ${e.message}`, true); }
  });
  if (can) {
    const num = el("input", { type: "number", min: 1, max: 365, step: 1, inputmode: "numeric", class: "days-input",
      value: counted ? last - first + 1 : "", "aria-label": "Days this session is played on" });
    // a session of several recordings: its days all on the first part, the others going on that same day
    const save = async (days) => {
      try {
        for (const [i, s] of mine.entries()) {
          state.days = await api(`/api/days/${encodeURIComponent(s.id)}`, jsonBody("PUT", { days: days === null ? null : i ? 1 : days }));
        }
        litSession = sessionKey(d); renderSessions();
      } catch (e) { setNote(`Not saved: ${e.message}`, true); }
    };
    row.append(el("form", { class: "days-set", onsubmit: (e) => { e.preventDefault(); if (num.value) save(Number(num.value)); } },
      num, el("button", { class: "inline-btn", type: "submit" }, "Set by hand"),
      mine.some((s) => s.set) ? el("button", { class: "inline-btn", type: "button", onclick: () => save(null) }, "As the AI counted") : null,
      again));
  }
  if (moments.length) {
    const counts = moments.filter((m) => !m.not).length;
    // a moment that isn't a day-end, taken off (and kept off when it's counted again); or one after all
    const mark = async (m, wrong) => {
      try {
        state.days = await api(`/api/days/${encodeURIComponent(m.session)}/not`,
          jsonBody("PUT", { at: m.at, quote: m.quote || "", what: m.what || "", wrong }));
        openDays = sessionKey(d); litSession = sessionKey(d); renderSessions();
      } catch (e) { setNote(`Not saved: ${e.message}`, true); }
    };
    const unchecked = { notes: "read from the notes only", no_dm: "not checked: nobody here is named the DM" };
    row.append(el("details", { class: "day-moments", open: openDays === sessionKey(d) },
      el("summary", { text: plural(counts, "new day") + (counts < moments.length ? ` (${moments.length - counts} taken off)` : "") }),
      el("ul", {}, moments.map((m) => el("li", { dir: "auto", class: m.not ? "day-not" : "" },
        el("span", { class: "muted small", text: m.clock || "notes" }), " ",
        el("span", { class: "day-what", text: m.what }),
        m.days > 1 ? el("strong", { text: ` (${m.days} days)` }) : null,
        m.unchecked && unchecked[m.unchecked] ? el("span", { class: "scope-tag", title: "Its words couldn't be held to the DM's: worth a look", text: unchecked[m.unchecked] }) : null,
        m.not ? el("span", { class: "muted small", text: " not a day-end" }) : null,
        can ? el("button", { class: "inline-btn", type: "button", onclick: () => mark(m, !m.not) }, m.not ? "It is one" : "Not a day-end") : null)))));
  }
  return row;
}
