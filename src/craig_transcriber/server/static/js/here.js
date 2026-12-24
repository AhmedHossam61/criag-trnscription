"use strict";

/* Who's on the site now (presence.py): this page says it's open, and who may see that gets the list,
   in the menu at the top right and on People. */

const HERE_EVERY = 30000, HERE_IDLE = 120000;
const hereTab = Math.random().toString(36).slice(2) + Date.now().toString(36);
let hereTouched = Date.now(), hereTimer = null, hereSoon = null;

// The part of the site that's open, how long since anyone touched it, and whether it's in front. Only the
// part ("plans", not which one); nothing typed or asked is sent.
function sayHere() {
  clearTimeout(hereTimer);
  hereTimer = setTimeout(sayHere, HERE_EVERY);
  if (!state.status || !state.status.user) return null;
  const body = { tab: hereTab, page: (state.here || "").split("/")[0].slice(0, 80), hidden: document.hidden,
    idle: Math.round((Date.now() - hereTouched) / 1000) };
  return fetch("/api/here", { ...jsonBody("POST", body), keepalive: true }).catch(() => {});   // the next one says it
}

// Moving about quickly is said once, where it ends
function hereChanged() { clearTimeout(hereSoon); hereSoon = setTimeout(sayHere, 400); }

for (const kind of ["pointerdown", "keydown", "wheel", "touchmove", "scroll"]) {
  addEventListener(kind, () => {
    const back = Date.now() - hereTouched > HERE_IDLE;
    hereTouched = Date.now();
    if (back) hereChanged();
  }, { passive: true, capture: true });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) hereTouched = Date.now(); sayHere(); });
addEventListener("pagehide", () => {
  if (!state.status || !state.status.user) return;
  navigator.sendBeacon("/api/here/left", new Blob([JSON.stringify({ tab: hereTab })], { type: "application/json" }));
});
addEventListener("pageshow", (e) => { if (e.persisted) sayHere(); });        // back to a page the browser had kept

/* --------------------------------------------------------------- the list */

const hereSpan = (s) => (s < 90 ? "a minute" : s < 5400 ? `${Math.round(s / 60)} minutes` : `${Math.round(s / 3600)} hours`);

function lastHere(at) {
  if (!at) return "not seen yet";
  const when = new Date(at * 1000), time = when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((midnight(new Date()) - midnight(when)) / 864e5);
  return days <= 0 ? `today, ${time}` : days === 1 ? `yesterday, ${time}` : days < 30 ? `${days} days ago`
    : when.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

function hereState(p) {
  if (p.using) return p.page ? `Using it now: ${p.page}` : "Using it now";
  const where = p.page ? ` on ${p.page}` : "";
  return p.hidden ? `Open in the background${where}` : `Open${where}, not touched for ${hereSpan(p.idle_s)}`;
}

function hereRow(p, full) {
  const c = p.character && state.party ? state.party.characters.find((x) => x.id === p.character) : null;
  return el("li", {},
    el("span", { class: `here-dot${p.using ? " using" : ""}`, "aria-hidden": "true" }),
    el("span", { class: "here-who" }, el("b", { text: p.name }), p.you ? el("span", { class: "muted", text: " (you)" }) : null,
      full && c ? el("span", { class: "muted", text: ` · ${c.name}` }) : null),
    el("span", { class: "here-what", text: hereState(p) }),
    full ? el("span", { class: "here-more muted", text: `On a ${p.devices.join(" and a ")}, since ${lastHere(p.since).replace(/^today, /, "")}` }) : null);
}

const mayWatch = () => Boolean(state.status && state.status.user && (state.status.can || []).includes("see_online"));

// The number beside your name in the top bar: how many others are here. The list is in the menu under it.
function hereCount(s) {
  const n = s.here || 0, badge = $("#here-count");
  badge.hidden = !n;
  badge.textContent = n || "";
  badge.setAttribute("aria-label", n === 1 ? "1 other person is on the site now" : `${n} other people are on the site now`);
  $("#here-menu").hidden = !mayWatch();
  if ($("#account-menu").open) hereMenu();
}

async function hereMenu() {
  const box = $("#here-menu");
  if (!mayWatch()) return;
  try {
    const r = await api("/api/here"), others = r.here.filter((p) => !p.you);
    box.replaceChildren(el("h3", { text: "On the site now" }),
      others.length ? el("ul", { class: "here-list" }, others.map((p) => hereRow(p, false)))
        : el("p", { class: "muted small", text: "Nobody but you." }));
  } catch (e) { box.replaceChildren(el("p", { class: "muted small", text: `Who's here couldn't be loaded: ${e.message}` })); }
}

$("#account-menu").addEventListener("toggle", () => { if ($("#account-menu").open) hereMenu(); });

// On People: everyone here now, and when the others last were. It keeps itself up to date while it's shown.
function hereSection() {
  const list = el("div", { class: "here-live" }, el("p", { class: "muted", text: "Loading…" }));
  const box = el("section", { class: "here", "aria-labelledby": "here-title" }, el("h3", { id: "here-title", text: "On the site now" }), list);
  const draw = async () => {
    if (!document.hidden) {
      try {
        const r = await api("/api/here");
        list.replaceChildren(el("ul", { class: "here-list full" }, r.here.map((p) => hereRow(p, true))),
          r.away.length ? el("p", { class: "section-label", text: "Last here" }) : "",
          r.away.length ? el("ul", { class: "here-list full away" }, r.away.map((p) => el("li", {},
            el("span", { class: "here-dot off", "aria-hidden": "true" }), el("span", { class: "here-who" }, el("b", { text: p.name })),
            el("span", { class: "here-what", text: lastHere(p.last) })))) : "");
      } catch (e) { list.replaceChildren(el("div", { class: "error-box", role: "alert", text: e.message })); }
    }
    setTimeout(() => { if (box.isConnected) draw(); }, 10000);
  };
  Promise.resolve(sayHere()).then(draw);          // this page first, so your own row is right
  return box;
}
