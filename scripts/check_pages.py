"""
Every page of the lore site, opened in Chrome on a computer's width and a phone's, looking for
what a player would trip over: a script error, a call to the server that failed, an error box on
the page, or a page wider than the screen.

    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py              # all of them
    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py maps people  # just these (and their sub-pages)
    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py --show       # with the browser on screen

Run it before a change goes in. It works on a copy of config/, assets/ and the data the pages read,
in a folder of its own, with the tests' stand-in models and no logins (so every page is open, as for
an admin): your own data is only read. Nothing is sent anywhere; the AI isn't asked anything.

It needs Chrome or Edge (or set CHROME to the browser's path), and the `websockets` package, which
the main environment has. It exits 1 if a page has a problem, listing each one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

# what the pages read: copied, so a look writes nothing of yours (visits, image copies)
COPY = ("config", "assets", "data/lore", "data/Maps", "data/plans", "data/rules", "data/art", "data/transcripts",
        "data/index", "data/sound.json", "data/visits.json")
WIDTHS = {"computer": (1280, 800), "phone": (390, 844)}
# the pages, as the address bar holds them (js/main.js applyView); "{x}" is the first one there is
PAGES = ["", "chat", "companions", "comics", "comics/{comic}", "rules", "rules/sessions", "rules/book/{book}",
         "npcs", "npcs/{npc}", "places", "items", "maps", "maps/{map}", "connections", "lore", "sessions", "library", "glossary", "plans",
         "tasks", "suggestions", "people", "privileges", "{character}", "art/{character}", "art/dm",
         "voice", "voice/{character}", "voice/dm"]
SETTLE_S, MOST_S = 0.7, 15.0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_browser() -> str:
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    places = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for found in [*places, *(shutil.which(n) or "" for n in ("google-chrome", "chromium", "chrome", "msedge"))]:
        if found and Path(found).is_file():
            return found
    sys.exit("error: no Chrome or Edge found; set CHROME to the browser's path")


def copy_site(into: Path) -> None:
    for rel in COPY:
        src = ROOT / rel
        if src.is_dir():
            shutil.copytree(src, into / rel, ignore=shutil.ignore_patterns(".cache", "*.tmp"))
        elif src.is_file():
            (into / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, into / rel)
    (into / "config" / "users.toml").unlink(missing_ok=True)      # no logins: open on this computer


def start_site(root: Path, port: int) -> None:
    import uvicorn
    from conftest import FakeEmbedder, FakeLLM, FakeReranker
    from craig_transcriber.rag.config import load_config
    from craig_transcriber.rag.engine import RagEngine
    from craig_transcriber.server.app import create_app

    config = load_config(root / "config" / "rag.toml")
    config.root, config.index_dir = root, root / "data" / "index"
    config.server.backups = ""                                    # no backup of the copy
    engine = RagEngine(config, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    server = uvicorn.Server(uvicorn.Config(create_app(engine, warm_up=False), host="127.0.0.1", port=port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()


def get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def wait_for(url: str, what: str, most: float = 30.0):
    until = time.time() + most
    while True:
        try:
            return get(url)
        except OSError:
            if time.time() > until:
                sys.exit(f"error: {what} didn't start")
            time.sleep(0.2)


def pages(base: str, only: list[str]) -> list[str]:
    """The pages to open, with a real comic, NPC, map, book and character in place of each {x}."""
    def first(path, key, field="id"):
        try:
            items = get(base + path).get(key) or []
        except OSError:
            return None
        return items[0][field] if items and isinstance(items[0], dict) else None
    ids = {"comic": first("/api/comics", "comics"), "npc": first("/api/npcs", "npcs"),
           "map": first("/api/maps", "maps"), "book": first("/api/rules", "books"),
           "character": first("/api/party", "characters")}
    out = []
    for page in PAGES:
        if only and not any(page == o or page.startswith(o + "/") for o in only):
            continue
        try:
            filled = page.format(**ids)
        except KeyError:
            continue
        if "None" not in filled.split("/"):        # none of that kind: nothing to open
            out.append(filled)
    return out


class Tab:
    """One browser tab, spoken to over Chrome's DevTools protocol."""

    def __init__(self, ws):
        self.ws, self.n, self.waiting, self.events = ws, 0, {}, []
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.waiting:
                self.waiting.pop(msg["id"]).set_result(msg)
            elif "method" in msg:
                self.events.append(msg)

    async def call(self, method: str, **params):
        self.n += 1
        done = asyncio.get_running_loop().create_future()
        self.waiting[self.n] = done
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        msg = await asyncio.wait_for(done, 30)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error'].get('message')}")
        return msg.get("result", {})

    async def value(self, expression: str):
        r = await self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")


# on the page, once it has settled: whatever scrolls the page sideways (the page itself, or a panel as
# wide as it: a small box that scrolls, like a code block, is meant to), what sticks out, and error boxes
LOOK = """(() => {
  const w = innerWidth, name = (e) => e.tagName.toLowerCase() + (e.id ? "#" + e.id : "")
    + [...e.classList].slice(0, 2).map((c) => "." + c).join("");
  const pages = [document.scrollingElement, ...[...document.querySelectorAll("body *")].filter((e) => {
    const s = getComputedStyle(e);
    // (a box scrolling one way scrolls the other too, as CSS has it: what tells a panel is its size)
    return /auto|scroll/.test(s.overflowX) && e.clientWidth >= w * 0.9 && e.clientHeight >= innerHeight / 2 && e.offsetParent;
  })];
  const clipped = (e, p) => {             // inside a box of its own that scrolls or hides what sticks out
    for (let a = e.parentElement; a && a !== p; a = a.parentElement) if (getComputedStyle(a).overflowX !== "visible") return true;
    return false;
  };
  const wide = pages.filter((p) => p.scrollWidth > p.clientWidth + 1).map((p) => {
    const edge = p === document.scrollingElement ? w : p.getBoundingClientRect().right, out = [];
    for (const e of p.querySelectorAll("*")) {
      const r = e.getBoundingClientRect();
      if (r.right > edge + 1 && r.width && e.offsetParent && !out.some((o) => o.contains(e)) && !clipped(e, p)) out.push(e);
      if (out.length >= 3) break;
    }
    return `${p === document.scrollingElement ? "the page" : name(p)} is ${p.scrollWidth}px wide on ${p.clientWidth}px`
      + (out.length ? ` (${out.map((e) => `${name(e)} reaches ${Math.round(e.getBoundingClientRect().right)}px`).join("; ")})` : "");
  });
  return { wide, boxes: [...document.querySelectorAll(".error-box")].filter((e) => e.offsetParent).map((e) => e.textContent.trim().slice(0, 160)) };
})()"""


async def check(base: str, browser: str, show: bool, todo: list[str]) -> list[tuple[str, str, str]]:
    import websockets

    port, profile = free_port(), tempfile.mkdtemp(prefix="scribe-pages-chrome-")
    args = [browser, f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--mute-audio", "about:blank"]
    chrome = subprocess.Popen(args + ([] if show else ["--headless=new"]),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    problems: list[tuple[str, str, str]] = []
    try:
        wait_for(f"http://127.0.0.1:{port}/json/version", "the browser")
        target = next(t for t in get(f"http://127.0.0.1:{port}/json/list") if t["type"] == "page")
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as ws:
            tab = Tab(ws)
            for domain in ("Page", "Runtime", "Log", "Network"):
                await tab.call(f"{domain}.enable")
            for width_name, (w, h) in WIDTHS.items():
                await tab.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1,
                               mobile=width_name == "phone")
                for page in todo:
                    label = f"#{page}" if page else "Home"
                    await tab.call("Page.navigate", url="about:blank")
                    tab.events.clear()
                    await tab.call("Page.navigate", url=f"{base}/#{page}")
                    await settle(tab)
                    found = said(tab.events)
                    look = await tab.value(LOOK) or {}
                    found += [f"wider than the screen: {x}" for x in look.get("wide", [])]
                    found += [f"error on the page: {b}" for b in look.get("boxes", [])]
                    problems += [(label, width_name, f) for f in found]
                    print(f"  {width_name:8} {label:22} {'ok' if not found else f'{len(found)} problem(s)'}", flush=True)
            tab.reader.cancel()
    finally:
        chrome.terminate()
        try:
            chrome.wait(10)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)
    return problems


async def settle(tab: Tab) -> None:
    """Until the page has loaded and asked the server nothing for a moment (or MOST_S has passed)."""
    start, quiet_since = time.time(), None
    while time.time() - start < MOST_S:
        await asyncio.sleep(0.1)
        open_ = {}
        for e in tab.events:
            p = e.get("params", {})
            if e["method"] == "Network.requestWillBeSent" and p.get("type") not in ("EventSource", "Media"):
                open_[p["requestId"]] = True
            elif e["method"] in ("Network.loadingFinished", "Network.loadingFailed"):
                open_.pop(p.get("requestId"), None)
        loaded = any(e["method"] == "Page.loadEventFired" for e in tab.events)
        if loaded and not open_:
            quiet_since = quiet_since or time.time()
            if time.time() - quiet_since >= SETTLE_S:
                return
        else:
            quiet_since = None


def said(events: list[dict]) -> list[str]:
    """The script errors, console errors and failed calls among what the tab reported."""
    out, urls = [], {}
    for e in events:
        p = e.get("params", {})
        if e["method"] == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            text = (d.get("exception") or {}).get("description") or d.get("text", "")
            out.append(f"script error: {text.splitlines()[0][:200]}")
        elif e["method"] == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            out.append("console: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))[:200])
        elif e["method"] == "Network.requestWillBeSent":
            urls[p["requestId"]] = p["request"]["url"]
        elif e["method"] == "Network.responseReceived" and p["response"]["status"] >= 400:
            out.append(f"{p['response']['status']} from {p['response']['url'].split('://', 1)[-1].split('/', 1)[-1][:120]}")
        elif e["method"] == "Network.loadingFailed" and not p.get("canceled"):
            out.append(f"failed to load {urls.get(p['requestId'], '?')[:120]}: {p.get('errorText')}")
    return list(dict.fromkeys(out))           # each once


def main() -> None:
    parser = argparse.ArgumentParser(description="Open every page of the lore site and report what's broken.")
    parser.add_argument("only", nargs="*", help="just these pages (as in the address bar: maps, people, npcs ...)")
    parser.add_argument("--show", action="store_true", help="show the browser instead of running it hidden")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    browser = find_browser()
    site = Path(tempfile.mkdtemp(prefix="scribe-pages-"))
    try:
        print("Copying the site's data ...", flush=True)
        copy_site(site)
        port = free_port()
        start_site(site, port)
        base = f"http://127.0.0.1:{port}"
        wait_for(base + "/api/status", "the site")
        todo = pages(base, args.only)
        if not todo:
            sys.exit(f"error: no such page: {', '.join(args.only)}")
        print(f"Opening {len(todo)} pages on a computer's width and a phone's ...", flush=True)
        problems = asyncio.run(check(base, browser, args.show, todo))
    finally:
        shutil.rmtree(site, ignore_errors=True)
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for page, width, what in problems:
            print(f"  {page} ({width}): {what}")
        sys.exit(1)
    print(f"\nAll {len(todo)} pages are fine on both widths.")


if __name__ == "__main__":
    main()
