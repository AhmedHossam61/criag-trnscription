"""
How often the archive's search finds the right passage: the questions in
config/search_questions.jsonl, each with where its answer is, searched as the
chat does it. On this PC only: no AI calls, and nothing is changed.

Usage:
    python scripts/search_accuracy.py                 # the score, by language and chat
    python scripts/search_accuracy.py --misses        # and the questions it missed, with what came first
    python scripts/search_accuracy.py --transcripts   # harder: the story questions in the recordings' own lines only
    python scripts/search_accuracy.py --answers       # the passage each answer is in (to check the questions)
    python scripts/search_accuracy.py --save before.json     # keep the ranks, to compare after a change:
    python scripts/search_accuracy.py --against before.json  # which questions got better or worse

Found: the right passage is among the 6 the answer is written from. MRR: how
near the top it is (1 = always first, 0.5 = second). Run it before and after
changing [retrieval], [reranker], [chunking] or the search's code. Add your own
questions to the file: the ones the chat got wrong are the best ones.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

QUESTIONS = ROOT / "config" / "search_questions.jsonl"


def seconds(clock: str) -> float:
    h, m, s = (float(x) for x in clock.split(":"))
    return h * 3600 + m * 60 + s


MOMENT = re.compile(r"([^\n]{0,70}), (\d\d:\d\d:\d\d)")     # "Session 20 (2026-12-12), 00:13:51: ...", on an NPC's page


def names_of(folder: str, docs: dict) -> set[str]:
    """How the site's pages may name a session: its folder, its date, its title."""
    title = next((d["title"] for path, d in docs.items() if path.endswith(f"{folder}/transcript.json")), "")
    return {folder, title.split(" (")[0], *re.findall(r"\d{4}-\d\d-\d\d", title)} - {""}


def holds(passage, place: dict, docs: dict) -> bool:
    """Whether the answer is in a passage: the transcript at that time, or an NPC's, place's or item's page
    telling of that moment."""
    if "from" in place and passage.kind == "lore":
        names = names_of(place["file"], docs)
        return any(seconds(place["from"]) <= seconds(clock) <= seconds(place["to"]) and any(n in said for n in names)
                   for said, clock in MOMENT.findall(passage.text))
    if place["file"].lower() not in passage.doc_id.lower():
        return False
    if "from" in place and not (passage.start_s is not None and passage.start_s < seconds(place["to"])
                                and (passage.end_s or passage.start_s) > seconds(place["from"])):
        return False
    text = passage.embed_text().lower()
    return all(words.lower() in text for words in place.get("says", []))


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("//")]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="How often the search finds the right passage.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "rag.toml")
    parser.add_argument("--index", type=Path, help="another index folder (a copy made with other settings)")
    parser.add_argument("--misses", action="store_true", help="show the questions it missed")
    parser.add_argument("--answers", action="store_true", help="show the passage each answer is in, and stop")
    parser.add_argument("--transcripts", action="store_true", help="search only the transcripts for the story questions")
    parser.add_argument("--save", type=Path, help="write each question's rank here")
    parser.add_argument("--against", type=Path, help="compare with ranks saved before")
    args = parser.parse_args()

    from craig_transcriber.rag.config import load_config
    from craig_transcriber.rag.engine import RagEngine
    config = load_config(args.config)
    config.index_dir = args.index.resolve() if args.index else config.index_dir
    engine = RagEngine(config)
    index, questions = engine.index, load(args.questions)
    if args.transcripts:
        questions = [q for q in questions if q.get("scope", "story") == "story"]
    focus = [d for d, info in index.docs.items() if info["kind"] == "transcript"] if args.transcripts else None
    if not index.passages:
        sys.exit("error: the index is empty: run scribe rag ingest first")
    right = [{p.id for p in index.passages if any(holds(p, place, index.docs) for place in q["in"])} for q in questions]
    if args.answers:
        for q, ids in zip(questions, right):
            print(f"\n{q['q']}  ({len(ids)} passages)")
            for p in [p for p in index.passages if p.id in ids][:2]:
                print(f"   {p.title} {p.location}: {' '.join(p.text.split())[:300]}")
        return
    lost = [q["q"] for q, ids in zip(questions, right) if not ids]
    if lost:
        print("No passage holds the answer to these (left out; is the file still indexed?):\n  " + "\n  ".join(lost))
    engine.warm_up()

    retriever, k = engine.retriever(focus=focus), config.retrieval.final_k
    ranks: dict[str, int] = {}
    took, missed = [], []
    for q, ids in zip(questions, right):
        if not ids:
            continue
        t0 = time.perf_counter()
        hits = retriever.search(q["q"], k, scope=q.get("scope", "story"))
        took.append(time.perf_counter() - t0)
        ranks[q["q"]] = next((n for n, h in enumerate(hits, 1) if h.passage.id in ids), 0)
        if not ranks[q["q"]]:
            missed.append((q["q"], hits[:2]))

    arabic = lambda q: bool(re.search("[\u0621-\u064a]", q))   # noqa: E731
    groups = {"all": list(ranks), "English": [q for q in ranks if not arabic(q)], "Arabic": [q for q in ranks if arabic(q)]}
    groups |= {f"{s} chat": [q["q"] for q in questions if q.get("scope", "story") == s and q["q"] in ranks]
               for s in ("story", "rules")}
    print(f"\n{'':12}  questions  found in {k}   MRR")
    for name, qs in groups.items():
        if qs:
            found = [ranks[q] for q in qs if ranks[q]]
            print(f"{name:12}  {len(qs):9}  {len(found):3} ({100 * len(found) / len(qs):3.0f}%)   {sum(1 / r for r in found) / len(qs):.3f}")
    print(f"\nOne search takes {1000 * sorted(took)[len(took) // 2]:.0f} ms (the middle one), {1000 * max(took):.0f} ms at most.")
    if args.misses:
        for q, hits in missed:
            print(f"\nMissed: {q}")
            for h in hits:
                print(f"   got {h.passage.title} {h.passage.location}: {' '.join(h.passage.text.split())[:160]}")
    if args.against:
        before = json.loads(args.against.read_text(encoding="utf-8"))
        for q, r in ranks.items():
            was = before.get(q)
            if was is not None and was != r:
                better = r and (not was or r < was)
                print(f"  {'better' if better else 'worse '}  {was or 'missed'} -> {r or 'missed'}  {q}")
    if args.save:
        args.save.write_text(json.dumps(ranks, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
