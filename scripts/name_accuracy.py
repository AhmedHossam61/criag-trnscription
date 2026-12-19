"""
How well the transcripts get the campaign's names, before and after `scribe correct`: measured on
lines a person has checked by ear, so a new correction prompt (or model) is judged on the same lines.

    .venv\\Scripts\\python scripts\\name_accuracy.py sample          # pick lines to check: data\\name_check\\sample.jsonl
    .venv\\Scripts\\python scripts\\name_accuracy.py score           # once some are checked: the report

`sample` picks lines from the transcripts that are hard for names: a campaign name (or one of its
other spellings) in what the model heard or in the correction, Arabic and English in one line, and two
people talking at once. Each row has the line as the model heard it ("raw"), as corrected ("corrected"),
and two blanks to fill by listening to the recording at that time: "checked" (the line as it was said,
each name spelled as config\\glossary.txt has it) and "checked_speaker" (who said it, if not the one
given). A row left blank isn't scored. Running `sample` again keeps the rows already checked.

`score` reports, for the raw lines and the corrected ones: the names written right out of all the
names said, the lines given to the wrong speaker, and what the correction broke: each name right before
it and wrong after, listed so each one is looked at before a new prompt is taken up.

Nothing is sent anywhere; it reads the transcripts' folders and the glossary.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from craig_transcriber.rag.glossary import parse_glossary  # noqa: E402

SAMPLE = ROOT / "data" / "name_check" / "sample.jsonl"
AT_ONCE_S = 1.5             # two speakers starting this close: talking over each other


def name_forms(glossary) -> dict[str, str]:
    """Every way a campaign name is written (lower-cased) -> the glossary's spelling of it."""
    forms = {n.lower(): n for n in glossary.names}
    for listed in glossary.spellings:
        forms |= {v.lower(): listed[0] for v in listed}
        forms[listed[0].lower()] = listed[0]
    return forms


def _pattern(forms: dict[str, str]) -> re.Pattern | None:
    if not forms:
        return None
    alts = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.IGNORECASE)


def said(text: str, forms: dict[str, str], pattern) -> dict[str, list[str]]:
    """Each name in a text: the glossary's spelling -> how it's written there, each time."""
    out: dict[str, list[str]] = {}
    for m in pattern.finditer(text or "") if pattern else ():
        out.setdefault(forms[m.group(0).lower()], []).append(m.group(0))
    return out


def right(text: str, truth: dict[str, list[str]], forms, pattern) -> dict[str, int]:
    """How many of the names said are written as the glossary spells them in `text`."""
    there = said(text, forms, pattern)
    return {name: min(len(times), sum(w.lower() == name.lower() for w in there.get(name, [])))
            for name, times in truth.items()}


def score(rows: list[dict], glossary) -> dict:
    forms = name_forms(glossary)
    pattern = _pattern(forms)
    out = {"lines": 0, "names": 0, "raw_right": 0, "corrected_right": 0, "raw_speakers_wrong": 0,
           "broke": [], "mended": 0, "added": []}
    for row in rows:
        if not (row.get("checked") or "").strip():
            continue
        out["lines"] += 1
        truth = said(row["checked"], forms, pattern)
        out["names"] += sum(len(t) for t in truth.values())
        raw, fixed = right(row["raw"], truth, forms, pattern), right(row["corrected"], truth, forms, pattern)
        out["raw_right"] += sum(raw.values())
        out["corrected_right"] += sum(fixed.values())
        for name in truth:
            if fixed[name] < raw[name]:
                out["broke"].append({"key": row["key"], "session": row["session"], "name": name,
                                     "raw": row["raw"], "corrected": row["corrected"], "checked": row["checked"]})
            out["mended"] += max(0, fixed[name] - raw[name])
        # a name the correction wrote that wasn't said
        for name, times in said(row["corrected"], forms, pattern).items():
            if len(times) > len(truth.get(name, [])) and len(times) > len(said(row["raw"], forms, pattern).get(name, [])):
                out["added"].append({"key": row["key"], "session": row["session"], "name": name,
                                     "corrected": row["corrected"], "checked": row["checked"]})
        if (row.get("checked_speaker") or "").strip() and row["checked_speaker"].strip().lower() != row["speaker"].lower():
            out["raw_speakers_wrong"] += 1
    return out


def report(s: dict) -> str:
    if not s["lines"]:
        return f"No line is checked yet: fill in \"checked\" in {SAMPLE.relative_to(ROOT)}, then run this again."
    pct = lambda n: f"{100 * n / s['names']:.0f}%" if s["names"] else "-"  # noqa: E731
    lines = [f"{s['lines']} checked lines, {s['names']} names said in them.",
             f"  Names right, as transcribed: {s['raw_right']} of {s['names']} ({pct(s['raw_right'])})",
             f"  Names right, corrected:      {s['corrected_right']} of {s['names']} ({pct(s['corrected_right'])})",
             f"  Mended by the correction: {s['mended']}; broken by it: {len(s['broke'])}; names it added that weren't said: {len(s['added'])}",
             f"  Lines given to the wrong speaker: {s['raw_speakers_wrong']} of {s['lines']}"]
    for b in s["broke"]:
        lines += ["", f"Broke {b['name']} ({b['session']} {b['key']}):", f"  heard:     {b['raw']}",
                  f"  corrected: {b['corrected']}", f"  said:      {b['checked']}"]
    for a in s["added"]:
        lines += ["", f"Added {a['name']} ({a['session']} {a['key']}):", f"  corrected: {a['corrected']}", f"  said:      {a['checked']}"]
    return "\n".join(lines)


def pick(transcripts: Path, glossary, per_session: int, seed: int = 7) -> list[dict]:
    """Hard lines from each transcript folder that has the model's lines (segments.jsonl)."""
    forms = name_forms(glossary)
    pattern = _pattern(forms)
    rng = random.Random(seed)
    rows = []
    for folder in sorted(p for p in transcripts.iterdir() if (p / "segments.jsonl").is_file()):
        fixes = json.loads((folder / "corrections.json").read_text(encoding="utf-8")) if (folder / "corrections.json").is_file() else {}
        segs = [json.loads(x) for x in (folder / "segments.jsonl").read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        segs = [s for s in segs if not s.get("dropped") and s.get("text")]
        starts = sorted((float(s["start_s"]), s["speaker"]) for s in segs)
        hard = []
        for s in segs:
            key = f"{s['track_index']}:{s['chunk_id']}"
            corrected = (fixes.get(key) or {}).get("text") or s["text"]
            if (fixes.get(key) or {}).get("drop"):
                continue
            named = bool(said(s["text"], forms, pattern) or said(corrected, forms, pattern))
            mixed = bool(re.search(r"[؀-ۿ]", s["text"]) and re.search(r"[A-Za-z]{3,}", s["text"]))
            at_once = any(abs(t - float(s["start_s"])) < AT_ONCE_S and who != s["speaker"] for t, who in starts)
            if named or mixed or at_once:
                hard.append((named * 2 + mixed + at_once, s, key, corrected))
        hard.sort(key=lambda h: (-h[0], rng.random()))
        for _, s, key, corrected in hard[:per_session]:
            rows.append({"session": folder.name, "key": key, "start_s": s["start_s"],
                         "clock": f"{int(s['start_s'] // 3600):02d}:{int(s['start_s'] % 3600 // 60):02d}:{int(s['start_s'] % 60):02d}",
                         "speaker": s["speaker"], "raw": s["text"], "corrected": corrected,
                         "checked": "", "checked_speaker": ""})
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Name accuracy of the transcripts, on lines checked by ear.")
    parser.add_argument("what", choices=("sample", "score"))
    parser.add_argument("--per-session", type=int, default=12, help="lines picked from each transcript (sample)")
    parser.add_argument("--glossary", type=Path, default=ROOT / "config" / "glossary.txt")
    parser.add_argument("--transcripts", type=Path, default=ROOT / "data" / "transcripts")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    glossary = parse_glossary(args.glossary.read_text(encoding="utf-8") if args.glossary.is_file() else "")
    kept = [json.loads(x) for x in SAMPLE.read_text(encoding="utf-8").splitlines() if x.strip()] if SAMPLE.is_file() else []
    if args.what == "score":
        print(report(score(kept, glossary)))
        return
    checked = {(r["session"], r["key"]): r for r in kept if (r.get("checked") or "").strip()}
    rows = list(checked.values()) + [r for r in pick(args.transcripts, glossary, args.per_session)
                                      if (r["session"], r["key"]) not in checked]
    SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    SAMPLE.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"{len(rows)} lines in {SAMPLE.relative_to(ROOT)} ({len(checked)} checked already). Listen to each at its "
          "clock, fill in \"checked\" (and \"checked_speaker\" if someone else said it), then run: score")


if __name__ == "__main__":
    main()
