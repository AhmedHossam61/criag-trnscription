# VAKT Lore / Craig Transcriber: project brief for an outside review

*Written 2026-11-30, at version 0.3.0. It describes what exists and works today, unless a section says "planned" or "not built".*

This document is for someone who has never seen the project and is asked to judge it and suggest improvements. It covers:
- what the project does and for whom;
- how it is built;
- who can do what;
- what it can't do, and why;
- what has already been tried;
- the constraints any suggestion has to live with.

The step-by-step user guide is `docs/GUIDE.md`, and the not-yet-built cloud hosting plan is `docs/HOSTING-PLAN.md`. This brief summarises both.

---

## 1. In one paragraph

A group of five friends play Dungeons & Dragons online over Discord: one Dungeon Master (DM) and four players. They speak **Egyptian Arabic mixed with English game terms**, as in "انت شايف المصباح، but it doesn't seem that they have noticed you". Sessions run 4 to 8 hours.

This project does two things.
- **It turns each recorded session into a speaker-labelled transcript.** This runs locally on one gaming PC with an 8 GB GPU.
- **It serves a private website, "VAKT Lore",** named after the party. On it the group can:
  - ask questions about their campaign, with cited answers drawn from the transcripts, their notes, character sheets and the D&D rulebooks;
  - browse and edit pages about their characters, the NPCs they've met, and lore;
  - make plans;
  - give their characters pictures and cloned voices.

It is built by one of the players, who is also the site's admin and runs the PC, working with an AI coding assistant. The budget is **$0**.

---

## 2. Hard constraints (any suggestion must fit these)

| Constraint | Detail |
|---|---|
| Budget | **$0 a month.** Free API tiers only (Gemini free tier). No paid plans: ElevenLabs voice cloning was dropped because it needs one. |
| Hardware | One Windows 11 PC with an NVIDIA **RTX 3050, 8 GB VRAM**. Everything heavy runs on it. |
| Uptime | Option A, which runs today: the site is up only while that PC is on. It's shared through **Tailscale Funnel** (a free public HTTPS address). |
| Language | Audio and much of the text are **Egyptian Arabic with English code-switching**. Fantasy names get misheard. The site's interface is in English, and content in either language is shown with `dir="auto"`. |
| Users | About 5 people: 4 players and a DM. One of the players is the admin and operator. |
| Operator | One person runs every command on the PC, including transcription, downloads and setup. The AI coding assistant edits code but is told never to launch long transcriptions or model downloads itself. |
| Privacy | The DM must not see the players' plans, and the players shouldn't see the DM's secrets. Voice samples and voice prints are personal data. Google's free Gemini tier may use what is sent to it to improve its products. |
| Environment | Python 3.12 and `uv`. There are two virtual environments, because their libraries conflict: `.venv-qwencleo` (transcription and the site) and `.venv-voice` (voice models; OmniVoice needs `transformers>=5` while qwen-asr pins 4.57.6). |

---

## 3. The people and what they do

| Actor | Who | What they do |
|---|---|---|
| **Operator** | The player who owns the PC (also an **admin** on the site) | Records sessions with the Craig bot on Discord. Runs transcription, correction and indexing from PowerShell. Keeps the config files, `.env` keys and `assets/` folders, and keeps the site and tunnel up. |
| **Admin** (site role) | The operator, possibly others | Everything a DM can do on the site, plus: upload and delete documents, re-index, manage logins on the **People** page, delete lore notes, and edit guild plans directly. |
| **DM** (site role) | The Dungeon Master | Reviews and accepts players' edits, runs the rules and glossary, numbers sessions, merges and deletes NPCs. Plays no character. Is kept out of the players' plans. |
| **Member** (site role) | Each player | Reads everything, asks the chats, writes about their own character, suggests changes to NPCs and lore, makes plans, and manages their own character's picture and voice. |
| **The LLM** (automated) | Gemini free tier, falling back to a local Ollama model | Writes answers. Corrects transcripts from the audio. Finds NPCs and rulings in transcripts. Reads character backstories into timelines. Checks suggestions against the sessions. Merges conflicting edits. |
| **Visitor** | Anyone with the public link | Sees only the sign-in page, the crest and the party picture. |

---

## 4. Architecture at a glance

```
 ON THE PC (operator, PowerShell)                       THE SITE (FastAPI, same PC, port 8000)
 ─────────────────────────────────                      ──────────────────────────────────────
 Discord ─► Craig bot zip (1 track/person)               Browser (vanilla JS single-page app)
           │                                                   │  cookie login
 scribe craig ─► QwenCleo-ASR (GPU) ─► filters ─┐              ▼
 scribe phone ─► diarize + voice match ─────────┤        app.py: ~95 JSON endpoints
           transcript.json / .txt / .srt ◄──────┘              │
 scribe correct ─► Gemini hears the audio, fixes names         ├─ RagEngine: router ─► hybrid search
           │                                                   │    (bge-m3 + BM25 + RRF) ─► reranker
 data/transcripts, data/documents, data/Books                  │    ─► Gemini / Ollama answer [n]
           │                                                   ├─ lore: characters, NPCs, notes,
 scribe rag ingest ─► data/index (embeddings, BM25)            │    suggestions, history (JSON files)
                                                               ├─ rules, glossary, plans, comics
 config/*.toml, glossary.txt, party.toml, .env                 ├─ art: pictures, greetings
                                                               └─ voice worker (.venv-voice subprocess,
 Tailscale Funnel ─► https://<pc>.ts.net ─► the site              OmniVoice / VoiceTut on the GPU)
```

- **Storage:** plain files. JSON for the lore, suggestions, plans and rules; `.npz` and JSON for the index. There's no database, and one server process with file locks handles everything.
- **Frontend:** one hand-written single-page app. Its script is split by page into `static/js/` (18 files, about 9,500 lines, loaded in order by `index.html`, sharing one scope), `app.css` about 1,700, plus `index.html` and `login.html`. There is no build step, framework or TypeScript.
- **Backend:** about 13,000 lines of Python in about 65 modules. The FastAPI app is made by `create_app` in `server/app.py` (sign-in and what every part shares), and its routes are in `server/api/`, a file per part of the site (party, voices, sessions, maps, ...), each an `install(app, site)`.
- **Tests:** 123 pytest tests (about 3,500 lines), with fake models, a fake LLM and stand-ins for the voice model. Frontend JavaScript is only syntax-checked (`node --check`). There's no continuous integration.
- **History:** 36 git commits since 2026-09-04.

---

## 5. Each part in detail

### 5.1 Transcription (`scribe craig`, `scribe phone`): operator only, on the GPU

**Input**
- **Craig recordings:** a Discord zip with one audio track per person. Exact silences make it easy to tell who spoke when.
- **One mixed recording:** a phone on the table, or a Zoom export.

**Model:** [QwenCleo-ASR](https://huggingface.co/mohammedaly22/QwenCleo-ASR), a 1.7B Qwen3-ASR fine-tuned on Egyptian Arabic with English kept in Latin script.

**Pipeline**
1. Chunk each speaker's speech. A pause of 1.5 s or more splits it, so lines are whole sentences.
2. Batch chunks of similar length on the GPU.
3. Filter hallucinations:
   - near-silent chunks (`--min-peak-db -40`);
   - clips with less than 25% detected speech (Silero VAD);
   - known invented phrases (YouTube-caption boilerplate, "بحبك … بحبني");
   - n-gram loops;
   - sentences repeated by every player.

   Dropped lines go to `dropped.txt`.
4. Write `transcript.txt`, `.srt` and `.json`, plus `segments.jsonl`. The `segments.jsonl` log lets a run stop and resume, and lets the outputs be rewritten without the GPU.

**Phone recordings:** diarization with pyannote (optional, needs a free Hugging Face token) or a built-in detector (Silero VAD, voice embeddings and clustering). Each speaker is then named by matching their voice against profiles learned from Craig sessions (`data/voices.npz`). This credited 96% of speaking time correctly in one test.

**Speed and resources**
- Craig: about 4× realtime (one hour of speech takes about 15 minutes).
- Phone: about 15 minutes per hour of recording.
- Uses 6.5 to 7 GB of VRAM, so the site should be stopped during long runs.

**Speaker names:** `config/speaker_map.txt` maps Discord usernames to characters and skips music bots. Skipping the bots saved about 22% of GPU time.

**Session numbers:** `--session 19` labels a recording "Session 19 (date)" across the site. It can be set later on the site.

**Known weaknesses**
- **Names get misheard.** Fantasy names and D&D terms come out wrong. `scribe craig --names` gives QwenCleo the glossary's names to listen for (new, not measured on the table's audio yet).
- **NPC lines aren't told apart from narration.** The DM voices every NPC on one track.
- **In-character and out-of-character talk aren't separated.**
- **Quiet audio can still produce an occasional invented line.**
- **Phone recordings handle overlapping speech badly.**

### 5.2 Correction (`scribe correct`): operator only, Gemini

- **What Gemini gets:** 30 minutes of **audio** at a time, with the transcript lines and `config/glossary.txt` (78 lines of campaign names, descriptions and other spellings).
- **What it returns:** only the lines it hears are wrong, plus lines where nobody actually spoke.
- **Cost:** 1 call per 30 minutes of session, so 12 calls for a 6-hour session. The free tier allows about 20 calls per key per day for `gemini-3.8-flash`, counted in `data/.gemini_usage.json`.
- **Resumable:** it continues the next day when quota runs out.
- **Reversible:** `--undo` and `--redo`; `segments.jsonl` is never modified.
- **Held to the audio:** a correction far too long for the time its line took is turned away, and the original words stay.
- Without the audio it falls back to a much weaker text-only mode.

### 5.3 The archive and the two chats (RAG): every signed-in user

**Sources**
- `data/documents/`: 5 character sheets (fillable PDFs; the form fields are read), session notes, lore. Accepts PDF, MD, DOCX, TXT and HTML.
- `data/transcripts/`: 8 sessions so far.
- `data/Books/`: 7 rulebook PDFs (2024 PHB, DMG and MM, older editions, a homebrew campaign book). These are kept out of git.
- Lore written on the site (5.5).

**Indexing**
- Passages of about 220 words with 40 words of overlap, kept under their document headings. Transcripts are cut into windows of up to 2 minutes, and the answering model also gets the line or two on either side.
- Embeddings: **BAAI/bge-m3** (multilingual, so an Arabic question finds English text) and **BM25** for exact names.
- Incremental: only new or changed files are embedded again. The index is about 33 MB.
- Re-index from the CLI (`scribe rag ingest`) or from the site's Library page (admin only).
- The Books page's word search can be narrowed to some books or the house rules (**Search in**), and the rulings list to one session.

**How a question is answered**
1. **Router:** logistic regression over the question's embedding plus a few keyword counts, trained on 91 labelled examples (`config/router_examples.jsonl`). It decides between **one-step** and **multi-step**. The user can also force either.
2. **Search:** dense top 40 and BM25 top 40 are merged by reciprocal rank fusion into 30 candidates. **bge-reranker-v2-m3** (cross-encoder) reranks them, reading up to 1,024 tokens of each, and the answer uses the top 6. `scripts/search_accuracy.py` measures it on 48 questions (`config/search_questions.jsonl`): the right passage is in the top 6 for 47 of them.
3. **Multi-step only:** the LLM plans up to 4 sub-questions, each is searched (4 passages each), and one follow-up round runs if something is missing. The answer uses up to 10 passages.
4. **Answer:** the LLM writes from the passages only, citing `[1]`, `[2]`.
   - Gemini **Flash-Lite** first: about 500 calls a day per Google Cloud project on the free tier, as reported. The site counts calls and shows how many are left.
   - Then Flash and 2.5 Flash when it's overloaded.
   - Then a local **Ollama qwen3:4b** with no limit.
   - Without any of them, the sources are shown with no answer.
5. **The answer page** shows the route, the router's probability and the number of searches. The sources panel shows each passage's reranker, meaning and keyword scores. **Show context** loads the neighbouring passages, and **Show the moment** opens the transcript around a line.

**Other behaviour**
- **Two chats:**
  - The **Story** chat reads documents, transcripts and lore, never the rulebooks.
  - The **Rules** chat reads house rules first, then the 2024 books, then older editions (only for ideas, and it says so). At most 50% of its sources can come from the story.
- **Scope filter:** search only some sessions, documents or books.
- **Memory:** a follow-up question is searched together with the question it leans on (`rag/followup.py`); one that stands alone isn't. The last 3 turns are shown to the LLM. Conversations are stored only in each person's browser.
- **Spellings:** a question that uses one spelling of a name ("Hareedy / Haridy / هريدي") searches for all of them, from the glossary's `## Other spellings` and each character's aliases.
- **Trust order:** lore written by players and checked by the DM or an admin is trusted for who someone is. Transcripts are trusted for what happened at the table. Answers point out where the two disagree.
- **Something wrong?** under every answer starts a correction to the right page.

### 5.4 Rules: reading for everyone, changes for DM and admins

- **Books & house rules page.** Each book is split by its PDF bookmarks (the PHB has about 900), or by its headings when it has none, so "Grappling" is one section with page citations. There's a search box. House rules are added on the site or kept as files.
- **Rulings from the sessions.** The LLM reads the transcripts, about one call per 6,000 words, and lists the rulings the DM made and the house rules decided at the table, each with its moment. The DM and admins can add, fix and delete them. 8 sessions have been read so far.
- **Scanned PDFs have no text.** They need OCR first (`ocrmypdf`).

### 5.5 Lore: characters, NPCs, lore notes, and the review workflow

**Character pages** (4 player characters and 2 companions, from `config/party.toml`)
- The portrait, a full-body picture (it can be a looping video), the title, and who plays them.
- The sheet laid out for reading.
- Every session they appear in: how much they spoke, and each line where someone names them.
- "Ask about them" buttons.
- Parts written by players (Looks, Personality, Backstory, Goals, Bonds, Notes).
- **From X's story:** the LLM reads the whole backstory in one call (Gemini Flash) and builds a timeline, a summary of their family, teachers, friends and enemies, and cards for the people in it. Each item cites the page of the sheet it comes from. 5 have been read. The player, the DM or an admin starts a reading.

**NPCs** (49 so far)
- Found in the transcripts by the LLM, about one call per 6,000 words; the DM or an admin starts it.
- **Stars** are personal; **Important** is set for everyone by the DM or an admin.
- Each NPC page has:
  - the name, other spellings, a summary, "What we know", and every moment from the sessions;
  - pencils beside the name and the summary;
  - merge, "is actually one of the party" ("the goliath" was Arnok), and delete, for the DM and admins.
- The NPC list sorts by last mentioned, last updated, name or most mentioned, and filters by when they last came up (latest session, last 3, not in the last 3, never, or one session) and when their page last changed.
- **Names stay in step with the glossary, both ways.**
  - An NPC found under a misheard name takes the glossary's spelling ("Falorak" becomes Valthoraak), from the CLI or the Glossary page.
  - A name changed on an NPC's page rewrites the glossary's line and keeps the old name under Other spellings; undo reverses it.
  - The Glossary page lists the remaining differences with a suggested side ("the page is newer", "misheard in the sessions", "conflict: people wrote both", "only sounds alike"). **Sync** applies the clear ones and leaves conflicts for a person.
  - It also lists the NPCs the glossary lacks, with **Add**.

**Lore notes:** places, factions and events, written on the site. There is 1 so far.

**Suggestion and review workflow** (17 suggestions so far, all accepted; 13 history entries)
- **Who can suggest what:**
  - Members write about their **own** character only.
  - Members can add and change NPCs and lore notes.
  - A member's change waits for review. A DM's or admin's change goes in at once.
- **Reviewers (the DM and admins) get:**
  - a word-level Before/After diff;
  - "This will affect" (pages, spellings, stars);
  - warnings: stale text, a part emptied, a conflicting suggestion;
  - **Accept**, **Change the wording first**, or **Decline** with a note;
  - partial accept of some parts;
  - **Accept all N from a player**;
  - keyboard shortcuts.
- **Check against the sessions:** the LLM splits the suggestion into claims and marks each Matches, Contradicted or Not in the sessions, citing the moment. One call per press.
- **Merging conflicting suggestions:** **Merge with AI** (one LLM call, editable result) or **Merge by hand**.
- **"I remember it too / differently":** other members react to waiting suggestions.
- **History and Undo:** every accepted change keeps what it replaced. The DM and admins can undo, unless the text changed again since.
- **Indexing:** accepted text is indexed at once, re-embedding only that file.

### 5.6 Plans: players only, never the DM

- **Guild plans:** every player sees them; the DM never does.
  - Any player posts one.
  - Admins edit directly; others suggest edits, which wait for an admin.
  - The author asks to delete; an admin deletes or restores.
- **Private plans:** the author shares with nobody, the whole guild (which can't be undone), or chosen people. The DM can be chosen, with a warning.
- **On every plan:** status (Idea, Underway, Done, Dropped), steps with owners, ticks, "I'm in / I'm against" votes, comments, and "New for you" badges.
- **Kept out on purpose:** plans are never indexed (no answer can quote one) and never committed to git (`data/plans/`).

### 5.7 Pictures, greetings and voices

**Pictures and greetings**
- Each character has a folder in `assets/<Name>/`: `portrait.png`, `full.png` or `full.mp4`, and `voice.mp3`.
- When a player signs in, or returns after 6 or more hours, their character greets them: the picture moves and the voice plays once.
- The DM is greeted with `assets/DM/`.
- A party banner on Home highlights each character when you point at them.

**The Picture and voice page** (the character's player, the DM or an admin; the DM's own page is for the DM and admins)
- Upload pictures, GIFs or videos and a greeting, and choose which greets.
- Delete is a soft delete with **Restore**.
- Uploads are kept in `data/art/`, outside git.

**The Voices page** (`#voice/<who>`, in the Party menu; the same privileges)
- The voice samples (each with its words and mood), the voice clone and what it said, and the lines for each page.
- **Conversations:** a grid of character against character: what one says on the other's page and what the host answers, played in turn, with the empty squares marked and a link to fill each. A player sees only their own character's row and column, and hears only their own lines and the answers to them (`GET /api/conversations`).

**Voice clones**
- **Make the voice** learns a voice from the samples. **Say it** speaks typed text (up to 500 characters) in that voice and keeps each phrase as an MP3 to replay, download or use as the greeting.
- **On the PC (free, the default):**
  - **OmniVoice** (k2-fsa) says English, and **VoiceTut-TTS** (its Egyptian Arabic fine-tune) says phrases with Arabic letters. Only one is on the GPU at a time; swapping takes about 20 s.
  - It runs in its own venv as a worker subprocess (JSON lines over stdin/stdout) that the site starts on demand and stops after 5 idle minutes.
  - It learns from **one** sample (2 to 20 s, best 5 to 10 s) whose exact words must be typed in.
  - ElevenLabs-style tags in phrases: `[pause]` and `[brief/long pause]` become real silences, and `[laughs]` and `[sighs]` become sounds. Mood tags such as `[Calm, amused]` are left out, because the model can't follow them; the mood comes from the sample. A line whose mood changes is cut at each mood, each part said from the sample marked with a mood that suits it, and the parts joined.
- **ElevenLabs (paid only, unused):** code supports per-character keys with rotation, but the free plan can't clone.

**Comics:** a reader for comics the group made, with pages from `assets/comics/<title>/`.

### 5.8 Glossary, sessions, library, people

- **Glossary page** (DM and admins): view `config/glossary.txt` by section, add lines, edit the whole file (it detects conflicting saves; the last 30 versions are kept), sync it with the NPC pages (5.5), and add NPCs it doesn't have yet.
- **Sessions page:** the list of sessions. The DM and admins number them.
- **Library** (admin uploads, deletes and re-indexes; everyone sees the file list): drag and drop to upload, up to 50 MB.
- **People** (admins): who can sign in, which character each login plays, and **Remove**.

### 5.9 Sign-in, sharing and security

- **Logins:** created on the PC (`scribe users add NAME [--admin|--dm]`).
  - Passwords must be 8 or more characters and are stored as hashes in `config/users.toml` (not in git).
  - A cookie session lasts 30 days.
  - 8 wrong passwords lock that name for 15 minutes.
  - Changing a password signs that person out everywhere.
- **No logins:** with no logins defined, the site is open on the PC itself but **refuses all tunnel traffic**.
- **Every rule is enforced twice:** the page hides what you can't do, and the API refuses it (403).
- **Secrets:** `.env` holds the Gemini keys (`GEMINI_API`, `GEMINI_API_2`, …), optional `ELEVEN_API_KEY*` and `HF_TOKEN`. It's read on each use, so new keys need no restart.

---

## 6. Who can do what (permission matrix)

✔ = allowed. "→ review" = allowed, but it waits for the DM or an admin. "PC" = only by running a command or editing files on the operator's PC.

| Action | Visitor | Member | DM | Admin | Notes |
|---|---|---|---|---|---|
| See the sign-in page, crest and party picture | ✔ | ✔ | ✔ | ✔ | |
| Ask the Story or Rules chat, see sources | | ✔ | ✔ | ✔ | Uses Gemini quota |
| Browse party, NPCs, lore notes, sessions, rules, comics, the Library list | | ✔ | ✔ | ✔ | |
| Write about **own** character | | → review | ✔ | ✔ | Login must be linked to the character |
| Write about **another** character | | ✗ | ✔ | ✔ | |
| Add or change an NPC or lore note | | → review | ✔ | ✔ | |
| React to others' waiting suggestions ("I remember it too") | | ✔ | API allows | API allows | Not your own. The page offers it to members only |
| Accept, decline, merge, check, accept-all, undo | | | ✔ | ✔ | |
| Star an NPC (personal) | | ✔ | ✔ | ✔ | |
| Mark an NPC important (for everyone) | | | ✔ | ✔ | |
| Merge NPCs, "one of the party", delete an NPC | | | ✔ | ✔ | |
| **Delete a lore note** | | | ✗ | ✔ | An inconsistency: the DM can delete NPCs but not notes |
| Find NPCs or rulings in the sessions (LLM run) | | | ✔ | ✔ | Also from the CLI |
| Read a character's story (LLM) | | Own only | ✔ | ✔ | |
| Add, edit or delete house rules and rulings | | | ✔ | ✔ | |
| View or edit the glossary, sync it with the NPC pages, add NPCs to it | | | ✔ | ✔ | Members can't even see it. A member's accepted rename still reaches the glossary |
| Number sessions | | | ✔ | ✔ | |
| Upload or delete documents, re-index | | | ✗ | ✔ | |
| People page: list, remove, link a login to a character | | | | ✔ | |
| Create logins, set passwords and roles | | | | PC | `scribe users …` |
| Picture and voice page, Voices page (clone, lines, conversations) | | Own character | ✔ (any, and the DM's own) | ✔ | |
| See guild plans, post one | | ✔ | ✗ never | ✔ | Admins are also players |
| Edit a guild plan directly | | → admin | ✗ | ✔ | |
| Private plans | | Own, plus the people chosen | Only if chosen | Own, plus if chosen | Admins don't see others' private plans |
| Transcribe, correct, ingest from the CLI, set up voices, tunnel, config, `.env`, assets | | | | PC | Operator only |

---

## 7. Resources and costs

**GPU (8 GB) budget**

| Thing | VRAM | When |
|---|---|---|
| Transcription (QwenCleo, batch 8) | 6.5 to 7 GB | During a run. Can't coexist with the site comfortably. |
| The site's embedder and reranker | About 2.5 GB | While the site runs |
| Voice model (OmniVoice or VoiceTut, one at a time) | Not measured yet | While making phrases; freed after 5 idle minutes |
| Ollama qwen3:4b | About 3 GB | Only when Gemini is out |

**LLM calls (Gemini free tier) by feature**

| Feature | Calls |
|---|---|
| One-step answer | 1 (Flash-Lite) |
| Multi-step answer | 2 to 3 |
| Correction | 1 per 30 minutes of audio (`gemini-3.8-flash`, about 20 a day per key, counted separately) |
| Find NPCs or rulings | About 1 per 6,000 transcript words |
| Read a character's story | 1 per character (Flash) |
| Check a suggestion against the sessions | 1 |
| Merge with AI | 1 |

**Models downloaded:**
- bge-m3 and bge-reranker-v2-m3: about 4.5 GB.
- QwenCleo-ASR.
- OmniVoice and VoiceTut, their audio tokenizer and the voice environment's torch: about 7.5 GB together.
- Optionally pyannote and Ollama models.

---

## 8. Data and storage

| Where | What | In git? |
|---|---|---|
| `data/recordings/` | Craig zips, phone audio | No |
| `data/transcripts/<id>/` | transcript.json, .txt, .srt, dropped, segments, recording.json, corrections | **Yes** |
| `data/documents/` | Character sheets, notes | **Yes** (characters) |
| `data/Books/*.pdf` | Rulebooks | No |
| `data/index/` | Embeddings and BM25 | No |
| `data/lore/` | NPCs, notes, characters, suggestions, history, stories, "not NPC" list | **Yes** |
| `data/rules/` | Rulings and house rules | **Yes** |
| `data/plans/` | Plans (players' secrets) | No, on purpose |
| `data/art/` | Uploaded pictures, voice samples, cloned voices | No (personal) |
| `data/voices.npz` | Players' voice prints | No (personal) |
| `config/users.toml`, `.env`, `data/.session_secret` | Logins and keys | No |
| `config/*.toml`, `glossary.txt`, `router_examples.jsonl` | Settings | Yes |

**Two risks to flag:**
- **The repository may be public.** The hosting plan, written earlier, says the GitHub repo `AhmedHossam61/criag-trnscription` is public. Session transcripts, lore and character sheets are committed. This wasn't re-checked when this brief was written.
- **There are no automatic backups.** `data/plans/` and `data/art/` live only on the PC.

---

## 9. Engineering practice

- **Code layout:**
  - `src/craig_transcriber/{cli, transcription, correction, llm, rag, server}`;
  - `scripts/setup.cmd` and `setup_voice.cmd` (uv-based environment setup);
  - `tests/`.
- **One CLI entry point:** `scribe` (`craig`, `phone`, `correct`, `import`, `rag`, `serve`, `rules`, `npcs`, `stories`, `users`).
- **Configuration:** `config/rag.toml` (models, retrieval, router, LLM providers, server, voices) and `config/party.toml` (the roster).
- **Writing style:** plain-English messages and docs. Windows-first (PowerShell and cmd commands). Some files use CRLF line endings.
- **Tests:** fakes for the embedder, reranker, LLM, voice model and torch, so they need no GPU or network. What isn't tested:
  - answer quality;
  - transcription accuracy (except ad-hoc comparisons);
  - frontend behaviour;
  - load.
- **Evaluation:** `scribe rag router-eval` (router accuracy on its examples) and `scribe rag search` (retrieval only). There's no question/answer evaluation set.

---

## 10. What it can't do today (limits and why)

**Availability and scale**
- The site is down whenever the PC is off or asleep.
- Heavy transcription and serving fight for the one GPU.
- One process with file storage. That's fine for 5 users; it was never tested with more.

**Transcription**
- Names are misheard until Gemini correction runs, and correction is limited by the free quota.
- There's no live or real-time transcription during a session.
- The DM's track mixes narration with every NPC's voice, and nothing attributes lines to NPCs.
- In-character and out-of-character talk aren't separated.
- Overlapping speech on phone recordings goes to the loudest person.

**Archive and chats**
- They know only what's in the files. Scanned PDFs need OCR.
- Answers depend on transcript quality and the free LLM quota.
- When Gemini is exhausted, the local fallback (qwen3:4b) is noticeably weaker.
- Conversations live in one browser: there's no sync across devices and no shared threads.
- Answer quality has no systematic evaluation.

**Lore**
- NPC and ruling extraction cost LLM calls and can be wrong; humans review afterwards.
- A lore note can't be deleted by the DM (admin only).
- Members can't upload documents.

**Voices**
- The local voice learns from one sample, can't act out moods on request, and gets Egyptian Arabic words wrong more often than English.
- ElevenLabs quality needs a paid plan.

**Notifications:** none outside the site (no email or push); only badges on the site.

**Interface:** English only, one campaign and party, no mobile app (the web page works on phones).

**Operations:** no CI, no automated backups, no monitoring. Logs go to the console and `data/art/_local/worker.log`.

---

## 11. Already tried or decided (please don't re-suggest without a new reason)

| Tried or decided | Result |
|---|---|
| Beam search 4 instead of 1 | No real gain (12 lines better, 11 worse, 2 more invented lines) at 2 to 3× the time. Kept at 1. |
| Batch sizes | QwenCleo's own wrapper doesn't batch, so the Qwen3-ASR model under it is loaded directly. 32 clips a batch since December 2026 (16 before), not timed yet. |
| Hotwords for names | QwenCleo's wrapper ignores them; the model under it takes them (`--names`, off unless asked for, not measured yet). Gemini correction with a glossary stays the main way. |
| Transcript passages that overlap | 1 or 2 shared lines found no more than none (30 to 32 of 40 questions). The lines around a passage go to the answering model instead. |
| Pause that splits lines | 1.5 s (whole sentences) replaced 0.45 s. |
| Hallucination control | Peak-dB gate, speech-ratio gate (Silero), phrase blacklist, n-gram loop detector, re-screen at write time. |
| Diarization for phone audio | The built-in detector was 96% correct in a test; pyannote is optional and better with overlap. |
| Answer model | Flash-Lite for its larger free quota; Flash for story reading; Ollama qwen3:4b as the no-limit fallback. |
| Retrieval | Hybrid dense + BM25 with RRF and a cross-encoder reranker; a router to choose one-step or multi-step. |
| ElevenLabs instant voice cloning | Needs a paid plan (the free plan returns a 400 error), so it moved to local models. |
| VoiceTut for every phrase | It gave English an Egyptian accent and pulled voices toward its speakers, so English now goes to base OmniVoice. |
| The voice worker reading stdin in a thread | It deadlocked `import torch` on Windows, so it now reads on the main thread and the site handles idle timeouts. |
| Plans in the index or in git | Excluded on purpose (privacy from the DM). |

---

## 12. Planned or considered, not built

- **Option B, free cloud hosting** (`docs/HOSTING-PLAN.md`), so the site stays up when the PC is off:
  - Render free tier;
  - a read-only site;
  - Gemini embeddings or an ONNX `multilingual-e5-small` instead of bge-m3;
  - no reranker;
  - Groq or OpenRouter as a second free LLM;
  - data shipped as a private GitHub "bundle" by `scribe publish`.

  Risks: free quotas changing, cold starts, weaker retrieval.
- **Transcription ideas** (from `docs/notes/info.md`):
  - try the `qwen3asr` backend, which takes hotwords but loses the Egyptian fine-tune;
  - an LLM pass to split in-character from out-of-character talk and attribute the DM's lines to NPCs;
  - per-scene recaps;
  - `faster-whisper` or Cohere as a fast rough draft;
  - Silero VAD for open-mic speakers;
  - more hallucination patterns.
- **Voices:** one voice per mood (a sample per mood).

---

## 13. Fixed versus open to change

**Fixed:**
- $0 budget;
- the single RTX 3050 PC as the place where transcription happens;
- Egyptian Arabic with English;
- 5 users;
- the DM kept out of plans;
- personal audio and voice data kept out of git.

**Open:**
- every model choice and retrieval setting;
- the architecture (file storage, the single big frontend file, the one-function backend);
- hosting (Option B or alternatives);
- which features to keep, cut or simplify;
- permissions (for example, letting the DM delete notes or re-index);
- testing and evaluation;
- interface and design.

---

## 14. Questions we'd like answered

1. **Where are the biggest wins for the table?** Which existing features matter most to a 5-person D&D group, and which are over-built?
2. **Answer quality:** how to measure and improve the RAG answers in Arabic and English within free tiers and 8 GB.
3. **Transcription accuracy for names and terms:** better use of the glossary, a different backend, or post-processing.
4. **Reliability and operations:** backups, the risk of a public repo, monitoring, what happens when quotas run out mid-session.
5. **Security and privacy:** a public Funnel address with password logins, Gemini's free-tier data terms, voice prints and samples.
6. **Maintainability:** split `app.js` and `app.py`? Move from JSON files to SQLite? Add frontend tests or CI? What is worth it for a one-developer, AI-assisted project?
7. **Hosting:** is Option B sound, or is there a better $0 route?
8. **Permissions:** are the roles right?
9. **New features worth their cost.** For example:
   - session recaps;
   - NPC attribution on the DM's track;
   - in-character vs out-of-character splitting;
   - notifications;
   - shared conversations;
   - a timeline of the campaign.

---

## Appendix A: command cheat sheet (operator, PowerShell)

```powershell
.\.venv-qwencleo\Scripts\Activate.ps1
scribe craig "data\recordings\SESSION.zip" --session 19        # transcribe a Craig zip
scribe phone "data\recordings\SESSION.m4a" --num-speakers 5     # transcribe one mixed recording
scribe correct -o data\transcripts\ID --audio "data\recordings\SESSION.zip"   # Gemini correction
scribe import "OLD\transcript.txt"                              # an old transcript as a session
scribe rag ingest                                               # index new or changed files
scribe serve                                                    # the site on http://127.0.0.1:8000
scribe rag ask|search|classify|status|router-eval               # archive from the terminal
scribe rules extract [--dry-run]   |  scribe rules books
scribe npcs find [--dry-run]       |  scribe npcs names [--apply]
scribe stories read [--dry-run]    |  scribe stories list
scribe users add NAME [--admin|--dm] | passwd | role | remove | list | character NAME CHAR
scripts\setup_voice.cmd                                         # local voice models (cmd)
tailscale funnel --bg 8000                                      # share the site
```

## Appendix B: terms

- **Craig:** a Discord bot that records each speaker as a separate track.
- **Diarization:** working out who spoke when in one mixed recording.
- **RAG:** retrieval-augmented generation; the answer is written only from retrieved passages.
- **BM25:** keyword ranking.
- **RRF:** reciprocal rank fusion, a way to merge two ranked lists.
- **Reranker:** a cross-encoder that scores each question and passage together.
- **Router:** the classifier that chooses one search (one-step) or several (multi-step).
- **Funnel:** Tailscale's free public HTTPS tunnel to a local port.
- **OmniVoice / VoiceTut-TTS:** open-source zero-shot voice cloning models. VoiceTut is OmniVoice fine-tuned on Egyptian Arabic.
- **In-character / out-of-character:** talk as the character, or as the player at the table.
