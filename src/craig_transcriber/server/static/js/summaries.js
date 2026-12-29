"use strict";

/* The sessions' summaries, to download: one, or several in one file, as .md or .txt. */

const summaryUrl = (keys, format) => `/api/summaries?${new URLSearchParams([["format", format], ...keys.map((k) => ["session", k])])}`;

// The recordings read in detail (deals, descriptions, clues...): the others' summaries are shorter.
const loadDetailed = once(async () => (state.detailed = new Set((await api("/api/summaries/detailed")).recordings)));

// On a session's card and under its recap: the button, then which kind of file.
function summaryButton(key, cls = "btn") {
  const button = el("button", { class: cls, type: "button", title: "Its recap and everything found in it, in one file" }, "Download summary");
  button.addEventListener("click", () => {
    const files = el("span", { class: "summary-files", role: "group", "aria-label": "Download the summary as" },
      ["md", "txt"].map((f) => el("a", { class: cls, href: summaryUrl([key], f), download: "" }, `Download .${f}`)));
    button.replaceWith(files);
    files.firstElementChild.focus();
  });
  return button;
}

// Above the sessions: tick the ones to have in one file. The ticks stay when the page redraws itself.
const summaryPick = { open: false, keys: new Set(), format: "md" };

function summaryPanel(entries) {
  if (!entries.length) return null;
  const P = summaryPick, all = newestFirst(entries);
  const recapped = new Set(state.recaps ? state.recaps.recaps.flatMap((r) => [r.session, ...(r.parts || [])]) : []);
  const lacks = (d) => {
    const parts = d.parts || [d];
    return [state.recaps && !parts.some((x) => recapped.has(sessionKey(x))) ? "recap" : "",
      state.detailed && d.kind === "recording" && !parts.every((x) => state.detailed.has(x.session)) ? "details" : ""].filter(Boolean);
  };
  const go = el("a", { class: "btn btn-primary" });
  const show = () => {
    const keys = all.map(sessionKey).filter((k) => P.keys.has(k));
    go.textContent = keys.length ? `Download ${plural(keys.length, "session")} as .${P.format}` : "Tick the sessions to download";
    go.setAttribute("aria-disabled", String(!keys.length));
    if (keys.length) { go.href = summaryUrl(keys, P.format); go.setAttribute("download", ""); }
    else go.removeAttribute("href");
  };
  const boxes = all.map((d) => {
    const key = sessionKey(d), box = el("input", { type: "checkbox" });
    box.checked = P.keys.has(key);
    box.addEventListener("change", () => { if (box.checked) P.keys.add(key); else P.keys.delete(key); show(); });
    return { key, box, row: el("label", {}, box, el("span", { dir: "auto", text: sessionHeading(d) }),
      lacks(d).length ? el("span", { class: "muted small", text: `no ${lacks(d).join(" or ")} yet` }) : null) };
  });
  const tick = (on) => { for (const b of boxes) { b.box.checked = on; if (on) P.keys.add(b.key); else P.keys.delete(b.key); } show(); };
  const formats = el("div", { class: "segmented", role: "radiogroup", "aria-label": "Kind of file" }, ["md", "txt"].map((f) => {
    const radio = el("input", { type: "radio", name: "summary-format", value: f });
    radio.checked = P.format === f;
    radio.addEventListener("change", () => { P.format = f; show(); });
    return el("label", {}, radio, el("span", { text: `.${f}` }));
  }));
  show();
  const panel = el("details", { class: "summary-panel" },
    el("summary", { text: "Download summaries" }),
    el("p", { class: "muted small", text: "Everything the site has on each session: its recap, the deals, items, places and NPCs in detail, what happened moment by moment, the days, rulings and notes. All in one file, oldest first." }),
    state.canEdit && all.some((d) => lacks(d).includes("details")) ? el("p", { class: "muted small", text: "“No details yet”: its summary is short until the AI reads the session in detail, with scribe details read (scribe update does it too)." }) : null,
    el("div", { class: "form-actions" },
      el("button", { class: "inline-btn", type: "button", onclick: () => tick(true) }, "All"),
      el("button", { class: "inline-btn", type: "button", onclick: () => tick(false) }, "None")),
    el("div", { class: "summary-list" }, boxes.map((b) => b.row)),
    el("div", { class: "form-actions" }, formats, go));
  panel.open = P.open;
  panel.addEventListener("toggle", () => { if (panel.isConnected) P.open = panel.open; });
  return panel;
}
