"""Settings for the archive, read from config/rag.toml over built-in defaults."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

from ..paths import CONFIG_DIR, INDEX_DIR, ROOT


@dataclass
class PartyConfig:
    name: str = ""             # the players' party; shown in the UI and told to the LLM
    tagline: str = "Lore of the party"
    emblem: str = "assets/emblem"
    banner: str = "assets/banner"      # the whole party in one picture: Home and the sign-in page
    dm: str = "assets/DM"              # the DM's picture and voice, for their greeting at sign-in
    roster: str = "config/party.toml"  # the characters: a page each, and who is who for the LLM
    comics: str = "assets/comics"      # a folder per comic, pages in name order
    glossary: str = "config/glossary.txt"  # campaign names: background for answers, other spellings for search


@dataclass
class SourcesConfig:
    documents: str = "data/documents"
    transcripts: str = "data/transcripts"


@dataclass
class RulesConfig:
    # Rulebooks and house-rule files: the Rules chat and the Rules page read them, the story chat doesn't.
    books: list[str] = field(default_factory=lambda: ["data/Books", "data/documents/rules"])
    titles: str = "config/books.toml"  # a title (and edition) for each book file
    store: str = "data/rules"          # rules added on the site, and those found in the sessions
    story_share: float = 0.5           # at most this share of a rules answer's sources from the story
    session_words: int = 6000          # transcript words per LLM call when finding rules in sessions


@dataclass
class LoreConfig:
    store: str = "data/lore"           # what the players write on the site, and the NPCs
    session_words: int = 6000          # transcript words per LLM call when finding NPCs in sessions
    maps: str = "data/Maps"            # the campaign's maps: every picture in it, and maps.json with their pins


@dataclass
class StoriesConfig:
    # Reading each character's story for their timeline and the people in it: one call each,
    # the whole story at once, tried in this order. The full Flash thinks harder than Flash-Lite.
    models: list[str] = field(default_factory=lambda: ["gemini-flash-latest", "gemini-3.8-flash"])
    thinking_budget: int | None = None   # None: the model decides how long to think


@dataclass
class VoicesConfig:
    # Voice clones (ElevenLabs), made from the samples on each Voices page.
    # The keys go in .env: ELEVEN_API_KEY_<character>, or ELEVEN_API_KEY for everyone;
    # one out of credits hands over to the next (server/voice_clone.py).
    model: str = "eleven_multilingual_v2"   # eleven_v3 speaks with more feeling
    max_phrase: int = 500                    # characters per phrase: each one costs that much of the quota
    # The voice on this PC (server/voice_local.py): free, set up by scripts/setup_voice.cmd.
    local: str = "last"                      # tried "first" or "last" among the keys, or "off"
    local_model: str = "k2-fsa/OmniVoice"   # English, and whatever isn't Arabic
    local_arabic_model: str = "mohammedaly22/VoiceTut-TTS"   # phrases with Arabic letters: its Egyptian fine-tune
    local_python: str = ".venv-voice/Scripts/python.exe"
    local_steps: int = 32                    # diffusion steps: 16 is faster, more is cleaner
    local_idle: int = 300                    # seconds without a phrase before it lets go of the GPU
    # A second model on this PC, to compare: a phrase is said with it only when chosen (scripts/setup_chatterbox.cmd)
    chatterbox_model: str = "ResembleAI/chatterbox"
    chatterbox_python: str = ".venv-chatterbox/Scripts/python.exe"


@dataclass
class ChunkingConfig:
    chunk_words: int = 220
    overlap_words: int = 40
    transcript_window_s: float = 120.0
    transcript_words: int = 220
    transcript_overlap_lines: int = 0     # lines a passage repeats from the one before; changing it re-embeds the transcripts only


@dataclass
class EmbeddingConfig:
    model: str = "BAAI/bge-m3"
    pooling: str = "cls"
    query_prefix: str = ""
    passage_prefix: str = ""
    max_length: int = 1024
    batch_size: int = 16
    device: str = "auto"


@dataclass
class RetrievalConfig:
    dense_k: int = 40
    keyword_k: int = 40
    candidates: int = 30
    final_k: int = 6


@dataclass
class RerankerConfig:
    enabled: bool = True
    model: str = "BAAI/bge-reranker-v2-m3"
    max_length: int = 1024     # a passage of Arabic takes 600-900 tokens: at 512 the end of most was never read
    batch_size: int = 8


@dataclass
class RouterConfig:
    mode: str = "classifier"
    threshold: float = 0.5
    examples: str = "config/router_examples.jsonl"


@dataclass
class MultistepConfig:
    max_subqueries: int = 4
    max_hops: int = 2
    per_query_k: int = 4
    max_context: int = 10
    wait_s: float = 4.0        # for the plan, and for the look at what's missing: then the answer goes on without


@dataclass
class GeminiConfig:
    model: str = "gemini-3.8-flash"
    fallback_models: list[str] = field(default_factory=list)  # tried in order when `model` is down
    # "Stronger model" in the chat: these answer first, then the usual ones when they're out of quota
    strong_models: list[str] = field(default_factory=lambda: ["gemini-pro-latest", "gemini-3.8-flash"])
    daily_limit: int = 20
    thinking_budget: int | None = None


@dataclass
class OllamaConfig:
    model: str = "qwen3:4b"
    url: str = "http://localhost:11434"
    think: bool | None = False         # qwen3 thinks before it answers unless told not to; None leaves it to the model


@dataclass
class LLMConfig:
    providers: list[str] = field(default_factory=lambda: ["gemini", "ollama"])
    temperature: float = 0.2
    history_turns: int = 3
    patience_s: float = 8.0    # an answer that hasn't started by then is asked for once more, beside the first; 0: never
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    ollama: OllamaConfig = field(default_factory=OllamaConfig)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_mb: int = 50
    users: str = "config/users.toml"   # logins; none -> the site is open (this computer only)
    session_days: int = 30             # how long a login lasts
    backups: str = "data/backups"      # a zip of what the site changes, every night (server/backup.py); "" for none
    backup_hour: int = 3               # when, by this PC's clock (0-23)
    backups_kept: int = 14
    site_url: str = ""                 # the address players open (the Funnel one), for links in emails;
                                       # "" uses the one a task was given from


@dataclass
class RagConfig:
    party: PartyConfig = field(default_factory=PartyConfig)
    sources: SourcesConfig = field(default_factory=SourcesConfig)
    rules: RulesConfig = field(default_factory=RulesConfig)
    lore: LoreConfig = field(default_factory=LoreConfig)
    stories: StoriesConfig = field(default_factory=StoriesConfig)
    voices: VoicesConfig = field(default_factory=VoicesConfig)
    chunking: ChunkingConfig = field(default_factory=ChunkingConfig)
    embedding: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    reranker: RerankerConfig = field(default_factory=RerankerConfig)
    router: RouterConfig = field(default_factory=RouterConfig)
    multistep: MultistepConfig = field(default_factory=MultistepConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    index_dir: Path = INDEX_DIR
    root: Path = ROOT

    def path(self, value: str) -> Path | None:
        """A configured path, resolved against the project root ("" -> None)."""
        if not value:
            return None
        p = Path(value)
        return p if p.is_absolute() else self.root / p

    def rules_folders(self) -> list[Path]:
        books = self.rules.books
        return [p for p in map(self.path, [books] if isinstance(books, str) else books) if p]


DEFAULT_CONFIG = CONFIG_DIR / "rag.toml"


def _merge(target, values: dict, where: str) -> None:
    known = {f.name: f for f in fields(target)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"{where}: unknown setting '{key}'")
        current = getattr(target, key)
        if is_dataclass(current):
            if not isinstance(value, dict):
                raise ValueError(f"{where}.{key} must be a table")
            _merge(current, value, f"{where}.{key}")
        else:
            setattr(target, key, value)


def load_config(path: Path | None = None) -> RagConfig:
    config = RagConfig()
    path = path or DEFAULT_CONFIG
    if path.exists():
        with path.open("rb") as fh:
            _merge(config, tomllib.load(fh), path.name)
    return config
