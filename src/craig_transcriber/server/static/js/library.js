"use strict";

/* The Library and the Glossary. */

/* ---------------------------------------------------------------- library */

function setNote(text, isError = false) {
  const note = $("#library-note");
  if (!note) return;   // they've gone to another page meanwhile
  note.textContent = text;
  note.classList.toggle("error", isError);
}

function docRow(doc, deletable) {
  const kind = doc.kind === "transcript" ? "Session" : doc.kind === "rules" ? "rules" : doc.kind;
  const row = el("li", { class: "doc" },
    el("span", { class: "kind" + (doc.kind === "transcript" ? " transcript" : ""), text: kind }),
    el("div", { style: "min-width:0" },
      el("div", { class: "name", dir: "auto", title: doc.path, text: doc.title }),
      el("div", { class: "meta", text: `${doc.passages} passages · ${doc.indexed || ""}` })));
  if (deletable) {
    const what = el("button", { class: "link-btn doc-what", type: "button", text: "What is it?", "aria-label": `What ${doc.title} is` });
    what.addEventListener("click", () => {
      const open = row.nextElementSibling;
      if (open && open.classList.contains("doc-kind")) { open.remove(); return; }
      const fields = kindFields(doc.path.split("/").pop(), guessFolder(doc.path));
      const move = el("button", { class: "btn btn-primary", type: "button", text: "Move it" });
      // a file there by that name already, with other contents: replace it, keep both, or say it's another
      const same = el("div", { class: "what-actions", hidden: true });
      const box = el("li", { class: "doc-kind" }, fields.node,
        el("div", { class: "what-actions" }, move, el("button", { class: "link-btn", type: "button", onclick: () => box.remove() }, "Cancel")), same);
      const send = async (sameName) => {
        move.disabled = true;
        same.hidden = true;
        try {
          const r = await api("/api/documents/kind", jsonBody("POST", { path: doc.path, ...fields.value(), same_name: sameName }));
          if (r.same) {
            const there = r.same.replace(/\//g, "\\");
            same.replaceChildren(el("p", { class: "small", text: `There's ${there} already, with other contents. Replace it with this one (the old one is kept in data\\documents\\.deleted), keep both, or change what this one is above.` }),
              el("button", { class: "btn btn-primary", type: "button", onclick: () => send("replace") }, "Replace it"),
              el("button", { class: "btn", type: "button", onclick: () => send("keep") }, "Keep both"));
            same.hidden = false;
            move.disabled = false;
            return;
          }
          setNote([r.moved === doc.path ? "It's there already."
            : r.duplicate ? `${r.moved.replace(/\//g, "\\")} has the same contents already: this copy is kept in data\\documents\\.deleted.`
            : `Moved to ${r.moved.replace(/\//g, "\\")}.` + (r.summary ? ` Index: ${r.summary}` : ""),
            r.replaced ? `The old ${r.replaced.split("/").pop()} is kept in data\\documents\\.deleted.` : "",
            ...(r.compared || []).map((c) => (c.started ? "Comparing it with its session: see it on the Sessions page." : c.why))].filter(Boolean).join(" "));
          filesChanged();
        } catch (e) { setNote(`Not moved: ${e.message}`, true); move.disabled = false; }
      };
      move.addEventListener("click", () => send("ask"));
      row.after(box);
    });
    row.append(what);
    const del = el("button", { class: "icon-btn del", type: "button", "aria-label": `Delete ${doc.title}` }, xIcon());
    confirmButton(del, "Delete", async () => {
      setNote(`Deleting ${doc.title} and re-indexing…`);
      try {
        const r = await api(`/api/documents?path=${encodeURIComponent(doc.path)}`, { method: "DELETE" });
        setNote(`Deleted. It's kept in ${r.kept.replace(/\//g, "\\")}, to bring back by hand. Index: ${r.summary}`);
      } catch (e) { setNote(`Could not delete: ${e.message}`, true); }
      filesChanged();
    });
    row.append(del);
  } else {
    row.append(el("span"));
  }
  return row;
}

// The Library's page: the files the chats read. Admins add and remove them, and re-index, here.
function renderLibrary() {
  pageTitle("Library");
  const input = el("input", { type: "file", id: "file-input", multiple: true, accept: ".pdf,.md,.markdown,.txt,.docx,.html,.htm" });
  const zone = el("label", { class: "dropzone", id: "dropzone", for: "file-input" }, input,
    el("span", { class: "dropzone-title", text: "Add documents" }),
    el("span", { class: "dropzone-hint", text: "Drop PDF, Markdown, Word, text or HTML files here, or click to choose. You'll say what each is: a book, a session, a character's sheet, lore or a rules book." }));
  input.addEventListener("change", () => askWhat(input.files));
  ["dragenter", "dragover"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => zone.addEventListener(t, () => zone.classList.remove("over")));
  zone.addEventListener("drop", (e) => { e.preventDefault(); askWhat(e.dataTransfer.files); });
  $("#profile").replaceChildren(el("div", { class: "profile-inner library-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Reference" }),
      el("h2", { text: "Library" }),
      el("p", { class: "muted", text: "The files the chats read: your lore, campaign notes, character sheets and rulebooks." })),
    zone,
    el("div", { class: "library-actions" },
      el("button", { class: "btn", id: "reindex", type: "button", onclick: reindexLibrary }, "Re-index"),
      el("span", { class: "muted small", id: "docs-dir" })),
    el("p", { class: "library-note", id: "library-note", role: "status" }),
    el("div", { id: "doc-groups" }, el("p", { class: "muted small", text: "Opening the Library…" }))));
  loadDocuments();
}

async function loadDocuments() {
  const groups = $("#doc-groups");
  if (!groups) return;
  try {
    const { documents, documents_dir } = await api("/api/documents");
    if (!groups.isConnected) return;
    $("#docs-dir").textContent = documents_dir ? documents_dir.split(/[\\/]/).slice(-2).join("/") : "";
    const files = documents.filter((d) => d.kind !== "transcript" && d.collection !== "rules");
    const books = documents.filter((d) => d.collection === "rules");
    const sessions = documents.filter((d) => d.kind === "transcript").length;
    groups.replaceChildren(
      el("div", { class: "doc-group" }, el("h3", { text: `Documents · ${files.length}` }),
        files.length ? el("ul", { class: "doc-list" }, files.map((d) => docRow(d, state.canEdit)))
                     : el("p", { class: "muted small", text: state.canEdit ? "None yet. Add files above." : "None yet." })),
      el("div", { class: "doc-group" }, el("h3", { text: `Rulebooks and rules · ${books.length}` }),
        books.length ? el("ul", { class: "doc-list" }, books.map((d) => docRow(d, false)))
                     : el("p", { class: "muted small", text: "Rulebooks in data/Books are added on re-index." })),
      el("div", { class: "doc-group" }, el("h3", { text: `Session transcripts · ${sessions}` }),
        el("p", { class: "muted small" },
          sessions ? "They're listed, numbered and asked about on the " : "Transcripts in data/transcripts are added on re-index, then listed on the ",
          el("a", { href: "#sessions" }, "Sessions"), " page.")));
  } catch (e) {
    if (groups.isConnected) groups.replaceChildren(el("p", { class: "muted small", text: `Could not load the library: ${e.message}` }));
  }
}

/* --------------------------------------------------------------- glossary */
// config/glossary.txt, the campaign's names: Gemini reads it when it corrects a transcript,
// and the AI with every question. Everyone reads it here; the DM and admins add to it, or edit it as text.

function renderGlossary() {
  pageTitle("Glossary");
  const page = el("div", { class: "profile-inner glossary-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Reference" }),
      el("h2", { text: "Glossary" }),
      el("p", { class: "muted", text: "The campaign's names and words, spelled the way the table wants them. Gemini reads it when it corrects a transcript, and the AI reads it with every question. The DM and admins add to it." })),
    el("p", { class: "muted small", text: "Opening the glossary…" }));
  $("#profile").replaceChildren(page);
  api("/api/glossary").then((g) => drawGlossary(page, g))
    .catch((e) => page.isConnected && page.lastChild.replaceWith(el("p", { class: "note error", role: "alert", text: `Could not open the glossary: ${e.message}` })));
}

// `lit`: a line just added, to show where it went
function drawGlossary(page, g, note = null, lit = "") {
  if (!page.isConnected) return;
  const redraw = (next, n, l) => { drawGlossary(page, next, n, l); refreshStatus(); };
  const say = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
  const fail = (e) => { say.className = "library-note error"; say.textContent = e.message; };
  // the NPCs still missing stay open, under the same section, while the DM adds them one by one
  const was = page.querySelector(".glossary-missing");
  const kept = was && { open: was.open, section: was.querySelector("select").value };
  const tools = g.can_edit ? [glossarySync(g, redraw, fail, kept), glossaryAdd(g, redraw, fail)] : [];
  page.replaceChildren(...[page.firstChild, say, ...tools, glossaryOrigins(),
    ...glossaryList(g, g.can_edit ? () => glossaryEditor(page, g, redraw) : null)].filter(Boolean));
  const line = lit && [...page.querySelectorAll(".glossary-lines li")].find((li) => li.dataset.text === lit);
  if (line) {
    line.scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
    lightUp(line);
  }
}

// Where the glossary and the NPC pages name someone differently, which side to believe,
// and the NPCs the glossary doesn't have yet. A name changed on an NPC's page changes
// the glossary by itself; what's left here is older, or was written differently on each side.
function glossarySync(g, redraw, fail, kept) {
  const diffs = g.renames, missing = g.missing || [];
  const post = async (url, body, button, said) => {
    button.disabled = true;
    try { const next = await api(url, jsonBody("POST", body)); redraw(next, { text: said(next) }); }
    catch (e) { button.disabled = false; fail(e); }
  };
  const when = (x) => (x.named_when ? ` ${ago(x.named_when)}` : "");
  const why = (x) => ({
    page: `${x.named_by} renamed the page from ${x.to}${when(x)}, so the glossary is behind.`,
    glossary: "Found in the sessions under a misheard name: the glossary lists it as another way of writing it.",
    conflict: `${x.named_by} named the page ${x.name}${when(x)}, but the glossary ${x.sure ? `writes it ${x.to}` : `has ${x.to}, which sounds like it`}. Which is right?`,
    check: "Found in the sessions. The names only sound alike, so check they're the same one.",
  })[x.advice];
  const row = (x) => {
    const said = {
      page: () => `The glossary calls them ${x.name} now, and keeps ${x.to} under Other spellings.`,
      glossary: () => (x.into ? `${x.name} joined ${x.to}: their moments and spellings are on ${x.to}'s page now.`
        : `${x.name} is ${x.to} now. The old spelling still finds them, and the glossary lists it under Other spellings.`),
      skip: () => `${x.name} stays as it is, and so does the glossary.`,
    };
    const act = (body, kind) => (e) => post("/api/glossary/renames", { npc: x.npc, to: x.to, ...body }, e.currentTarget, said[kind]);
    const usePage = el("button", { class: "btn" + (x.advice === "page" ? " btn-primary" : ""), type: "button", dir: "auto",
      title: `The glossary's line for ${x.to} says ${x.name} instead`, onclick: act({ keep: "page" }, "page") }, `Use “${x.name}”`);
    const useGlossary = el("button", { class: "btn" + (x.advice === "glossary" ? " btn-primary" : ""), type: "button", dir: "auto",
      title: x.into ? `They become one NPC, on ${x.to}'s page` : `The NPC page is renamed ${x.to}`,
      onclick: act({}, "glossary") }, x.into ? `Merge into ${x.to}` : `Use “${x.to}”`);
    return el("li", { class: "rename-row sync-row" + (x.advice === "conflict" ? " conflict" : "") },
      el("div", { class: "sync-names" },
        el("span", { class: "sync-side" }, el("span", { class: "sync-label", text: "NPC page" }),
          el("a", { href: `#npcs/${x.npc}`, dir: "auto", text: x.name })),
        el("span", { class: "rename-arrow", "aria-hidden": "true", text: "≠" }),
        el("span", { class: "sync-side" }, el("span", { class: "sync-label", text: "Glossary" }), el("strong", { dir: "auto", text: x.to }))),
      el("p", { class: "sync-why", text: why(x) }),
      x.line ? el("p", { class: "rename-line", dir: "auto", text: x.line }) : null,
      el("div", { class: "rename-actions" }, usePage, useGlossary,
        el("button", { class: "inline-btn", type: "button", onclick: act({ skip: true }, "skip") }, "Not the same")));
  };
  // Sync takes the clear ones: names changed on the pages go into the glossary, misheard pages take the glossary's
  const clear = diffs.filter((x) => x.advice === "page" || (x.advice === "glossary" && !x.into));
  const ups = clear.filter((x) => x.advice === "page").length, downs = clear.length - ups;
  const left = diffs.length - clear.length;
  const sync = clear.length ? el("div", { class: "sync-bar" },
    el("button", { class: "btn btn-primary", type: "button", onclick: (e) => post("/api/glossary/sync", {}, e.currentTarget, (next) => {
      const s = next.synced, done = [];
      if (s.glossary.length) done.push(`the glossary writes ${listOf(s.glossary)} as ${s.glossary.length === 1 ? "the page does" : "their pages do"}`);
      if (s.pages.length) done.push(`${plural(s.pages.length, "NPC page")} took the glossary's spelling (${listOf(s.pages)})`);
      return done.length ? `In step: ${done.join(", and ")}.${next.renames.length ? ` ${plural(next.renames.length, "difference")} left for you.` : ""}`
        : "Nothing was clear enough to sync.";
    }) }, `Sync ${clear.length}`),
    el("span", { class: "muted small", text: [ups ? `${plural(ups, "name")} from the NPC pages into the glossary` : "",
      downs ? `the glossary's spelling onto ${plural(downs, "NPC page")}` : ""].filter(Boolean).join("; ")
      + (left ? `. ${left === 1 ? "One needs" : `${left} need`} you below.` : ".") })) : null;
  return el("section", { class: "glossary-renames" },
    el("h3", { class: "section-label" }, "The glossary and the NPC pages",
      el("span", { class: "label-meta", text: diffs.length ? plural(diffs.length, "difference") : "in step" })),
    el("p", { class: "muted small", text: diffs.length
      ? "Names they write differently, and which side to believe. Either way, the other spelling is kept, so the transcripts still find them."
      : "They agree on every NPC's name. A name changed on an NPC's page changes here too." }),
    sync,
    diffs.length ? el("ul", { class: "rename-list" }, diffs.map(row)) : null,
    missing.length ? glossaryMissing(g, missing, post, kept) : null);
}

// NPCs the glossary has no line for: adding one helps Gemini spell them in the next transcript
function glossaryMissing(g, missing, post, kept) {
  const sections = g.name_sections || [];
  const pick = el("select", {}, (sections.length ? sections : ["Campaign names"]).map((t, i, all) =>
    el("option", { value: t, selected: t === (all.includes(kept && kept.section) ? kept.section
      : all.find((x) => /npc|campaign/i.test(x)) || all[0]) }, t)));
  const add = (ids) => (e) => post("/api/glossary/npcs", { npcs: ids, section: pick.value }, e.currentTarget,
    (next) => `Added ${listOf(next.added)} under ${pick.value}, with their other spellings. Gemini and the chats use them from the next transcript and question.`);
  const important = missing.filter((x) => x.important);
  return el("details", { class: "glossary-missing", open: Boolean(kept && kept.open) },
    el("summary", {}, "NPCs the glossary doesn't have yet", el("span", { class: "label-meta", text: missing.length })),
    el("p", { class: "muted small", text: "Adding one writes their name and the first sentence of their summary, and their other spellings under Other spellings." }),
    el("div", { class: "form-row missing-tools" },
      el("label", { class: "field" }, el("span", { text: "Add them under" }), pick),
      important.length ? el("button", { class: "btn", type: "button", onclick: add(important.map((x) => x.npc)) },
        important.length === 1 ? "Add the important one" : `Add the ${important.length} important ones`) : null),
    el("ul", { class: "missing-list" }, missing.map((x) => el("li", { class: "missing-row" },
      el("div", { class: "missing-who" },
        el("a", { href: `#npcs/${x.npc}`, dir: "auto", text: x.name }),
        x.important ? el("span", { class: "imp-badge", text: "Important" }) : null,
        x.sessions ? el("span", { class: "muted small", text: `in ${plural(x.sessions, "session")}` }) : null,
        x.summary ? el("span", { class: "missing-summary", dir: "auto", text: x.summary }) : null),
      el("button", { class: "inline-btn", type: "button", onclick: add([x.npc]) }, "Add")))));
}

// Names found elsewhere: the search agent looks the campaign's names up online, for an anime, a game, a film
// or a book that has one like it. Everyone sees what it found; whoever may check runs it, and says when it's wrong.
const ORIGIN_KIND = { character: "One of the party", npc: "NPC", place: "Place", item: "Item", glossary: "Glossary" };
const ORIGIN_HREF = { character: (n) => `#${n.id}`, npc: (n) => `#npcs/${n.id}`, place: () => "#places", item: () => "#items" };

// the check fell back on what the AI knows (rag/origins.py KNOWN)
const NO_WEB = "Google's web search isn't open to your Gemini keys (a free plan may have none of it), so the AI answered from what it knows: those notes have no pages to check them against.";

function glossaryOrigins() {
  const box = el("section", { class: "glossary-origins" }, el("p", { class: "muted small", text: "Opening the names found elsewhere…" }));
  const load = () => { loadOrigins.reset(); return loadOrigins().then(draw); };
  const fail = (e) => box.isConnected && box.append(el("p", { class: "note error", role: "alert", text: e.message }));
  const turn = (n, on) => async (e) => {
    e.currentTarget.disabled = true;
    try { draw(state.origins = await api("/api/origins/dismiss", jsonBody("PUT", { name: n.name, on }))); } catch (err) { fail(err); }
  };
  const row = (o, n) => el("li", { class: "origin-row" },
    el("div", { class: "origin-who" },
      ORIGIN_HREF[n.kind] ? el("a", { href: ORIGIN_HREF[n.kind](n), dir: "auto", text: n.name }) : el("strong", { dir: "auto", text: n.name }),
      el("span", { class: "muted small", text: `${ORIGIN_KIND[n.kind]} · checked ${n.checked}` }),
      n.dismissed ? el("span", { class: "muted small", text: `· ${n.dismissed.by || "someone"} said it's not the same` }) : null,
      o.can_check ? el("button", { class: "inline-btn", type: "button", onclick: turn(n, !n.dismissed) }, n.dismissed ? "Show it again" : "Not the same") : null),
    originNote(n, true));
  // It spends the day's AI calls, so say how many first
  const confirm = async (button, redo) => {
    button.disabled = true;
    let plan;
    try { plan = await api("/api/origins/check", jsonBody("POST", { redo, dry_run: true })); }
    catch (e) { button.disabled = false; fail(e); return; }
    const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
    button.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
      el("button", { class: "btn", type: "button", onclick: () => draw(state.origins) }, "Cancel"),
      el("span", { class: "form-note", text: `${plural(plan.names, "name")}, a few to each search. Answers come from Gemini with Google Search.` })));
    go.addEventListener("click", async () => {
      go.disabled = true;
      try { await api("/api/origins/check", jsonBody("POST", { redo })); await load(); } catch (e) { fail(e); }
    });
  };
  const draw = (o) => {
    if (!o) return;
    const x = o.status || {}, shown = o.names.filter((n) => !n.dismissed), wrong = o.names.filter((n) => n.dismissed);
    const left = o.total - o.checked, parts = [
      el("h3", { class: "section-label" }, "Names found elsewhere",
        el("span", { class: "label-meta", text: o.checked ? shown.length : "not checked yet" })),
      el("p", { class: "muted small", text: `The AI looks up the names of the party, the NPCs, places and items, and the glossary's on the web, and notes the ones an anime, a game, a film or a book already has, or one close to it. ${o.checked} of ${plural(o.total, "name")} checked.` })];
    if (x.running) {
      const pct = x.total ? Math.round((100 * (x.done || 0)) / x.total) : 0;
      parts.push(el("div", { class: "extract-box" },
        el("div", { class: "extract-line" }, el("span", { class: "dot busy" }), `Searching for ${x.name || "the names"}…`),
        el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
        el("div", { class: "muted small", text: `${x.done || 0} of ${plural(x.total || 0, "name")} checked · ${x.found || 0} found elsewhere so far` }),
        x.web === false ? el("p", { class: "muted small", text: NO_WEB }) : null,
        o.can_check ? el("div", { class: "form-actions" }, x.cancel
          ? el("span", { class: "muted small", text: "Stopping after the names it's asking about now…" })
          : el("button", { class: "btn", type: "button", onclick: async (e) => {
            const btn = e.currentTarget;      // the page asks again every 4 s, and shows it stopping
            btn.disabled = true;
            try { await api("/api/origins/cancel", { method: "POST" }); btn.replaceWith(el("span", { class: "muted small", text: "Stopping after the names it's asking about now…" })); }
            catch (err) { btn.disabled = false; fail(err); }
          } }, "Stop")) : null));
      setTimeout(() => box.isConnected && load().catch(() => {}), 4000);
    } else {
      if (x.error) parts.push(el("p", { class: "note error", text: x.error }));
      else if (x.finished) parts.push(el("p", { class: "note", text: `The last check ${x.cancelled ? `was stopped at ${x.finished}${x.cancelled_by ? ` by ${x.cancelled_by}` : ""}, the next check going on from there` : `finished at ${x.finished}`}: ${plural(x.done || 0, "name")} checked, ${x.found || 0} found elsewhere.${x.stopped ? " It stopped at the day's AI calls; the next check goes on from there." : ""}${x.web === false ? ` ${NO_WEB}` : ""}` }));
      if (o.can_check && o.total) {
        const start = el("button", { class: "btn" + (left ? " btn-primary" : ""), type: "button" }, left ? `Check ${plural(left, "new name")}` : "Check every name again");
        start.addEventListener("click", () => confirm(start, !left));
        parts.push(el("div", { class: "form-actions" }, start, left && o.checked
          ? el("button", { class: "inline-btn", type: "button", onclick: (e) => confirm(e.currentTarget, true) }, "Check every name again") : null));
      }
    }
    if (shown.length) parts.push(el("ul", { class: "origin-list" }, shown.map((n) => row(o, n))));
    else if (o.checked && !x.running) parts.push(el("p", { class: "muted note", text: "None of the names checked so far is used elsewhere." }));
    if (wrong.length) parts.push(el("details", { class: "origin-wrong" },
      el("summary", {}, "Said not to be the same", el("span", { class: "label-meta", text: wrong.length })),
      el("ul", { class: "origin-list" }, wrong.map((n) => row(o, n)))));
    box.replaceChildren(...parts);
  };
  loadOrigins().then(draw).catch((e) => box.isConnected && box.replaceChildren(el("p", { class: "note error", text: `Could not open the names found elsewhere: ${e.message}` })));
  return box;
}

function glossaryAdd(g, redraw, fail) {
  const sections = g.sections.filter((s) => s.title);
  if (!sections.length) sections.push({ title: "Campaign names", spellings: false });
  const select = el("select", {}, sections.map((s) => el("option", { value: s.title }, s.title)));
  select.value = (sections.find((s) => /campaign/i.test(s.title)) || sections[0]).title;
  const input = el("input", { type: "text", dir: "auto", maxlength: 600, autocomplete: "off", required: true });
  const hint = el("span", { class: "form-note" });
  const explain = () => {
    const spellings = (sections.find((s) => s.title === select.value) || {}).spellings;
    input.placeholder = spellings ? "Valthoraak / Falorak / فالثوراك" : "Valthoraak -- the BBEG; misheard as Falorak";
    hint.textContent = spellings ? "Every way it gets written, separated by /. The first is the one to use."
      : "The name first, then what it is or how it gets misheard.";
  };
  select.addEventListener("change", explain);
  explain();
  const add = el("button", { class: "btn btn-primary", type: "submit" }, "Add");
  return el("form", { class: "glossary-add", onsubmit: async (e) => {
    e.preventDefault();
    const line = input.value.trim().split(/\s+/).join(" ");
    if (!line) return;
    add.disabled = true;
    try {
      const next = await api("/api/glossary/lines", jsonBody("POST", { section: select.value, line }));
      redraw(next, { text: `Added to ${select.value}. The AI uses it from the next question.` }, line);
    } catch (err) { add.disabled = false; fail(err); }
  } },
    el("h3", { class: "section-label", text: "Add to the glossary" }),
    el("div", { class: "form-row" },
      el("label", { class: "field" }, el("span", { text: "Section" }), select),
      el("label", { class: "field grow" }, el("span", { text: "Name, and what it is" }), input)),
    el("div", { class: "form-actions" }, add, hint));
}

// Every section and its lines, with a search over them; the notes ('#' lines) are left out.
function glossaryList(g, edit) {
  const box = el("div", { class: "glossary-sections" }, g.sections.map((s) => el("section", { class: "glossary-section" },
    el("h3", { class: "section-label" }, s.title || "At the top", el("span", { class: "label-meta", text: s.lines.length })),
    el("ul", { class: "glossary-lines" }, s.lines.map((l) => glossaryLine(l, s.spellings))))));
  const none = el("p", { class: "muted small", hidden: true, text: "Nothing in the glossary has those words." });
  const search = el("input", { type: "search", class: "rule-search-input", dir: "auto", placeholder: "Find a name or a word",
    "aria-label": "Find in the glossary", oninput: () => {
      const q = search.value.trim().toLowerCase();
      let any = false;
      for (const section of box.children) {
        let shown = 0;
        for (const li of section.querySelectorAll("li")) {
          li.hidden = Boolean(q) && !li.dataset.text.toLowerCase().includes(q);
          shown += !li.hidden;
        }
        section.hidden = !shown;
        any ||= shown > 0;
      }
      none.hidden = any;
    } });
  const changed = g.changed ? ` Last changed on the site by ${g.changed.by || "someone"} on ${g.changed.when}.` : "";
  return [
    edit && g.left_out ? el("p", { class: "note error", text: `The glossary is longer than a question to the AI has room for: its last ${plural(g.left_out, "line")} ${g.left_out === 1 ? "isn't" : "aren't"} read by the chats. Shorten some lines, or move what matters most up (Edit as text).` }) : null,
    el("div", { class: "rule-tools" }, el("div", { class: "rule-search" }, search),
      edit ? el("button", { class: "btn", type: "button", onclick: edit }, "Edit as text") : null),
    g.sections.length ? box : el("p", { class: "muted", text: edit ? "The glossary is empty. Add the campaign's names above." : "The glossary is empty." }), none,
    edit ? el("p", { class: "glossary-foot muted small", text: `Saved in ${g.file}.${changed} Its notes (lines starting with #) aren't shown here; Edit as text has them.` })
      : el("p", { class: "glossary-foot muted small", text: `${changed.trim()} A name missing or spelled wrong? Tell the DM.`.trim() })];
}

function glossaryLine(l, spellings) {
  if (spellings) {   // "Hareedy / Haridy / هريدي -- a note"
    const cut = l.text.indexOf(" -- ");
    const names = (cut < 0 ? l.text : l.text.slice(0, cut)).split("/").map((x) => x.trim()).filter(Boolean);
    return el("li", { "data-text": l.text },
      el("strong", { dir: "auto", text: names[0] || l.text }),
      // the "/" outside each name, or an Arabic one carries it to its far side
      names.slice(1).flatMap((n) => [el("span", { class: "sep", "aria-hidden": "true", text: "/" }), el("span", { class: "also", dir: "auto", text: n })]),
      cut >= 0 ? el("span", { class: "gloss-rest", dir: "auto", text: ` ${l.text.slice(cut + 1)}` }) : null);
  }
  return el("li", { "data-text": l.text, dir: "auto" }, l.head ? el("strong", { text: l.head }) : null, l.head ? l.text.slice(l.head.length) : l.text);
}

function glossaryEditor(page, g, redraw) {
  const area = el("textarea", { class: "glossary-text", spellcheck: "false", "aria-label": "The glossary, as text" });
  area.value = g.text;
  const say = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button", onclick: async () => {
    save.disabled = true;
    try { redraw(await api("/api/glossary", jsonBody("PUT", { text: area.value, version: g.version })), { text: "Saved. The AI uses it from the next question." }); }
    catch (e) { save.disabled = false; say.className = "form-note error"; say.textContent = e.message; }
  } }, "Save");
  page.replaceChildren(page.firstChild, el("section", { class: "glossary-editor" },
    el("h3", { class: "section-label", text: "The glossary, as text" }),
    el("p", { class: "muted small", text: "“## ” starts a section, and lines starting with # are notes for whoever edits it. Under Other spellings: one name per line, every way it gets written, separated by /, the one to use first." }),
    area,
    el("div", { class: "form-actions" }, save,
      el("button", { class: "btn", type: "button", onclick: () => drawGlossary(page, g) }, "Cancel"), say)));
  area.focus({ preventScroll: true });
  area.setSelectionRange(0, 0);
  area.scrollTop = 0;
}

async function reindexLibrary() {
  const btn = $("#reindex");
  btn.disabled = true;
  setNote("Indexing new and changed files…");
  refreshStatus();
  try { const r = await api("/api/reindex", { method: "POST" }); setNote(`Index: ${r.summary}`); }
  catch (e) { setNote(`Re-index failed: ${e.message}`, true); }
  finally { btn.disabled = false; filesChanged(); }
}

// Files came, went or were renumbered: the pages and counts that show them ask again.
function filesChanged() {
  loadFocusOptions.reset(); loadSessions.reset();
  if (state.view.kind === "library") loadDocuments();
  if (state.view.kind === "sessions") renderSessions();
  else loadSessions().then(renderPartyList, () => {});
  refreshStatus();
}

// What a Library file is (app.py file_place): each kind has its folder, which the rest of the site reads.
const FILE_KINDS = {
  book: "A book or other writing",
  session: "A session: its notes, write-up or transcript",
  character: "A character's sheet",
  lore: "Lore: the world, its places and people",
  rules: "A rules book (for the rules chat)",
};
const SESSION_IN_NAME = /(?:^|[^a-z])(?:session|sess|s)[\s_.#-]*0*(\d{1,4})(?!\d)/i;
const DATE_IN_NAME = /(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)/;
const nameSlug = (t) => t.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

// the kind a file already in the Library is, from its folder
function guessFolder(path) {
  const folder = path.split("/").slice(-2, -1)[0];
  return { sessions: "session", characters: "character", lore: "lore", rules: "rules" }[folder] || "book";
}

// The fields saying what one file is: its kind, and the session's number and date, or whose sheet.
function kindFields(name, kind = null) {
  const stem = name.replace(/\.[^.]+$/, "");
  const characters = (state.party && state.party.characters) || [];
  const whose = characters.find((c) => [c.name, c.id].some((n) => n && nameSlug(stem).split("-").includes(nameSlug(n))));
  const number = (stem.match(SESSION_IN_NAME) || [])[1] || "";
  kind = kind || (number ? "session" : whose ? "character" : "book");
  const id = `k${Math.random().toString(36).slice(2, 8)}`;
  const pick = el("select", { id: `${id}-kind`, "aria-label": `What ${name} is` },
    Object.entries(FILE_KINDS).map(([k, label]) => el("option", { value: k, selected: k === kind }, label)));
  const num = el("input", { type: "number", min: 1, max: 9999, value: number, id: `${id}-n`, placeholder: "12" });
  const day = el("input", { type: "date", value: (stem.match(DATE_IN_NAME) || [])[1] || "", id: `${id}-d` });
  const who = el("select", { id: `${id}-c` }, el("option", { value: "", text: characters.length ? "Whose?" : "No characters in the party yet" }),
    characters.map((c) => el("option", { value: c.id, selected: whose && c.id === whose.id }, c.name)));
  const sessionBits = el("span", { class: "what-more" },
    el("label", { for: num.id, text: "Session" }), num, el("label", { for: day.id, text: "played on" }), day,
    el("span", { class: "muted small", text: "(the day if you like)" }));
  const characterBits = el("span", { class: "what-more" }, el("label", { for: who.id, text: "Whose" }), who);
  const sync = () => {
    sessionBits.hidden = pick.value !== "session";
    characterBits.hidden = pick.value !== "character";
  };
  pick.addEventListener("change", sync);
  sync();
  return {
    node: el("div", { class: "what-row" }, el("span", { class: "what-name", dir: "auto", text: name }), pick, sessionBits, characterBits),
    value: () => {
      const v = { kind: pick.value };
      if (pick.value === "session") {
        if (num.value) v.session = Number(num.value);
        if (day.value) v.date = day.value;
      }
      if (pick.value === "character") v.character = who.value;
      return v;
    },
  };
}

// Files dropped or chosen: asked what each is before they go in.
async function askWhat(fileList) {
  const files = [...fileList];
  const input = $("#file-input");
  if (input) input.value = "";
  if (!files.length) return;
  await loadParty();
  $("#ask-what")?.remove();
  const rows = files.map((f) => ({ f, fields: kindFields(f.name) }));
  const add = el("button", { class: "btn btn-primary", type: "button", text: files.length > 1 ? `Add the ${files.length}` : "Add it" });
  const box = el("div", { class: "ask-what", id: "ask-what", role: "group", "aria-labelledby": "ask-what-title" },
    el("p", { class: "small", id: "ask-what-title" }, el("b", { text: "What is it?" }),
      " A session's file shows on the Sessions page under its number; a character's sheet on their page; a rules book is read by the rules chat."),
    el("ul", {}, rows.map((r) => el("li", {}, r.fields.node))),
    el("div", { class: "what-actions" }, add, el("button", { class: "link-btn", type: "button", onclick: () => box.remove() }, "Cancel")));
  add.addEventListener("click", async () => {
    box.remove();
    // the same kind together (a session or a sheet is its own), so the index is made once for them
    const groups = new Map();
    for (const r of rows) {
      const meta = r.fields.value(), key = JSON.stringify(meta);
      if (!groups.has(key)) groups.set(key, { meta, files: [] });
      groups.get(key).files.push(r.f);
    }
    for (const g of groups.values()) await upload(g.files, "ask", g.meta);
  });
  $("#library-note").after(box);
}

// A file called like one in the Library already, with other contents: asked, file by file, whether it
// replaces the old one (put aside in data\documents\.deleted) or both are kept.
function askSameName(files, meta = {}) {
  const note = $("#library-note");
  if (!note || !files.length) return;
  const old = $("#same-name");
  const box = old || el("div", { class: "same-name", id: "same-name", role: "group", "aria-label": "Files with the same name" });
  const rows = files.map((f) => {
    const li = el("li", {}, el("span", { dir: "auto" }, el("b", { text: f.name }),
      meta.kind === "character" ? " would stand in for the sheet there now." : " is in the Library already, with other contents."));
    const pick = (how) => { li.remove(); if (!box.querySelector("li")) box.remove(); upload([f], how, meta); };
    li.append(el("span", { class: "same-name-actions" },
      el("button", { class: "btn btn-primary", type: "button", onclick: () => pick("replace") }, "Replace it"),
      el("button", { class: "btn", type: "button", onclick: () => pick("keep") }, "Keep both"),
      el("button", { class: "link-btn", type: "button", onclick: () => { li.remove(); if (!box.querySelector("li")) box.remove(); } }, "Don't add it")));
    return li;
  });
  if (old) {
    old.querySelector("ul").append(...rows);
    return;
  }
  box.append(el("p", { class: "small", text: "Replace the old one with the new, or keep both (the new one gets a (2) after its name, and the chat reads both)? A replaced file is kept in data\\documents\\.deleted." }),
    el("ul", {}, rows));
  note.after(box);
}

async function upload(fileList, sameName = "ask", meta = { kind: "book" }) {
  const files = [...fileList];
  if (!files.length) return;
  const form = new FormData();
  files.forEach((f) => form.append("files", f, f.name));
  form.append("same_name", sameName);
  for (const [k, v] of Object.entries(meta)) form.append(k, v);
  setNote(`Uploading ${files.length} file${files.length > 1 ? "s" : ""} and indexing… large PDFs take a minute.`);
  const btn = $("#reindex"), input = $("#file-input");
  btn.disabled = true;
  try {
    const r = await api("/api/documents", { method: "POST", body: form });
    const rejected = Object.entries(r.rejected || {}).map(([n, why]) => `${n}: ${why}`);
    const failed = Object.entries(r.failed || {}).map(([n, why]) => `${n.split("/").pop()}: ${why}`);
    const parts = [];
    const renamed = sameName === "keep" ? r.saved : [];
    const where = { session: "to the sessions", character: "as the sheet", lore: "to the lore", rules: "to the rules books" }[meta.kind];
    if (r.saved.length) parts.push(`Added ${r.saved.length === 1 ? r.saved[0] : r.saved.length}${where ? ` ${where}` : ""}. Index: ${r.summary}.`);
    if ((r.replaced || []).length) parts.push(`Replaced ${r.replaced.join(", ")}; the old one is in data\\documents\\.deleted.`);
    if (renamed.length) parts.push(`Both kept: the new one is ${renamed.join(", ")}.`);
    if (rejected.length) parts.push(`Not added: ${rejected.join("; ")}.`);
    if (failed.length) parts.push(`Could not read: ${failed.join("; ")}.`);
    if ((r.same || []).length) parts.push(`${plural(r.same.length, "file")} with the same name as one there: choose below.`);
    for (const c of r.compared || []) parts.push(c.started ? `Comparing ${c.note.split("/").pop()} with its session: see it on the Sessions page.` : c.why);
    setNote(parts.join(" "), (!r.saved.length && !(r.same || []).length) || failed.length > 0);
    askSameName(files.filter((f) => (r.same || []).includes(f.name)), meta);
  } catch (e) {
    setNote(`Upload failed: ${e.message}`, true);
  } finally {
    btn.disabled = false;
    input.value = "";
    filesChanged();
  }
}
