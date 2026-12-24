"use strict";

/* Rules and books. */

/* ------------------------------------------------------------------ rules */

// #rules: the rulebooks, read rule by rule, and the house rules. #rules/sessions:
// the rules found in the transcripts. #rules/book/<id>[/<n>]: one book, one rule.
// Admins and the DM add, edit and delete rules; every change is indexed at once,
// so the rules chat can cite it.
const EMPTY_RULES = { books: [], house: [], sessions: [], rulings: 0, categories: [], kinds: [], can_edit: false, extraction: {} };
const KIND_CLASS = { "house rule": "house", ruling: "ruling", explanation: "explain" };
const lastPart = (heading) => (heading ? heading.split(" > ").pop() : "");

const loadRules = once(async () => {
  try { state.rules = await api("/api/rules"); state.rulesError = null; }
  catch (e) { state.rules = { ...EMPTY_RULES }; state.rulesError = e.message; }
  renderRulesList();
  return state.rules;
});
const loadRuleSessions = once(async () => (state.ruleSessions = (await api("/api/rules/sessions")).sessions));

async function loadBook(id) {
  if (!state.books[id]) state.books[id] = await api(`/api/rules/books/${encodeURIComponent(id)}`);
  return state.books[id];
}

function pageTitle(text) {
  $("#chat-title").textContent = text;
  document.title = `${text} · ${partyName()} Lore`;
}

function renderRulesList() {
  const r = state.rules, s = state.status;
  const items = [];
  if (state.rulesError) items.push(el("li", { class: "chat-empty error", text: state.rulesError }));
  if (r) {
    const read = r.sessions.filter((x) => x.batches_total && x.batches_done >= x.batches_total).length;
    // house rules: those added on the site, and the entries of house-rules files
    const house = r.house.length + r.books.filter((b) => b.house).reduce((n, b) => n + b.entries, 0);
    items.push(navRow("#rules", "Books & house rules", `${plural(r.books.filter((b) => !b.house).length, "book")} · ${plural(house, "house rule")}`));
    // each book folds away under the shelf; it opens by itself on a book's page
    if (r.books.length) {
      const reading = state.view.kind === "book";
      let open = reading;
      try { open = reading || localStorage.getItem("lorekeeper.navBooks") === "1"; } catch (e) {}
      const books = el("details", { class: "nav-sub", open }, el("summary", {}, plural(r.books.length, "book")),
        el("ul", { class: "party-list" }, r.books.map((b) => el("li", {}, el("a", {
          class: "party-row sub", href: b.entries ? `#rules/book/${b.id}` : "#rules", title: b.note || b.title },
          el("span", { class: "who-text" }, el("span", { class: "n", text: b.title }),
            el("span", { class: "s", text: b.entries ? plural(b.entries, b.house ? "rule" : "section") : b.indexed ? "can't be searched yet" : "not read yet" })))))));
      books.addEventListener("toggle", () => { if (!reading) try { localStorage.setItem("lorekeeper.navBooks", books.open ? "1" : "0"); } catch (e) {} });
      items.push(el("li", {}, books));
    }
    items.push(navRow("#rules/sessions", "Rulings from the sessions", `${plural(r.rulings, "ruling")} · ${read} of ${plural(r.sessions.length, "session")} read`));
  } else {
    items.push(navRow("#rules", "Books & house rules"), navRow("#rules/sessions", "Rulings from the sessions"));
  }
  items.push(navRow("#library", "Library", s ? plural(s.documents, "file") : ""));
  if (s && s.glossary != null) items.push(navRow("#glossary", "Glossary", plural(s.glossary, "name")));
  $("#rules-list").replaceChildren(...items);
  markNav();
}

function rulesHead(page, title, text) {
  return el("header", { class: "page-head" },
    el("div", { class: "eyebrow", text: "Rules" }),
    el("h2", { text: title }),
    el("p", { class: "muted", text }),
    el("nav", { class: "rules-tabs", "aria-label": "Rules pages" },
      el("a", { href: "#rules", "aria-current": page === "books" ? "page" : null }, "Books & house rules"),
      el("a", { href: "#rules/sessions", "aria-current": page === "sessions" ? "page" : null }, "From the sessions")));
}

function ruleCard(rule, page) {
  const meta = [];
  if (rule.where) meta.push(rule.where);
  if (rule.by) meta.push(`added by ${rule.by}${rule.added ? ` on ${rule.added}` : ""}`);
  else if (rule.source === "session") meta.push("found in the transcript");
  if (rule.edited) meta.push(`edited${rule.edited_by ? ` by ${rule.edited_by}` : ""}`);
  const name = rule.title || rule.text.slice(0, 80);
  const actions = [el("button", { type: "button", onclick: () => askFresh(`${name}: how does this work at our table, and what do the books say?`, "rules") }, "Ask about this")];
  if (rule.session && rule.at != null) actions.push(el("button", { type: "button", onclick: () => showMoment(rule) }, "Show the moment"));
  if (state.rules.can_edit) {
    actions.push(el("button", { type: "button", onclick: () => { state.editing = rule.id; renderRulesView(); } }, "Edit"));
    actions.push(confirmButton(el("button", { type: "button", text: "Delete" }), "Delete it", async () => {
      try { await api(`/api/rules/${encodeURIComponent(rule.id)}`, { method: "DELETE" }); }
      catch (e) { state.rulesNote = { text: `Could not delete: ${e.message}`, error: true }; }
      refreshRules();
    }));
  }
  return el("article", { class: "rule-card", id: `rule-${rule.id}` },
    el("div", { class: "rule-head" },
      el("span", { class: `rule-kind ${KIND_CLASS[rule.kind] || ""}`, text: rule.kind }),
      rule.category ? el("span", { class: "rule-cat", text: rule.category }) : null,
      page === "sessions" && rule.clock ? el("span", { class: "clock", text: (rule.unsure ? "after " : "") + rule.clock }) : null),
    rule.title ? el("h3", { dir: "auto", text: rule.title }) : null,
    el("p", { class: "rule-text", dir: "auto", text: rule.text }),
    rule.quote ? el("blockquote", { class: "rule-quote", dir: "auto" },
      rule.speaker ? el("span", { class: "speaker", text: rule.speaker }) : null, el("span", { text: rule.quote })) : null,
    el("div", { class: "rule-foot" },
      meta.length ? el("span", { class: "rule-meta", text: meta.join(" · ") }) : null,
      el("span", { class: "rule-actions" }, actions)));
}

function ruleForm(rule, page) {
  const r = state.rules;
  const isNew = !rule.id;
  const field = (label, control, cls = "") => el("label", { class: `field ${cls}` }, el("span", { text: label }), control);
  const select = (name, options, value) => el("select", { name },
    options.map(([v, label]) => el("option", { value: v, selected: v === value }, label)));
  const kinds = r.kinds.length ? r.kinds : ["ruling", "house rule", "explanation"];
  const note = el("span", { class: "form-note", role: "status" });
  const form = el("form", { class: "rule-form", id: `rule-${rule.id || "new"}` },
    el("h3", { text: isNew ? (page === "books" ? "New house rule" : "New ruling") : "Edit this rule" }),
    field("The rule", el("textarea", { name: "text", rows: 4, dir: "auto", required: true, maxlength: 3000, text: rule.text || "",
      placeholder: page === "books" ? "Drinking a potion is a bonus action; giving one to someone else takes an action."
                                    : "Sneak Attack works with thrown daggers." })),
    el("div", { class: "form-row" },
      field("Short title", el("input", { name: "title", value: rule.title || "", dir: "auto", maxlength: 140, placeholder: "Potions" }), "grow"),
      field("Kind", select("kind", kinds.map((k) => [k, k[0].toUpperCase() + k.slice(1)]), rule.kind || (page === "books" ? "house rule" : "ruling"))),
      field("Category", el("input", { name: "category", value: rule.category || "", list: "rule-categories", maxlength: 40, placeholder: "Combat" }))),
    page === "sessions"
      ? el("div", { class: "form-row" },
          field("Session", select("session", [["", "Not tied to a session"], ...r.sessions.map((s) => [s.id, s.title])], rule.session || ""), "grow"),
          field("At", el("input", { name: "at", value: rule.clock || "", placeholder: "01:23:45", inputmode: "numeric", maxlength: 8, pattern: "[0-9:]*" })))
      : field("Where it comes from", el("input", { name: "where", value: rule.where || "", maxlength: 140, placeholder: "The DM, session 4 · instead of PHB p. 195" })),
    el("datalist", { id: "rule-categories" }, r.categories.map((c) => el("option", { value: c }))),
    el("div", { class: "form-actions" },
      el("button", { class: "btn btn-primary", type: "submit" }, isNew ? "Add the rule" : "Save"),
      el("button", { class: "btn", type: "button", onclick: () => { state.editing = null; renderRulesView(); } }, "Cancel"),
      note));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { page, ...Object.fromEntries(new FormData(form)) };
    note.textContent = "Saving and indexing…";
    note.classList.remove("error");
    form.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      const res = await api(isNew ? "/api/rules" : `/api/rules/${encodeURIComponent(rule.id)}`, {
        method: isNew ? "POST" : "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      state.editing = null;
      state.rulesNote = res.indexed ? { text: `${isNew ? "Added" : "Saved"}. The rules chat can find it now.` }
                                    : { text: res.note || "Saved." };
      await refreshRules();
    } catch (err) {
      note.textContent = err.message;
      note.classList.add("error");
      form.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    }
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); state.editing = null; renderRulesView(); } });
  requestAnimationFrame(() => form.querySelector("textarea").focus());
  return form;
}

// A note about the last change, shown once above the page.
function takeRulesNote() {
  const n = state.rulesNote;
  state.rulesNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

function searchBar(page, onFilter) {
  const input = el("input", { type: "search", class: "rule-search-input", value: state.ruleQuery, dir: "auto", "aria-label": "Search the rules",
    placeholder: page === "books" ? "Search the books and house rules…" : "Filter the rules from the sessions…" });
  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.ruleQuery = input.value; onFilter(); }, page === "books" ? 250 : 60);
  });
  const askIt = el("button", { class: "btn", type: "button", title: "The rules chat searches by meaning, not just words",
    onclick: () => { const q = input.value.trim(); if (q) askFresh(q, "rules"); else input.focus(); } }, "Ask the rules chat");
  return el("div", { class: "rule-search" }, input, askIt);
}

// "Player's Handbook (2024)" -> ["Player's Handbook", "2024"]
const splitTitle = (title) => { const m = title.match(/^(.*?)\s*\(([^()]+)\)$/); return m ? [m[1], m[2]] : [title, ""]; };
// The rules chat goes by the 2024 books; the others are for monsters, places and ideas.
const isCurrent = (b) => /\b2024\b/.test(b.title);
const sortBooks = (books) => [...books].sort((x, y) =>
  isCurrent(y) - isCurrent(x) || Boolean(y.entries) - Boolean(x.entries) || x.title.localeCompare(y.title));

function renderRulesBooks() {
  const r = state.rules;
  pageTitle("Books & house rules");
  const editing = state.editing;
  // House rules are one list: those added here, and the ones in house-rules files.
  const files = r.books.filter((b) => b.house), books = sortBooks(r.books.filter((b) => !b.house));
  const count = r.house.length + files.reduce((n, b) => n + b.entries, 0);
  const house = el("section", { class: "rules-section" },
    el("h3", { class: "section-label" }, "House rules",
      el("span", { class: "label-meta", text: count ? plural(count, "rule") : "" }),
      r.can_edit && editing !== "new" ? el("button", { class: "btn label-btn", type: "button",
        onclick: () => { state.editing = "new"; renderRulesView(); } }, "Add a house rule") : null),
    editing === "new" ? ruleForm({}, "books") : null,
    r.house.length ? el("div", { class: "rule-list" }, r.house.map((rule) => (editing === rule.id ? ruleForm(rule, "books") : ruleCard(rule, "books")))) : null,
    files.map((b) => el("div", { class: "house-file" },
      el("h4", {}, "From the file ", b.entries ? el("a", { href: `#rules/book/${b.id}`, text: b.title }) : el("span", { text: b.title })),
      el("ul", { class: "house-entries", id: `house-${b.id}` },
        el("li", { class: "muted small", text: b.entries ? "Opening…" : b.note || "Not read yet." })))),
    !count && !files.length && editing !== "new" ? el("p", { class: "muted note", text: r.can_edit
      ? "None yet. Add the rules your table plays by; the rules chat puts them above the books."
      : "None yet. The DM or an admin adds them here." }) : null);
  const current = books.filter(isCurrent), other = books.filter((b) => !isCurrent(b)), both = current.length && other.length;
  const shelf = el("section", { class: "rules-section" },
    el("h3", { class: "section-label" }, "Rulebooks", el("span", { class: "label-meta", text: books.length ? plural(books.length, "book") : "" })),
    books.length ? null : el("p", { class: "muted note", text: state.canEdit
      ? "No rulebooks yet. Put the PDFs in data/Books, then re-index in the Library." : "No rulebooks yet." }),
    both ? el("h4", { class: "shelf-label", text: "The rules we play by" }) : null,
    current.length ? el("div", { class: "tomes" }, current.map(bookTile)) : null,
    both ? el("h4", { class: "shelf-label", text: "Older editions and other books" }) : null,
    both ? el("p", { class: "muted note", text: "The rules chat goes by the 2024 books. It uses these for monsters, places and ideas, and says when it does." }) : null,
    other.length ? el("div", { class: "tomes" }, other.map(bookTile)) : null);
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    rulesHead("books", "Books & house rules", "The rules your table plays by, and the books behind them. Search them here, or ask the rules chat."),
    takeRulesNote(),
    searchBar("books", updateBookResults),
    bookPicks(r),
    el("div", { id: "rule-results", hidden: true }),
    el("div", { id: "rule-default", class: "rules-body" }, house, shelf)));
  for (const b of files.filter((f) => f.entries)) {
    loadBook(b.id).then((book) => {
      const list = document.getElementById(`house-${b.id}`);
      if (list) list.replaceChildren(...book.entries.map((e) => el("li", {},
        el("a", { href: `#rules/book/${b.id}/${e.n}`, dir: "auto", text: lastPart(e.heading) || "Introduction" }))));
    }).catch(() => {});
  }
  if (state.ruleQuery.trim()) updateBookResults();
}

// A rulebook on the shelf, like a cover: its name, its edition, and how much of it can be searched.
function bookTile(b) {
  const [name, edition] = splitTitle(b.title);
  const readable = b.entries > 0;
  const why = readable ? "" : !b.indexed ? (state.canEdit ? b.note : "Not read yet.")
    : state.canEdit ? b.note : "Can't be searched yet: it's a scanned book with no text in it.";
  return el(readable ? "a" : "div", { class: "tome" + (readable ? "" : " unread") + (isCurrent(b) ? " current" : ""),
    href: readable ? `#rules/book/${b.id}` : null },
    el("span", { class: "tome-name", dir: "auto", text: name }),
    edition ? el("span", { class: "tome-edition", text: edition }) : null,
    readable ? el("span", { class: "tome-count", text: plural(b.entries, "section") }) : el("span", { class: "tome-note", text: why }));
}

// What the Books page's search looks in: everything, or the books picked (any number of them).
function bookPicks(r) {
  const house = r.house.length || r.books.some((b) => b.house && b.entries);
  const choices = [...(house ? [["house", "House rules"]] : []),
    ...sortBooks(r.books.filter((b) => !b.house && b.entries)).map((b) => [b.id, b.title])];
  if (choices.length < 2) return null;
  const known = new Set(choices.map(([id]) => id));
  state.ruleBooks = state.ruleBooks.filter((id) => known.has(id));   // a book that's gone
  const row = el("div", { class: "cat-row book-picks", role: "group", "aria-label": "Search in" });
  const draw = () => row.replaceChildren(el("span", { class: "picks-label", text: "Search in" }),
    ...[["", "Everything"], ...choices].map(([id, title]) => {
      const on = id ? state.ruleBooks.includes(id) : !state.ruleBooks.length;
      return el("button", { class: "cat-chip" + (on ? " on" : ""), type: "button", "aria-pressed": String(on), dir: "auto",
        onclick: () => {
          state.ruleBooks = !id ? [] : on ? state.ruleBooks.filter((x) => x !== id) : [...state.ruleBooks, id];
          draw();
          updateBookResults();
        } }, title);
    }));
  draw();
  return row;
}

let searchSeq = 0;
async function updateBookResults() {
  const results = $("#rule-results"), fallback = $("#rule-default");
  if (!results) return;
  const q = state.ruleQuery.trim();
  results.hidden = !q; fallback.hidden = Boolean(q);
  if (!q) return;
  const books = state.rules.books;
  // the house rules are the ones added here ("house") and the house-rules files
  const ids = state.ruleBooks.flatMap((id) => (id === "house" ? ["house", ...books.filter((b) => b.house).map((b) => b.id)] : [id]));
  const names = state.ruleBooks.map((id) => (id === "house" ? "the house rules" : (books.find((b) => b.id === id) || {}).title)).filter(Boolean);
  const where = names.length ? ` in ${listOf(names)}` : "";
  const seq = ++searchSeq;
  results.replaceChildren(el("p", { class: "muted note", text: "Searching…" }));
  let res;
  try { res = await api(`/api/rules/search?page=books&q=${encodeURIComponent(q)}${ids.length ? `&books=${ids.join(",")}` : ""}`); }
  catch (e) { results.replaceChildren(el("p", { class: "note error", text: e.message })); return; }
  if (seq !== searchSeq) return;
  const n = res.results.length;
  results.replaceChildren(
    el("p", { class: "muted small", text: n ? `${plural(n, "result")}${n >= 60 ? " (the first 60)" : ""}${where} with every word. The rules chat searches by meaning.`
                                          : `Nothing${where} has all of those words. Try fewer${names.length ? " or more books" : ""}, or ask the rules chat: it searches by meaning.` }),
    el("div", { class: "rule-list" }, res.results.map((hit) => (hit.type === "rule" ? ruleCard(hit.rule, "books")
      : el("a", { class: "rule-hit", href: `#rules/book/${hit.book}/${hit.n}` },
          el("div", { class: "hit-where" }, el("span", { text: hit.book_title }), el("span", { class: "clock", text: hit.location })),
          el("div", { class: "hit-heading", dir: "auto", text: hit.heading ? hit.heading.split(" > ").join(" › ") : "(untitled)" }),
          el("div", { class: "hit-snippet", dir: "auto", text: hit.snippet }))))));
}

function matchesRule(rule, words, category) {
  if (category && rule.category !== category) return false;
  const text = [rule.title, rule.text, rule.quote, rule.category, rule.speaker, rule.kind].join(" ").toLowerCase();
  return words.every((w) => text.includes(w));
}

async function renderRulesSessions() {
  const r = state.rules;
  pageTitle("Rules from the sessions");
  let groups;
  try { groups = await loadRuleSessions(); }
  catch (e) {
    $("#profile").replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message })));
    return;
  }
  if (state.view.kind !== "rules" || state.view.page !== "sessions") return;
  const editing = state.editing;
  const categories = [...new Set(groups.flatMap((g) => g.rules.map((x) => x.category)).filter(Boolean))].sort();
  const list = el("div", { class: "rules-body" });
  const chips = el("div", { class: "cat-row" });
  const key = (g) => g.id || "loose";
  if (!groups.some((g) => key(g) === state.ruleSession)) state.ruleSession = "";
  const fill = () => {
    const words = state.ruleQuery.toLowerCase().split(/\s+/).filter(Boolean);
    const filtering = words.length || state.ruleCategory;
    chips.replaceChildren(...["", ...categories].map((c) => el("button", {
      class: "cat-chip" + (state.ruleCategory === c ? " on" : ""), type: "button", "aria-pressed": String(state.ruleCategory === c),
      onclick: () => { state.ruleCategory = c; fill(); } }, c || "All")));
    const shown = groups.filter((g) => !state.ruleSession || key(g) === state.ruleSession)
      .map((g) => ({ ...g, rules: g.rules.filter((x) => matchesRule(x, words, state.ruleCategory)) }))
      .filter((g) => g.rules.length || !filtering);
    list.replaceChildren(...(shown.length ? shown.map(sessionGroup)
      : [el("p", { class: "muted note", text: "No rule from the sessions matches that." })]));
  };
  fill();
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    rulesHead("sessions", "From the sessions", "Rulings the DM made, house rules decided and rules explained at the table, each with the moment it was said."),
    takeRulesNote(),
    extractBox(),
    el("div", { class: "rule-tools" }, searchBar("sessions", fill),
      groups.length > 1 ? toolPick("Session", [["", "All sessions"], ...groups.map((g) => [key(g), g.title])], state.ruleSession,
        (v) => { state.ruleSession = v; fill(); }) : null,
      r.can_edit && editing !== "new" ? el("button", { class: "btn", type: "button",
        onclick: () => { state.editing = "new"; renderRulesView(); } }, "Add a ruling") : null),
    editing === "new" ? ruleForm({}, "sessions") : null,
    categories.length ? chips : null,
    list));
  renderSessionIndex();
}

function sessionGroup(g) {
  const read = !g.id ? "" : g.total && g.done >= g.total
    ? `read${g.extracted ? ` ${g.extracted.slice(0, 10)}` : ""}${g.model ? ` by ${g.model.split(" (")[0]}` : ""}`
    : g.total ? `read ${g.done} of ${g.total} parts` : "not read yet";
  return el("section", { class: "rules-section", id: `rs-${g.id || "loose"}` },
    el("h3", { class: "section-label session-label" }, g.title, el("span", { class: "label-meta", text: [plural(g.rules.length, "rule"), read].filter(Boolean).join(" · ") })),
    g.rules.length ? el("div", { class: "rule-list" }, g.rules.map((x) => (state.editing === x.id ? ruleForm(x, "sessions") : ruleCard(x, "sessions"))))
      : el("p", { class: "muted note", text: g.total ? "No rules came up in this session." : "Not read for rules yet." }));
}

function extractBox() {
  const r = state.rules, x = r.extraction || {};
  const unread = r.sessions.filter((s) => !(s.batches_total && s.batches_done >= s.batches_total));
  const box = el("div", { class: "extract-box", id: "extract-box" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.found || 0, "rule")} found so far` }));
    pollExtraction();
    return box;
  }
  box.append(el("div", { class: "extract-line" },
    el("span", { class: "dot" + (unread.length ? "" : " ok") }),
    unread.length ? `${plural(unread.length, "session")} not read for rules yet.` : "Every session has been read for rules."));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  if (x.missed) box.append(el("p", { class: "note", text: x.missed }));
  else if (!x.error && x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.found || 0, "rule")}.` }));
  if (r.can_edit && unread.length) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, "Find the rules in them");
    start.addEventListener("click", () => confirmExtraction(box, start));
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: "The language model reads each transcript in parts, one call per part, and writes down every ruling, house rule and rule explained at the table." }));
  return box;
}

// It spends the day's LLM calls, so say how many first.
async function confirmExtraction(box, button) {
  button.disabled = true;
  let plan;
  try { plan = await api("/api/rules/extract", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dry_run: true }) }); }
  catch (e) { button.disabled = false; box.append(el("p", { class: "note error", text: e.message })); return; }
  const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
  const row = el("div", { class: "form-actions" }, go,
    el("button", { class: "btn", type: "button", onclick: () => refreshRules() }, "Cancel"),
    el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` }));
  button.parentNode.replaceWith(row);
  go.addEventListener("click", async () => {
    go.disabled = true;
    try { await api("/api/rules/extract", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); }
    catch (e) { state.rulesNote = { text: e.message, error: true }; }
    refreshRules();
  });
}

let extractTimer = null;
function pollExtraction() {
  clearTimeout(extractTimer);
  extractTimer = setTimeout(async () => {
    let x;
    try { x = await api("/api/rules/extract"); } catch (e) { pollExtraction(); return; }
    if (state.rules) state.rules.extraction = x;
    const here = state.view.kind === "rules" && state.view.page === "sessions";
    if (x.running) {
      if (here && $("#extract-box")) $("#extract-box").replaceWith(extractBox()); else pollExtraction();
    } else if (here) refreshRules();
    else { loadRules.reset(); loadRuleSessions.reset(); }
  }, 3000);
}

function renderSessionIndex() {
  const groups = state.ruleSessions || [];
  $("#appearances").replaceChildren(
    el("section", { class: "app-group" }, el("h3", { text: "Sessions" }),
      el("ol", { class: "mentions" }, groups.map((g) => el("li", { class: "doc-mention" },
        el("button", { class: "panel-link", type: "button", onclick: () => {
          closePanels();
          const target = document.getElementById(`rs-${g.id || "loose"}`);
          if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
        } }, g.title),
        el("span", { class: "muted small", text: plural(g.rules.length, "rule") }))))),
    el("p", { class: "cards-empty", text: "“Show the moment” on a rule opens the lines around it here." }));
}

async function showMoment(rule, back = renderSessionIndex) {
  // a page with no side panel (Places, Maps, ...) gets one for the moment; the next page sets it back
  if (app.classList.contains("bare")) {
    app.classList.remove("bare");
    $("#open-catalog").hidden = false;
    $("#appearances").hidden = false;
    $("#catalog-title").textContent = "Session moments";
  }
  openCatalog();
  const box = $("#appearances");
  box.replaceChildren(el("p", { class: "cards-empty", text: "Opening the moment…" }));
  let m;
  try { m = await api(`/api/rules/moment?session=${encodeURIComponent(rule.session)}&at=${rule.at}`); }
  catch (e) { box.replaceChildren(el("div", { class: "error-box", role: "alert", text: e.message })); return; }
  let here = null;
  const items = m.lines.map((line) => {
    const slot = el("div", { class: "fix-slot" });
    const add = state.status && state.status.lore ? el("button", { class: "add-line", type: "button", title: "Add this to a page", "aria-label": "Add this line to a page",
      onclick: async () => {
        if (slot.firstChild) { slot.replaceChildren(); return; }
        slot.append(await targetPicker({ text: `${rule.title || ""} ${line.text}`, npcs: rule.npc ? [rule.npc] : [],
          intro: "Add this line to the page it belongs on, as a suggestion you can still change:",
          onPick: (target) => writeUp({ ...target, append: quoteLine(line.speaker, line.clock, line.text, m.title), source: `${m.title}, ${line.clock}` }),
          onCancel: () => slot.replaceChildren() }));
      } }, "+") : null;
    const li = el("li", { class: "mention" },
      el("span", { class: "clock", text: line.clock }),
      el("div", {}, el("span", { class: "speaker", text: line.speaker }), el("span", { class: "line", dir: "auto", text: line.text }), slot),
      add);
    if (!here && line.start_s >= rule.at - 0.5) { here = li; li.classList.add("here"); }
    return li;
  });
  box.replaceChildren(el("section", { class: "app-group" },
    el("h3", { text: m.title }),
    el("div", { class: "app-stats", text: `Around ${m.clock} · ${rule.title || "the rule"}` }),
    items.length ? el("ol", { class: "mentions" }, items) : el("p", { class: "cards-empty", text: "No lines there any more." }),
    back ? el("button", { class: "link-btn", type: "button", onclick: back }, "All sessions") : null));
  if (here) here.scrollIntoView({ block: "center" });
}

// A book's contents, by its first heading (the chapter); each rule indented by depth.
function chapters(book) {
  const out = [];
  for (const e of book.entries) {
    const path = e.heading ? e.heading.split(" > ") : [];
    const name = path[0] || "Front matter";
    if (!out.length || out[out.length - 1].name !== name) out.push({ name, entries: [] });
    out[out.length - 1].entries.push({ ...e, path });
  }
  return out;
}

function contentsList(book, groups, current, compact) {
  return groups.map((ch) => {
    const open = current != null ? ch.entries.some((e) => e.n === current) : groups.length <= 2;
    return el("details", { class: "contents-group", open },
      el("summary", {}, el("span", { dir: "auto", text: ch.name }), el("span", { class: "label-meta", text: ch.entries.length })),
      el("ol", { class: "contents-list" + (compact ? " compact" : "") }, ch.entries.map((e) => el("li", {},
        el("a", { href: `#rules/book/${book.id}/${e.n}`, class: e.n === current ? "active" : null, "aria-current": e.n === current ? "page" : null,
                  style: `padding-inline-start:${8 + Math.max(0, e.path.length - 2) * 14}px` },
          el("span", { dir: "auto", text: e.path.length > 1 ? e.path[e.path.length - 1] : "Introduction" }),
          el("span", { class: "clock", text: e.location.replace(/^pp?\. /, "") }))))));
  });
}

async function renderBook(id, n) {
  const box = $("#profile");
  let book;
  try { book = await loadBook(id); }
  catch (e) {
    box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }),
      el("a", { href: "#rules", text: "All rulebooks" })));
    return;
  }
  if (state.view.kind !== "book" || state.view.id !== id) return;
  const groups = chapters(book);
  $("#appearances").replaceChildren(el("nav", { class: "app-group contents", "aria-label": "Contents" },
    el("h3", {}, el("a", { href: `#rules/book/${id}`, text: book.title })), contentsList(book, groups, n, true)));
  const current = $("#appearances a.active");
  if (current) current.scrollIntoView({ block: "center" });

  if (n == null) {
    pageTitle(book.title);
    box.replaceChildren(el("div", { class: "profile-inner" },
      el("header", { class: "page-head" },
        el("a", { class: "eyebrow", href: "#rules", text: "Rulebooks" }),
        el("h2", { text: book.title }),
        el("div", { class: "facts" }, el("span", { class: "chip", text: plural(book.entries.length, book.kind === "pdf" ? "section" : "rule") }),
          el("span", { class: "chip", text: plural(groups.length, "chapter") }))),
      el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
        [`What are the most important rules in ${book.title}?`, `What in ${book.title} matters most for our campaign?`]
          .map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q, "rules") }, q))),
      el("section", { class: "contents-page" }, contentsList(book, groups, null, false))));
    return;
  }
  box.replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted", text: "Opening the rule…" })));
  let entry;
  try { entry = await api(`/api/rules/books/${encodeURIComponent(id)}/${n}`); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "book" || state.view.id !== id || state.view.n !== n) return;
  const path = entry.heading ? entry.heading.split(" > ") : [];
  const title = path.length ? path[path.length - 1] : `${book.title}, ${entry.location}`;
  pageTitle(title);
  const step = (side, label) => (side ? el("a", { class: "btn", href: `#rules/book/${id}/${side.n}` },
    label === "←" ? `← ${lastPart(side.heading) || "Before"}` : `${lastPart(side.heading) || "Next"} →`) : el("span"));
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("a", { class: "eyebrow", href: `#rules/book/${id}`, text: book.title }),
      el("h2", { dir: "auto", text: title }),
      path.length > 1 ? el("div", { class: "entry-path", dir: "auto", text: path.slice(0, -1).join(" › ") }) : null,
      el("div", { class: "facts" }, el("span", { class: "chip", text: entry.location }),
        el("span", { class: "chip", text: plural(entry.text.split(/\s+/).filter(Boolean).length, "word") }))),
    el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
      [`How does ${title} work?`, `Has ${title} come up in our sessions?`]
        .map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q, "rules") }, q))),
    el("article", { class: "sheet-text entry-text" }, renderBlocks(reflow(entry.text))),
    el("nav", { class: "comic-nav" }, step(entry.prev, "←"), step(entry.next, "→"))));
}

function renderRulesView() {
  const v = state.view;
  if (v.kind === "book") return renderBook(v.id, v.n);
  if (v.kind !== "rules") return null;
  return v.page === "sessions" ? renderRulesSessions() : renderRulesBooks();
}

// After a change: ask the server again and draw the page where it was.
async function refreshRules() {
  loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset();
  const top = $("#profile").scrollTop;
  await loadRules();
  await renderRulesView();
  $("#profile").scrollTop = top;
}
