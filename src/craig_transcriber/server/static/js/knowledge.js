"use strict";

/* Knowledge: what the AI found in a session, what it asks, and what it would record. Nothing goes on the
   site until someone approves it here and presses Put in (server/api/knowledge.py). */

const mayKnow = () => Boolean(state.status && (state.status.can || []).includes("knowledge"));
// what's typed and which folds are open, kept while the page redraws itself
const know = { drafts: {}, open: new Set(), timer: null, editing: null, section: "", query: "", jump: null, seq: 0 };

const KNOW_STATE = { new: "Not read yet", reading: "Partly read", sorting: "Read, not all sorted", ready: "Read", changed: "Its lines changed since it was read" };
const KNOW_SURE = { fact: "Fact", belief: "Belief", rumor: "Rumor", theory: "Theory", speculation: "Speculation" };
const KNOW_ASKS = { gap: "Missing", unclear: "Unclear", unresolved: "Left open", conflict: "Contradiction" };
const KNOW_KIND = { character: "Character", npc: "NPC", place: "Place", item: "Item", event: "Event", relationship: "Relationship",
  discovery: "Discovery", development: "Development", deal: "Deal", unresolved: "Left open", plan: "Plan", progress: "Progress" };
const KNOW_DO = { new: "New plan", done: "Step done", steps: "New steps", note: "Progress note", status: "New status" };
const knowUrl = (...parts) => `/api/knowledge/${parts.map(encodeURIComponent).join("/")}`;

// Folds that stay as they were left when the page redraws
function knowFold(id, summary, ...inside) {
  const d = el("details", { class: "know-fold", open: know.open.has(id) }, el("summary", {}, summary), inside);
  d.addEventListener("toggle", () => { if (d.isConnected) { if (d.open) know.open.add(id); else know.open.delete(id); } });
  return d;
}

function knowJob(s) {
  const j = s.job;
  if (!j) return null;
  if (j.running) return el("p", { class: "know-job", role: "status", text: (j.step === "reading" ? `Reading the session: part ${j.done + 1} of ${j.of}, twice.`
    : j.step === "sorting" ? `Comparing it with the site: ${j.done + 1} of ${j.of}.` : "Waiting for its turn…")
    + (j.waiting ? ` Google is busy: trying again in ${j.waiting} seconds.` : "") + " You can leave this page; it goes on." });
  return j.error ? el("p", { class: "note error", role: "alert", text: j.error }) : null;
}

const knowCalls = (s) => `${s.exact ? "" : "about "}${plural(s.calls, "AI call")}`;

// Read, go on, or read again: each says what it costs first
function knowRead(s, done) {
  if (s.job && s.job.running) return null;
  const go = async (again) => {
    try { await api(`${knowUrl(s.session, "read")}${again ? "?again=true" : ""}`, { method: "POST" }); }
    catch (e) { state.loreNote = { text: e.message, error: true }; }
    done();
  };
  if (s.state === "ready") return null;
  const label = { new: "Read this session", reading: "Go on", sorting: "Go on", changed: "Read it again" }[s.state];
  return confirmButton(el("button", { class: "btn btn-primary", type: "button", title: `It takes ${knowCalls(s)}` }, `${label} (${knowCalls(s)})`),
    `Use ${knowCalls(s)}?`, () => go(false));
}

async function renderKnowledge() {
  const v = state.view, box = $("#profile");
  clearTimeout(know.timer);
  pageTitle("Knowledge");
  let data;
  try { data = await api(v.id ? knowUrl(v.id) : "/api/knowledge"); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view !== v) return;
  drawKnowledge(data);
}

function drawKnowledge(data) {
  const v = state.view, box = $("#profile"), top = box.scrollTop;
  if (v.kind !== "knowledge") return;
  box.replaceChildren(v.id ? knowSession(data) : knowList(data));
  box.scrollTop = top;
  const to = v.id && know.jump && [...box.querySelectorAll("[data-id]")].find((x) => x.dataset.id === know.jump);
  know.jump = null;
  if (to) {
    for (let d = to.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
    to.scrollIntoView({ block: "center" });
  }
  clearTimeout(know.timer);
  const running = v.id ? data.job && data.job.running : data.sessions.some((s) => s.job && s.job.running);
  if (running) know.timer = setTimeout(async () => {
    // a line being typed isn't drawn over: it waits for the next look
    const typing = document.activeElement && document.activeElement.closest("#profile textarea, #profile input");
    if (state.view === v && !typing) renderKnowledge();
    else if (state.view === v) drawLater(v);
  }, 3000);
}

function drawLater(v) { know.timer = setTimeout(() => { if (state.view === v) (document.activeElement && document.activeElement.closest("#profile textarea, #profile input") ? drawLater(v) : renderKnowledge()); }, 3000); }

/* ------------------------------------------------------------ the search */

const KNOW_STATUS = { open: "Not answered", answered: "Answered", confirmed: "Confirmed", rejected: "Rejected", unknown: "Unknown on purpose",
  skipped: "Still unresolved", settled: "Settled", pending: "Waiting for review", approved: "Approved, not in yet", applied: "On the site" };

function knowHit(s, h) {
  const go = el("a", { href: `#knowledge/${encodeURIComponent(s.session)}`, dir: "auto", text: h.title, onclick: () => { know.jump = h.id; know.section = ""; } });
  const about = h.type === "finding" ? [KNOW_KIND[h.kind], KNOW_SURE[h.certainty] + (h.said_by ? ` (${h.said_by})` : ""), h.known_by.length && `known by ${listOf(h.known_by)}`, h.note || h.clock]
    : [h.type === "question" ? "Question" : "Change", KNOW_STATUS[h.status], h.certainty && h.certainty !== "fact" && KNOW_SURE[h.certainty]];
  return el("li", {}, h.type === "finding" ? el("b", { dir: "auto", text: h.title }) : go,
    el("span", { class: "muted small", text: ` ${about.filter(Boolean).join(" · ")} ` }),
    h.recording && !h.unsure ? el("button", { class: "link-btn", type: "button", onclick: () => showMoment({ session: h.recording, at: h.at, title: h.text.slice(0, 80) }, null) }, "Show the moment") : null,
    h.unsure ? el("span", { class: "change-tag warn", text: "Not found in the transcript" }) : null,
    h.text ? el("p", { dir: "auto", text: h.text }) : null);
}

// The box, and under it what it finds in place of the sessions (`rest`)
function knowSearch(rest) {
  const out = el("div", { class: "know-results", "aria-live": "polite" });
  const input = el("input", { type: "search", class: "rule-search-input", value: know.query, dir: "auto", "aria-label": "Search what the AI found, asked and proposed",
    placeholder: "Search every session read: a name, a place, a word…" });
  let timer;
  const run = async () => {
    const q = know.query.trim(), seq = ++know.seq;
    rest.hidden = q.length >= 2;
    if (q.length < 2) { out.replaceChildren(); return; }
    let r;
    try { r = await api(`/api/knowledge/search?q=${encodeURIComponent(q)}`); }
    catch (e) { if (seq === know.seq) out.replaceChildren(el("p", { class: "note error", text: e.message })); return; }
    if (seq !== know.seq) return;
    const shown = r.sessions.reduce((n, s) => n + s.hits.length, 0);
    out.replaceChildren(el("p", { class: "muted small", text: r.total ? `${plural(r.total, "result")}${shown < r.total ? `, the newest ${shown} shown` : ""}.` : "Nothing in the sessions read so far." }),
      ...r.sessions.map((s) => el("section", { class: "know-section" }, el("h4", { dir: "auto", text: s.title }), el("ul", { class: "know-lines" }, s.hits.map((h) => knowHit(s, h))))));
  };
  input.addEventListener("input", () => { know.query = input.value; clearTimeout(timer); timer = setTimeout(run, 200); });
  if (know.query) run();
  return [input, out];
}

/* ---------------------------------------------------------- the sessions */

function knowList(data) {
  const row = (s) => {
    const bits = [s.open && plural(s.open, "question"), s.waiting && `${plural(s.waiting, "change")} to review`,
      s.approved && `${s.approved} approved, not in yet`, s.applied && `${s.applied} put in`].filter(Boolean);
    return el("li", { class: "rule-card know-row" },
      el("div", { class: "rule-head" }, el("a", { class: "sugg-target", href: `#knowledge/${encodeURIComponent(s.session)}`, dir: "auto", text: s.title }),
        el("span", { class: "change-tag" + (s.state === "changed" ? " warn" : ""), text: KNOW_STATE[s.state] })),
      bits.length ? el("p", { class: "muted small", text: bits.join(" · ") }) : null, knowJob(s),
      el("div", { class: "form-actions" }, s.state === "new" ? null : el("a", { class: "btn", href: `#knowledge/${encodeURIComponent(s.session)}`, text: "Open" }),
        knowRead(s, renderKnowledge)));
  };
  const open = data.unresolved;
  const rest = el("div", { class: "know-rest" },
    open.length ? knowFold("unresolved", `Still unresolved (${open.length})`, el("ul", { class: "know-lines" }, open.map((q) => el("li", {},
      el("a", { href: `#knowledge/${encodeURIComponent(q.session)}`, dir: "auto", text: q.ask }), el("span", { class: "muted small", text: ` ${q.title}` }))))) : null,
    data.sessions.length ? el("ol", { class: "rule-list know-sessions" }, data.sessions.map(row)) : el("p", { class: "muted note", text: "No sessions yet." }));
  return el("div", { class: "profile-inner knowledge" },
    el("header", { class: "page-head" }, el("div", { class: "eyebrow", text: "Chronicle" }), el("h2", { text: "Knowledge" }),
      el("p", { class: "muted", text: "The AI reads a whole session, asks about what's unclear or doesn't fit, and proposes what the site should record. You answer and decide: nothing goes in without you." })),
    takeLoreNote(), data.sessions.some((s) => s.state !== "new") ? knowSearch(rest) : null, rest);
}

/* ----------------------------------------------------------- one session */

async function knowSend(url, method, body, said) {
  try {
    const data = await api(url, body === undefined ? { method } : jsonBody(method, body));
    if (said) state.loreNote = { text: typeof said === "function" ? said(data) : said, error: Boolean(data.failed) };
    drawKnowledge(data);
    return true;
  } catch (e) {
    state.loreNote = { text: e.message, error: true };
    await renderKnowledge();
    return false;
  }
}

// Where it comes from: the line of the transcript, and the way there
function knowEvidence(list) {
  if (!list.length) return null;
  return el("ul", { class: "know-evidence" }, list.slice(0, 6).map((e) => el("li", {},
    e.quote ? el("q", { dir: "auto", text: e.quote }) : null,
    el("span", { class: "muted small" }, [e.speaker, e.note || e.clock].filter(Boolean).join(", ")),
    e.recording && !e.unsure ? el("button", { class: "link-btn", type: "button", onclick: () => showMoment({ session: e.recording, at: e.at, title: e.text.slice(0, 80) }, null) }, "Show the moment") : null,
    el("p", { class: "small", dir: "auto", text: e.text }))));
}

function knowQuestion(d, q) {
  const send = (body) => knowSend(knowUrl(d.session, "questions", q.id), "POST", body).then((ok) => { if (ok) delete know.drafts[q.id]; });
  const head = el("div", { class: "rule-head" }, el("span", { class: "change-tag" + (q.kind === "conflict" ? " warn" : ""), text: KNOW_ASKS[q.kind] }),
    q.record ? el("span", { class: "muted small", dir: "auto", text: `About ${q.record.name}` }) : null,
    q.side === "plans" ? el("span", { class: "change-tag", text: "Plans: the DM doesn't see this" }) : null);
  const card = el("article", { class: "rule-card know-question", "data-id": q.id }, head, el("h4", { class: "know-ask", dir: "auto", text: q.ask }));
  if (q.status !== "open") {
    const said = { answered: "You answered", confirmed: "Confirmed", rejected: "The AI's reading is wrong", unknown: "Unknown on purpose", skipped: "Skipped: still unresolved", settled: "Settled" }[q.status];
    card.append(el("p", { class: "sugg-reply", dir: "auto", text: `${said}${q.answer.text ? `: ${q.answer.text}` : "."}${q.answer.by ? ` (${q.answer.by})` : ""}` }),
      el("div", { class: "form-actions" }, el("button", { class: "btn", type: "button", onclick: () => send({ do: "reopen" }) }, "Take it back")));
    return card;
  }
  const text = el("textarea", { dir: "auto", rows: 2, maxlength: 2000, "aria-label": "Your answer", placeholder: "Your answer, in your own words" });
  text.value = know.drafts[q.id] || "";
  text.addEventListener("input", () => { know.drafts[q.id] = text.value; });
  const answer = el("button", { class: "btn btn-primary", type: "button", onclick: () => (text.value.trim() ? send({ do: "answer", text: text.value }) : text.focus()) }, "Answer");
  card.append(
    q.why ? el("p", { dir: "auto" }, el("b", { text: "Why it asks: " }), q.why) : "",
    q.needed ? el("p", { dir: "auto" }, el("b", { text: "What it needs: " }), q.needed) : "",
    knowEvidence(q.evidence) || "",
    q.options.length ? el("div", { class: "know-options" }, el("span", { class: "muted small", text: "Is it one of these?" }),
      q.options.map((o, n) => el("button", { class: "know-option", type: "button", dir: "auto", title: "Confirm this one", onclick: () => send({ do: "confirm", choice: n, text: text.value }) },
        o, n === 0 && q.reading ? el("span", { class: "muted small", text: q.kind === "conflict" ? " (what this session says)" : " (the AI's reading)" }) : null))) : "",
    text,
    el("div", { class: "form-actions" }, answer,
      q.reading ? el("button", { class: "btn", type: "button", title: "With what's right, if you write it above", onclick: () => send({ do: "reject", text: text.value }) }, "The AI's reading is wrong") : null,
      el("button", { class: "btn", type: "button", title: "A mystery on purpose: it isn't asked again, and no guess is recorded", onclick: () => send({ do: "unknown" }) }, "Unknown on purpose"),
      el("button", { class: "btn", type: "button", title: "It stays on the list of what's unresolved", onclick: () => send({ do: "skip" }) }, "Skip")));
  return card;
}

const planLines = (f, d) => [f.title && ["Title", f.title], "text" in f && f.text && ["The plan", f.text], f.category && ["Category", d.categories[f.category]],
  f.status && ["Status", d.statuses[f.status]], f.steps && f.steps.length && ["Steps", f.steps.map((s, n) => `${n + 1}. ${s.text}${s.who ? ` (${s.who})` : ""}`).join("\n")]].filter(Boolean);

function knowProposal(d, p) {
  const url = (...x) => knowUrl(d.session, "proposals", p.id, ...x), lore = p.side === "lore", labels = lore ? d.fields[p.kind === "fact" ? "note" : p.kind] || {} : {};
  const isNew = lore ? !p.target && p.kind !== "fact" : p.action === "new";
  const what = !lore ? KNOW_DO[p.action] : p.kind === "fact" ? "What happened" : isNew ? `New ${p.kind === "npc" ? "NPC" : (p.topic || "note").toLowerCase()}` : "Change";
  const card = el("article", { class: `rule-card sugg know-proposal ${p.status}`, "data-id": p.id },
    el("div", { class: "rule-head" }, el("span", { class: `rule-kind ${lore ? "house" : "ruling"}`, text: what }), el("span", { class: "sugg-target", dir: "auto", text: p.name }),
      p.certainty !== "fact" ? el("span", { class: "change-tag warn", text: KNOW_SURE[p.certainty] }) : null,
      p.known_by.length ? el("span", { class: "change-tag", dir: "auto", text: `Known by ${listOf(p.known_by)}` }) : null,
      el("span", { class: `sugg-status ${{ approved: "accepted", applied: "accepted", rejected: "declined" }[p.status] || "pending"}`,
        text: { pending: "Waiting for you", approved: "Approved", rejected: "Rejected", applied: "In" }[p.status] })),
    p.why ? el("p", { class: "sugg-why", dir: "auto" }, el("span", { class: "sugg-why-label", text: "Why: " }), p.why) : "");
  if (p.status === "applied") {
    card.append(el("p", { class: "sugg-reply" }, `${p.result.said} (${p.applied_by || "this computer"}, ${p.applied}) `, p.result.link ? el("a", { href: p.result.link, text: "Open it" }) : ""));
    return card;
  }
  if (know.editing === p.id) { card.append(knowEditor(d, p, labels, url)); return card; }
  if (lore) {
    const keys = Object.keys(p.after).filter((k) => p.after[k] && !(isNew && (k === "name" || k === "title")));
    card.append(el("div", { class: "changes" }, keys.map((k) => el("section", { class: "change" }, el("h4", { class: "change-label", text: p.kind === "fact" ? "Settled fact" : labels[k] || k }), diffView(p.before[k] || "", p.after[k], k)))));
  } else {
    if (p.step) card.append(el("p", { class: "know-step", dir: "auto", text: `✓ ${p.step.text}` }));
    card.append(el("dl", { class: "know-plan" }, planLines(p.action === "new" ? p.fields : { ...p.fields, title: "" }, d).flatMap(([k, v]) => [el("dt", { text: k === "The plan" && p.action === "note" ? "Note" : k }), el("dd", { dir: "auto", text: v })])));
    if (p.action === "new") {
      const mine = el("input", { type: "checkbox" });
      mine.checked = p.guild;
      mine.addEventListener("change", () => knowSend(url(), "PUT", { guild: mine.checked }));
      card.append(el("label", { class: "know-guild" }, mine, " For the guild (else it becomes one of your own plans)"));
    }
  }
  if ((p.near || []).length) card.append(el("p", { class: "note", text: `The site has ${listOf(p.near)}. If it's the same, reject this and change that page.` }));
  if (p.stale) card.append(el("p", { class: "note error", text: p.stale }));
  if (p.error) card.append(el("p", { class: "note error", text: `It didn't go in: ${p.error}` }));
  if (p.answers.length) card.append(el("p", { class: "muted small", text: `From ${plural(p.answers.length, "answer")} of yours, too.` }));
  card.append(knowFold(`from-${p.id}`, "Where it comes from", knowEvidence(p.evidence) || el("p", { class: "muted small", text: "Your answers." }), p.answers.length ? el("ul", { class: "know-lines" }, p.answers.map((a) => el("li", { dir: "auto", text: a }))) : null));
  if (p.held.length) card.append(el("p", { class: "muted small", text: "It rests on a question that's still open: answer that first (or skip it)." }));
  const decide = (how) => knowSend(url(how), "POST");
  card.append(el("div", { class: "form-actions" }, p.status === "pending" ? [
    el("button", { class: "btn btn-primary", type: "button", disabled: Boolean(p.held.length || p.stale), onclick: () => decide("approve") }, "Approve"),
    p.action === "done" ? null : el("button", { class: "btn", type: "button", onclick: () => { know.editing = p.id; drawKnowledge(d); } }, "Change it"),
    el("button", { class: "btn", type: "button", onclick: () => decide("reject") }, "Reject")]
    : el("button", { class: "btn", type: "button", onclick: () => decide("reopen") }, "Take it back")));
  return card;
}

// The whole of each field, as it will read
function knowEditor(d, p, labels, url) {
  const lore = p.side === "lore", form = el("form", { class: "know-form" }), boxes = {};
  const add = (key, label, value, long = true) => {
    const x = el(long ? "textarea" : "input", { dir: "auto", rows: long ? Math.min(14, Math.max(2, Math.ceil(value.length / 70))) : null });
    x.value = value;
    boxes[key] = x;
    form.append(el("label", { class: "field" }, el("span", { text: label }), x));
  };
  const pick = (key, label, value, from) => {
    boxes[key] = el("select", {}, Object.entries(from).map(([v, t]) => el("option", { value: v, selected: v === value }, t)));
    form.append(el("label", { class: "field" }, el("span", { text: label }), boxes[key]));
  };
  if (lore) for (const [k, v] of Object.entries(p.after)) {
    if (k === "topic") continue;
    add(k, p.kind === "fact" ? "Settled fact" : labels[k] || k, v, LONG_FIELDS.has(k));
  } else {
    const f = p.fields;
    if ("title" in f) add("title", "Title", f.title, false);
    if ("text" in f) add("text", p.action === "note" ? "Note" : "The plan", f.text);
    if ("category" in f) pick("category", "Category", f.category, { "": "Unsorted", ...d.categories });
    if ("status" in f) pick("status", "Status", f.status, d.statuses);
    if ("steps" in f) add("steps", "Steps, one per line; who does it after a | (Scout the gate | Kael)", f.steps.map((s) => s.text.replace(/\n/g, " ") + (s.who ? ` | ${s.who}` : "")).join("\n"));
  }
  form.append(el("div", { class: "form-actions" }, el("button", { class: "btn btn-primary", type: "submit" }, "Save the change"),
    el("button", { class: "btn", type: "button", onclick: () => { know.editing = null; drawKnowledge(d); } }, "Cancel"), el("span", { class: "form-note", role: "status" })));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = Object.fromEntries(Object.entries(boxes).map(([k, x]) => [k, x.value]));
    if (lore && p.after.topic) out.topic = p.after.topic;
    if ("steps" in out) out.steps = out.steps.split("\n").filter((l) => l.trim()).map((l) => { const [text, who = ""] = l.split("|"); return { text: text.trim(), who: who.trim() }; });
    try {
      const data = await api(url(), jsonBody("PUT", lore ? { fields: out } : { plan: out }));
      know.editing = null;
      drawKnowledge(data);
    } catch (err) { const note = form.querySelector(".form-note"); note.textContent = err.message; note.classList.add("error"); }
  });
  return form;
}

function knowFindings(d, list) {
  const link = (r) => (r.kind === "character" ? `#${r.target}` : r.kind === "npc" ? `#npcs/${r.target}` : itemNote(r.target) ? "#items" : "#places");
  return el("ul", { class: "know-lines" }, list.map((f) => el("li", {},
    el("span", { class: "muted small", text: `${KNOW_KIND[f.kind]} · ${KNOW_SURE[f.certainty]}${f.said_by ? ` (${f.said_by})` : ""}${f.known_by.length ? ` · known by ${listOf(f.known_by)}` : ""} · ${f.note || f.clock} ` }),
    el("b", { dir: "auto", text: `${f.subject}: ` }), el("span", { dir: "auto", text: f.text }),
    f.record ? el("a", { class: "small", href: link(f.record), text: ` On ${f.record.name}'s page` }) : null,
    f.unsure ? el("span", { class: "change-tag warn", text: "Not found in the transcript" }) : null)));
}

function knowSession(d) {
  const open = d.questions.filter((q) => q.status === "open").sort((a, b) => b.weight - a.weight);
  const clashes = open.filter((q) => q.kind === "conflict"), asks = open.filter((q) => q.kind !== "conflict");
  const dealt = d.questions.filter((q) => q.status !== "open");
  const running = d.job && d.job.running;
  const section = (title, about, ...inside) => el("section", { class: "sugg-section" }, el("h3", { class: "section-label" }, title), about ? el("p", { class: "muted small", text: about }) : null, inside.flat());
  const live = d.proposals.filter((p) => ["pending", "approved"].includes(p.status)), decided = d.proposals.filter((p) => !live.includes(p));
  const names = Object.keys(d.sections).filter((k) => live.some((p) => p.section === k));
  if (!names.includes(know.section)) know.section = "";
  const chips = names.length > 1 ? el("div", { class: "cat-row" }, ["", ...names].map((k) => el("button", { class: "cat-chip" + (know.section === k ? " on" : ""), type: "button", "aria-pressed": String(know.section === k),
    onclick: () => { know.section = k; drawKnowledge(d); } }, `${k ? d.sections[k] : "Everything"} (${k ? live.filter((p) => p.section === k).length : live.length})`))) : null;
  const known = d.findings.filter((f) => f.use === "known"), left = d.findings.filter((f) => !f.use);
  const again = d.state === "ready" && !running && d.fresh ? el("div", { class: "know-again" },
    el("p", { text: `${plural(d.fresh, "answer")} since the AI last looked. It reads what they touch again, with them: some questions may go, some may come, and the changes below follow.` }),
    el("button", { class: "btn btn-primary", type: "button", onclick: () => knowSend(knowUrl(d.session, "sort"), "POST") }, "Look again with the answers")) : null;
  const drops = Object.entries(d.dropped);
  return el("div", { class: "profile-inner knowledge" },
    el("header", { class: "page-head" }, el("a", { class: "eyebrow", href: "#knowledge", text: "Knowledge" }), el("h2", { dir: "auto", text: d.title }),
      el("p", { class: "muted", text: d.state === "ready" ? `Read by ${d.model}, ${plural(d.rounds.length, "round")}: ${plural(d.findings.length, "finding")}, ${plural(open.length, "open question")}, ${plural(live.length, "change")} to review.` : KNOW_STATE[d.state] + "." })),
    takeLoreNote(), knowJob(d),
    el("div", { class: "form-actions" }, knowRead(d, renderKnowledge)),
    d.missed ? el("p", { class: "note error", text: `The AI's answer for ${plural(d.missed, "part")} of this session couldn't be read, so what's in there is missing. Read it again to try once more.` }) : null,
    clashes.length ? section("Contradictions", "What this session says against what the site has. Neither side is changed until you say which is right.", el("div", { class: "rule-list" }, clashes.map((q) => knowQuestion(d, q)))) : null,
    asks.length ? section(`Questions (${asks.length})`, "Answer what you can. What you skip stays on the list of what's unresolved, for the next sessions.", el("div", { class: "rule-list" }, asks.map((q) => knowQuestion(d, q)))) : null,
    again,
    dealt.length ? knowFold("dealt", `Questions dealt with (${dealt.length})`, el("div", { class: "rule-list" }, dealt.map((q) => knowQuestion(d, q)))) : null,
    d.earlier.length ? knowFold("earlier", `Unresolved from earlier sessions (${d.earlier.length})`, el("ul", { class: "know-lines" }, d.earlier.map((q) => el("li", {}, el("a", { href: `#knowledge/${encodeURIComponent(q.session)}`, dir: "auto", text: q.ask }), el("span", { class: "muted small", text: ` ${q.title}` }))))) : null,
    live.length ? section("Review the changes", "What the site would record. Approve, change or reject each one; only the approved ones go in, when you press the button.", chips,
      Object.keys(d.sections).filter((k) => names.includes(k) && (!know.section || know.section === k)).map((k) => el("div", { class: "know-section" }, el("h4", { text: d.sections[k] }),
        el("div", { class: "rule-list" }, live.filter((p) => p.section === k).map((p) => knowProposal(d, p)))))) : null,
    d.approved ? el("div", { class: "know-apply" }, el("span", { text: `${plural(d.approved, "change")} approved${d.waiting ? `, ${d.waiting} still waiting` : ""}.` }),
      el("button", { class: "btn btn-primary", type: "button", onclick: async (e) => {
        e.currentTarget.disabled = true;
        await knowSend(knowUrl(d.session, "apply"), "POST", undefined, (r) => `${plural(r.done, "change")} put in.${r.failed ? ` ${r.failed} couldn't go in: see why on each.` : ""}${r.note ? ` ${r.note}` : ""}`);
        loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
        refreshStatus();
      } }, `Put in ${d.approved === 1 ? "it" : `the ${d.approved}`}`)) : null,
    decided.length ? knowFold("decided", `Put in or rejected (${decided.length})`, el("div", { class: "rule-list" }, decided.map((p) => knowProposal(d, p)))) : null,
    known.length ? knowFold("known", `Stays as it is: the site says it already (${known.length})`, knowFindings(d, known)) : null,
    left.length ? knowFold("left", `Found, and nothing proposed for it (${left.length})`, knowFindings(d, left)) : null,
    d.findings.length ? knowFold("all", `Everything it found (${d.findings.length})`, knowFindings(d, d.findings)) : null,
    drops.length ? knowFold("dropped", "Left out of the AI's answers", el("ul", { class: "know-lines" }, drops.map(([why, n]) => el("li", { text: `${n} × ${why}` })))) : null,
    d.state === "ready" && !running ? el("div", { class: "form-actions" }, confirmButton(el("button", { class: "btn", type: "button" }, "Read the session again from the start"), "All of it again?", () =>
      knowSend(`${knowUrl(d.session, "read")}?again=true`, "POST"))) : null);
}
