"use strict";

/* Comics. */

/* ----------------------------------------------------------------- comics */

const loadComics = once(async () => {
  try { takeComics(await api("/api/comics")); state.comicsError = null; }
  catch (e) { state.comics = []; state.comicsError = e.message; }
  renderPartyList();
  return state.comics;
});

function takeComics(r) { state.comics = r.comics; state.comicsMax = r.max_mb || 50; }
// The ones to show off: a draft is only on the Comics page, for those who make them
const finishedComics = () => (state.comics || []).filter((m) => !m.draft);
// (a site not restarted since writer.js came has neither the page nor the privilege)
const canWrite = () => Boolean(window.renderWriter && can("write_comics"));

// A comic's details, for the add form and the change box.
function comicFields(m = {}) {
  const title = el("input", { type: "text", maxlength: 120, dir: "auto", value: m.title || "", placeholder: "Its title", "aria-label": "Title" });
  const date = el("input", { type: "date", value: m.date || "", "aria-label": "Date" });
  const summary = el("textarea", { rows: 3, dir: "auto", maxlength: 2000, placeholder: "What happens in it, in a sentence or two.", "aria-label": "Summary" });
  summary.value = m.summary || "";
  const had = new Set((m.characters || []).map((c) => c.id || c.name));
  const roster = state.party ? state.party.characters : [];
  // a name in comic.toml the roster doesn't know stays, ticked
  const others = (m.characters || []).filter((c) => !c.id).map((c) => ({ id: c.name, name: c.name }));
  const ticks = [...roster, ...others].map((c) => {
    const box = el("input", { type: "checkbox", value: c.name, checked: had.has(c.id) });
    return el("label", { class: "check-chip" }, box, c.name);
  });
  const box = el("div", { class: "comic-fields" },
    el("label", { class: "field" }, el("span", { text: "Title" }), title),
    el("label", { class: "field field-date" }, el("span", { text: "Date" }), date),
    el("label", { class: "field field-wide" }, el("span", { text: "Summary" }), summary),
    ticks.length ? el("fieldset", { class: "field field-wide cast-pick" }, el("legend", { text: "Characters in it" }), ticks) : null);
  box.values = () => ({ title: title.value.trim(), date: date.value, summary: summary.value.trim(),
    characters: ticks.map((t) => t.querySelector("input")).filter((i) => i.checked).map((i) => i.value) });
  box.title = title;
  return box;
}

// Pages in a row to put in order: drag them, or ↑ ↓ (which also work with keys and on phones).
// items: [{key, src, label}]; a page marked off (Take out) is left out when saved.
function pageOrder(items, { removable = false } = {}) {
  const list = el("ol", { class: "page-order" });
  let dragging = null;
  const draw = (focus = null) => {
    list.replaceChildren(...items.map((item, n) => {
      const move = (by) => () => { items.splice(n + by, 0, items.splice(n, 1)[0]); draw(`${item.key}:${by}`); };
      const btn = (by, text, label) => el("button", { class: "btn icon-only", type: "button", disabled: n + by < 0 || n + by >= items.length,
        title: label, "aria-label": `${label}: ${item.label}`, "data-key": `${item.key}:${by}`, onclick: move(by) }, text);
      const out = removable ? el("button", { class: "link-btn", type: "button", "aria-pressed": String(Boolean(item.out)),
        onclick: () => { item.out = !item.out; draw(); } }, item.out ? "Keep it" : "Take out") : null;
      const li = el("li", { class: "page-tile" + (item.out ? " out" : ""), draggable: "true" },
        el("span", { class: "page-no", text: item.out ? "–" : String(items.slice(0, n + 1).filter((x) => !x.out).length) }),
        item.src ? el("img", { src: item.src, alt: "", draggable: "false" }) : el("span", { class: "page-file", dir: "auto", text: item.label }),
        el("div", { class: "page-tools" }, btn(-1, "←", "Earlier"), btn(1, "→", "Later"), out));
      li.addEventListener("dragstart", (e) => { dragging = n; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(n)); li.classList.add("dragging"); });
      li.addEventListener("dragend", () => { dragging = null; li.classList.remove("dragging"); });
      li.addEventListener("dragover", (e) => { if (dragging !== null) { e.preventDefault(); li.classList.add("drop-here"); } });
      li.addEventListener("dragleave", () => li.classList.remove("drop-here"));
      li.addEventListener("drop", (e) => {
        e.preventDefault();
        if (dragging === null || dragging === n) return draw();
        items.splice(n, 0, items.splice(dragging, 1)[0]);
        dragging = null;
        draw();
      });
      return li;
    }));
    const again = focus && list.querySelector(`[data-key="${CSS.escape(focus)}"]`);
    if (again) (again.disabled ? [...again.parentElement.querySelectorAll("button.icon-only")].find((b) => b !== again) : again).focus();
  };
  draw();
  list.redraw = draw;
  return list;
}

const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
const tooBig = (files) => files.find((f) => f.size > (state.comicsMax || 50) * 1024 * 1024);

// "Add a comic" on the Comics page: its details and its pages, pictures (put in order here) or one PDF.
function comicAddBox() {
  const fields = comicFields();
  const file = el("input", { type: "file", multiple: true, accept: "image/png,image/jpeg,image/webp,application/pdf,.pdf", "aria-label": "The pages: pictures or a PDF" });
  let items = [];
  const order = el("div", { class: "page-order-slot" });
  file.addEventListener("change", () => {
    for (const it of items) if (it.src) URL.revokeObjectURL(it.src);
    items = [...file.files].sort((a, b) => natural(a.name, b.name)).map((f, n) => ({
      key: `f${n}`, file: f, label: f.name, src: f.type.startsWith("image/") ? URL.createObjectURL(f) : null }));
    order.replaceChildren(items.length ? pageOrder(items) : "",
      items.length ? el("p", { class: "muted small", text: "In this order: drag a page, or use ← and →. A PDF's own pages keep their order." }) : "");
  });
  const said = el("span", { class: "form-note", role: "status" });
  const write = canWrite() ? el("button", { class: "btn btn-primary", type: "button" }, "Write on the pages") : null;
  const go = el("button", { class: write ? "btn" : "btn btn-primary", type: "button" }, write ? "Add it as it is" : "Add the comic");
  const put = async (draft) => {
    const v = fields.values();
    if (!v.title) { said.textContent = "Give it a title first."; fields.title.focus(); return; }
    if (!items.length) { said.textContent = "Choose its pages first: pictures, or one PDF."; return; }
    const big = tooBig(items.map((i) => i.file));
    if (big) { said.textContent = `${big.name} is larger than ${state.comicsMax} MB.`; return; }
    const form = new FormData();
    for (const [k, val] of Object.entries(v)) if (k !== "characters") form.append(k, val);
    for (const name of v.characters) form.append("characters", name);
    for (const it of items) form.append("files", it.file, it.file.name);
    if (draft) form.append("draft", "true");
    go.disabled = true;
    if (write) write.disabled = true;
    said.textContent = `Putting up ${plural(items.length, "file")}…`;
    try {
      const r = await api("/api/comics", { method: "POST", body: form });
      takeComics(r);
      renderPartyList();
      fields.remove();             // it's on the site now, so leaving the page asks nothing
      navigate(draft ? `comics/${r.id}/write/1` : `comics/${r.id}`);
    } catch (e) { said.textContent = `Not added: ${e.message}`; go.disabled = false; if (write) write.disabled = false; }
  };
  go.addEventListener("click", () => put(false));
  if (write) write.addEventListener("click", () => put(true));
  return el("details", { class: "map-add comic-add", id: "comic-add" }, el("summary", {}, write ? "Make a comic" : "Add a comic"),
    el("div", { class: "map-add-body" }, fields,
      el("label", { class: "field field-wide" }, el("span", { text: "Pages" }), file), order,
      write ? el("p", { class: "muted small", text: "Pictures with no words yet? Write on the pages: you put the speech bubbles on yourself, and it stays a draft until you show it to everyone. Pictures that already have their words: Add it as it is." }) : null,
      el("div", { class: "form-actions" }, write, go, said)),
    el("p", { class: "muted small", text: "Pictures (PNG, JPEG or WebP), one per page, or a PDF: the site takes each page's picture out of it. It goes in assets\\comics, in a folder of its own." }));
}

// "Change this comic" under a comic: its details, its pages in order (or taken out), more pages, or delete it.
function comicEditBox(m) {
  const fields = comicFields(m);
  const items = m.pages.map((src, n) => ({ key: `p${n + 1}`, n: n + 1, src: sizedImage(src, 192), label: `Page ${n + 1}` }));
  const order = pageOrder(items, { removable: true });
  const more = el("input", { type: "file", multiple: true, accept: "image/png,image/jpeg,image/webp,application/pdf,.pdf", "aria-label": "More pages" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    const v = fields.values();
    if (!v.title) { said.textContent = "It needs a title."; fields.title.focus(); return; }
    const kept = items.filter((i) => !i.out).map((i) => i.n);
    const added = [...more.files].sort((a, b) => natural(a.name, b.name));
    if (!kept.length && !added.length) { said.textContent = "Keep one page at least, or delete the comic."; return; }
    const big = tooBig(added);
    if (big) { said.textContent = `${big.name} is larger than ${state.comicsMax} MB.`; return; }
    save.disabled = true;
    said.textContent = "Saving…";
    try {
      let r = await api(`/api/comics/${m.id}`, jsonBody("PUT", { ...v, order: kept }));
      if (added.length) {
        const form = new FormData();
        for (const f of added) form.append("files", f, f.name);
        said.textContent = `Putting up ${plural(added.length, "file")}…`;
        r = await api(`/api/comics/${r.id}/pages`, { method: "POST", body: form });
      }
      takeComics(r);
      renderPartyList();
      state.comicNote = "Saved.";
      fields.remove();
      if (r.id === m.id) renderComic(m.id); else navigate(`comics/${r.id}`);
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const del = confirmButton(el("button", { class: "btn", type: "button" }, "Delete the comic"), "Delete it", async () => {
    try {
      takeComics(await api(`/api/comics/${m.id}`, { method: "DELETE" }));
      renderPartyList();
      fields.remove();
      navigate("comics");
    } catch (e) { said.textContent = `Not deleted: ${e.message}`; }
  });
  return el("details", { class: "map-add comic-edit" }, el("summary", {}, "Change this comic"),
    el("div", { class: "map-add-body" }, fields,
      el("div", { class: "field field-wide" }, el("span", { text: "Pages: drag them, or use ← and →" }), order),
      el("label", { class: "field field-wide" }, el("span", { text: "Add pages after these (pictures or a PDF)" }), more),
      el("div", { class: "form-actions" }, save, del, said)),
    el("p", { class: "muted small", text: "A page taken out goes to a deleted folder inside the comic's folder; a deleted comic to assets\\comics\\deleted." }));
}

// The comic's characters: their portrait and a link to their page when the roster knows them.
function castChips(comic, linked = true) {
  return comic.characters.map((who) => {
    const c = who.id && state.party ? state.party.characters.find((ch) => ch.id === who.id) : null;
    return c ? el(linked ? "a" : "span", { class: "cast", href: linked ? `#${c.id}` : null }, avatar(c, "xs"), c.name)
             : el("span", { class: "cast", text: who.name });
  });
}

function renderComics() {
  $("#chat-title").textContent = "Comics";
  document.title = `Comics · ${partyName()} Lore`;
  const comics = finishedComics(), drafts = (state.comics || []).filter((m) => m.draft);
  const cards = (list) => el("div", { class: "comic-grid" }, list.map((m) => el("a", { class: "comic-card", href: `#comics/${m.id}` },
    el("img", { class: "comic-cover", src: sizedImage(m.pages[0], 800), alt: "", loading: "lazy" }),
    el("div", { class: "cc-body" },
      el("h3", { text: m.title }),
      el("div", { class: "cc-meta", text: [plural(m.pages.length, "page"), m.date].filter(Boolean).join(" · ") }),
      m.summary ? el("p", { dir: "auto", text: m.summary }) : null,
      m.characters.length ? el("div", { class: "cast-row" }, castChips(m, false)) : null))));
  const add = can("comics") ? comicAddBox() : null;
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Comics" }),
      el("p", { class: "muted", text: "The party's adventures, drawn." }),
      add && canWrite() ? el("div", { class: "form-actions" }, el("button", { class: "btn btn-primary", type: "button", onclick: () => {
        add.open = true;
        add.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "start" });
        $("input", add).focus({ preventScroll: true });
      } }, "Make a comic")) : null),
    state.comicsError ? el("p", { class: "note error", text: state.comicsError }) : null,
    drafts.length ? el("section", { class: "comic-drafts" }, el("h3", { text: "Not finished yet" }),
      el("p", { class: "muted small", text: "Only those who make comics see these, until they're shown to everyone." }), cards(drafts)) : null,
    comics.length ? cards(comics) : drafts.length ? null : el("p", { class: "muted note",
      text: can("comics") ? "No comics yet. Add one below, or put each comic's pages in a folder of its own, assets/comics/<title>/, named 01, 02, 03 … so they read in order."
        : "No comics yet." }),
    add));
  $("#appearances").replaceChildren(el("p", { class: "cards-empty", text: "Open a comic to see its pages here." }));
}

function renderComic(id) {
  // the drafts aren't in the ← → of the finished ones
  const drafted = (state.comics || []).find((m) => m.id === id && m.draft), comics = drafted ? [drafted] : finishedComics();
  const i = comics.findIndex((m) => m.id === id);
  if (i < 0) {
    $("#chat-title").textContent = "Comics";
    $("#profile").replaceChildren(el("div", { class: "profile-inner" },
      el("p", { class: "muted note", text: "That comic isn't in assets/comics any more." }),
      el("a", { href: "#comics", text: "All comics" })));
    $("#appearances").replaceChildren();
    return;
  }
  const m = comics[i];
  $("#chat-title").textContent = m.title;
  document.title = `${m.title} · ${partyName()} Lore`;
  const pages = m.pages.map((src, n) => el("figure", { class: "comic-page", id: `page-${n + 1}` },
    el("a", { href: src, target: "_blank", rel: "noopener", title: "Open full size" },
      el("img", { src, alt: `${m.title}, page ${n + 1}`, loading: n < 2 ? "eager" : "lazy" })),
    canWrite() && m.pages.length > 1 ? el("a", { class: "page-write", href: `#comics/${m.id}/write/${n + 1}` }, "Write on this page") : null));
  const show = m.draft && can("comics") ? el("button", { class: "btn btn-primary", type: "button", onclick: async () => {
    show.disabled = true;
    try {
      takeComics(await api(`/api/comics/${m.id}`, jsonBody("PUT", { draft: false })));
      state.comicNote = "Everyone sees it now.";
      renderPartyList();
      renderComic(m.id);
    } catch (e) { show.disabled = false; show.after(el("span", { class: "form-note error", text: `Not shown yet: ${e.message}` })); }
  } }, "Show it to everyone") : null;
  const step = (j, label) => (comics[j] ? el("a", { class: "btn", href: `#comics/${comics[j].id}` }, `${label} ${comics[j].title}`) : el("span"));
  const note = state.comicNote;
  state.comicNote = null;
  $("#profile").replaceChildren(el("div", { class: "profile-inner comic-reader" },
    el("header", { class: "page-head" },
      el("a", { class: "eyebrow", href: "#comics", text: "Comics" }),
      el("h2", { text: m.title }),
      m.date ? el("div", { class: "muted small", text: m.date }) : null,
      m.summary ? el("p", { class: "summary", dir: "auto", text: m.summary }) : null,
      m.characters.length ? el("div", { class: "cast-row" }, castChips(m)) : null),
    note ? el("p", { class: "note ok", role: "status", text: note }) : null,
    m.draft ? el("p", { class: "note waiting", text: "A draft: only those who make comics see it." }) : null,
    canWrite() || show ? el("div", { class: "form-actions" }, show,
      canWrite() ? el("a", { class: "btn", href: `#comics/${m.id}/write/1` }, "Write on the pages") : null) : null,
    can("comics") ? comicEditBox(m) : null,
    el("div", { class: "comic-pages" }, pages),
    el("nav", { class: "comic-nav" }, step(i - 1, "←"), step(i + 1, "→"))));
  $("#appearances").replaceChildren(
    el("div", { class: "app-group" },
      el("h3", { text: plural(m.pages.length, "page") }),
      el("div", { class: "comic-thumbs" }, m.pages.map((src, n) => el("button", {
        class: "comic-thumb", type: "button", "aria-label": `Page ${n + 1}`,
        onclick: () => { closePanels(); $(`#page-${n + 1}`).scrollIntoView({ behavior: "smooth", block: "start" }); } },
        el("img", { src: sizedImage(src, 192), alt: "", loading: "lazy" }), el("span", { text: n + 1 }))))),
    m.characters.length ? el("div", { class: "app-group" }, el("h3", { text: "In this comic" }),
      el("div", { class: "cast-col" }, castChips(m))) : null);
}
