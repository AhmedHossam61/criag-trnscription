"use strict";

/* Recaps and levels. */

/* ----------------------------------------------------------------- recaps */
// "Previously on...": the AI's recap of each session, read in the DM's voice. Home shows the
// last one; #recaps shows them all, oldest first, as the story so far. The voice is made the
// first time someone presses play, and kept; an edit has it read again.

const loadRecaps = once(async () => (state.recaps = await api("/api/recaps")));

function recapRoom() {
  const R = state.recaps;
  if (!R || (!R.recaps.length && !(R.can_edit && R.missing))) return null;
  const last = R.recaps[R.recaps.length - 1];
  return room(last ? `Previously, on ${partyName()}…` : "Previously on…",
    R.recaps.length > 1 ? el("a", { class: "room-link", href: "#recaps" }, "The story so far") : null,
    last ? recapCard(last, { home: true }) : recapWriter(R), "wide recap-room");
}

// One recap: what happened, where they stopped, what's still open; play, and for the DM, Edit.
function recapCard(r, { home = false } = {}) {
  const R = state.recaps;
  const card = el("article", { class: "recap", id: `recap-${r.session}` });
  const draw = () => card.replaceChildren(...[      // replaceChildren() would write a null out as "null"
    home ? null : el("h3", {}, el("a", { href: `#sessions/${encodeURIComponent(r.session)}`, text: r.title })),
    home ? el("div", { class: "recap-of muted small", text: r.title }) : null,
    el("p", { class: "recap-happened", text: r.happened }),
    r.stopped ? el("p", { class: "recap-stopped" }, el("b", { text: "Where we stopped: " }), r.stopped) : null,
    r.open && r.open.length ? el("div", { class: "recap-open" }, el("b", { text: "Still open" }),
      el("ul", {}, r.open.map((o) => el("li", { text: o })))) : null,
    // its recordings changed since (one moved to another session): kept as the DM corrected it, until they say
    r.recordings_changed && R && R.can_edit ? el("p", { class: "form-note" },
      "This session's recordings have changed since this recap was written. ",
      el("button", { class: "link-btn", type: "button", onclick: async (e) => {
        e.target.disabled = true;
        try { await api(`/api/recaps/write?session=${encodeURIComponent(r.session)}`, { method: "POST" }); renderRecapsIfOpen(); }
        catch (err) { e.target.disabled = false; e.target.after(el("span", { class: "error", text: ` ${err.message}` })); }
      } }, "Write it again")) : null,
    el("div", { class: "form-actions recap-actions" },
      sound.get().recaps ? recapPlay(r) : null,
      R && R.can_edit ? el("button", { class: "link-btn", type: "button", onclick: () => card.replaceChildren(recapEditor(r, draw)) }, "Edit") : null,
      summaryButton(r.session, "link-btn"),
      r.edited_by ? el("span", { class: "muted small", text: `Corrected by ${r.edited_by}` }) : null)].filter(Boolean));
  draw();
  return card;
}

// Play: the DM's voice reads it, made the first time anyone presses play (a minute or so), then kept.
function recapPlay(r) {
  const button = el("button", { class: "voice-btn", type: "button", "aria-pressed": "false" },
    el("span", { class: "voice-icon", html: SPEAKER }), el("span", { class: "voice-label", text: "Play" }));
  const said = el("span", { class: "muted small", role: "status" });
  const label = (t) => { button.querySelector(".voice-label").textContent = t; };
  let audio = null;
  const play = () => {
    if (soundLevel() === 0) { said.textContent = "Sound is off: turn it up under Sound, in the menu at the top right."; return; }
    audio = audio || sound.track(new Audio(r.audio));
    audio.volume = soundLevel();
    audio.onended = () => { label("Play"); button.setAttribute("aria-pressed", "false"); };
    audio.play().then(() => { label("Stop"); button.setAttribute("aria-pressed", "true"); said.textContent = ""; },
      () => { said.textContent = "Press Play again to hear it."; });
  };
  const wait = async () => {
    for (let n = 0; n < 120; n++) {
      await new Promise((ok) => setTimeout(ok, 3000));
      if (!button.isConnected) return;
      let now;
      try { now = await api(`/api/recaps/${encodeURIComponent(r.session)}`); } catch (e) { continue; }
      if (now.audio) { r.audio = now.audio; button.disabled = false; label("Play"); return play(); }
      if (!now.voicing) { button.disabled = false; label("Play"); said.textContent = now.voice_error || "The voice couldn't read it."; return; }
    }
  };
  button.addEventListener("click", async () => {
    if (audio && !audio.paused) { audio.pause(); audio.currentTime = 0; label("Play"); button.setAttribute("aria-pressed", "false"); return; }
    if (r.audio) return play();
    button.disabled = true;
    label("The DM is reading it…");
    said.textContent = "The first time takes a minute or so; after that it's kept.";
    try {
      const now = await api(`/api/recaps/${encodeURIComponent(r.session)}/voice`, { method: "POST" });
      if (now.audio) { r.audio = now.audio; button.disabled = false; return play(); }
      wait();
    } catch (e) { button.disabled = false; label("Play"); said.textContent = e.message; }
  });
  return el("span", { class: "recap-play" }, button, said);
}

function recapEditor(r, back) {
  const happened = el("textarea", { rows: 5, maxlength: 1500, "aria-label": "What happened" });
  happened.value = r.happened;
  const stopped = el("textarea", { rows: 2, maxlength: 500, "aria-label": "Where they stopped" });
  stopped.value = r.stopped || "";
  const open = el("textarea", { rows: 4, "aria-label": "Still open, one a line" });
  open.value = (r.open || []).join("\n");
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      const now = await api(`/api/recaps/${encodeURIComponent(r.session)}`, jsonBody("PUT",
        { happened: happened.value, stopped: stopped.value, open: open.value.split("\n").map((x) => x.trim()).filter(Boolean) }));
      Object.assign(r, now);
      back();
    } catch (e) { said.textContent = e.message; save.disabled = false; }
  });
  return el("div", { class: "recap-editor" },
    el("label", { class: "field" }, el("span", { text: "What happened" }), happened),
    el("label", { class: "field" }, el("span", { text: "Where they stopped" }), stopped),
    el("label", { class: "field" }, el("span", { text: "Still open (one a line)" }), open),
    el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said),
    el("p", { class: "muted small", text: "Saved, it goes up at once, and the DM's voice reads it again the next time someone presses play." }));
}

// The DM's button for the recaps not written yet (scribe update writes them too).
function recapWriter(R) {
  const said = el("p", { class: "form-note", role: "status" });
  const job = R.writing;
  if (job.running) {
    said.textContent = `Writing the recaps: ${job.done} of ${job.total}…`;
    if (!state.recapPoll) {
      state.recapPoll = setTimeout(async () => {
        state.recapPoll = null;
        try { state.recaps = await api("/api/recaps"); } catch (e) { return; }
        if (state.view.kind === "home") fillHome(); else if (state.view.kind === "recaps") renderRecaps(state.view.id);
      }, 4000);
    }
  } else if (job.errors && job.errors.length) said.textContent = `Not written: ${job.errors.join("; ")}`;
  const go = !job.running && R.missing ? el("button", { class: "btn", type: "button", onclick: async () => {
    try { state.recaps = await api("/api/recaps/write", { method: "POST" }); fillHome(); renderRecapsIfOpen(); }
    catch (e) { said.textContent = e.message; }
  } }, `Write ${R.missing === 1 ? "the recap" : `${R.missing} recaps`} not written yet`) : null;
  return el("div", { class: "recap-writer" },
    R.missing ? el("p", { class: "muted small", text: `${plural(R.missing, "session")} without a recap. scribe update writes them too.` }) : null,
    go, said);
}

function renderRecapsIfOpen() { if (state.view.kind === "recaps") renderRecaps(state.view.id); }

async function renderRecaps(id) {
  pageTitle("The story so far");
  const box = $("#profile");
  let R;
  try { loadRecaps.reset(); [R] = await Promise.all([loadRecaps(), loadSessions().catch(() => null), loadDetailed().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "recaps") return;
  box.replaceChildren(el("div", { class: "profile-inner recaps-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Chronicle" }),
      el("h2", { text: "The story so far" }),
      el("p", { class: "muted", text: "Each session's Previously on…, oldest first, written by the AI from the transcript, or from the players' notes when nobody recorded it." })),
    summaryPanel(chronicle()),
    R.recaps.length ? el("ol", { class: "recap-list" }, R.recaps.map((r) => el("li", {}, recapCard(r))))
      : el("p", { class: "muted note", text: "No recaps yet." }),
    R.can_edit ? recapWriter(R) : null));
  const at = id && document.getElementById(`recap-${id}`);
  if (at) { at.scrollIntoView({ block: "start" }); lightUp(at); }
}

// On a session's card: its recap, a click away.
function sessionRecap(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  const r = state.recaps && state.recaps.recaps.find((x) => [x.session, ...(x.parts || [])].some((p) => keys.has(p)));
  return r ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Recap" }),
    el("p", { class: "session-npcs" }, `${r.happened.split(/(?<=[.!?])\s/)[0]} `, el("a", { href: `#recaps/${encodeURIComponent(r.session)}`, text: "Read it all" }))) : null;
}

/* ----------------------------------------------------------------- levels */
// Classes and levels: read once from the sheets, then milestones. Home has the party's level and,
// for the DM, "Level up the party"; each character's page has their line and its history; a
// session's card says who levelled up in it.

const loadLevels = once(async () => (state.levels = await api("/api/levels")));

function takeLevels(r) {
  state.levels = r;
  for (const c of (state.party ? state.party.characters : [])) c.levels = r.characters[c.id] || null;
  renderPartyList();
}

const levelOf = (c) => (state.levels && state.levels.characters[c.id]) || c.levels || null;
const sessionLabel = (key) => {
  const d = state.sessions && chronicle().find((x) => (x.parts || [x]).some((p) => sessionKey(p) === key));
  return d ? sessionHeading(d) : key;
};

// Home: the party's level, and the DM's box to raise it.
function levelsRoom() {
  const L = state.levels;
  if (!L) return null;
  const level = L.party_level;
  const missing = L.with_sheet.filter((id) => !L.characters[id]);
  if (!level && !L.can_level) return null;
  const last = L.history[0];
  const body = el("div", { class: "levels-room" },
    level ? el("p", { class: "party-level" }, el("span", { class: "big", text: level }), el("span", { text: "Party level" })) : null,
    level ? el("ul", { class: "level-list" }, mains().map((c) => {
      const x = L.characters[c.id];
      return el("li", {}, el("a", { href: `#${c.id}`, text: c.name }), el("span", { class: "muted", text: x ? x.text : "no level yet" }));
    })) : el("p", { class: "room-empty", text: "Nobody's level is known yet." }),
    last ? el("p", { class: "muted small", text: `Last level-up: ${sessionLabel(last.session)}, ${longDate(last.when)}.` }) : null,
    L.can_level ? levelTools(L, missing) : null);
  return room("Levels", null, body);
}

function levelTools(L, missing) {
  const said = el("p", { class: "form-note", role: "status" });
  const slot = el("div", {});
  const job = L.reading;
  if (job.running) {
    said.textContent = `Reading the sheets: ${job.done} of ${job.total}…`;
    if (!state.levelPoll) {
      state.levelPoll = setTimeout(async () => {
        state.levelPoll = null;
        try { takeLevels(await api("/api/levels")); } catch (e) { return; }
        fillHome();
      }, 2500);
    }
  } else if (job.total) {
    said.textContent = `Read ${plural(job.found, "level")} from the sheets.` + (job.errors.length ? ` Not read: ${job.errors.join("; ")}.` : "");
  }
  const read = missing.length && !job.running ? el("button", { class: "btn", type: "button", onclick: async () => {
    try { takeLevels(await api("/api/levels/read", jsonBody("POST", {}))); fillHome(); }
    catch (e) { said.textContent = e.message; }
  } }, `Read ${missing.length === 1 ? "a level" : `${missing.length} levels`} from the sheets`) : null;
  const up = Object.keys(L.characters).length ? el("button", { class: "btn btn-primary", type: "button",
    onclick: () => slot.replaceChildren(levelUpForm(L, () => slot.replaceChildren())) }, "Level up the party") : null;
  const last = L.history[0];
  const undo = last ? confirmButton(el("button", { class: "link-btn", type: "button" }, "Undo the last level-up"), "Undo it", async () => {
    try { takeLevels(await api(`/api/levels/undo/${last.id}`, { method: "POST" })); fillHome(); }
    catch (e) { said.textContent = e.message; }
  }) : null;
  return el("div", { class: "level-tools" }, el("div", { class: "form-actions" }, up, read, undo), said, slot);
}

// Each character with a level goes up one: in their class, another of theirs, or a new one; a subclass when they reach it.
function levelUpForm(L, close) {
  const sessions = state.sessions ? newestFirst(chronicle()) : [];
  const session = el("select", { "aria-label": "The session it happened in" },
    sessions.map((d) => el("option", { value: sessionKey(d) }, sessionHeading(d))));
  const rows = mains().concat(companions()).filter((c) => L.characters[c.id]).map((c) => {
    const x = L.characters[c.id];
    const pick = el("select", { "aria-label": `${c.name} goes up in` },
      x.classes.map((k) => el("option", { value: k.name }, `${k.name} ${k.level} → ${k.level + 1}`)),
      el("optgroup", { label: "A new class (multiclass)" },
        L.classes.filter((n) => !x.classes.some((k) => k.name === n)).map((n) => el("option", { value: n }, `${n} 1`))));
    const sub = el("input", { type: "text", maxlength: 60, dir: "auto", placeholder: "Subclass, if they get one now", "aria-label": `${c.name}'s new subclass` });
    const showSub = () => { const k = x.classes.find((y) => y.name === pick.value); sub.hidden = Boolean(k && k.subclass); };
    pick.addEventListener("change", showSub);
    showSub();
    const row = el("div", { class: "level-row" }, el("span", { class: "level-who" }, avatar(c, "sm"),
      el("span", {}, el("b", { text: c.name }), el("span", { class: "muted small", text: ` level ${x.level} → ${x.level + 1}` }))), pick, sub);
    row.value = () => ({ id: c.id, name: pick.value, subclass: sub.hidden ? "" : sub.value.trim() });
    return row;
  });
  const said = el("span", { class: "form-note", role: "status" });
  const go = el("button", { class: "btn btn-primary", type: "button" }, "Level up");
  go.addEventListener("click", async () => {
    if (!session.value) { said.textContent = "Choose the session first."; return; }
    go.disabled = true;
    const choices = Object.fromEntries(rows.map((r) => r.value()).map(({ id, ...v }) => [id, v]));
    try {
      takeLevels(await api("/api/levels/up", jsonBody("POST", { session: session.value, choices })));
      fillHome();
    } catch (e) { said.textContent = e.message; go.disabled = false; }
  });
  return el("div", { class: "level-up" },
    el("label", { class: "field" }, el("span", { text: "In the session" }), session),
    rows, el("div", { class: "form-actions" }, go, el("button", { class: "btn", type: "button", onclick: close }, "Cancel"), said));
}

// On a character's page: their classes, where each level came, and (for the DM) a correction.
function levelBlock(c) {
  const L = state.levels, x = levelOf(c);
  if (!x && !(L && L.can_level)) return null;
  const steps = L ? L.history.filter((h) => h.changes.some((ch) => ch.character === c.id)) : [];
  const box = el("section", { class: "level-block" });
  const draw = () => box.replaceChildren(
    el("div", { class: "level-head" },
      el("span", { class: "meet-label", text: "Level" }),
      x ? el("span", { class: "level-text" }, el("b", { text: `Level ${x.level}` }), ` · ${x.text}`) : el("span", { class: "muted", text: "Not known yet." }),
      L && L.can_level ? el("button", { class: "link-btn", type: "button", onclick: () => box.replaceChildren(levelEditor(c, x, draw)) }, x ? "Correct" : "Set it") : null),
    steps.length ? el("ol", { class: "level-steps" }, steps.map((h) => {
      const ch = h.changes.find((y) => y.character === c.id);
      return el("li", {}, el("span", { text: `Level ${ch.level}` }), ` · ${ch.class} ${ch.class_level}${ch.subclass ? ` (${ch.subclass})` : ""} · `,
        el("a", { href: `#sessions/${encodeURIComponent(h.session)}`, text: sessionLabel(h.session) }));
    })) : "");
  draw();
  return box;
}

function levelEditor(c, x, back) {
  const rows = (x ? x.classes : [{ name: "", subclass: "", level: 1 }]).map((k) => ({ ...k }));
  const list = el("div", { class: "level-edit" });
  const said = el("span", { class: "form-note", role: "status" });
  const draw = () => list.replaceChildren(...rows.map((k, n) => {
    const name = el("input", { type: "text", list: "class-names", maxlength: 60, value: k.name, placeholder: "Class", "aria-label": "Class" });
    const sub = el("input", { type: "text", maxlength: 60, dir: "auto", value: k.subclass, placeholder: "Subclass", "aria-label": "Subclass" });
    const level = el("input", { type: "number", min: 1, max: 20, value: k.level, "aria-label": "Level in it" });
    name.addEventListener("input", () => { k.name = name.value; });
    sub.addEventListener("input", () => { k.subclass = sub.value; });
    level.addEventListener("input", () => { k.level = Number(level.value) || 1; });
    return el("div", { class: "level-row" }, name, sub, level,
      el("button", { class: "link-btn", type: "button", onclick: () => { rows.splice(n, 1); draw(); } }, "Remove"));
  }), el("datalist", { id: "class-names" }, (state.levels ? state.levels.classes : []).map((n) => el("option", { value: n }))));
  draw();
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    try {
      takeLevels(await api(`/api/levels/${c.id}`, jsonBody("PUT", { classes: rows.filter((k) => k.name.trim()) })));
      x = levelOf(c);
      back();
      renderProfile(c.id);
    } catch (e) { said.textContent = e.message; }
  });
  return el("div", { class: "level-editor" }, el("span", { class: "meet-label", text: `${c.name}'s classes` }), list,
    el("div", { class: "form-actions" },
      el("button", { class: "btn", type: "button", onclick: () => { rows.push({ name: "", subclass: "", level: 1 }); draw(); } }, "Add a class"),
      save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said),
    el("p", { class: "muted small", text: "For a level read wrong from the sheet. To go up a level, use Level up the party on Home, so the session is kept." }));
}

// On a session's card: who levelled up in it.
function sessionLevels(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  const steps = state.levels ? state.levels.history.filter((h) => keys.has(h.session)) : [];
  if (!steps.length) return null;
  const names = new Map((state.party ? state.party.characters : []).map((c) => [c.id, c.name]));
  return el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Level up" }),
    el("p", { class: "session-npcs" }, steps.flatMap((h) => h.changes).flatMap((ch, i) => [i ? "; " : "",
      el("a", { href: `#${ch.character}`, text: names.get(ch.character) || ch.character }), ` reached level ${ch.level} (${ch.class} ${ch.class_level}${ch.subclass ? `, ${ch.subclass}` : ""})`])));
}
