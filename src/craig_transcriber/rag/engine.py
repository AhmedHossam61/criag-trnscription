"""
The archive's question answering, end to end.

    question ──► router ──► one-step:  search ─────────────────────────┐
                        └─► multi-step: plan sub-queries ─► search each │
                                        ─► follow-up search if gaps ────┤
                                                                        ▼
                                               sources ──► LLM ──► answer with [n] citations

`RagEngine.ask()` yields events as it goes (route, plan, sources, tokens,
done), which the chat UI streams and the terminal prints.

There are two chats over one index: the story chat (notes, sheets,
transcripts; no rulebooks) and the rules chat (rulebooks, house rules and
rulings first, with some story so it can tie them to the campaign).
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import Future
from typing import Callable, Iterator

from ..llm.base import RESTART, LLMProvider, LLMUnavailable, ProviderChain
from ..transcription.filters import normalize_arabic
from ..sessions import notes_session, read_info, session_date, session_number, session_title
from . import prompts
from .config import RagConfig
from .followup import capital_at, resolve
from .glossary import GlossaryFile
from .index import Index, IngestReport, ingest
from .lore import Lore
from .models import CrossEncoderReranker, Embedder, Reranker, TransformerEmbedder
from .party import Party
from .retriever import Hit, Retriever
from .router import QueryRouter, Route
from .rules import Rules


def build_llm(config: RagConfig) -> LLMProvider:
    providers: list[LLMProvider] = []
    for name in config.llm.providers:
        if name == "gemini":
            from ..llm.gemini import GeminiProvider
            g = config.llm.gemini
            models = [g.model, *g.fallback_models]
            for n, model in enumerate(models, start=1):
                providers.append(GeminiProvider(model, g.daily_limit, g.thinking_budget, hurry=n < len(models)))
        elif name == "ollama":
            from ..llm.ollama import OllamaProvider
            o = config.llm.ollama
            providers.append(OllamaProvider(o.model, o.url, o.think))
        else:
            raise ValueError(f"unknown LLM provider '{name}' in rag.toml (gemini or ollama)")
    return ProviderChain(providers, config.llm.patience_s)


def build_strong_llm(config: RagConfig, usual: LLMProvider) -> LLMProvider:
    """The chat's "Stronger model": [llm.gemini] strong_models first, then the usual chain when they're out of
    quota (a free key may have little or none of Pro), so the question is still answered."""
    from ..llm.gemini import GeminiProvider
    g = config.llm.gemini
    strong: list[LLMProvider] = [GeminiProvider(m, g.daily_limit, g.thinking_budget, hurry=True) for m in g.strong_models]
    return ProviderChain([*strong, *(usual.providers if isinstance(usual, ProviderChain) else [usual])]) if strong else usual


def build_story_llm(config: RagConfig) -> LLMProvider:
    """The stronger models [stories] names, for reading each character's story once."""
    from ..llm.gemini import GeminiProvider
    s = config.stories
    return ProviderChain([GeminiProvider(m, config.llm.gemini.daily_limit, s.thinking_budget, persist=False) for m in s.models])


SCOPES = ("story", "rules")
_PROMPTS = {
    "story": (prompts.ANSWER_SYSTEM, prompts.PLAN_SYSTEM, prompts.FOLLOWUP_SYSTEM),
    "rules": (prompts.RULES_ANSWER_SYSTEM, prompts.RULES_PLAN_SYSTEM, prompts.RULES_FOLLOWUP_SYSTEM),
}


EDGE_LINES, EDGE_WORDS = 2, 50


def with_edges(sources: list[dict], index: Index) -> list[dict]:
    """The sources as the answering model reads them: a transcript's with the line or two just before and after,
    so a question and its answer aren't cut apart. (Repeating those lines in the passages searched instead made
    the search no better: scripts/search_accuracy.py.)"""
    here = {s["id"] for s in sources}

    def edge(passage, last: bool) -> list[str]:
        if passage is None or passage.id in here:       # it's a source itself
            return []
        lines = [x for x in passage.text.splitlines() if x.strip()]
        kept: list[str] = []
        for line in (lines[::-1] if last else lines)[:EDGE_LINES]:
            if sum(len(x.split()) for x in [*kept, line]) > EDGE_WORDS:
                break
            kept.append(line)
        return kept[::-1] if last else kept

    out = []
    for s in sources:
        if s["kind"] == "transcript":
            before, after = index.neighbours(s["id"])
            s = s | {"text": "\n".join([*edge(before, True), s["text"], *edge(after, False)])}
        out.append(s)
    return out


def spread(per_query: list[list[Hit]], limit: int) -> list[Hit]:
    """The best passages of several searches, a round of each at a time, so every part of a question gets its
    best ones in before any gets its third."""
    picked: dict[str, Hit] = {}
    for depth in range(max((len(hits) for hits in per_query), default=0)):
        for hits in per_query:
            if depth < len(hits) and len(picked) < limit:
                picked.setdefault(hits[depth].passage.id, hits[depth])
    return list(picked.values())


def heuristic_split(question: str, limit: int) -> list[str]:
    """Without an LLM to plan: split on question marks and 'and'/'compare' joints."""
    parts = re.split(r"\?|\band (?:also |then )?(?=what|who|how|why|when|where|which)|،| وكمان ", question)
    parts = [p.strip(" ,.;") for p in parts if len(p.strip().split()) >= 2]
    return parts[:limit] or [question]


def in_background(fn: Callable, *args) -> Future:
    """fn(*args) on a thread nobody has to wait for (a pool waits for its own when it closes, and Python for the pool's)."""
    out: Future = Future()

    def run() -> None:
        try:
            out.set_result(fn(*args))
        except Exception as exc:  # noqa: BLE001 -- raised where the result is read
            out.set_exception(exc)
    threading.Thread(target=run, daemon=True).start()
    return out


class RagEngine:
    def __init__(self, config: RagConfig, *, embedder: Embedder | None = None,
                 reranker: Reranker | None = None, llm: LLMProvider | None = None,
                 use_reranker: bool | None = None, story_llm: LLMProvider | None = None,
                 strong_llm: LLMProvider | None = None):
        self.config = config
        self._story_llm = story_llm
        self._strong_llm = strong_llm
        self.embedder = embedder or TransformerEmbedder(config.embedding)
        enabled = config.reranker.enabled if use_reranker is None else use_reranker
        if reranker is None and enabled:
            reranker = CrossEncoderReranker(config.reranker, config.embedding.device)
        self.reranker = reranker if enabled else None
        self.llm = llm or build_llm(config)
        self.router = QueryRouter(
            config.router.mode, config.router.threshold,
            config.path(config.router.examples), self.embedder,
            config.index_dir / "router.npz",
        )
        self.party = Party(config)
        self.glossary = GlossaryFile(config.path(config.party.glossary))
        self.rules = Rules(config, self.party)
        self.lore = Lore(config, self.party)
        self.lore.glossary = self.glossary
        self._lock = threading.RLock()   # guards index swaps
        self._index: Index | None = None
        self.ingesting = False
        self.last_ingest: IngestReport | None = None

    @property
    def strong_llm(self) -> LLMProvider:
        """Made when first asked for: the chat's "Stronger model" (build_strong_llm)."""
        if self._strong_llm is None:
            self._strong_llm = build_strong_llm(self.config, self.llm)
        return self._strong_llm

    @property
    def story_llm(self) -> LLMProvider:
        """Made when first needed: most runs never read a story."""
        if self._story_llm is None:
            self._story_llm = build_story_llm(self.config)
        return self._story_llm

    # -- index ----------------------------------------------------------------

    @property
    def index(self) -> Index:
        with self._lock:
            if self._index is None:
                self._index = Index.load(self.config.index_dir)
            return self._index

    def warm_up(self) -> None:
        """Load the index and models now, so the first question is fast."""
        _ = self.index
        for model in (self.embedder, self.reranker):
            if model is not None and hasattr(model, "load"):
                model.load()
        self.router.ensure_model()

    def reindex(self, *, rebuild: bool = False, full: bool = False,
                progress: Callable[[str], None] = print) -> IngestReport:
        """`full`: also embed again what only its title or its cutting changed (index.ingest): for the re-index
        someone asks for, as nobody should wait on that for a small change on the site."""
        with self._lock:
            if self.ingesting:
                raise RuntimeError("indexing is already running")
            self.ingesting = True
        try:
            index, report = ingest(self.config, self.embedder, rebuild=rebuild, full=full, progress=progress)
            with self._lock:
                self._index = index
                self.last_ingest = report
            return report
        finally:
            self.ingesting = False

    def retriever(self, index: Index | None = None, focus: list[str] | None = None) -> Retriever:
        return Retriever(self.config.retrieval, index or self.index, self.embedder, self.reranker,
                         self._expand, self.config.rules.story_share, focus)

    def status(self) -> dict:
        index = self.index
        kinds: dict[str, int] = {}
        for doc in index.docs.values():
            kinds[doc["kind"]] = kinds.get(doc["kind"], 0) + 1
        rules_passages = int(index.rules.sum())
        indexed_model = index.manifest.get("embedding_model")
        return {
            "party": {"name": self.config.party.name, "tagline": self.config.party.tagline},
            "documents": len(index.docs),
            "passages": len(index.passages),
            "rules_passages": rules_passages,
            "kinds": kinds,
            "embedding_model": self.embedder.name,
            "index_model": indexed_model,
            "index_stale": bool(indexed_model and indexed_model != self.embedder.name),
            "reranker": self.reranker.name if self.reranker else None,
            "router": self.config.router.mode,
            "llm": self.llm.describe(),
            "ingesting": self.ingesting,
            "models_loaded": all(getattr(m, "loaded", True) for m in (self.embedder, self.reranker) if m),
        }

    def documents(self) -> list[dict]:
        docs = [d | {"collection": d.get("collection", "story")} | self._session_of(d) for d in self.index.docs.values()]
        return sorted(docs, key=lambda d: (d["kind"] == "transcript", d["collection"] == "rules", d["path"]))

    def _session_of(self, doc: dict) -> dict:
        """A transcript's session: its folder name, number and date (read fresh, so a new number shows at once)."""
        if doc.get("kind") != "transcript":
            return {}
        folder = (self.config.root / doc["path"]).parent
        info = read_info(folder)
        return {"session": folder.name, "number": session_number(info),
                "date": session_date(info), "title": session_title(folder, info)}

    def focus_options(self) -> dict:
        """What each chat can be focused on: {scope: [{group, items: [{ids, title, detail}]}]}."""
        docs = [d for d in self.documents() if d.get("passages")]

        def item(d: dict, detail: str = "") -> dict:
            return {"ids": [d["path"]], "title": d["title"], "detail": detail}

        sessions = sorted((d for d in docs if d["kind"] == "transcript"),
                          key=lambda d: (d["number"] is None, d["number"] or 0, d["date"], d["session"]))
        notes = [d for d in docs if d["collection"] != "rules" and d["kind"] not in ("transcript", "lore", "settled")]
        lore = [d for d in docs if d["kind"] == "lore"]
        written = [{"ids": [d["path"] for d in group], "title": title, "detail": detail}
                   for title, group, detail in (
                       ("NPCs", [d for d in lore if "/npcs/" in d["path"]], "everyone the party has met"),
                       ("Places and items", [d for d in lore if "/notes/" in d["path"]], "found in the sessions or written on the site"),
                       ("Characters, as the players tell them", [d for d in lore if "/characters/" in d["path"]],
                        "looks, backstory, goals"),
                       ("Settled from the session notes", [d for d in docs if d["kind"] == "settled"],
                        "what really happened, checked against the transcripts"))
                   if group]
        books = [d for d in docs if d["collection"] == "rules" and d["kind"] == "pdf"]
        house = [d for d in docs if d["collection"] == "rules" and d["kind"] not in ("pdf", "rules")]
        stored = [d for d in docs if d["kind"] == "rules"]          # data/rules: added.json, sessions/<id>.json
        found = [d for d in stored if d["path"].split("/")[-2] == "sessions"]
        added = [d for d in stored if d not in found]

        # a session brings its own notes, and what was settled from them: they complete its transcript
        said = [(d["path"], *notes_session(d["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0]))
                for d in notes if "/sessions/" in f"/{d['path']}"]
        settled = {d["path"].rsplit("/", 1)[-1][:-5]: d["path"] for d in docs if d["kind"] == "settled"}
        recording = lambda d: d["path"].split("/")[-2]           # noqa: E731

        def session_item(d: dict) -> dict:
            n = d["number"]
            same = [x for x in sessions if x["number"] == n] if n is not None else [d]
            keys = [recording(x) for x in same] + ([f"notes-{n}"] if n is not None else [])
            ids = [d["path"]] + [path for path, num, day in said
                                 if (num == n if n is not None else num is None and day and day == d["date"])]
            return item(d, " · ".join(x for x in (d["date"] if n is not None else "", d["session"]) if x)) | {
                "ids": ids + [settled[k] for k in keys if k in settled]}
        played = {d["number"] for d in sessions if d["number"] is not None}
        only_notes: dict[int, list[str]] = {}            # a session the site has only notes about
        for path, num, _day in said:
            if num is not None and num not in played:
                only_notes.setdefault(num, []).append(path)
        numbered = [(n, {"ids": paths + ([settled[f"notes-{n}"]] if f"notes-{n}" in settled else []),
                         "title": f"Session {n}", "detail": "its notes"}) for n, paths in only_notes.items()]
        numbered += [(d["number"], session_item(d)) for d in sessions if d["number"] is not None]
        played_items = [i for _n, i in sorted(numbered, key=lambda x: x[0])] + [
            session_item(d) for d in sessions if d["number"] is None]
        story = [{"group": "Sessions", "items": played_items},
                 {"group": "Documents", "items": [item(d, d["path"].split("/", 2)[-1]) for d in notes]},
                 {"group": "Written on the site", "items": written}]
        yours = [item(d, "house rules") for d in house] + [item(d) for d in added]
        if found:
            yours.append({"ids": [d["path"] for d in found], "title": "Rules found in the sessions",
                          "detail": f"{len(found)} session{'s' if len(found) != 1 else ''}"})
        rules = [{"group": "Rulebooks", "items": [item(d) for d in books]},
                 {"group": "Your rules", "items": yours}]
        return {scope: [g for g in groups if g["items"]] for scope, groups in (("story", story), ("rules", rules))}

    def passage(self, passage_id: str) -> dict | None:
        index = self.index
        i = index.by_id.get(passage_id)
        if i is None:
            return None
        p = index.passages[i]
        before, after = index.neighbours(passage_id)
        # a transcript's passages share a line or two at their edges: shown once
        shown = set(p.text.splitlines()) if p.kind == "transcript" else set()
        rest = lambda q: ("\n".join(x for x in q.text.splitlines() if x not in shown) or None) if q else None   # noqa: E731
        return {
            "id": p.id, "doc_id": p.doc_id, "title": p.title, "kind": p.kind, "heading": p.heading,
            "location": p.location, "text": p.text, "before": rest(before), "after": rest(after),
        }

    # -- asking ---------------------------------------------------------------

    def classify(self, question: str) -> Route:
        vec = self.embedder.encode([question], query=True)[0]
        return self.router.decide(question, vec)

    def _expand(self, query: str) -> str:
        """A keyword search gets every spelling of the names it uses: the roster's, then the glossary's."""
        for expand in (self.party.expand_query, self.lore.expand_query, lambda q: self.glossary.current.expand(q)):
            try:
                query = expand(query)
            except (OSError, ValueError):   # a broken roster or glossary must not break search
                pass
        return query

    def _system(self, system: str) -> str:
        try:
            roster = self.party.describe(self.lore.titles())
        except (OSError, ValueError):
            roster = ""
        try:
            roster = "\n".join(x for x in (roster, self.lore.describe()) if x)
        except (OSError, ValueError):   # a broken file in data/lore must not stop an answer
            pass
        try:
            roster = "\n".join(x for x in (roster, self.lore.levels.describe(self.party.characters),
                                             self.lore.routes.describe(), self.lore.maps.describe_roads()) if x)
        except (OSError, ValueError):
            pass
        try:
            glossary = self.glossary.current.text
        except (OSError, ValueError):
            glossary = ""
        return prompts.for_party(system, self.config.party.name, roster, glossary)

    def names_at(self) -> Callable[[str], int | None]:
        """Where in a text the first thing the campaign knows by name is: the party, an NPC, a place or an item
        (as their pages spell them), a glossary name, or else a word with a capital letter."""
        try:
            known = {x for n in self.lore.links.nodes().values() for x in n["names"]}
        except (OSError, ValueError, KeyError):      # a broken file in data/lore must not stop an answer
            known = set()
        try:
            known |= {normalize_arabic(x).lower() for x in self.glossary.current.names}
        except (OSError, ValueError):
            pass
        names = sorted((re.escape(x) for x in known if len(x) > 2), key=len, reverse=True)
        found = re.compile(rf"(?<!\w)(?:{'|'.join(names)})(?!\w)") if names else None

        def at(text: str) -> int | None:
            m = found.search(normalize_arabic(text).lower()) if found else None
            return min((x for x in (m.start() if m else None, capital_at(text)) if x is not None), default=None)
        return at

    def search_query(self, question: str, history: list[dict]) -> str:
        """The question as it is searched: with the one it leans on, when it only makes sense after it (followup.py)."""
        return resolve(question, history, self.names_at())[0] if history else question

    def ask(self, question: str, history: list[dict] | None = None,
            mode: str = "auto", scope: str = "story", focus: list[str] | None = None,
            strong: bool = False) -> Iterator[dict]:
        """focus: files (doc ids) to search instead of the whole collection; see Retriever. strong: the
        answer is written by the stronger model (build_strong_llm); the search is the same."""
        history = history or []
        t0 = time.time()
        question = question.strip()
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
        if not question:
            yield {"type": "error", "message": "Ask a question first."}
            return
        index = self.index
        if not index.passages:
            yield {"type": "error",
                   "message": "The archive is empty. Add files to data/documents and run Re-index."}
            return
        answer_system = _PROMPTS[scope][0]
        # files deleted or renamed since they were picked drop out; none left: ask, rather than search everything
        picked = list(dict.fromkeys(focus or []))
        focus = [d for d in picked if d in index.docs]
        if picked and not focus:
            yield {"type": "error", "code": "focus_gone",
                   "message": "Every file this chat was kept to is gone (deleted or renamed since). "
                              "Pick other files, or search everything."}
            return
        focus_titles = list(dict.fromkeys(index.docs[d]["title"] for d in focus))

        query = self.search_query(question, history)
        query_vec = self.embedder.encode([query], query=True)[0]
        if mode in ("single", "multi"):
            route = Route(mode, 1.0 if mode == "multi" else 0.0, "you")
        else:
            route = self.router.decide(question, query_vec)
        yield {"type": "route", **route.as_dict(), "query": query, "scope": scope, "focus": focus_titles}

        retriever = self.retriever(index, focus)
        t_search = time.time()
        if route.mode == "single":
            hits = retriever.search(query, self.config.retrieval.final_k, query_vec, scope)
            yield {"type": "plan", "hop": 1, "queries": [query], "planner": "none"}
        else:
            hits = yield from self._multi_step(query, query_vec, retriever, scope)
        search_s = time.time() - t_search

        sources = [h.as_source(n) for n, h in enumerate(hits, start=1)]
        yield {"type": "sources", "sources": sources}

        prompt = prompts.answer_prompt(question, with_edges(sources, index), history, self.config.llm.history_turns, focus_titles)
        system = self._system(answer_system)
        try:     # what the things the question names are linked to (links.py), a step or two out
            linked = self.lore.links.describe_for(query) if scope == "story" else ""
        except (OSError, ValueError, KeyError):
            linked = ""
        if linked:
            system += "\n\n" + linked
        t_answer = time.time()
        answer = []
        pieces = None
        llm = self.strong_llm if strong else self.llm
        try:
            pieces = llm.stream(system, prompt, temperature=self.config.llm.temperature)
            for piece in pieces:
                if piece is RESTART:        # that model broke off; the next one starts over
                    answer.clear()
                    yield {"type": "restart"}
                    continue
                answer.append(piece)
                yield {"type": "token", "text": piece}
        except LLMUnavailable as exc:
            yield {"type": "error",
                   "message": f"No language model could answer: {exc}. The sources above are what the search found."}
            return
        yield {
            "type": "done", "answer": "".join(answer),
            "model": getattr(pieces, "used", None) or llm.describe(),     # this answer's, not another's
            "timing": {"search_s": round(search_s, 2), "answer_s": round(time.time() - t_answer, 2),
                       "total_s": round(time.time() - t0, 2)},
        }

    def _plan(self, question: str, scope: str = "story") -> tuple[list[str], str]:
        limit = self.config.multistep.max_subqueries
        try:
            raw = self.llm.quick(self._system(_PROMPTS[scope][1].format(max_q=limit)), question,
                                 schema=prompts.PLAN_SCHEMA, temperature=0.0)
            queries = [q.strip() for q in json.loads(raw).get("queries", []) if q.strip()]
            if queries:
                return queries[:limit], "llm"
        except (LLMUnavailable, json.JSONDecodeError, AttributeError):
            pass
        return heuristic_split(question, limit), "rules"

    def _follow_up(self, question: str, tried: list[str], per_query: list[list[Hit]], scope: str = "story") -> list[str]:
        """What to search for next, having seen the best passages found for every part so far."""
        limit = self.config.multistep.max_subqueries
        sample = [h.as_source(0) for h in spread(per_query, 12)]
        try:
            raw = self.llm.quick(self._system(_PROMPTS[scope][2].format(max_q=limit)),
                                 prompts.followup_prompt(question, tried, sample),
                                 schema=prompts.FOLLOWUP_SCHEMA, temperature=0.0)
            data = json.loads(raw)
        except (LLMUnavailable, json.JSONDecodeError):
            return []
        if not isinstance(data, dict) or data.get("complete"):
            return []
        seen = {q.lower() for q in tried}
        return [q.strip() for q in data.get("queries", []) if q.strip() and q.strip().lower() not in seen][:limit]

    def _multi_step(self, query: str, query_vec, retriever: Retriever, scope: str = "story"):
        """`query`: the question as it can be searched alone (search_query), which the planner reads too."""
        ms = self.config.multistep
        # the question itself is searched while the model thinks how to split it. Google can take minutes over
        # either of the model's two parts here, and both only help the search: neither gets longer than wait_s
        asked, planned = time.monotonic(), in_background(self._plan, query, scope)
        own = retriever.search(query, max(ms.per_query_k, self.config.retrieval.final_k), query_vec, scope)
        try:
            subqueries, planner = planned.result(timeout=max(0.0, asked + ms.wait_s - time.monotonic()))
        except TimeoutError:
            subqueries, planner = heuristic_split(query, ms.max_subqueries), "rules"
        bare = lambda q: q.lower().strip(" ?؟!.,;")           # noqa: E731 -- the question without its "?" is the same search
        queries = list({bare(q): q for q in reversed(subqueries) if bare(q) != bare(query)}.values())[::-1]
        per_query: list[list[Hit]] = [own[:ms.per_query_k] if queries else own]     # not split: as much as one-step finds
        yield {"type": "plan", "hop": 1, "queries": [query, *queries], "planner": planner}

        tried: list[str] = [query]
        for hop in range(1, ms.max_hops + 1):
            per_query += retriever.search_many(queries, ms.per_query_k, scope)
            tried += queries
            if hop == ms.max_hops or planner != "llm":
                break
            try:
                queries = in_background(self._follow_up, query, tried, per_query, scope).result(timeout=ms.wait_s)
            except TimeoutError:
                break
            if not queries:
                break
            yield {"type": "plan", "hop": hop + 1, "queries": queries, "planner": "llm"}
        return spread(per_query, ms.max_context)
