# How to run everything

Everything goes through one command, `scribe`:

| You want to | Command | Part |
|---|---|---|
| **Do everything after a session, in one go** | `scribe update` | below |
| Transcribe a Craig zip from Discord (one track per player) | `scribe craig` | A |
| Transcribe one mixed recording (a phone on the table, a Zoom export, ...) | `scribe phone` | B |
| Fix misheard names and terms with Gemini | `scribe correct` | C |
| Ask questions about your documents and sessions | `scribe serve` (chat UI) or `scribe rag` | D |

All commands below are for **PowerShell**, run from the project folder
`G:\AI_ML\Projects\Criag_transcriber`. Recordings go in `data\recordings\`,
transcripts land in `data\transcripts\<recording id>\`, and the documents the
archive answers from go in `data\documents\`.

### After a session: one command

Put the Craig zip in `data\recordings\`, then:
```powershell
scribe update --dry-run      # what it would do, and how many calls: nothing runs
scribe update                # do it
```
It runs every step below in order, and each does only what's new:

1. **Transcribe** each Craig zip in `data\recordings\` that has no transcript yet, and the clips an earlier run couldn't (Part A; up to 3 tries each, then it goes on without them).
2. **Correct** each session not fully corrected, with its zip or phone recording (Part C). A correction far too long for the time its line took is put back to the speech model's words first.
3. **Find the rules, the NPCs, the places, the items and the links between them** in the sessions not read yet (D.12, D.13).
4. **Write the recap** ("Previously on…", on Home) of each session without one, or whose lines changed since; one the DM edited is left alone (D.9).
5. **Read the characters' stories** not read yet, or whose sheet changed (D.9).
6. **Read the class and level** of each character who has none yet, from their sheet (D.9). Once each: after that, levels go up on the site.
7. **Read the newest session for the Knowledge page**: what the AI asks you, and what it would record (D.9). About 25 to 60 calls.
8. **Read each session in detail**, for the summaries to download (D.9). The most calls, so it comes last.
9. **Index** it all, so both chats find it (D.2).

Run it whenever you like: what's done is skipped, so a second run straight after does nothing. When Gemini's daily quota runs out, that step stops. When Google is too busy to answer ("503", "high demand"), it waits a minute and asks again, then four minutes; still busy, the run leaves the recaps, stories, levels, Knowledge and details for next time, because Google counts every try as one of the day's calls, answered or not. Run it again in an hour or so. The end of the run says what's still to do, and the next run carries on there. A session whose correction isn't finished isn't read for rules, NPCs, places, items or its recap yet: read before its names are fixed, it would be read again after. A session corrected later is read again anyway, and what was edited on the site is kept.

- **Number it as you go**: `scribe update data\recordings\craig-XYZ.sesx.zip --session 20` (or number it on the site's Sessions page later).
- **One session in two recordings** (Craig stops at 6 hours): name both zips with the one number, `scribe update data\recordings\FIRST.sesx.zip data\recordings\SECOND.sesx.zip --session 21`. The site shows them as part 1 and part 2, by when each started.
- **Any Craig zip is found**, whatever it's called: Craig now names some downloads by a key alone (`ys2wgC9….sesx.zip`), and the recording's id is read from inside the zip.
- **Leave a step out**: `--skip correct`, or several: `--skip rules --skip stories`. The steps are `transcribe`, `correct`, `rules`, `npcs`, `places`, `items`, `links`, `recaps`, `stories`, `levels`, `knowledge`, `index`.
- **A phone recording** needs `scribe phone` first (Part B: it asks how many speakers). Then `scribe update` does the rest.
- **The site.** Transcribing shares the GPU with `scribe serve`, so stop the site for a long recording; the command warns you if it's running. Afterwards, restart `scribe serve` so the chats use the new index (the command says so).

Each step is also its own command, as in the parts below.

---

## 0. One-time setup

### 0.1 Requirements
- An NVIDIA GPU with CUDA (tested on an RTX 3050 8 GB).
- `ffmpeg` on the PATH. Check with `ffmpeg -version`. If it's missing: `winget install Gyan.FFmpeg`.
- `uv`. Check with `uv --version`. If it's missing: `winget install --id=astral-sh.uv -e`.

### 0.2 Create the environment
The `.venv-qwencleo` environment already exists on this machine, with the project installed in it. To rebuild it from scratch (from **cmd**, not PowerShell):

```cmd
scripts\setup.cmd qwencleo
```

This installs torch, the speech model, and this project (`scribe`, the archive and the chat UI).

The voice clones on the lore site can run on this PC too, in an environment of their own (D.9, "A voice on this PC"):

```cmd
scripts\setup_voice.cmd
```

If you ever change `pyproject.toml` or move the folder, re-install the project into the environment:

```powershell
uv pip install --python .\.venv-qwencleo\Scripts\python.exe -e ".[rag,server,correct]"
```

### 0.3 Activate it (every new terminal)

```powershell
.\.venv-qwencleo\Scripts\Activate.ps1
```

The prompt should start with `(.venv-qwencleo)`. If `scribe` is not found, or you see `No module named 'qwencleo_asr'`, you are in the wrong environment (for example `.venv`). Run `deactivate`, then activate `.venv-qwencleo`.

### 0.4 Check everything works

```powershell
scribe craig --check-env
```

After changing the site's code, `python scripts\check_pages.py` opens every page in Chrome (hidden) on a computer's width and a phone's, on a copy of your data with stand-in models, and lists any script error, failed call to the server, error box, or page wider than the screen. Then it presses through a few flows a player goes through: typing on Home while it redraws itself, leaving a page with something typed and not saved, and Back with a phone's menu sheet open (`--flows` runs just those). It takes about a minute, writes nothing of yours, and sends nothing anywhere; `python scripts\check_pages.py maps people` checks just those pages, `--show` shows the browser.

---

## Part A: Craig recordings (`scribe craig`)

### A.1 Transcribe a session
Put the Craig `.zip` in `data\recordings\` (no need to extract it) and run:

```powershell
scribe craig "data\recordings\craig-v3owGZBtlLQA-kLUAHXQ8yB5gQu8PPAhxF3gfZdDmYF.sesx.zip" --session 19
```

- The output goes to `data\transcripts\<recording id>\`, here `data\transcripts\v3owGZBtlLQA\`. Use `-o FOLDER` to choose another.
- `--session 19` is the campaign's session number: the archive and the site call it **Session 19 (2026-11-21)**, so "what happened in session 19?" finds it and you can pick it by number in the chat (D.3). It's optional; you can number a session later, or change its number, on the site's **Sessions** page or with `--rewrite-outputs --session 19` (A.5). A resumed run keeps the number.
- Speaker names come from `config\speaker_map.txt` automatically (see A.3).

The output folder will contain:

| File | What it is |
|---|---|
| `transcript.txt` | Readable transcript, grouped by speaker. **Start here.** |
| `transcript.srt` | Subtitles with timestamps (opens in VLC next to the audio). |
| `transcript.json` | Everything, for scripts. The archive (Part D) reads this. |
| `dropped.txt` | Lines the filters threw away as likely hallucinations. Check it if something seems missing. |
| `segments.jsonl` | Raw progress log used for resume. Don't edit it. |
| `recording.json` | Which recording and settings this folder belongs to, and its session number (`"Session": "19"`). |

### A.2 Stop and resume
Press `Ctrl+C` any time. To continue, run **the exact same command** again; finished parts are skipped. The command refuses to mix a different recording into the same folder.

### A.3 Speaker names: `config\speaker_map.txt`
Craig names tracks by Discord username. `config\speaker_map.txt` renames them:

```
ahmedhoss61  = Kael
geniusgamerm = Dungeon Master
jockie*      = SKIP      # music bot: not transcribed at all
```

- The left side ignores case, and `*` matches anything.
- `SKIP` drops that track.
- If a run shows a raw username, add a line for it and use A.5 to rename without re-transcribing.
- To use a different file, pass `--speaker-map FILE`.

### A.4 Try it on a few minutes first

```powershell
# Only the first 5 minutes
scribe craig "data\recordings\session.zip" -o data\experiments\test --limit 300

# Just show how much speech there is per player; no GPU
scribe craig "data\recordings\session.zip" --dry-run

# A window in the middle: 03:15:00 to 03:20:00 (seconds = h*3600 + m*60)
scribe craig "data\recordings\session.zip" -o data\experiments\window --start 11700 --limit 12000
```

Use `data\experiments\` for tests: the archive only reads `data\transcripts\`, so trial runs don't end up in the answers. To compare settings, run the same window into a separate folder per setting and read the two `transcript.txt` files side by side.

### A.5 Re-write the transcript without re-transcribing
Use this after editing `config\speaker_map.txt`, or after the hallucination filters are updated:

```powershell
scribe craig --rewrite-outputs -o data\transcripts\v3owGZBtlLQA
scribe craig --rewrite-outputs -o data\transcripts\v3owGZBtlLQA --session 19   # and number it
```

It takes seconds and doesn't use the GPU.

### A.6 Older output folders (`--min-gap`)
Folders made before the "whole sentences" change used the older 0.45 s setting. The command stops and tells you if you mix settings.

- **To finish or rewrite an old folder as-is**, add `--min-gap 0.45`.
- **For the better, whole-sentence version**, transcribe again into a **new** folder.

### A.7 Useful options

| Option | Default | When to change it |
|---|---|---|
| `--min-peak-db` | `-40` | Skips near-silent chunks (mic hiss) that the model turns into invented sentences. Use `-35` if you still see junk such as "web development"; use `-45` if a quiet player loses real lines. |
| `--min-gap` | `1.5` | Pause length (seconds) that splits a player's speech. Higher gives longer lines. |
| `--batch-seconds` | `120` | Lower it (e.g. `60`) if you get out-of-memory errors or the run is very slow. |
| `--batch-size` | `32` | Max chunks per GPU batch (`--batch-seconds` limits it too). It was 16: go back to `--batch-size 16` if a run is slower or runs out of memory. |
| `--names`, `--names 50` | off | Gives the speech model the campaign's names (30, or as many as you say) from the glossary to listen for. An experiment: try it on ten minutes first (A.4), with and without, in two folders, since a model told a name can also hear it where nobody said it. |
| `--hotwords FILE` | off | The same with your own list, one name per line. |
| `--beams` | `1` | Beam search. Tested with `4` on 5 minutes checked against the audio: no real gain (12 lines better, 11 worse) and 2 more invented lines, at 2–3× the time. Leave at `1`. |
| `--start` | none | Start N seconds into the recording, for testing a window (see A.4). |
| `--min-speech-ratio` | `0.25` | Clips up to 6 s where a speech detector hears talking in less than 25% of the clip are skipped (laughs, breaths, lip smacks the model writes sentences for). `0` turns it off; `0.35` is stricter but may cut real one-word replies. |
| `--language` | `auto` | `ar` forces Arabic output; `en` forces English. |
| `--scratch-dir` | system temp | Temporary audio needs about 1 GB per player per 8 hours. Point it at a roomy drive if C: is tight. |

Speed: about 4× realtime. One hour of *speech* (not recording length) takes about 15 minutes.

---

## Part B: one mixed recording (`scribe phone`)

The command does three things:

1. **Who spoke when.** Splits the recording into speaker turns (diarization).
2. **Who is who.** Names each speaker by comparing their voice with saved voice profiles.
3. **Transcribe.** Uses the same model, filters and resume as Part A.

### B.1 Build the voice profiles (once)
The profiles are learned from your Craig recordings, where each track is one known person:

```powershell
scribe phone --enroll "data\recordings\craig-F4fL0XAStKft-NbceN5GheS_qljB8l0sFInUlcqgBPm.sesx.zip" "data\recordings\craig-v3owGZBtlLQA-kLUAHXQ8yB5gQu8PPAhxF3gfZdDmYF.sesx.zip" --speaker-map config\speaker_map.txt
```

- This writes `data\voices.npz` and takes about 2 minutes per recording. **It is already done** for three earlier sessions.
- Each new Craig session you enroll **adds** to the profiles, which makes matching more reliable.
- To start over, delete `data\voices.npz`.
- `voices.npz` contains your friends' voice prints, so it is kept out of git on purpose.

### B.2 Transcribe the recording
Any audio or video format ffmpeg reads works (m4a, mp3, wav, ogg, mp4, ...):

```powershell
scribe phone "data\recordings\session.m4a" --num-speakers 5 --session 19
```

The output goes to `data\transcripts\phone-session\` (or `-o FOLDER`). `--session` is the campaign's session number, as in A.1. Always pass `--num-speakers` with the number of people who talk; it matters a lot for accuracy.

The console shows the speakers it found and how sure it is about each:

```
Speakers:
  SPEAKER_00     8.4 min  -> Dungeon Master   (closest voice: Dungeon Master 0.84)
  SPEAKER_04     0.7 min  -> Arnok            (closest voice: Arnok 0.59)
```

- Scores above about **0.5** are confident.
- A speaker scoring under 0.45 isn't named and shows up as `Speaker N`.

Besides the files from A.1, the output folder gets:

| File | What it is |
|---|---|
| `speaker_samples\SPEAKER_00.wav` ... | A ~12-second clip of each speaker. **Listen to these to check the names.** |
| `speakers.json` | Speaker → name, with the similarity scores. |
| `diarization.json` | The saved "who spoke when". Re-runs reuse it instead of redoing it. |

Resume works like A.2: run the same command again.

### B.3 Fix or set names (no re-transcribing)
Make a text file, e.g. `config\phone_names.txt`:

```
SPEAKER_03 = Thalion        # rename by speaker id
Speaker 6  = Guest          # or by the name currently shown
Vaelor     = SKIP           # hide someone from the transcript
```

Then run:

```powershell
scribe phone --rewrite-outputs -o data\transcripts\phone-session --speaker-map config\phone_names.txt
```

### B.4 Better speaker detection with pyannote (optional, recommended)
Without setup, the command uses its **built-in** detector, which scored 96% correct in testing. **pyannote** is usually more accurate, especially when people talk over each other. It is free but needs a Hugging Face account:

1. Create a token (type "Read") at https://hf.co/settings/tokens.
2. Open https://hf.co/pyannote/speaker-diarization-community-1 and accept the conditions.
3. Give the token to the command, in either of two ways:
   ```powershell
   # Option 1: for this terminal only
   $env:HF_TOKEN = "hf_xxxxxxxxxxxxxxxx"

   # Option 2: save it once for good
   hf auth login
   ```

After that, `scribe phone` uses pyannote automatically (`--diarizer auto`). To force one or the other:

```powershell
--diarizer pyannote   # error if it can't load (shows why)
--diarizer basic      # always the built-in one
```

### B.5 Redo the speaker detection
The "who spoke when" result is saved. To redo it, for example with a different `--num-speakers` or after setting up pyannote, use a new `-o` folder. Alternatively, delete `diarization.json` **and** `segments.jsonl` from the old folder.

### B.6 Try it on a few minutes first

```powershell
# Speakers and names only, no transcription (about 1 minute)
scribe phone "data\recordings\session.m4a" -o data\experiments\phone --num-speakers 5 --dry-run

# First 5 minutes, fully transcribed (a full run into the same folder starts over: the trial is set aside)
scribe phone "data\recordings\session.m4a" -o data\experiments\phone5 --num-speakers 5 --limit 300
```

### B.7 Useful options

| Option | Default | Meaning |
|---|---|---|
| `--num-speakers N` | none | Number of people talking. **Always set it.** |
| `--min-speakers` / `--max-speakers` | none | Use these instead when you're not sure (pyannote only). |
| `--voices FILE` | `data\voices.npz` | Which profile file to use. |
| `--diarizer` | `auto` | `auto`, `pyannote` or `basic` (see B.4). |
| `--hf-token` | `$HF_TOKEN` | Token for pyannote, passed on the command line. |
| `--min-gap` | `1.5` | Joins one person's turns across pauses up to this many seconds. |
| `--min-peak-db` | `-50` | Skips near-silent chunks (laxer than Craig because phones always have room noise). |
| `--limit`, `--dry-run`, `--batch-seconds`, `--language`, `--scratch-dir` | | Same as Part A. |

Speed: about 15 minutes per hour of recording on the RTX 3050.

### B.8 Tips for recording with a phone
- Put the phone **in the middle of the table**, not next to one person.
- Use a recorder app that saves **WAV**, or m4a at **128 kbps or higher**.
- Turn off "voice note" noise reduction or "speech enhancement" if the app has it.
- Fewer people talking at once means better speaker names and better text.
- Quiet speakers (e.g. Arnok) are the hardest; sitting closer to the phone helps.

---

## Part C: fix misheard words with Gemini (`scribe correct`)

The speech model gets names, D&D terms and fast slang wrong: "religion check" comes out as "الريجيت شيك" and "Arnok" as "ارضك". After transcribing (Part A or B), this sends Gemini **the audio** of each window together with the transcript lines and your glossary. Gemini fixes what it hears is wrong, and marks lines where nobody actually spoke.

From a Craig zip, Gemini hears **each line from its own speaker's microphone**: the lines are cut from their players' tracks and played one after another, with a short silence between. With everyone mixed together, two players talking at once could swap words: a check of Session 18 against its audio found Gemini putting one player's words on another's line. A phone recording has one microphone, so its window is sent as it is. A transcript begun the old way, with everyone mixed, is finished that way; `--redo` corrects it all again line by line.

**Checking the quality.** To see how good a transcript is, give Gemini (2.5 Pro, in the browser) five busy minutes of the audio and our text of them, and ask for every mistake. `data\experiments\gemini-check\` has one made from Session 18 (01:42:00 to 01:47:00), with the instructions at the top of the text file; its report led to the line-by-line audio, the rules in the correcting prompt (Arabic prefixes on English words, Arabic that sounds like English, never moving a number or a word between lines) and the game terms added to the glossary.

### C.1 Setup (once)
- **API keys:** put them in `.env` in the project folder (see `.env.example`):
  ```
  GEMINI_API=your-first-key
  GEMINI_API_2=your-second-key
  ```
  Get keys at https://aistudio.google.com/apikey. When one key runs out of quota, the next takes over. Add as many as you like: any name that starts with `GEMINI_API` counts (`GEMINI_API_6`, `GEMINI_API_7`, ...), each with its own name, and it's used from the next call on, with no restart. A key Google doesn't accept is passed over, and the health panel says which one it is. The free quota is per Google Cloud project, so a second key of the same project adds no calls. `scribe keys` tries every key with one tiny call for each model and says what Google answers (`--dry-run` calls nothing). The "calls left" shown start from `daily_limit` in `config\rag.toml`, a guess; once Google turns a key away for the day, its own number is used. `.env` is kept out of git.
- **Glossary:** edit `config\glossary.txt` with your campaign's names and words (NPCs, places, items, how names get misheard). Names matter most; Gemini knows the D&D rules already.
  The lore site reads it too. Its answering model gets the glossary as background, so it knows who an NPC is. Under `## Other spellings`, list a name's spellings on one line, separated by ` / ` (`Hareedy / Haridy / هريدي`), the preferred one first. A question that uses any of them then searches for all of them. Changes apply on the next question, with no restart or re-index. Everyone can read it on the site, and the DM and admins add to it there (**Glossary**, D.15).

### C.2 Run it

```powershell
# Craig session: pass the same zip (config\speaker_map.txt is used for SKIP tracks)
scribe correct -o data\transcripts\v3owGZBtlLQA --audio "data\recordings\craig-v3owGZBtlLQA-kLUAHXQ8yB5gQu8PPAhxF3gfZdDmYF.sesx.zip"

# Phone session: pass the recording
scribe correct -o data\transcripts\phone-session --audio "data\recordings\session.m4a"
```

- **One call per 30 minutes of session.** A 6-hour session needs 12 calls; the free tier gives about 20 per key per day. Played one after another, a Craig window's lines make about 34 minutes of audio.
- **The lines around it.** Each window is sent with the last lines before it and the first after, to read, not to correct. When Google answers with another model than the one asked, the run says so.
- **Progress is saved after every call.** If the daily limit is reached, run the same command the next day and it continues. When Google is busy ("503 UNAVAILABLE", "high demand"), the window is tried again after a minute and again after four; if it's still busy for the next window too, the run stops, to keep the calls you have left, and the next run of the same command (or `scribe update`) carries on there. A session isn't read for NPCs, places, items, links or its recap until its every window is corrected.
- **Try one call first:** add `--max-calls 1`. To see the plan without spending calls: `--dry-run` (it changes no file, with `--redo` too).
- **`--redo`** corrects it all again into a new set beside the old one (`corrections.json.redo`, `llm_progress.json.redo`); the transcript keeps the old corrections until every window of the redo is done, then the new set takes their place. Stopped early (out of calls), the next run of the same command, without `--redo`, carries the redo on.
- **How good are the names?** `python scripts\name_accuracy.py sample` picks hard lines (a campaign name, Arabic and English in one line, two people at once) into `data\name_check\sample.jsonl`; listen to each at its time and fill in `checked` (and `checked_speaker`). `python scripts\name_accuracy.py score` then reports the names right out of all said, before and after correction, the lines given to the wrong speaker, and each name the correction broke, to look at before a new prompt is taken up.
- The call budget is shared with the archive's answers (Part D), counted per key and per model in `data\.gemini_usage.json`.

### C.3 What you get
| File | What it is |
|---|---|
| `transcript.txt` / `.srt` / `.json` | Now the **corrected** version. In `.json`, changed lines keep the old text in `original_text`. |
| `transcript-uncorrected.txt` | The transcript before correction, to compare. |
| `corrections.json` | Every change Gemini made (`text`, or `drop` for "nobody spoke"), with the old text in `was`. |
| `corrections.players.json` | Lines players said were wrong, as the DM approved them on the site: laid over Gemini's every time, and never touched by `scribe correct` (not even `--redo` or `--undo`). |
| `dropped.txt` | Includes the lines Gemini marked as no speech (`llm-no-speech`). |

`segments.jsonl` is never changed, so nothing is lost:
- `--rewrite-outputs` (Part A/B) keeps the corrections.
- `scribe correct -o FOLDER --undo` removes them all.
- `--redo` throws them away and corrects again, e.g. after improving the glossary.

### C.4 Options
| Option | Default | Meaning |
|---|---|---|
| `--glossary` | `config\glossary.txt` | Your names and terms. |
| `--window-min` | `30` | Minutes of session per call. Larger means fewer calls, but Gemini may skim. |
| `--model` | `gemini-3.8-flash` | Which Gemini model. `--list-models` shows what your key can use. |
| `--daily-limit` | `20` | Calls per key per day; the command stops before Google does. |
| `--max-calls` | none | Stop after N calls in this run. |
| Without `--audio` | | Text-only mode: Gemini only fixes obvious things (glossary names, English spelled in Arabic letters). Much weaker; use the audio. |

After correcting, run `scribe rag ingest` (or **Re-index** in the UI) so the archive picks up the corrected text.

---

## Part D: the archive (ask questions about your files)

A small RAG system over three kinds of files:

- **Your documents** in `data\documents\`: campaign notes, character sheets, lore, homebrew. PDF, Markdown, Word (`.docx`), text and HTML are read, in any subfolder. It starts with `lore\`, `characters\`, `sessions\` (hand-written recaps) and `rules\`; the folders are only for you to keep things tidy, and you can add more.
- **Rulebooks** in `data\Books\` (and your own rules in `data\documents\rules\`). They have their own chat and their own pages; see D.12.

The page is named after your party, set under `[party]` in `config\rag.toml` (`name = "VAKT"`). The LLM is told the name too, so "What has VAKT done so far?" is understood as a question about your group. Put the party's emblem at `assets\emblem.png` (or `.svg`, `.webp`, `.jpg`) and restart `scribe serve`: it replaces the built-in sigil in the header and becomes the browser-tab icon.
- **Session transcripts** in `data\transcripts\*\transcript.json`, added automatically.

### D.1 How an answer is made
1. **Router.** A small classifier decides whether the question needs **one search** ("What does Ritual Adept do?") or **several** ("Compare what the cult and the guardians want"). It is trained on the examples in `config\router_examples.jsonl`.
2. **Search.** Each search combines meaning (the `bge-m3` embedding model, which matches English and Arabic to each other) with exact words (BM25, for names like "Arnok").
3. **Rerank.** A local cross-encoder (`bge-reranker-v2-m3`) reads the question with each candidate passage, whole, and keeps the most relevant.
4. **Multi-step only.** The LLM splits the question into sub-questions while the question itself is searched, the sub-questions are searched together, and if something is still missing it runs one more round of searches.
5. **Answer.** The LLM (Gemini, or a local Ollama model) writes the answer from the passages only, citing them as `[1]`, `[2]`.

### D.2 First run

```powershell
# 1. Add your files
copy "C:\path\to\Campaign notes.md" data\documents\lore\
copy "C:\path\to\Players Handbook.pdf" data\Books\

# 2. Build the index. The first time downloads the two models (about 4.5 GB)
scribe rag ingest

# 3. Start the chat UI, then open http://127.0.0.1:8000
scribe serve
```

Afterwards, `scribe rag ingest` only re-reads files that are new or changed, so it takes seconds. On the site, the **Library** page (under **Reference**, in the bar at the top) does the same: drop files on it to upload and index them, and **Re-index** after adding files by hand or finishing a transcript. Before they go in, it asks **What is it?** for each, guessing from the name:
- **A book or other writing**: the top of `data\documents\`, read by the story chat.
- **A session: its notes, write-up or transcript**, with its number (and the day it was played, if you like). It goes in `data\documents\sessions\` named `Session 7.pdf` (or `Session 7 - 2026-03-14.pdf`), and shows on the **Sessions** page under that number: with the session's recording if there is one, or as a session of its own if not. A PDF works like any other file. A note for a session the site has already (its recording, or other notes) is compared with it at once (D.17). A session's notes complete its transcript: the chats read them as the players' own account, a little above the transcript, and picking the session in the chat brings its notes along; finding the NPCs and places reads them too (D.13). (To add an old transcript as a full session, with speakers and times, use `scribe import` instead.)
- **A character's sheet**, saying whose: it goes in `data\documents\characters\` under their name, and is the sheet on their page. One for a character who has a sheet already is asked about, like a file with the same name.
- **Lore: the world, its places and people**: `data\documents\lore\`.
- **A rules book**: the rules books folder, read by the rules chat (D.12).

A file already in the Library has **What is it?** too, to move it where it belongs (a session PDF put in as a book, say). A file with the name of one already there, but other contents (a newer version of a book), isn't added until you choose, under the drop box: **Replace it** puts the old one in `data\documents\.deleted\` and the new one takes its name; **Keep both** adds the new one as `name (2)`, and the chat then reads both; **Don't add it** leaves things as they were. **Delete** puts a file in `data\documents\.deleted\` (out of the index); to bring it back, move it out of there and **Re-index**.

### D.3 The chat UI
- **Home** is the page the site opens on, and where the crest at the top left (or **Home** in the bar beside it) brings you back. It shows each part of the archive: the party, the sessions (newest number first), the rules, your recent questions, the comics and the Library. Click a session to open it on the **Sessions** page. The question box is at the bottom, as in the chat; asking there starts a new conversation. On a phone, the menus are in a bar along the bottom.
- **The bar at the top** reaches every page. **Home**, then a menu for each part: **Party** (the characters and **Companions**), **Chronicle** (what happened: sessions, comics), **World** (NPCs, places, items, maps, connections), **Reference** (books and house rules, with each book folded under them; rulings from the sessions; the Library; the Glossary) and **Questions** (**Ask a new question**, then your last five; **All … questions** shows the rest). Then **Plans** and **Suggestions**, with a badge when something waits for you. The menu lit up holds the page you're on. On the right: **Search**, the side panel's button (Sources, Moments, Pages or Contents, where a page has one), the theme, and the menu with your name: **People** and **Privileges** (admins), **Sound**, **Sign out**, and the server's line. One menu opens at a time; Escape or a click elsewhere closes it. On a narrower screen the bar keeps the words and drops the icons. On a phone, the brand, **Search** and your menu stay at the top, and **Home**, **Party**, **Chronicle**, **World** and **More** (Reference, Questions, Plans and Suggestions) sit in a bar along the bottom, each opening as a sheet; **More** turns orange when Plans or Suggestions have something waiting.
- **The right panel** (sources, session moments, a book's contents, a comic's pages) opens only when you ask for it: the button at the top right says what it holds, and a citation, **Show the moment** or **All … moments** opens it too. Going to another page closes it again.
- **Story / Rules** under the question box: which chat you're asking. The story chat reads your documents and the transcripts; the rules chat reads the rulebooks and your rules first (D.12). A conversation keeps the chat it started in; switching starts a new one.
- **Everything** (the funnel button next to them): what the chat searches. Click it to pick some sessions or documents (story chat), or some books and rules (rules chat); only those are searched, and each answer says "Only …" above it. Use it for "what happened?" about one night, or to keep a rules answer to the 2024 books. With books picked, the rules chat still reads the sessions. A new conversation starts with what you picked last; changing it in a conversation applies to the next question. What's picked shows above the question box ("Searching this session: Session 19 (2026-11-21)"), each with an **×** that takes it off; **Search everything** in the list clears them all.
- **Advanced** (beside them) shows **Auto / One-step / Multi-step**: Auto lets the router decide; the other two force a mode, and the button says which while one is forced.
- **Stronger model** (under **Advanced**, for those with **Ask the stronger model**) has Gemini Pro write the answer: it thinks harder and takes longer. The free tier has little or no Pro, so when it's used up the usual model answers, and the answer says which one did. The models are `strong_models` under `[llm.gemini]` in `config\rag.toml`.
- **The Sessions page** (under **Chronicle**) is the campaign as it happened, newest first. Each session shows its number, name and date (with the time it started, on your computer's clock), how long it ran, who was at the table, the session notes written about it, what **comes up** in it (the NPCs and the glossary's names it keeps coming back to and the other sessions don't, then the NPCs met in it) and the rulings made. **Ask about this session** fills in the question box, searching only that session. **Read the transcript** opens what was said, ten minutes at a time: **Next 10 minutes** goes on, the slider jumps anywhere in it. The first minutes often say where the party is, which is the quickest way to tell which session it was.
- **Who was at the table** uses `config\speaker_map.txt`, so an old transcript that still says a Discord name shows the character (`venom*  = Riven`). A player who left, and has an NPC page in place of a character's, is shown with that page. Someone with two accounts gets a line for each; a second account that speaks as someone else gets that name (`thehollowone*  = The Hollow One`).
- **Number, date, time and name.** Admins and the DM press **Number it** (or **Edit details**) on a session to set its campaign number, the day and time it was played, and a name for it ("The siege of Dawn"). The page says what the next number is. It's saved in that session's `recording.json` (the number also in the header of its `transcript.txt`); Craig's own start time stays as it was. The session is then called "Session 19 (2026-11-21)" everywhere, with its name when it has one ("Session 19: The siege of Dawn (2026-11-21)"): in answers, on the Rules page, on character and NPC pages and in the list above. Changing it takes seconds; nothing is embedded again. Until it has a number it is called by its day ("Session 2026-11-21"), never by the recording's id.
- **A session recorded in two parts.** When Craig was stopped and started again, both recordings belong to one session. Recordings with the same number are one session: one card on the page, its length and who was there added up, **Read the transcript** with a **Part 1 / Part 2** switch, and **Ask about this session** searching both. Elsewhere they are "Session 19, part 1" and "Session 19, part 2". Before they are numbered, recordings from the same day are taken as one session the same way; giving them different numbers separates them. **Number it** on a session in parts numbers (and names, and dates) every part; the time is when the first part began.
- **Session notes.** A file in `data\documents\sessions\` whose name says which session it is about (`Session 20.md`, `Notes for session 4.txt`, `Session 05 - 2026-03-14.docx`) shows on that session, and the chats read it like any other document. Notes for a session that was never recorded get a place of their own on the page, under their number.
- **Changing a session's notes.** **Edit the text** under its notes (for those with **Number and name the sessions**) opens their words to change. A `.txt` or `.md` file is saved over; the site can't write into a PDF, Word or HTML file, so its words are kept as a `.txt` by the same name and the original goes to `data\documents\.deleted`. **Change its number** gives the file another session's number (or day), and **Edit details** does the same on a session that has only notes. When the new number is taken by another file, you **Replace it** (the old one goes to `.deleted`) or **Keep both**. Two notes files with the same number and no recording are one session, and its card says so, in case one of them belongs to another.
- **Deleting what was found in a session.** **Delete what was found** on its card (press twice; for those with **Delete what was found in sessions**, the DM and editors) takes off everything the AI got from it, and leaves the session itself, its recordings and its notes, as they are: its moments on the NPC, place and item pages and in the links (and a page or link only it had, that nobody edited, ranked or starred), its recap and the DM's reading of it, what was settled from its notes, and the rulings found in it. Reading it again for NPCs, places, items or links then starts over. Nothing is erased: it all goes to `data\.deleted\sessions\<when> <title>\`, each file where it was under there, with the pages and links as they were before in `pages-before\` and a `deleted.json` listing it all, to put back by hand (then **Re-index**).
- **Resetting a session.** **Reset** on its card (press twice; for those with **Reset sessions**, the DM and editors; the first press says about how many AI calls it takes) does the same delete, then has the AI read that session again from the start, one reading after another: its NPCs, places, items, links, days, rulings and recap. A bar at the top of the Sessions page says which reading it's on, and the page redraws when it's done. A count of days set by hand stays, and what was settled from its notes comes back as waiting for the DM to settle again. Reset and **Delete what was found** wait their turn: while a reading, a recap or a notes comparison is going they say so and take nothing off.
- **Read from older lines.** When a transcript is corrected (or a session's notes change) after it was read, its card says which readings came from what it said before (the NPCs, the days, the recap...), and **Read those again** reads just those (for those with **Reset sessions**); nothing else is taken off. A recap the DM corrected by hand isn't written over: its card on the Recaps page offers **Write it again**, as it does when a recording moves to another session.
- **A line that's wrong.** In **Read the transcript**, **Suggest a correction** beside a line sends what was really said to the DM. Whoever has **Approve corrections to the transcripts** (the DM) sees it under the line, with **Approve** and **Decline**, and the card says how many wait. An approved line is written into the transcript and its `corrections.players.json`, so it stays when the transcript is corrected again. The reader also opens where you stopped reading that session last time, with **From the start**.
- **Counting the days.** **Count the days in N sessions** at the top of the Sessions page has the AI find each place the story's day ends: the party makes camp or goes to bed, the DM ends the day or gives the long rest, or the story skips ahead ("three days later"). One night is one day, however many lines tell of it (camp, long rest, dawn, breakfast). Each session's **Days** row shows how many days it covers and which of the story's; **Count again** recounts that session alone, and **Set by hand** overrides the AI's count. Under **N new days**, **Not a day-end** takes one wrong moment off (it stays off through **Count again**; **It is one** puts it back). A moment read only from the notes, or from a stretch where nobody is named the DM, is marked: its words couldn't be held to the DM's. Sessions with no recording and no notes can't be counted, so the story is on **at least** a day until someone says: open **Days are missing** at the top and type how many days passed in each gap (0 if it was still the same day). A recording with a session number but no date is counted by its number.
- Under each answer, **… searches** (or **One search**) opens how it searched: one-step or multi-step, the router's probability, and the searches it ran. The answer itself comes first.
- **Sources** (the right panel): the passages the answer used, numbered like the citations. Click a `[2]` in the answer, or **… sources** under it, to open them at that passage. **Show context** loads the passages just before and after it. **Show all** opens a passage, with its scores: the reranker's relevance (`rel`), the meaning similarity (`sim`) and the keyword score (`kw`).
- Conversations are kept in your browser, each sign-in's apart: on a shared computer the next player doesn't see yours. Leaving a page with something typed and not saved asks first (**Stay** or **Leave it**), and a page that redraws itself leaves a box being typed in as it is.
- A chat kept to files that are all gone since (deleted or renamed) stops and asks: **Pick other files**, or **Search everything**.
- A follow-up like "and what about him?" or "طب وليه؟" is searched together with the question it leans on, even two questions back. One that stands alone ("What does Kael think of him?" names Kael) is searched as it is.
- The server's line (**● Ready**, in the menu at the top right; the dot beside your name shows the same) opens, when clicked, to show the models, the index size, and how many Gemini calls are left today.

### D.4 From the terminal

```powershell
scribe rag status                       # what is indexed
scribe rag ask "What does Ritual Adept do?"
scribe rag ask --mode multi "Compare the cult and the guardians"
scribe rag search "celestial shards"    # retrieval only, no LLM call: check what it finds
scribe rag classify "Who has dark vision in the party?"
scribe rag router-eval                  # router accuracy on its examples
scribe rag ingest --rebuild             # re-embed everything
python scripts\search_accuracy.py       # how often the search finds the right passage (no LLM call)
```

`search_accuracy.py` asks the 48 questions in `config\search_questions.jsonl`, half of them in Arabic, each with where its answer is. `--misses` shows what it got wrong, `--transcripts` searches the recordings alone (harder), and `--save before.json`, then `--against before.json` after a change, says which questions got better or worse. Add a question the chat got wrong: one line, with the session's folder and the time of the answer.

### D.5 Which LLM answers
Set in `config\rag.toml` under `[llm]`. Providers are tried in order:

```toml
providers = ["gemini", "ollama"]
```

- **Gemini** uses the keys in `.env`. Answers use **Flash-Lite** (`gemini-flash-lite-latest`): its free tier allows far more calls a day than Flash (reported around 500 against 20), which a whole party asking questions needs. `scribe correct` keeps its own model and its own count. The limit is **per Google Cloud project, not per key**, so a second key only helps if it was made in a different project. Your real numbers are at https://aistudio.google.com/rate-limit; set `daily_limit` to match. A one-step question costs **1 call**; a multi-step question costs **2–3** (plan, maybe one follow-up, answer). To save calls, set `max_hops = 1` under `[multistep]`. `scribe correct --list-models` lists the models your key can use. Google also turns a key away for a minute when it's asked too often at once, with the same message as a used-up day: the site tells the two apart, so a key asked too fast rests for as long as Google says (a recap or **Find the …** waits it out; the chat says when to try again), and a key out for the day comes back by itself when Google's day turns, without restarting `scribe serve`. An answer Google doesn't send within 3 minutes stops with an error instead of waiting for ever. On the free tier, Google may use what is sent to improve its products.
- **Ollama** runs a model on your own GPU: no limit, nothing leaves the computer. Install from https://ollama.com, then:
  ```powershell
  ollama pull qwen3:4b
  ```
  `qwen3:4b` fits next to the embedder and reranker in 8 GB. When Gemini is out of calls, the archive switches to it automatically. To use only Ollama, set `providers = ["ollama"]`.

### D.6 The router
- `scribe rag router-eval` shows the classifier's cross-validated accuracy on `config\router_examples.jsonl`, next to plain keyword rules, and lists the questions it gets wrong.
- To teach it, add lines to `config\router_examples.jsonl` (`"single"` or `"multi"`), especially questions it routed wrongly. It retrains in under a second the next time it starts.
- `[router] mode` in `rag.toml`: `classifier` (default), `heuristic` (keyword rules, no training), or `single` / `multi` to always use one path.

### D.7 Trying other models
All in `config\rag.toml`:

| Setting | Default | Notes |
|---|---|---|
| `[embedding] model` | `BAAI/bge-m3` | Any Hugging Face embedding model. Set `pooling` to match it (`cls` for bge, `mean` for e5, `last` for Qwen3-Embedding), and the prefixes for models that want them (`query: ` / `passage: ` for e5). Changing it rebuilds the index. |
| `[reranker] model` | `BAAI/bge-reranker-v2-m3` | Any cross-encoder. `enabled = false`, or `scribe serve --no-rerank`, to compare answers without it. |
| `[retrieval] final_k` | `6` | Passages an answer is written from (one-step). |
| `[reranker] max_length` | `1024` | How much of a passage it reads, in tokens. At 512 the end of most Arabic passages was cut off. |
| `[chunking] chunk_words` | `220` | Passage size. Changing it rebuilds the index. |
| `[chunking] transcript_overlap_lines` | `0` | Lines each transcript passage repeats from the one before. 1 and 2 were measured and found no more. Changing it embeds the transcripts again, not the books. |

Numbering a session renames it everywhere at once; the next `scribe rag ingest` (or **Re-index**, or `scribe update`) also embeds it under its new name.

`scribe rag search "..."` is the quickest way to see how a change affects what is found.

### D.8 Good documents
- **Character sheets:** fillable PDFs (the official 5e sheet, D&D Beyond exports) work; what was typed in the form fields is read too. Name each file after the character (`characters\Kael.pdf`), since answers cite the file name. `scribe rag read FILE` prints exactly what the archive gets from a file, without loading any models.
- Text PDFs work; **scanned** PDFs (images of pages) have no text to read and come out empty. Run OCR on them first.
- Markdown headings (`#`, `##`) and Word heading styles are kept, so answers can cite "Campaign notes > The Cult".
- One topic per file is easier to manage than one giant file: deleting or updating it only touches its own passages.

### D.9 The party's pages
**Party** in the bar at the top has a page for each character in `config\party.toml`: the four player characters, and a **Companions** page with a card for each companion. A page shows:
- the portrait, name, title and who plays them;
- their sheet (`sheet = "data/documents/characters/Kael.pdf"`), laid out for reading;
- on the right, every session they're in: how much they spoke, and each line where someone else names them;
- buttons that ask the archive about them.

**A new copy of the sheet.** When a player rewrites their character's story, they put it up again with **Upload a new sheet** under **Sheet** on their page (or **Upload their sheet** when there's none yet): PDF, Word, Markdown or text. It takes the old one's place under the same name in `data\documents\characters\`, the old one is kept in `data\documents\.deleted\characters\` (to bring back by hand), and the archive is indexed again, so the chats read the new one at once. The page then says the sheet has changed since their story was read: **Read it again** has the AI read it (below). Each player may do this for their own character; the DM and editors for anyone (**Replace any character's sheet** on Privileges, D.11). A sheet named in `config\party.toml` keeps its type: Kael's is `Kael.pdf`, so a new one for him must be a PDF too.

The sheet is laid out for reading: lines printed on every page (a running title) are left out, and an "At a glance" list of labels and values (Race, Age, Height...) is shown as a small table.

To fill in a character, edit their entry in `config\party.toml` (title, summary, sheet, aliases) and reload the page; no restart needed. Each character has a folder in `assets\` named after them (`assets\Kael\`, `assets\Hasaneen\`, ...): their page shows `portrait.png` from it (`.jpg` and `.webp` work too), or the first image in the folder. Other art can live there as well.

**Full-body pictures.** Next to the portrait, a character's page shows a full-body picture in an arch: `full.png` (or `.jpg`, `.webp`) from their folder, or the folder's one other picture (Kael's "Kael Veyron in the Celestial Library.png"). A folder with several other pictures needs one of them named `full`, or `full = "assets/Thalion/battle.png"` in their entry. Clicking the arch opens the whole picture.

**Moving pictures and a voice.** Put a short looping video in the folder as `full.mp4` (or `.webm`), or an animated GIF, and it moves instead of the still. The still stays as what shows while the video loads, and for anyone whose device asks for less motion. A video is far smaller and sharper than a GIF of the same picture. Turn a GIF, or any clip, into one with:
```powershell
ffmpeg -i kael.gif -movflags +faststart -pix_fmt yuv420p -vf "scale=trunc(iw/2)*2:trunc(ih/2)*2" -an -crf 24 assets\Kael\full.mp4
```
Put `voice.mp3` (or `.m4a`, `.ogg`, `.wav`) in the folder too. The player linked to that character (`scribe users character NAME kael`, D.13) is greeted by them: their voice plays, with nothing over the page. It happens when they sign in, and since a login lasts weeks, also whenever they come back after 6 hours or more away. Their page gets a **Hear Kael** button too. Keep the voice short: a line or two.

**Sound**, in the menu at the top right (with your name), holds each player's sound settings. The site keeps them for each login, so they follow the player to their phone:
- **Volume**, for everything the site plays: greetings, **Hear** buttons, answers read aloud and voice samples. **Mute everything** silences it all.
- **Your greeting**: **Voice only** (the default), **Picture and voice**, or **Off**. With picture and voice, the picture moves in an arch over the page, the voice plays once, and the greeting goes a moment after it ends (or at **Continue**); it shows on Home only.
- **Answers read aloud**, for players with an ElevenLabs key of their own (below).
- **Recaps**: the **Play** button under "Previously on…" (D.9).
- **Lines for each page**: your character's lines as you open a page (below).

Each player's settings are kept in `data\sound.json` (not in git).

Browsers only play sound after someone clicks or types on the page. At sign-in, pressing **Sign in** counts, so the voice usually plays at once. When the browser holds it back, the voice plays at the first click, tap or key anywhere, and Escape stops it. (With picture and voice, **Hear Kael** becomes the greeting's main button instead.) The moving picture always plays, since a silent video may start by itself. (The 6 hours is `GREET_AFTER_MS` in `static/js/home.js`.)

**Changing them on the site.** A character's player, the DM or an admin can change the picture and the greeting without touching the folder: **Change picture or greeting** on the character's page opens their **Picture and voice** page (the DM's own is **Your picture and greeting**, on their Home). There they put up a new full-body picture (a picture, a GIF or a short video), choose which voice greets the player, or go back to the original from `assets\`. Nothing in `assets\` changes. What's put up is kept in `data\art\<character>\`, which isn't in git because the voice samples are the players' own. Every earlier picture and voice stays there to choose again, and **Delete** only puts one aside: **Restore**, under **Deleted**, brings it back.

**The Voices page.** The rest of a character's voice has a page of its own: **Voices** in the **Party** menu, or **Voice and lines** on the character's page (the DM's: **Your voice and lines**, on their Home). It holds the voice samples, the voice clone with what it said, the lines for each page, and the conversations (below). Each player sees their own character's; a role with **Change anyone's picture and voice** (D.11) picks anyone's, or the DM's, from the names along the top. No new switch: the same privilege covers both pages. **Greet with this**, beside a sample or something the clone said, is there too; the Picture and voice page shows which greeting is in use, and puts up a new one.

**Lines for each page.** On the Voices page, **Lines for each page** holds what the character says as their player opens a page: any page of the site (Home, the chat, their own page, Companions, Recaps, Sessions, a comic, the NPCs and an NPC's page, Places, Items, the maps, Connections, the rules, the Library, the Glossary, Plans, Tasks, Suggestions, and the rest), listed under **Pages** in **For the page**. A line is a recording (**Add recordings…**), one of the clone's phrases (**Use this phrase**), or something the clone says now (**Say it as a line**), each for the page chosen above them. Its box grows with what's written in it and keeps the line breaks, so a long line pasted with its [directions] stays readable; Ctrl+Enter says it too. On opening a page, one of its lines plays at random, never the same one twice running, at most once a page every 4 minutes, never over another sound, and never on the first page of a visit, where the greeting plays. Only that character's player hears them; Escape stops one. **Switch off** keeps a line without saying it; **Delete** puts it aside, under Deleted. Each player changes their own character's lines; a role with **Change anyone's picture and voice** changes everyone's, the DM's included. The **Lines for each page** switch under **Sound** stops them for you.

**Speaking to each other.** Under **For the page**, **Speaking to someone, on their page** has a line for each other character's page ("Opening Thalion's page"), and **Answering who comes to this page** has the character's replies ("Answering Kael", "Answering the DM", and "Answering anyone else" for whoever has no answer of their own). When Kael's player opens Thalion's page, Kael says one of his lines for it and, as it ends, Thalion answers with one of his for Kael (else one for anyone). Kael's player hears both. Thalion answers only when Kael has spoken, and Escape or leaving the page stops them both. Each player records their own side: Kael's line on Kael's Voices page, Thalion's answer on Thalion's. The DM can speak on a character's page too, and is answered with the lines for the DM.

**What still has no line.** Above the lines, the section counts the pages that have one, and **No line yet** lists the rest: press one to pick it under **For the page**. In that list, and beside each page there, "no line yet" marks the empty ones. When another character speaks on this character's page and nothing answers them (no answer for them, and none for anyone else), a note says so, and that answer is picked first: "Kael speaks to Vaelor on this page, and Vaelor has no answer yet". On Kael's own page, a note names whose page has no answer for him yet; that one is theirs to add.

**Conversations.** At the bottom of the Voices page, a grid of the party against itself: across the top, whose page it is; down the side, who opens it (the DM too). Each square says how many lines that one has for that page (**says 2**) and how many answers the host has for them (**answers 1**, or **answers anyone** when only "Answering anyone else" would answer). ▶ plays one of each in turn, as the two players would hear them; press it again, or Escape, to stop. An empty square says **nothing yet**, and a half-done one **no line** or **no answer**: press it to go to the Voices page of whoever should add it, with that page already picked under **For the page**. The character open on the page is lit across and down. Everyone sees and hears every square, so the players hear how the other characters talk to each other: that's the **Hear every conversation** privilege (D.11), on for every role. Each player still changes only their own character's lines. With it switched off for a role, that role's grid shows only their own character's row and column: what they say on each page, and the answers to them, which they may hear; of the others' lines on their page, only how many there are. The DM, or a role with **Change anyone's picture and voice**, always sees and hears every square.

**A voice clone (ElevenLabs).** Every voice put up on the Voices page, and every greeting, is also a sample. With an ElevenLabs key, **Make the voice** sends the samples (the newest 25) to ElevenLabs' instant voice cloning. Then **Say it** has the voice say whatever is typed, up to 500 characters, and each phrase is kept on the page to hear again, download, or greet with. The keys go in `.env`:
```
ELEVEN_API_KEY_vaelor=...     # Vaelor's own: each player can bring their own account
ELEVEN_API_KEY_vaelor_2=...   # and a second one
ELEVEN_API_KEY=...            # one for everyone (ELEVEN_API_KEY_2, ... more; ELEVEN_API_KEY_dm is the DM's own)
```
As with the Gemini keys, when one is out of credits (or refused) the next takes over: the character's own keys first, then everyone's, then the other characters' own. A voice lives in the ElevenLabs account that made it, so the next account first learns it from the same samples (a few seconds, once). The page lists the keys in that order, says when one was skipped and why, and shows which key said each phrase. The site reads `.env` each time, so a new key needs no restart. Instant cloning needs a paid ElevenLabs plan, and each phrase costs its length in characters from that account's quota. Good samples are one voice with no music or anyone talking over it; a minute or two of clips in all is plenty. New or deleted samples don't change a voice already made: the page says so, and **Make it again** makes a new one and removes the old one from ElevenLabs. Which ElevenLabs model speaks is `model` under `[voices]` in `config\rag.toml`: `eleven_multilingual_v2`, or `eleven_v3` for more feeling.

**Answers read aloud (ElevenLabs).** A player with a key of their own in `.env` (`ELEVEN_API_KEY_vaelor`, named after the character they play or their login) gets a **Listen** button under each chat answer. It reads the whole answer, and **Stop** (or Escape) stops it. Only their own keys read for them, so it costs their own account: the answer's length in characters, once. An answer heard before plays from what was kept (`data\.cache\readings\`, the newest 400) and costs nothing; the note beside the button says which. The everyone key (`ELEVEN_API_KEY`) never reads answers. Under **Sound** they choose who reads:
- **a ready-made voice** from their ElevenLabs account, listed with **Hear it** to try one (the account's first voice until they choose);
- **their character's own voice**, the clone from the Voices page. ElevenLabs first learns it from the samples with their key, which needs a paid plan, as above. Without one, choose a ready-made voice: those work on the free plan.

The reading skips the citation numbers, links and code, and says the campaign's names as the glossary's `sounds like` tells it to. A long answer comes in parts: the first is short, so it starts soon, and the next is fetched while one plays. **Hear answers read aloud** on the Privileges page (D.11) turns the button off for a role. **Answers read aloud** under Sound turns it off for one player.

**A voice on this PC (free).** Without a paid ElevenLabs plan, the voice can be made on this computer, and nothing leaves it. Two models share the job: OmniVoice says English (and the rest), and VoiceTut-TTS, its Egyptian Arabic fine-tune (by the author of QwenCleo), says phrases with Arabic letters. Set it up once, from **cmd**:
```cmd
scripts\setup_voice.cmd
```
It makes its own environment, `.venv-voice` (OmniVoice needs transformers 5, which the transcription environment mustn't get), downloads torch, both models and their audio tokenizer (about 7.5 GB in all), and says a test line with each into `data\art\_local\voice-check-*.wav`: listen to them. Run it again any time: what's downloaded is kept. With only one of the models downloaded, it says everything. From then on the Voices pages list **this PC** among the keys, first (`local = "first"` under `[voices]`) or after them (`"last"`), with no restart. It learns from one sample, not all of them: the newest one whose words are typed in under **What it says**, 2 to 20 seconds long, and without a mood (below). 5 to 10 seconds of one clear voice is best, and the words must be exactly what's said. **Make the voice** only picks that sample, so it's instant. The first **Say it** starts the model in the background, so it takes longer while the model loads; after that a phrase takes roughly as long as it lasts. Only one model is on the GPU at a time, so a phrase in the other language waits while they swap (about 20 seconds). After `local_idle` seconds (5 minutes) without a phrase it leaves and gives the GPU back, so transcription can use it. `local_steps = 16` is faster and a little rougher. A phrase with Arabic letters is said as Egyptian Arabic by VoiceTut (English words in it are fine), any other as English by OmniVoice. Tags in square brackets, as ElevenLabs writes them, work as far as the model can follow: `[pause]` is a silence (`[brief pause]` shorter, `[long pause]` longer), `[laughs]` and `[sighs]` are sounds, and moods like `[Calm, slightly amused]` aren't read aloud.

**Chatterbox, to compare (free).** A second model can say phrases on this PC: Chatterbox, by Resemble AI. Set it up once, from **cmd**:
```cmd
scripts\setup_chatterbox.cmd
```
It makes its own environment, `.venv-chatterbox`, because Chatterbox needs older torch and transformers than OmniVoice. It downloads torch and the model (about 5.5 GB in all) and says a test line into `data\art\_local\voice-check-chatterbox.wav`. From then on, once a voice is made, the **Say it** form on each Voices page has **Said by**: the usual voice, or **this PC · Chatterbox**. It's never tried in turn, only when chosen, so say the same line with each and compare: every phrase says which model said it. It uses the voice already made (the same sample, and the mood samples for a `[mood]`), so there's nothing to make again. It says English only, and leaves `[laughs]` and `[sighs]` out; `[pause]` still makes a silence. It takes turns with OmniVoice on the GPU, so the first phrase after switching takes longer while the other model loads.

**Moods.** The voice on this PC takes a line's mood from the sample it says it from, so give it a sample for each mood. Put up a few short lines said each way (angry, gentle, amused, cold: lines made with ElevenLabs' free voice design work), type in what each says, and write its mood in the **Mood** box beside it. A line with a mood in square brackets is then said from the sample whose mood suits it best: `[angry]`, and also `[Quiet anger, restrained frustration, firm voice]`, find the sample marked "angry", since anger, frustration and firm are words for that mood (the same word counts most; between equals, the newest sample). A line without a mood, or with one no sample has, is said from the usual sample, the one the voice was made from. A mood lasts until the next one, and a new one changes the sample there: `[Dry, condescending] Well, well... Thalion. [Brief pause, slightly amused] I trust you slept well.` says its first part from the sample marked "cold" or "dry", waits a moment, and says the rest from the "amused" one, joined into one phrase. A direction that is only a pause (`[long pause]`) changes nothing but the wait. It takes a little longer, a part at a time. **Say it like** picks one sample by hand for the whole line instead. Each phrase says which moods it was said like ("cold, dry then amused"). A sample with a mood is used as soon as it has one; **Make it again** is only needed for the usual sample to be chosen from new ones.

**Names.** A campaign name the voice says wrong gets `sounds like "…"` on its line in the glossary (`config\glossary.txt`, or the Glossary page): `Valthoraak, the BBEG -- sounds like "Val thor awk"`. Every voice clone then reads it that way, and every other spelling of it under **Other spellings** too; the phrase keeps the name as written. The party's lines work the same: `Kael (player ahmedhoss61) -- sounds like "Kyle"`. Write it as an English reader would say it, with spaces between the parts if one runs together. Its Egyptian Arabic gets more words wrong than its English, so say it again or reword it. **When it doesn't sound like them:** cut the sample to 5 to 10 seconds of them talking normally (no music, effects or long pauses), in the language they'll mostly speak, and type its words exactly; then **Make it again**. VoiceTut was trained on Egyptian voices, so it pulls a voice toward them; that's why English goes to OmniVoice. When it fails, the page says why, and `data\art\_local\worker.log` has the details. `local_model` (English) and `local_arabic_model` under `[voices]` name the two; `local_arabic_model = ""` has `local_model` say Arabic too. After changing one, run the setup again to download it.

**The party picture.** `banner` under `[party]` in `config\rag.toml` is a picture of the whole party. It sits at the top of Home, waking with the crest the first time Home opens, and behind the sign-in card. Unlike the rest of the site, it is visible before signing in, like the crest. `banner_x` and `banner_y` in each character's entry say where they stand in it, in percent from its left and top. Pointing at a portrait in Home's party list lights that character up in the picture, and clicking someone in the picture opens their page. Change the picture and re-measure: open it, find each character's middle, and divide by the width and height.

**Comics.** **Comics** (under **Chronicle**) has a cover for each comic, and a reader with the pages one under another. Each comic is a folder in `assets\comics\` (`assets\comics\Two Minutes\`). Name the pages so they sort in reading order: `01.jpeg`, `02.jpeg`, ... (WhatsApp names don't). An optional `comic.toml` next to them sets the title, a summary, the date and who is in it (`characters = ["Kael", "Arnok"]`, which link to their pages). A new folder shows up on the next page reload.

Those with **Add comics** (the DM, until you change it on Privileges) don't need the folder: **Make a comic** on the Comics page takes its title, date, summary, the characters in it (ticked), and its pages: pictures (PNG, JPEG or WebP), put in order by dragging them or with ← and →, or one PDF. From a PDF the site takes the picture on each page; a page with no picture on it (only drawn text and shapes) stops it with a note, because turning that into a picture needs another free package (PyMuPDF), which isn't installed. Pictures that already have their words: **Add it as it is**. Pictures with none yet: **Write on the pages** (below). The site writes the folder, numbers the pages `01`, `02`, ... and writes `comic.toml`. **Change this comic** above a comic's pages changes all of that, puts its pages in another order, **Take out** a page (it goes to a `deleted` folder inside the comic's folder), adds pages after the last, or **Delete the comic** (click twice; the folder moves to `assets\comics\deleted`). The comics are in the nightly backup.

**Writing on the pages.** Make the pictures without words, and put the words on them here, instead of asking an AI to draw the text. **Write on the pages** (when making a comic, or above a comic's pages) opens a page with the picture and what to add to it: **Speech**, **Thought**, **Shout**, **Whisper**, **Narration** (a box) and **Sound effect** (big letters with an edge).
- Press one and type: the bubble makes itself as big as its words. Drag it where it goes; drag the pointed handle to whoever says it, and the round one to size it by hand (**Fit to the words** undoes that). The arrow keys move what's picked, and Delete takes it off.
- **How it looks** has its kind, letters (Comic, Handwritten, Storybook, Ancient, Loud), their size, its tilt, its colours, and what lies in front. English and Arabic both work. The letters come from Google Fonts, like the site's own.
- **Save** (Ctrl+S) puts the page with its words where everyone reads it. The small pages above the picture open the others, saving this one on the way, and **+ Pictures** adds more. Undo is Ctrl+Z.
- The picture without the words is always kept, so they can be changed or taken off later (**Take all the words off**, then Save). It's in the comic's `words` folder, with what each page says; leave that folder where it is.
- What isn't saved yet is kept in that browser, and is there when the page is opened again. When someone else saved the same page in the meantime, it says so, and asks whose to keep.
- A comic started with **Write on the pages** is a **draft**: only those who make comics or write on them see it, under **Not finished yet**, and it isn't in What's new. **Show it to everyone** on its page ends that (`draft = true` in its `comic.toml`).

The search finds a comic by the words written this way. Everyone may write on the comics to start with; **Write on the comics** on Privileges changes that. Adding the pictures themselves stays with **Add comics**.

**Aliases matter.** The transcripts write names in Arabic (كايل, حسنين) or misheard (رادش for Raddis). Every spelling in `aliases` is found on the page, and a question that uses one spelling also searches for the others. If a page says someone never comes up, look for how the transcripts spell them and add it.

**Their story: a timeline and the people in it.** Under the summary, a character's page has **From Kael's story**, the AI's reading of their whole sheet:
- **At a glance**: their family (a † marks the dead), who trained them and in what, their friends, and who they hate.
- **Family & people**: everyone in the story, as family, teachers, friends, love and enemies, with how the character feels about each one and why.
- **Timeline**: what happened, in the order of their life, under each chapter of it (a first life and a second, say).

The two are folded at first, each with how many it holds ("Family & people · 11 people · 6 family", "Timeline · 20 events"); open or fold each one, and the site keeps it that way in your browser. Every item links to the page of the sheet it comes from, and a name anywhere in the story (at a glance, or in the timeline) opens the people at that person's card. A card links to their own page when they are one of the party or an NPC with the same name. Someone the story never names is left out, and listed as left out, so the AI can't slip in a person who isn't there. It can still misread, so check what matters against the sheet.

The character's player, the DM or an admin presses **Read Kael's story** on the page (one LLM call, about a minute), or in a terminal:
```powershell
scribe stories read --dry-run     # whose stories, how many words, which model: no LLM call
scribe stories read               # every story not read yet, or changed since: one call each
scribe stories read kael --redo   # one of them again
scribe stories list               # whose has been read, when, and by which model
```
When a sheet changes, the page says so and offers **Read it again**. The readings are kept in `data\lore\stories\`, one file each. They are not indexed: the chats read the sheet itself. The models are under `[stories]` in `config\rag.toml`, tried in order: the full Gemini Flash by default, free with the keys you have. A stronger model reads better: put `"gemini-pro-latest"` first to use Gemini Pro, which may need a paid key (aistudio.google.com/rate-limit shows what yours allows; a character costs a few cents).

**Classes and levels.** Each character's class, subclass and level show on their page ("Level 6 · Wizard 6 (Bladesinging)", or "Fighter 2 / Wizard 5" for a multiclass), in the **Party** menu, and on Home, with the party's level. The AI reads them once from the sheets: `scribe update` does it for a character who has none yet, so does **Read … from the sheets** on Home, or:
```powershell
scribe levels read --dry-run      # whose sheets, which model: no LLM call
scribe levels read                # those without a level yet: one call each
scribe levels list                # everyone's classes and levels, and the level-ups
```
After that it's milestones, on the site: **Level up the party** on Home (for those with **Level up the party**, the DM until you change it on Privileges) asks the session it happened in, and for each character the class they go up in: their own, another of theirs, or a new one (a multiclass). A class without a subclass yet gets a box for the one they pick now. Everyone goes up one together. The session's card on the Sessions page then says who reached which level, and each character's page lists their level-ups with the session. **Undo the last level-up** takes it back (click twice). **Correct** beside a character's level fixes one the AI read wrong; going up a level goes through Level up the party, so the session is kept. They're in `data\lore\levels.json`.

The chats get everyone's classes and levels with every question. Ask "Can we take on a young red dragon?" and the answer weighs its challenge rating against the party's levels. It's an estimate, and it says so.

**Previously on….** Home opens with the recap of the last session: what happened, where the party stopped, and what's still open. The AI writes one for each session once its transcript is on the site, and it goes up at once, with no review. `scribe update` writes them, so does **Write … recaps not written yet** (for those with **Edit the recaps**), or:
```powershell
scribe recaps write --dry-run     # which sessions, how many calls: no LLM call
scribe recaps write               # every session without a recap, oldest first
scribe recaps list                # read them all in the terminal
```
Each is written from the whole session (a long one in pieces first), with the recap before it, by the models under `[stories]`. Two recordings of one session make one recap. A session nobody recorded (1 to 5) shows its recap too, when `data\lore\recaps\notes-<number>.json` has one, written from the players' notes; the AI doesn't write those by itself. **Play** has the DM's voice read it. The first press makes the reading on this PC (a minute or so; it needs the DM's voice made on their Voices page, and never spends an ElevenLabs key). After that it's kept, so it plays at once for everyone. It plays only when someone presses play. Those with **Edit the recaps** (the DM, until you change it on Privileges) get **Edit** under it; saved, the next play reads the new text. **The story so far** (on Home, or **Read it all** on a session's card) lists every session's recap, oldest first. A switch under **Sound** hides the play button for you. They're in `data\lore\recaps\`, the text and the reading.

**Download the summaries.** **Download summary**, on a session's card and under each recap, gives that session's whole summary as a file, `.md` or `.txt`: to keep, or to give to ChatGPT or another AI. For several sessions in one file, open **Download summaries** at the top of the Sessions page (or The story so far), tick them (or **All**), choose `.md` or `.txt`, and download. The sessions go in oldest first. Each has its recap, the settled facts, the session in detail (below), what happened moment by moment, its NPCs, places, items and connections, the days, level-ups and rulings, and its notes in full; not the transcript. It's put together from what the site has already, so downloading costs no AI calls. A session without a recap yet is marked **no recap yet** in the list: write it first for a fuller file. Everyone who can open the site can download them.

**The details in them** come from a reading of their own: every scene and fight, the deals with their price, conditions and deadlines, the promises and debts, what the party learned, the items, places and important NPCs as fully as the DM described them, and what was won or paid. A recap is kept short to be read aloud, so it leaves most of this out. `scribe update` reads each new session, or:
```powershell
scribe details read --dry-run     # which recordings, how many calls: no LLM call
scribe details read               # every recording not read yet, or corrected since
scribe details list               # how much was read from each
```
When Google is busy ("503 UNAVAILABLE", "504 DEADLINE_EXCEEDED"), it waits and asks again for up to 5 minutes, then leaves that piece for the next run and tries the one after it once; busy for that too, it stops, as each try uses up one of the day's calls. Each piece is saved as it comes, so when it stops, run it again and it carries on. A session marked **no details yet** has a shorter summary until then. A session's **Reset** reads them again too. A settled fact still outweighs them: the AI can mishear.

**Knowledge** (Chronicle menu, or **Knowledge** on a session's card). The AI reads a session's whole transcript and notes, in small pieces, twice each (not its recap or details), and works in rounds with you:

1. **Read this session.** The button says how many AI calls it takes (about 25 to 60). You can leave the page. If the day's quota runs out, **Go on** carries on from there.
2. **Contradictions and questions.** Each shows the line it comes from, why it asks and what it needs. Confirm one of the readings, answer in your own words, say the AI's reading is wrong, mark it **Unknown on purpose** (not asked again), or **Skip** it (it stays under *Still unresolved*, and later sessions are checked for the answer).
3. **Look again with the answers.** Only what your answers touch is sorted again. Do it as many times as you need; what's answered isn't asked again.
4. **Review the changes**, by section: characters, story and lore, items, plans, guild growth, personal, side jobs, unsorted. **Approve**, **Change it** or **Reject** each. One that rests on an open question waits for it.
5. **Put in.** Only then does the site change, and only by what's approved. Each change to a page is in its history and can be undone. Without **Review suggestions**, yours go in as suggestions; a member's change to a guild plan waits for an admin.

Rumors, beliefs and theories say so in the text, and so does what only some characters know. Text that's already on a page is replaced only after you answered that it's wrong. A plan's step is offered as done only when the session shows it was carried out.

**Search** (the box at the top of the Knowledge page) looks through everything found, asked, answered and proposed in every session read, under any spelling the glossary or the pages list, and says whether each is a fact, a rumor, still open or on the site. It uses no AI calls. The chats don't read this page: they know only what was put in.

Who may use it: admins, and the **Manage the campaign's knowledge** privilege (the DM and editors, until you change it). Everything about the guild's plans on this page is shown only to who may see those plans, so never to the DM; nobody's own plans are read. `scribe update` reads the newest session by itself (`--skip knowledge` leaves it out). Or:

```
scribe knowledge read --dry-run      # which session, how many calls: no LLM call
scribe knowledge read                # the newest session, or those since the last one read
scribe knowledge read --session 21   # that one
scribe knowledge list                # how far each session is
```

### D.10 Older or lower-quality transcripts
- **Only the `transcript.txt` from an earlier run** (lines like `[00:00:06.299] Dungeon Master:`): import it, from wherever it is:
  ```powershell
  scribe import "C:\old\transcript.txt"
  scribe import "C:\old\session5.txt" --id session-05 --date 2026-03-14 --session 5   # no '# Recording' / '# Start time' header
  ```
  It becomes `data\transcripts\<recording id>\` with a `transcript.json`, so it counts as a real session (character pages included). Speaker names go through `config\speaker_map.txt`, so Discord names and the old "Vaylor" come out right. Times inside a turn are estimated; turn starts are exact. If the same recording was already transcribed properly, the import refuses, since that version is better.
- **Folders from this tool** (with a `transcript.json` inside, e.g. an old `out-AqliOggnsXbo`): copy the folder into `data\transcripts\`, then re-index. They count like any other session, including on the character pages. If the old folder used the 0.45 s setting, refresh its speaker names and filters with `scribe craig --rewrite-outputs -o data\transcripts\FOLDER --min-gap 0.45`. If you still have the Craig zip, transcribing it again gives a much better transcript.
- **Text or Word files from elsewhere**: put them in `data\documents\sessions\`, named so you can tell them apart (`Session 05 - 2026-03-14.txt`). Answers can cite them, and character pages list them under "In your documents", but the per-session speaking counts only come from `transcript.json` folders.

### D.11 Sharing the site with the party
The site runs on your PC and Tailscale Funnel gives it a fixed `https://….ts.net` address. It's free, with no domain and no router settings. The party just opens the link and signs in. Your PC has to be on while they use it.

**1. Logins (once).** Without any, the site refuses everything that comes through the tunnel.
```powershell
scribe users add Ahmed --admin     # you: may do everything, and set what the others may
scribe users add Hazem --dm        # the DM: changes the rules (D.12), numbers sessions (D.3), reviews ...
scribe users add Rica --editor     # an editor: helps keep the lore in order
scribe users add Seif              # members: read, browse the party, ask questions
scribe users add Hazem
scribe users add Abdo
scribe users list
```
Each asks for a password (8 characters or more), stored only as a hash in `config\users.toml` (not committed). `scribe users passwd NAME` sets a new one and signs that person out everywhere; `scribe users role NAME admin|dm|editor|member` gives someone another role (so does the Privileges page, below); `scribe users remove NAME` takes a login away. Admins can also remove people on the site: **People** (in the menu at the top right, next to **Sign out**) lists who can sign in, with a **Remove** button (click twice) that signs that person out at once. A running server picks up changes at once.

**Privileges.** What each role may do is set on the **Privileges** page (next to **People**, admins only), the way a Discord server sets its roles. Pick a role on the left: it shows who has it, with **Make someone a …** to give it to someone, and a switch for each privilege: review suggestions, write about any character, replace any character's sheet, delete places and items, manage the NPCs, mark the bosses, find the places in the sessions, find the items in the sessions, manage the links, edit the travel times, edit the maps, level up the party, edit the recaps, add comics, write on their pages, number the sessions, change the rules, change the glossary, manage the Library, change anyone's picture and voice, hear answers read aloud, see the guild's plans, run them, give the players tasks (D.16), ask beyond the daily share of questions (below), see who's on the site (below), and settle the session notes (D.17). A switch counts from that person's next click; nobody signs in again. **Back to the defaults** undoes a role's changes. The switches are kept in `config\privileges.json`, beside `users.toml`, as each role's changes from its defaults, so a privilege added later starts as its defaults say.

- **Admin** may do everything, always, and alone sees People and Privileges. Their switches stay on, and nobody can change their own role, so there is always an admin.
- **DM**, until you change it: reviews suggestions, writes about any character, replaces anyone's sheet, manages the NPCs, marks the bosses, finds the places and the items in the sessions, manages the links, edits the travel times and the maps (and draws the roads on them), levels up the party, edits the recaps, adds comics and writes on them, numbers the sessions, changes the rules and the glossary, changes anyone's picture and voice, gives the players tasks (D.16), asks beyond the daily share of questions, settles the session notes (D.17), and hears answers read aloud. The guild's plans are hidden from them.
- **Editor**, new: what the DM does with the lore (settling the session notes too), without the levels, recaps, adding comics (they may write on them), pictures and voices, and they see the guild's plans like a player.
- **Member**: reads, asks and suggests, writes about their own character, uploads a new copy of their own sheet, writes on the comics, hears answers read aloud (with a key of their own), and sees the guild's plans.

**A forgotten password.** On the sign-in page, **Forgot your password?** asks for the name and emails a code to the address that login has on the site (a player gives theirs on **Tasks**, an admin on **People**). The code and a new password go on the next page. It works once, for 15 minutes, and only on the page that asked for it; the new password signs them out everywhere else. Someone signed in finds it as **New password** in the menu at the top right. The page never says whether a name has a login or an email address, and one login gets five codes an hour at most. It needs the Gmail of D.16; without it, or for a login with no address, use `scribe users passwd NAME`. When a code can't be emailed, the window running `scribe serve` says why.

If someone can't sign in: the name ignores capitals, but the password must match exactly. Phones don't capitalise the first letter in a password box, so `Moon2525` typed as `moon2525` fails. Eight wrong tries lock that name for 15 minutes on that device's address only, so a stranger guessing someone's password locks out only themselves; 60 wrong tries from anywhere lock the name everywhere (restarting `scribe serve` clears it). When in doubt, `scribe users passwd NAME` sets a fresh one.

**Who's on the site now.** The green number on the person icon at the top right is how many others have the site open. Open that menu for the list: a full dot is someone using it now (the page is in front, and they touched it in the last two minutes), a ring is someone who only has it open. **People** has the same with more: their character, a phone or a computer, since when, and when everyone else was **Last here**. It keeps itself up to date. You see which part of the site they're on (NPCs, Chat, Plans), never which plan, or what they ask. Closing the page counts at once; a phone that goes to sleep drops off after about a minute and a half. Only people who signed in are known: someone looking at the sign-in page isn't shown. Admins see it; **See who's on the site** on Privileges gives it to another role, and one that can't see the guild's plans isn't told when someone is on them. When each person was last here is kept in `data\presence.json`; nothing else is.

**A lost phone, or a shared computer left signed in.** **Sign out my other devices**, in the menu at the top right, signs you out everywhere but where you are. Admins have **Sign out everywhere** on each person on **People** (click twice), and `scribe users signout NAME` does the same from a terminal. The password stays as it was, so they just sign in again on their own devices.

**2. Tailscale (once).** Install it from https://tailscale.com/download and sign in (the free Personal plan is enough). Then, in PowerShell (an Administrator one if it says access is denied):
```powershell
tailscale funnel --bg 8000
```
The first time, it prints a link to switch on HTTPS and Funnel for your account; open it, approve, and run the command again. It prints your address, e.g. `https://desktop-abc.tail1234.ts.net`. That address stays the same, and `--bg` keeps it on after restarts. Send it to the party.

**3. Each time you want the site up:**
```powershell
scribe serve
```
`tailscale funnel status` shows whether it is public; `tailscale funnel reset` takes it down.

**After a new session:** stop `scribe serve`, run `scribe update` (top of this guide), and start the site again. (Left running, it's safe too: the site and `scribe update` take turns changing the lore through `data\lore\.lock`, so an NPC renamed on the site while the update finds NPCs keeps both changes. Only the GPU is slower.) Or, with the site up: transcribe and correct as usual, then press **Re-index** on the site's Library page (signed in as admin), and **Find the … in them** on the Rules, NPCs and Places pages. Re-indexing from the site uses the models the server already has loaded. A command in a second terminal loads a second copy, and the server keeps answering from the old index until it restarts.

**What a member sees:** both chats, the Party and Rules pages and the list of files. Uploading, deleting and Re-index are admin only; adding, editing and deleting rules is for admins and the DM. Both are checked in the page and in the API. Conversations stay in each person's own browser.

**Good to know:**
- Every question uses your Gemini quota. If it runs out, answers come from Ollama on your GPU (D.5), or the site shows the sources without an answer.
- **Each player's share of the questions**, so one long chat can't use up everyone's day: 25 questions a day each to start with (a question takes 1 to 4 AI calls). Admins change it, or set 0 for no limit, on **People**, under **How the site is doing**, which also shows who asked how many today. It comes back when Google's day turns (midnight Pacific time), with the keys' calls. Admins, and anyone with **Ask beyond the daily share** on Privileges (the DM, to start with), aren't held to it. A player near the end sees how many are left in the question box. It's kept in `data\usage.json`.
- **On a phone's home screen, like an app.** In Chrome on Android, the menu's **Add to Home screen** (or **Install app**); in Safari on an iPhone, **Share**, then **Add to Home Screen**. It opens full screen with the party's emblem as its icon. It's still the same site: it needs the PC on, and signs in the same way.
- The pages tell browsers not to show them inside another site (a trick to make someone click without knowing it) and not to guess a file's type.
- Funnel addresses are public names: anyone can reach the sign-in page, so use real passwords. Eight wrong passwords for a name lock it for 15 minutes from that address (60 from anywhere lock it everywhere).
- Transcribing on the GPU while the site is up is slow (see Troubleshooting). Stop `scribe serve` for long transcriptions.

**Backups.** While `scribe serve` runs, it zips everything the site changes every night at 3:00 by this PC's clock: `config\` (logins, privileges, the glossary), and the lore, NPCs and places, the maps and their pins, the comics, plans, tasks, rules, the Library, the sessions, the pictures and voices put up, the sound settings, what's new for each player (`data\visits.json`), the questions asked today (`data\usage.json`), the players' voice prints (`data\voices.npz`, which tell phone recordings who is speaking: without it, everyone is enrolled again), and what **Delete what was found** and **Reset** took off a session (`data\.deleted\`). It also makes one a minute after starting if the last is a day old. The newest 14 stay in `data\backups\` (not in git, since they hold the logins and the plans). The rulebook PDFs, the index, the recordings and `.env` aren't in them: keep your own copy of `.env`. Above them on **People**, **How the site is doing** shows admins, in one place, the AI calls left today on each Gemini key (and any Google is turning away for now), the last backup and whether it worked, the free disk space (a warning under 2 GB, since a session's recordings take near 1 GB), an error from when the site started, and any of the site's files that can't be read (a hand edit gone wrong, with the line it fails on). Such a file is left out of its page, so the rest still shows, and nothing is saved over it until it's fixed by hand or taken from a backup. Admins see the backups at the bottom of **People**, with **Back up now** and **Download** (keep one somewhere other than this PC now and then). Set `backups`, `backup_hour` and `backups_kept` under `[server]` in `config\rag.toml`; `backups = ""` turns them off. **Bring one thing back** on a backup lists what in it is gone since, or changed since: an NPC, a lore note or place, what the players wrote about a character, a recap, a story, or a map's pins and roads (with its picture, if that's gone too). **Bring it back** (click twice) puts that one as it was that night, and nothing else; what it replaces is kept first in `data\backups\replaced\` with the date and time, so it can be put back by hand. To bring a whole backup back: stop `scribe serve`, unzip it into the project folder so its `config`, `data` and `assets` folders replace those there, and start the site again.

To keep the site up while your PC is off, see the free-hosting plan in `docs\HOSTING-PLAN.md` (Option B).

### D.12 Rules
The rules have two pages, under **Reference** in the bar at the top, and the **Rules** chat answers from both.

**Books & house rules.** First the **house rules** your table plays by: the ones added on the site (admins and the DM add them with **Add a house rule**, and edit or delete them on their cards) and the ones in house-rules files. Then the rulebooks in `data\Books\`: the 2024 books ("the rules we play by"), then older editions and setting books, which the rules chat uses only for monsters, places and ideas. Each book is read section by section rather than page by page: its bookmarks (the PHB has about 900) become its contents, so "Grappling" or "Aboleth" is its own section, cited by page. A book without bookmarks is split at its headings. Open a book to read it section by section; the search box finds every section and house rule with all the words you type. **Search in**, under it, narrows that to the books you pick (as many as you like) or to **House rules**; **Everything** searches them all again. A scanned book with no text shows as "Can't be searched yet" (admins see how to fix it).

**From the sessions.** Rulings the DM made, house rules decided and rules explained at the table, found in the transcripts by the LLM. Each has the session, the time, and what was said (in its own language, usually Arabic); **Show the moment** opens the lines around it. The search box and the category chips narrow the list, and **Session** shows one session's rulings. Admins and the DM can add one by hand (**Add a ruling**), fix one the LLM got wrong, or delete it. To read new sessions, press **Find the rules in them** on that page (it says how many LLM calls it takes first), or:
```powershell
scribe rules extract --dry-run      # which sessions, how many calls (about one per 6000 words)
scribe rules extract                # read them, then index what was found
```
A run stopped by the daily quota carries on where it stopped the next time. Reading a session again (`--redo`) keeps the rules someone edited on the site.

**The rules chat** puts your rules first, then the 2024 books, then older editions (only for ideas, and it says so). It also reads the story, so "What do you think this monster is?" gets what the sessions say about the creature, then the likeliest monster from the books. At most half its sources come from the story (`story_share` under `[rules]` in `rag.toml`). The story chat never reads the rulebooks.

**Adding books.** Put the PDF in `data\Books\`, set its title and edition in `config\books.toml` (the rules chat uses the edition), and re-index. Your own rules can sit there too as `.md`, `.txt` or `.docx` (Markdown headings become entries). Rules added on the site are saved in `data\rules\` and indexed at once. `scribe rules books` shows how each book was read; one with no text is a scan and needs OCR first (for example `ocrmypdf --skip-text in.pdf out.pdf`).

### D.13 What the players write: characters, NPCs, places and items
The players add to the archive from the site, and an admin or the DM checks each change before it goes in.

**Link each login to its character (once).** On **People**, pick who each person plays in the **Plays** column, or:
```powershell
scribe users character Seif vaelor     # the id from config\party.toml; "none" unlinks
```
That person's Home then opens with their character: how much of its page is written, what is still missing, and a **Write about …** button.

**The DM plays no one.** Leave their **Plays** as **Runs the world**. Their Home has a Dungeon Master room instead of a character:
- the sessions not numbered yet, which opens the Sessions page to number them;
- the NPCs met in the latest session, to mark the ones who matter as important;
- the suggestions waiting for review.

It also reminds them that the players read everything on the site, so the world's secrets stay off it. At sign-in and on Home, as in D.9, the DM is greeted with their own picture and voice from `assets\DM\` (`full.png` or a moving `full.mp4`, and `voice.mp3`; `dm` under `[party]` in `rag.toml`), or else with the whole party picture.

**Suggesting a change.** Change only the part that's wrong or missing:
- **On a character's page**, the parts (Looks, Personality, Backstory…) are folded to one line each; click one to read it. **Open all** / **Close all** is remembered in that browser. The pencil beside a part opens a form with just that part, already filled in with what's there. The parts not written yet are listed under them, and each opens its own box.
- **On an NPC's page**, **Suggest a change** opens "What we know", and the pencils beside the name and the summary open those (the name's pencil opens the other spellings too). On a place or an item, it opens its text.
- **Other parts** are buttons under the boxes (**Also change:**). The send button counts the changes ("Send 2 changes for review"). Only what differs from what's there now is sent.
- **Why, or where it comes from** is optional. The reviewer sees it at the top of the suggestion.
- **Writing about your own character** (from Home, **Write about …**) opens the parts still unwritten, all of them the first time, with the "Be as detailed as you can" box and the word meter. The chats can only answer from what is written.
- **From a wrong answer.** Under every Lore answer, **Something wrong?** asks who or what the answer got wrong. The ones the question and answer name come first (the one named first is chosen), then the pages it cited, then everything else you can write about, and **A new place** or **A new item**. **Write it** opens that page with its form, and the question as the reason, so the reviewer sees what the chat said.
- **From a session.** On a character's page, each line under **In the sessions** has a **+** (shown on hover) that starts a suggestion with that line quoted: speaker, session and time. Choose the part it belongs in, and it goes at the end of that part, to put in your own words. On an NPC's page, **Add to what we know** under a moment does the same. In the transcript that **Show the moment** opens, the **+** beside any line asks which page it belongs on.

Members can write about their own character only. They can add and change NPCs, places and items. The DM and admins can change any character.

**Waiting, editing, answers.** A suggestion waits under **Suggestions** (top left). For admins and the DM, the badge counts what is waiting for review; for members, it counts new answers. Until someone decides, the sender can **Edit it** (from Suggestions, or from the waiting note on the character or NPC page) or **Take it back**. The sender sees who answered, on their Home and under Suggestions. An admin's or the DM's own changes go straight in. Everything is saved in `data\lore\`.

**"I remember it too."** Members also see the others' waiting suggestions, under **From the others** (and a note on the page they are about). Press **I remember it too**, or **I remember it differently** and say what you remember and where. Press it again to take it back. The sender can't react to their own. Reviewers see the reactions on the card ("Nour remembers it differently: …"). A reaction made before the sender changed their suggestion says so.

**Reviewing.** Admins and the DM review the same queue (filter it by Characters, NPCs or Places and items):
- **Before and After.** Each part shows side by side (one above the other on a phone), word by word: what goes out struck through in red, what comes in marked in green, with the count ("6 words in, 3 words out"). Long unchanged stretches fold to "… 40 words the same …"; click to see them. "Before" is what is on the site now, since that is what accepting replaces.
- **This will affect.** Where the change shows and who it touches. For example, which pages; that renaming an NPC keeps the old name as another spelling; which spellings the chats will find them by; how many sessions and stars an NPC has; whether it replaces what another player wrote.
- **Check first.** Warnings: a part that changed after this was sent, a part it empties, spellings it drops, or another waiting suggestion that changes the same thing.
- **Deciding.** **Accept**, **Change the wording first** (After turns into boxes) and then accept, or **Decline**, with an optional word back. With more than one part, **Leave this out** takes only some of them ("Accept (1 of 2 parts)"); the rest stays as it is.
- **Check against the sessions.** Asks the site's language model (Gemini first, then Ollama) what the session transcripts say. It splits the suggestion into claims, and marks each **Matches**, **Contradicted** or **Not in the sessions**, with **Show the moment** for the line it relies on. "Not in the sessions" is normal for a backstory: much of it never comes up at the table. One search and one model call each time you press it. The answer is kept on the card for every reviewer, and marked "It changed after this check" if the sender edits it.
- **Keys.** On the Suggestions page: **J** and **K** move between waiting suggestions, **A** accepts, **D** declines, **W** opens **Change the wording first**, **C** checks it against the sessions. They do nothing while you're typing in a box.
- **A player's lot at once.** When someone has more than one waiting, **Accept all N from …** takes them in one go, with one re-index. Those that need a look stay: another change to the same thing, a change on the site since, or someone who remembers it differently. The button then says how many it takes ("Accept 2 of Seif's 3").

**Merging.** Two people may change the same thing before either is accepted, or the text may change after someone sent theirs. Accepting one would then quietly undo the other, so the card offers a merge (pick which one when there are several):
- **Merge with AI** asks the site's language model (the `[llm]` providers in `rag.toml`: Gemini first, then Ollama) for one text that keeps both people's changes. Only the parts both changed are sent, one call each time you press it. Its note says what it combined and any contradiction it settled. The draft lands in boxes you can edit. Nothing goes in until you press **Accept the merge**.
- **Merge by hand** opens the same boxes, starting from both changes put together where they touch different words. Where they touch the same words, it starts from the later version and says so. Where both wrote into an empty part, it starts with both texts, one after the other.
- Either way, each version is shown as its change to what it started from. Accepting a merge accepts both suggestions: both people see "merged with …'s suggestion" with your word back, and the page credits both.

**Changes so far, and undoing one.** Every accepted change keeps what it replaced, in `data\lore\history.json`. **Changes so far** on a character's or NPC's page lists them, newest first, as Before and After, with who sent each and who accepted it. Admins and the DM get **Undo** there and on the accepted card under Suggestions. Undo puts the old text back as a change of its own, so it shows in the list and can be undone too. It refuses:
- when those parts changed again since, because undoing would lose that as well (change it by hand instead);
- for something the change created (a new NPC or note): delete it from its page instead.

Changes accepted before this list existed have no Undo.

**How it reaches the chats.** Accepted text is indexed at once; only that file is re-embedded, and an edit replaces the old version. If a re-index is already running, the change goes in as soon as it ends. In the sources the chats read, this text is marked as written by the players and checked by an admin or the DM. The chats trust it for who someone is, names and spellings and backstories, and use the transcripts for what happened at the table, pointing out where the two disagree. For NPC entries, only "What we know" counts as checked; their session lines are the language model's summaries of the transcripts.

**NPCs.** The **NPCs** page (under **World**, or Home) lists everyone the party has met:
- **Stars.** Everyone stars the NPCs they care about. Stars belong to each account and show only on that person's Home.
- **Sorting and filtering.** Under the search box, folded under **Sort and filters** (it stays open while one is in use):
  - **Sort**: **Last mentioned** (the default), **Last updated** (the newest change to the page, to the minute), **Name**, **Most mentioned** or **Most described** (those the DM took the most time describing). The browser remembers the choice.
  - **Mentioned**: in the latest session, in the last 3 sessions, not in the last 3 (the ones the party hasn't seen for a while), never (added by hand), or in one session you pick.
  - **Updated**: today, in the past week, in the past month, or over a month ago.

  Sorted by update, or filtered by it, each card also says when its page last changed and who changed it. **Clear the filters** shows everyone again.
- **Important.** Admins and the DM mark NPCs **Important** for everyone; those come first on the page and on Home.
- **Bosses.** A foe the party fought can be marked a **Boss** or a **Mini boss**: the choice beside the NPC's name on its page (**NPC**, **Mini boss**, **Boss**). The card shows it, **Bosses** at the top of the NPCs page shows only them, and the chats are told ("Which bosses have we beaten?"). Marking them is for those with **Mark the bosses** (the DM and editors, until you change it on Privileges). The Stone Armor (the first Warden, from 2026-06-29) is on the NPC page this way: found as an item at first, it was a creature.
- **NPC pages.** Each NPC page has **How they look**, as described in the sessions (the fullest first), and lists every moment from the sessions, with **Show the moment** (a moment from the session's notes says *notes*, and **Read the notes** opens them on the Sessions page).
- **Described in detail.** Each moment is scored for how fully the DM described them, from only a name to a long, vivid description. The more the DM takes time over someone, the more they matter: those described at length are marked **Described in detail** on their card, can be sorted first, and the chats are told about them along with the ones marked important.
- **Merging.** Admins and the DM can merge two names for the same NPC (moments, spellings and stars move over) or delete something that isn't an NPC.
- **One of the party.** When the table calls a player character by race or looks ("the goliath" for Arnok), the search may list it as an NPC. Open it, choose the character under **One of the party**, and press **Merge** twice. The entry goes, and reading those sessions again won't bring it back. It doesn't become another name for the character, since a goliath NPC can turn up too. Instead, the chats and the search are told the table has called Arnok that, and they judge from the context. **Delete** also remembers, for the sessions the entry came from.
- **Give each character a one-line title** with their race and class, like "Goliath barbarian". Write it on their page or as `title` in `config\party.toml`. The chats and the NPC search read it, which is how they can tell "the goliath" is Arnok.

The list fills from the sessions with the LLM, like the rules (about one call per 6000 words). Each session is read from its notes too (`data\documents\sessions`, D.2), before its transcript: the notes spell the names right and keep what the transcript missed or garbled, so they complete it. A session with only notes is read from them alone. Adding or changing a session's notes has it read again. Press **Find the NPCs in them** at the bottom of that page (it says how many calls first), or:
```powershell
scribe npcs find --dry-run    # which sessions, how many calls
scribe npcs find              # read them, then index what was found
scribe npcs list              # what's there now
```
A run stopped by the quota carries on next time. `--redo` reads a session again and keeps NPCs someone edited on the site. Sessions read before how they look was added have no looks yet: `scribe npcs find --redo` (and `scribe places find --redo`) reads them again for it; `--dry-run` first says how many calls.

**Names as the glossary spells them.** The transcripts mishear names, so an NPC can be found as "Falorak" when the glossary says Valthoraak. Finding NPCs uses the glossary's spelling when it lists the name (under `## Other spellings`, or one that sounds like it). For the NPCs found before:
```powershell
scribe npcs names            # NPCs spelled differently from config\glossary.txt: changes nothing
scribe npcs names --apply    # rename them (--skip NAME leaves one as it is)
```
It also lists names that only sound alike, so read the list before `--apply`. A rename keeps the old name as another spelling, so searches and the transcripts still find them. It also uses the new name on the other NPC pages, and adds the old spelling to the glossary's `## Other spellings`. An NPC who already has a page under the glossary's name is merged into it. Each rename is in the page's history and can be undone there. The Glossary page (D.15) offers the same renames as buttons. Re-index afterwards so the chats use the new names.

**It works the other way too.** When a new name for an NPC goes in on their page (an admin's or the DM's own change, or an accepted suggestion), the glossary follows: its line for them starts with the new name, and `## Other spellings` lists the old one after it. The card the reviewer accepts says so first. Undoing the rename puts the glossary back. A glossary that never named the NPC isn't touched. The Glossary page's **The glossary and the NPC pages** (D.15) catches what's left: renames from before this, and names written differently on each side.

**Places.** The **Places** page (under **World**) lists the places the party has been to or heard of, each with its name and what it's like. **Add a place** writes one, and it's accepted the same way. Both chats answer from it, and its history and undo work as for an NPC. **Sort** orders them by newest, last updated, name or **Most described**.

The places fill from the sessions too, notes first, the way the NPCs do, in a run of their own (about one call per 6000 words): press **Find the places in them** at the bottom of the Places page (it says how many calls first), or:
```powershell
scribe places find --dry-run    # which sessions, how many calls
scribe places find              # read them, then index what was found
scribe places list              # what's there now: been there, heard of, or written by hand
```
Each place found gets what kind it is (city, tavern, dungeon), what it's like, **How it looks** as the DM described it (the fullest description, with **more descriptions** for the rest; its pin on a map shows it too), **described in detail** when the DM took time over it, and **In the sessions**: every moment it comes up, with **Show the moment**. The card says whether the party has been there or only heard of it. Names are spelled as the glossary spells them. A place someone wrote by hand gets the moments too, and keeps what they wrote. The chats read the moments, so "Have we been to Solania?" can be answered. Finding them is for those with **Find the places in the sessions** (the DM and editors, until you change it on Privileges). They also get **Same place as…** on each card, for one place found under two names: its moments, spellings and text move to the other. **Not a place** takes off one found by mistake, and reading those sessions again won't bring it back. A run stopped by the quota carries on next time. `--redo` reads a session again and keeps the places someone edited or wrote.

A city's quarters, guilds and orders are places of their own, pinned on the city's map: Solenia's map has the Truelight Bearers, the Veiled Horizon, the Verdant Circle, the Karmesin Reich, and the Veiled Horizon's Hidden Library, where Dharak's disciples are. Keep their names off the city's **Other spellings**, or a pin can only stand on the city.

**Items.** The **Items** page (under **World**) lists what the party has found, been given, used or lost: a sword with a name, a key, a letter, an echo shard. Each card says what kind it is, **bought** or **found**, **who has it** (as of the last session it came up in), **How it looks** as the DM described it, **described in detail** when the DM took time over it, and **In the sessions**: every moment it comes up, with who had it then and **Show the moment**. **All**, **Bought** and **Found** above the list show one kind or both; the chips under it show what one of the party has; the search finds an item by its name, its kind or who has it. **Sort** orders them by newest, last updated, name or **Most described**. **Add an item** writes one, accepted the same way as a place, and both chats answer from it ("Who has the iron key?", "What did we buy in Danafor?").

The items fill from the sessions too, notes first, in a run of their own (about one call per 6000 words): press **Find the items in them** at the bottom of the Items page (it says how many calls first), or:
```powershell
scribe items find --dry-run    # which sessions, how many calls
scribe items find              # read them, then index what was found
scribe items list              # every item, who has it, and the sessions it comes up in
```
An item is something one person can pick up, carry and use. Creatures are left out, even ones made of stone like an animated armour, and so are furniture and fixtures (shelves, altars, chests, statues), the parts of a room or a puzzle that stay where they are (a stone sphere on its platform), bodies, spells, ordinary gear (rope, rations, torches) and plain coins. The AI says whether the party bought an item (paid or traded for it) or found it (found, looted, won or was given it). Those with **Find the items in the sessions** (the DM and editors, until you change it on Privileges) get **Mark it bought** or **Mark it found** on each card to set it right; what they say stays when the sessions are read again. They also get **Same item as…**, for one item found under two names, and **Not an item**, which takes one off for good. `--redo` reads a session again and keeps the items someone edited, wrote or marked.

**Maps.** The **Maps** page (under **World**) shows the campaign's maps: every picture in `data\Maps` (PNG, JPEG or WebP) is one, named after its file until someone renames it. Renaming the picture's file in the folder is safe: it keeps its name, pins and links (the site knows it by its size). A picture edited and renamed at once looks like a new map, so do one, start the site, then the other. Open one to look around: drag it, scroll or pinch to zoom, or use **+**, **−** and **Whole map** (the keys +, − and 0 work too). Each pin stands on a place: it opens a card with what's written about it, **Read about it** (its card on the Places page) and **Ask about it**. A blue pin opens another map, and a place that has a map of its own says **Its map** on its card, so the region's map leads to the city's. Each place's card on the Places page says which maps it's on; the link opens the map at its pin. The address of an open pin (`#maps/<map>/<pin>`) can be sent to someone.

A map can hold **sub-maps**: the kingdom's map holds its regions', a region's holds its towns', and a town's can hold a dungeon's. The Maps page shows the top maps; under a map, **Maps inside …** shows its sub-maps, and above it the path (Maps › Eldathor › The Royal Heartlands) leads back up. The arrows on a map's sides (or Page Up and Page Down) open the map before and after it on the same level, so the regions of the kingdom go round together. To open a sub-map from a spot on the bigger map, pin it there (below): a sub-map no pin opens yet says so.

Those with **Edit the maps** (the DM and editors, until you change it on Privileges) get:
- **Add a map** at the bottom of the Maps page: the picture goes into `data\Maps`. Dropping a picture in the folder works too. **Add a map inside …** under a map adds a sub-map of it.
- **Edit pins** above a map: click where a place is, then type what's there. The places there are (by any of their spellings) and the maps ("Map: …", a pin that opens it; a map's sub-maps first) are suggested as you type. A name that's none of them makes a new place on the Places page, to write about: the button says **Add "…" and pin it**, and Enter does it too. So a city's map takes its guilds, temples and districts by their names. Drag a pin to move it. A pin's card has **Change** and **Take it off**.
- **Draw a road** above a map: click a place's pin (or anywhere) to start, click along the way the road goes, and finish on another pin. Ending (or starting) on a road drawn before joins it there with a fork, so the road from Danafor that splits toward Solenia and Klifra is one road as far as the fork. **End it here** (or Enter) leaves a road in the open, off toward another map; **Undo** (or Backspace) takes back the last click; Escape lets go of the road, and again stops drawing. While drawing, a dot shows where a click lands, filled when it joins a pin or road. When the road is drawn its card opens to add its travel time (with **Edit the travel times**). A road's card has **Change its shape**: drag a bend (an orange dot) to move it, or one of the white dots between two to bend the road there; tap a bend twice to take it off, and **Make it straight** takes them all off. From the keyboard, Tab to a bend: the arrows move it (with Shift, further) and Delete takes it off. Each change is saved a moment after; the road's ends stay where they are, so what it joins stays joined. **Done** goes back to the road's card. Its card also has **Its name** ("the King's Road") and **What it is**: a road, a track (dotted), a river (blue), a sea lane (blue dashes) or a mountain pass (grey dashes), each drawn its own way, with the name along it, then **Save**. The chats know the named ones and what they join ("Which river runs past Danafor?"). It also has **Take part of it off**: click the road where the part to go begins, then where it ends (on one of the road's ends to take it off up to there); the stretch shows in red as you go, and only that stretch goes. The rest of the road stays, with its name and kind, each piece ending where it was cut, and a branch that met the stretch keeps its end there. **Start again** or Escape lets go. **Take the road off** takes the whole road: a branch taken off leaves the road it forked from whole again. **The roads on this map**, under it, lists every road; each opens its card, the way to reach one from the keyboard. Moving a pin moves the roads' ends with it; taking a pin off leaves its roads ending where it stood.
- **Find the places on it** above a map: the AI (the full Gemini Flash, one call from the free daily quota, usually under a minute) reads the names written on the map and suggests a pin for each place not pinned there yet, as faded pins with a list under the map. **Keep** pins one (**Keep all** pins them all); **Skip** drops it. A name that's one of a map's sub-maps becomes a pin that opens it. Names not on the Places page yet are listed apart, with **Add the place and pin it**. Nothing is saved until you keep it, and a kept pin can be dragged into place after. It reads printed names best; tiny or fancy lettering can be missed. The picture is sent to Google, as the transcripts are.
- **Order and names** on the Maps page (for the top maps) and above a map's sub-maps (for those): the maps in a list to put in order with ↑ and ↓ and rename, then **Save**. The pages and the arrows follow that order; a picture new to the folder goes last. **Rename** beside a map's name changes just that one.
- **Change this map** under it: its name, a line about it, the place it's the map of, **Inside** (the bigger map it's a part of, or none for a top map), **How wide** (the picture from its left edge to its right, in miles, km, leagues or feet: many maps have a scale bar to read it from), and **Delete the map**, which moves the picture to `data\Maps\deleted` (its sub-maps move up a level).

**Travel times.** How far apart two places are: on a place's card, **Travel times** lists the trips from it ("Klifra · half a day", "Solenia · 2 days on horseback"), each name opening that place. A trip goes both ways, so it shows on both cards. On a map, a trip between two places pinned on it follows the roads drawn there when they join the two (the shortest way), else it's a dashed line straight across; its time sits at its middle. **Click the dashed line** (or its time) to see it on its own: with **Edit the travel times**, **Take this travel time off** removes it there, and **Change it on …'s card** opens the place to change it. Draw a road between the two places and the time follows the road instead. **Click a road** (or its time) to see where it begins and ends and how long it takes: the whole way is lit from one end to the other. A stretch shared by several trips lists them all ("Solenia to Eldmore · 1 day", "Klifra to Solenia · half a day"); click one to light its way. With **Edit the travel times**, a road's card has **Add a travel time along it**, starting with the nearest places each way along it. **Roads and times** above the map hides and shows them all. A pin's card lists its trips too, and **By road**: the places its roads reach with no other place between (through the forks). On a map that says how wide it is (**Change this map**), each road's card says how long it is and **By road** how far each place is ("Klifra about 42 miles"), the legs through the forks added up, and the chats are told those distances too, so a question about two places with no travel time written still has an answer. The chats are told them all, so "how far is Solenia from Danafor?" has an answer. Those with **Edit the travel times** (the DM and editors, until you change it on Privileges) get **Add how far it is from another place** on each place's card: the other place, how long ("half a day", "2 days") or how far ("30 miles"), or both, how they travel if it matters (on foot, by boat), and a note; each trip has **Change** and **Remove**. They're kept in `data\Maps\routes.json`, in the nightly backup with the maps.

Everyone sees every pin. Deleting a place takes its pins and travel times off the maps, and **Same place as…** moves them to the place kept. Names, pins, roads and where they stand are in `data\Maps\maps.json`, which is in the nightly backup with the pictures.

**Connections.** The **Connections** page (under **World**) draws how the party, the NPCs, the places and the items are linked, like Obsidian's graph: a dot for each, coloured by kind (the party's with their pictures, a boss ringed), and a line for each link, saying how ("Kael carries the Iron Key", "Chris serves Hareedy", "Hareedy lives in Danafor"). Drag the drawing, scroll or pinch to zoom, and drag a dot to move it; pointing at one lights it and the things it's linked to, with the words on its lines. Tap a dot for its card: what it is, **Open its page**, **Start from it** (only what's one or two steps from it; **Steps** above changes how far), **Ask about it**, and each of its links with the session it was found in. **Start from…** finds a thing by name. The kinds above the drawing hide and show the party, NPCs, places or items; **As of** shows only what was known by a session, so you can watch the world fill in; **Only links someone checked** hides the dashed lines (found by the AI, nobody has said yet they're right); **Show things with no links** adds the lonely ones. **All the links shown, as a list**, under it, has the same in words, for the keyboard and screen readers. An NPC's page has its links too, under **Connections**, with a small drawing; a place's and an item's cards have **Connections**, which opens the page starting from it. The chats are told the links of what a question names, two steps out, so "Who works for the man in Danafor?" has an answer.

The links come from the sessions, notes first, in a run of their own (about one call per 6000 words, like the items): press **Find the links in them** on the Connections page (it says how many calls first), or `scribe links find` (below). The AI only links things already known (the party, the NPCs, the places and the items), so find those first: `scribe update` does it in that order. The party's main characters (`role = "main"` in `config\party.toml`) are always linked to each other, **travels with**, from every session on: nobody says it at the table, so the AI wouldn't find it. A pair a session already links ("Kael is a friend of Vaelor") shows that instead. These lines can't be changed or taken off; change the roster to change them. Those with **Manage the links** (the DM and editors, until you change it on Privileges) get, on each link, **It's right** (its line goes solid), **Change** (what it says) and **Take it off**, and **Add a link** on a card. A link someone checked, changed or added stays when the sessions are read again; one taken off stays off, and one changed isn't found again under its old words. **Links taken off**, under the drawing, lists them, with **Let it back**. The links are kept in `data\lore\links.json`, in the nightly backup with the lore.
```powershell
scribe links find --dry-run    # which sessions, how many calls
scribe links find              # read them, then index
scribe links list              # every link; --of Hareedy: only his
```

**What you took off or changed stays that way.** Reading the sessions again, any of them (`--redo` too), never brings back a name taken off: an NPC deleted, a place or item taken off as **Not a place** or **Not an item**, under any of its spellings. A place or item renamed keeps its old name hidden, so the next reading puts what it finds under the old name on the renamed card, and doesn't make a new one. An NPC renamed keeps the old name under **Other spellings**, so what's found under it goes to them too. A spelling taken off an NPC's **Other spellings** means it isn't them: it isn't added back, and a moment found only under that spelling no longer goes to them (it goes to an NPC called that, or makes a new one, which you can delete for good). A name an NPC has now always counts first: an old one never takes a moment from the page called that now. NPCs someone edited, starred or marked a boss stay too. **Names taken off**, at the bottom of the NPCs, Places and Items pages (for those who may manage them), lists what's been taken off and when, with **Let it back**: the next reading may then find it again.

**Factions, legends and events** have no page of their own. The Knowledge page keeps the ones a session brings as facts on that session's page, and both chats answer from them.

**What's new.** Home opens with what changed since your last visit: new sessions, NPCs, places, items, comics, level-ups, and suggestions accepted. Each opens its page. The site remembers, for each login, what there was when you were last here (in `data\visits.json`, not in git). A visit starts after two hours away; until then the list stays as it was, so it doesn't empty as you look around. **Seen them** empties it at once. On your first visit there's nothing new, since everything is. It lists only what your role may see; nobody needs a privilege for it.

**Search.** **Search** in the top bar (or Ctrl+K, anywhere; a magnifier on a phone) looks through the whole site as you type: the party, NPCs, places, items, maps, comics, glossary lines, every line of the sessions, the rules and, for the players, the plans. Every word typed must be there; a name counts most. A name typed in Latin letters also finds the lines that spell it in Arabic ones, from the glossary's and the pages' spellings. Click a result to open it (a session line opens that moment beside the page), or use the arrows and Enter. **Ask the chat** at the bottom sends the words to the story chat instead. It uses no AI, so it costs nothing, and each role sees only what it may.

### D.14 Plans: the guild's, and your own

**Plans** (in the top bar) is where the players plan. Home shows no plans, so none are on screen when the DM is beside you. The DM is kept out of it, and so are the chats: plans are never indexed, so no answer can quote one.

The page has **New guild plan** / **New personal plan** at the top, then four tabs: **Mine**, **Guild**, **Shared** (once someone shares a plan with you) and **AI ideas**. Each tab says how many plans it holds, with a dot when one is new for you. The arrow keys move between tabs. **Deleted plans** and the answered changes stay at the bottom, whichever tab is open. Opening a link to a plan opens its tab. Plans always opens on **Mine**, wherever you were before, so opening it with the DM beside you doesn't show the guild's plans. Only pressing **Guild**, or a link to a guild plan, opens the guild's. Saving a plan of yours keeps you on **Mine**; posting a guild plan leaves you on the tab you were on. A DM sees no tabs, only the plans shared with them.

- **List or Board.** On a computer, **Guild** and **Mine** have a **List** / **Board** switch (the site remembers your choice in this browser). The board has a column for **Idea**, **Underway** and **Done**, with **Dropped** folded below. Each plan is a small card with its category, steps done, votes and comments. Press one to open it in full under the board, where you tick steps, vote, comment and change it. Drag a card to another column to change its status. It follows the same rules as **Change it**: your own plans and, for admins, guild plans move at once; anyone else's move of a guild plan is sent as a change for an admin to accept. Dragging to **Done** doesn't write **What came of it**: open the plan and **Change it** for that. Phones always show the list.

- **Guild plans** are seen by every player: every login but the DM's. Any player can post one, and it shows at once. After that, an admin changes it directly; anyone else's change (**Suggest a change**) waits for an admin. Until then, every player sees it under the plan as Before and After, and its sender can change it again or **Take it back**. Admins find the waiting ones at the top of the **Guild** tab (the other tabs only say how many), with **Accept** or **Decline** and an optional word back. The sender sees the answer under **Your changes, answered**. A guild plan stays the guild's: it can't be made private. An admin deletes it directly; its author presses **Ask to delete it**, which waits for an admin the same way (every player sees the request under the plan, and the author can **Take it back**).
- **Your plans** are yours. **New guild plan** and **New personal plan** open the same form, with **Who sees it** first: **The whole guild**, **Only me**, or **Me and people I choose**: any login, the DM too (the form warns you when the DM is one of them). Who will see it is said again beside the save button, and on the plan's card once it's saved. You change it without asking anyone. **Who sees it** on the card changes the choice later. Giving a plan to the guild is for good: it can't be made private again. Admins don't see your private plans unless you pick them.
- **Deleted plans** aren't gone for good. They wait under **Deleted plans** at the bottom of Plans, with their steps, comments, votes and any changes waiting on them, and **Restore** brings one back as it was. An admin restores guild plans (the author's request shows "Restored" under their answered changes); you restore your own private ones, and the people you shared one with don't see it until you do.
- **On every plan:** a status (**Idea**, **Underway**, **Done**, **Dropped**), steps with who does each, **I'm in** / **I'm against**, and comments. While writing a step, **Shift+Enter** starts a new line in it and **Enter** saves the plan. Anyone who sees a plan can tick its steps, comment and say where they stand. Ticks go in at once, even on guild plans; an accepted change keeps them.
- **What's new.** The Plans link counts plans with something new since you last opened the page (a new plan, a change, a tick, a comment), plus, for admins, changes waiting. Those plans are marked **New for you** until you leave the page.
- Guild plans show **Ideas and underway** first; **Done** and **Dropped** are a click away.
- **Categories.** A plan can say what it's about: **Story & lore** (the campaign's threads, mysteries, lore), **Guild growth** (the guild itself: its treasury, members, a base, its standing), **Side job** (contracts, bounties, errands, earning coin) or **Personal** (one character's own past, ties and goals). Any plan can have any category, whoever sees it; one without is **Unsorted**. Choose it under **Category** in the plan form; each card shows it. The **Show** chips at the top of the **Guild**, **Mine** and **Shared** tabs show one category at a time. You sort your own plans. A guild plan is sorted by whoever has **Sort guild plans** (Privileges, under Plans; on for editors and members): on a new one directly, on one already posted as a change an admin accepts, like any other. Without it, the form has no **Category** for guild plans, and a plan of yours given to the guild loses its category.
- **What came of it.** When a plan's status is **Done**, the form shows **What came of it**: write what happened because of it. The AI's ideas build on it. It's a done plan's only: moving the plan back to another status clears it. Left empty, they read the recap of the first session after the plan was marked done instead, labelled as what happened next, not as its result.
- **Never the DM.** A login with the DM's role never sees guild plans, ideas or the AI's ideas, even if an admin turns Plans privileges on for the dm role. A DM sees a private plan only when its author picks them under **Who sees it**.

#### Ideas from the AI

The **AI ideas** tab starts with **Ask for a plan**, and then two rows: **For the guild** and **For** your character. **Suggest plans** asks Gemini once for up to three ideas and uses 1 of your questions for the day (the button says how many are left). It can take up to a minute; the server asks in the background, so you can leave the page or put the phone away, and the ideas are there when you come back. It needs logins (it's off on a site with no logins) and the **Ask the AI for plan ideas** privilege (Privileges, under Plans; on for editors and members).

- **Ask for a plan** is for something you want: write it in your words ("We need 500 gold in 10 days: how?", at most 300 letters), choose **For the guild** or **For** your character, and press **Ask**. It's one of your questions too, and you can leave the page while it thinks. The answer shows under **You asked**, with what you asked; **Change it and ask again** puts it back in the box. Asking again for the same one (guild or character) replaces the last answer. Gemini reads what you asked as a request, never as a fact: every idea must rest on something in the campaign, it names only people, places and things the campaign has (a name only your question uses doesn't count), and its numbers are yours ("50 gold a day" from 500 in 10) or the records' (a price a recap gives); an idea with a payout or a name of its own is left out. Besides the usual records it reads the campaign's day (once days are counted) and up to six more found for your question, without the AI, among all the sessions' recaps and open threads, the settled facts, and the NPC, place and item pages. Never the transcripts, the session notes or anyone's sheet. For your character it needs no lead from their story. Nobody else sees what you asked; a plan you make from an idea doesn't keep it, though its wording may repeat it.
- **What Gemini reads.** For the guild: the last three sessions' recaps and what they left open, the facts the DM settled, guild plans that are **Underway** (title and steps), guild plans that are **Done** (title, steps, what came of it), and only the titles of **Dropped** ones. Steps go in the order you wrote them, each with whether it's ticked, so it knows what has happened, which step is next, and doesn't suggest a finished step again. Ticking a step of a plan that's still an **Idea** counts as beginning it, so it's read too. For your character: where their story (once it's marked read) meets the campaign (the people and places it names that the campaign has met, and open threads naming them), and your own plans, underway and done. Never an **Idea** with nothing ticked, never comments or votes, never who does a step, and never another player's private plans.
- **What's kept of its answer.** Each idea has a title, why, steps, a category (kept when you post it, and changeable in the form), and **Where it comes from**: the recaps, threads, facts or plans it builds on, with links. An idea that names someone or something the campaign doesn't have, or cites what it wasn't given, is left out (the row says how many). **Like a plan you have** links a plan it overlaps.
- **Yours until you post it.** Nobody else sees your ideas: not the other players, not admins, not the DM. **Make it a guild plan** (or **Make it my plan**) opens the plan form filled in to change first, and posts it as an **Idea**: to every player, or to you alone. **Not for us** hides one (**Bring it back** under **Not for us**). Ideas you posted or hid aren't suggested again, and a guild idea another player already posted leaves your list. Removing a login on People deletes its ideas too.
- **When the campaign moves on** (a new recap, a newly settled fact, a step ticked, a plan done), the row says the ideas are from before; **Suggest again** for fresh ones.
- **Never searched.** Ideas, like plans, are never indexed, so no chat answer can quote one.

Everything is kept in `data\plans\` (`plans.json`, `changes.json`, `ideas.json` for the AI's ideas, and `seen.json` for what's new). It isn't in the lore folders, so re-indexing never reads it. It is also left out of git (`.gitignore`), since the DM might read the repository. The nightly backup (D.11) has it, so keep the backups where the DM can't open them.

### D.15 The glossary on the site

**Glossary** (under **Reference**) shows `config\glossary.txt` by section: the campaign's names and what they are, and their other spellings, with a search box. Every player can read and search it. Adding to it, **Edit as text** and **The glossary and the NPC pages** are for the DM and admins.
- **Add to the glossary**: pick a section, write the name first and then what it is or how it gets misheard (`Valthoraak -- the BBEG; misheard as Falorak`), and press **Add**. It goes at the end of that section. Under **Other spellings**, write every way the name gets written, separated by `/`, the one to use first.
- **Edit as text** opens the whole file, its `#` notes too, to change or delete anything. If someone else saved it while you were editing, saving says so instead of overwriting their change.
- **The glossary and the NPC pages** lists every NPC the two name differently, with both names side by side, and which side to believe:
  - **"Renamed the page from …, so the glossary is behind"**: someone changed the name on the page before the glossary followed renames. **Use** the page's name rewrites the glossary's line.
  - **"Found in the sessions under a misheard name"**: the glossary lists the page's name as another spelling. **Use** the glossary's name renames the page (or **Merge into** an NPC who already has that name).
  - **Which is right?** (marked at its side): someone named the page one way and the glossary says another. Pick one.
  - **"The names only sound alike"**: check they're the same one first.

  The suggested side is the highlighted button, and **Not the same** stops offering that pair. **Sync** takes every clear one at once: names changed on the pages go into the glossary, and misheard pages take the glossary's spelling. It never merges two pages, and leaves the conflicts and the sound-alikes for you. Either way, the other spelling is kept, so the transcripts still find them.
- **NPCs the glossary doesn't have yet** (folded, under that list): **Add** writes one into the section you pick, as their name and the first sentence of their summary, with their other spellings under `## Other spellings`. **Add the important ones** adds every NPC marked important. Gemini then spells them right in the next transcript.

Changes reach the chats from the next question, and `scribe correct` uses them the next time it corrects a transcript. The site keeps the last 30 versions it replaced in `data\lore\glossary-versions\`.

**Names found elsewhere** (on the same page, for everyone) is the search agent: the AI looks up the campaign's names on the web, using Gemini with Google Search, and notes the ones an anime, a manga, a game, a film, a book, a myth or a famous person already has, or a name close to it. It checks the party, the NPCs, places and items with a capitalised word in their name (not "rope" or "the watchtower"), and every name in the glossary. D&D's own standard spells, items and monsters don't count.
- **Check N new names** (the DM and editors, as **Check the names online** on Privileges says) first says how many calls it takes (five names to a call, from the same day's Gemini calls as everything else), then searches in the background. A name it checked is kept in `data\lore\origins.json` and isn't searched again, so the next run only takes new or renamed names. If the day's calls run out, it stops and the next check continues from there. **Check every name again** searches them all once more.
- Each name it found shows here with what it's like ("Valthorak, a dragon lord in … · video game") and the pages that say so. The same note shows on the NPC's page, the character's page and the place's or item's card.
- **Not the same** takes a wrong note off the pages and keeps it off even after a new check. It's listed under **Said not to be the same**, where **Show it again** brings it back.

### D.16 Tasks, emailed to the players

**Tasks** (in the bar at the top, with a number for the ones you haven't done) is where the DM gives the players something to do: most often to review a page of the site ("Is the recap of session 12 right?", "Check Abo El Wafa's page"), or anything else ("Bring the map of the city").

- **Giving one** (the DM and admins, as **Give tasks** on Privileges says): **The task** in a few words, **What to do** if there's more to say, **A page to look at** (paste the page's address from the address bar, or write what comes after the `#`, like `npcs/abo-el-wafa`), a **Due by** day if there is one, and **For**: one player, several, or **Everyone**. Quicker still: open the page you want looked at and press **Give a task about this page** in the menu at the top right; the form opens with that page filled in.
- **Each player** sees theirs under **For you**, with **Open the page to look at**. They write what they found if anything (for a review, what's wrong) and press **Done**; **Not done after all** takes it back. They see how many others have done it, not what they said. One past its day stays there in red until they do it; ones on hold wait under **Yours on hold**.
- **Whoever gives tasks** sees, under **Given**, who has done each and what they said, and how emailing each went. **Change** edits a task (someone added is emailed; someone taken off loses their tick), **Email them again** emails those who haven't done it, and **Delete** (click twice) takes it off the page. The open ones come first; the rest are kept in lists you open: **On hold**, **Missed** (past the due day and not done by everyone) and **Done by everyone**, so there's no need to delete a task to tidy up. **Put on hold** keeps a task and its answers but takes it out of the players' number and sends no reminder; **Take off hold** gives it back. A missed one can still be done late, and a later **Due by** day (under **Change**) opens it again.

**Their email.** Each player gives theirs on the Tasks page (**Your email**). Admins see and change everyone's on **People**, or with `scribe users email NAME ADDRESS` (`none` takes it away). It's kept in `config\users.toml` beside the logins, and only those who give tasks and the admins see it. Without one, the tasks are still on the site; the email just isn't sent ("no email address" under **Given**).

**The emails (once).** They're sent from your Gmail, with an App Password (a separate password for one program, which you can take back at any time without changing your own):
1. Your Google account needs 2-Step Verification on (myaccount.google.com, **Security**).
2. Open https://myaccount.google.com/apppasswords, give it a name ("lore site"), and copy the 16 letters it shows.
3. Put both in `.env`, beside the Gemini keys (the site reads `.env` each time it sends, so no restart):
   ```
   GMAIL_ADDRESS=you@gmail.com
   GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
   ```
4. So the links in the emails open the site from anywhere, set `site_url` under `[server]` in `config\rag.toml` to your Funnel address (`site_url = "https://desktop-abc.tail1234.ts.net"`). Left empty, they use the address the task was given from.

Each player a task is for is emailed when it's given, and once more the day before it's due if they haven't done it (the site looks every hour, so it has to be running). The Tasks page says whether emailing is on, and from which address. **Send a test email**, beside it, emails you at once (your own address, else the Gmail it sends from), so a wrong App Password shows there and then, with the reason, instead of on the next task. It's for those who give tasks; it sends nothing to the players. Tasks are kept in `data\tasks\tasks.json`, in the nightly backup and out of git.

---

### D.17 Session notes, compared and settled
When a note goes in for a session the site has already (with **What is it?** in the Library, D.2, or put in `data\documents\sessions\` and compared by hand), the site compares it with what it has about that session: the recap, the other notes, and the transcript. It takes one AI call, plus one for each part of the transcript (about 5 for a 6-hour session), out of the day's free calls, and runs in the background. A note for a session the site knows nothing else about is the first word on it, so there's nothing to compare.

On the **Sessions** page, the session's card shows each point (Home says how many wait):
- **New**: the note says something the site doesn't. **Add it**, **Leave it out**, or **Write our own** to say it better.
- **They disagree**: the note says one thing and the site another. **The note is right**, **The site is right**, or **Write our own** when neither is.
- **At the table**: the transcript's lines on that point, each saying whether it backs the note or the site, and a line saying which way they lean (that answer's button is highlighted). Click a time to read the transcript from there.

What you choose is **Settled** on the session's card, with who settled it. The chats search what's settled before the transcripts and take it as the final word on what happened, over a transcript, a recap or a note. **Undo** (or **Take it back**) opens a point again. **Compare with the session**, under a session's notes, compares them (again) by hand, say after the note was changed. Settling is the **Settle session notes** switch on Privileges: on for the DM and editors to start with; everyone sees the points and what's settled. It's kept in `data\lore\settled\`, one file per session, and in the backups (bring one back with **Bring one thing back**, D.11). The recap itself isn't rewritten: correct it by hand if a settled point changes it (D.9).

## Troubleshooting

| Problem | Fix |
|---|---|
| `scribe` not found / `No module named 'qwencleo_asr'` | Wrong environment. Run `deactivate`, then `.\.venv-qwencleo\Scripts\Activate.ps1`. If it still isn't found, re-install the project (0.2). |
| `ffmpeg not found` | `winget install Gyan.FFmpeg`, then open a new terminal. |
| The Maps page shows empty boxes at first | The site is making smaller copies of big map pictures, a few seconds each, once; wait a moment and they appear. They're kept in `data\.cache\images`, so it's quick after that; copies nobody has asked for in 30 days (of pictures changed since) are cleared once a week. |
| `error: ... already holds recording X` | That folder belongs to another recording. Use a different `-o`. |
| `error: ... was transcribed with --min-gap 0.45` | Old folder; see A.6. |
| Very slow, GPU memory full | Windows spills VRAM into system RAM instead of crashing. Close other GPU apps (browser, games, `scribe serve`), or use `--batch-seconds 60`. |
| `pyannote unavailable (GatedRepoError ...)` | No token, or the model's conditions weren't accepted; see B.4. The command falls back to the built-in detector meanwhile. |
| Invented lines ("web development", "بحبك ... بحبني") | Raise `--min-peak-db` (e.g. `-35`) in a new folder. New filter patterns can be applied to old folders with `--rewrite-outputs`. |
| `scribe correct`: "out of quota" on every key | The free daily limit is used up. Run the same command tomorrow; finished windows are kept. |
| `scribe correct`: a window "failed" | Usually temporary (server busy). Run the same command again; only unfinished windows are sent. |
| **Merge with AI** says no language model could merge them | The Gemini keys are out of quota (or missing) and Ollama isn't running. Press **Merge by hand** instead, or try again later. |
| **Check against the sessions** says no language model could check it | As for merging: Gemini out of quota or missing, and Ollama not running. Try again later; nothing was saved. |
| **Undo** says a part "changed after this" | Someone changed that part again after the change you want to undo. Undoing would lose theirs too, so change it by hand. |
| The DM says they can't see Plans | That's by design: the DM sees the Plans link only when a player has shared a private plan with them, and never the guild's plans. |
| A character's voice didn't play | The browser held the sound back: it plays at the first click or key (with picture and voice, at the greeting's **Hear** button). Check that **Sound** (the menu at the top right) isn't **Off**. It plays only when the login is linked to that character (`scribe users character NAME kael`) and their folder has `voice.mp3`. |
| The greeting doesn't show on Home | By default only the voice plays: **Sound** (the menu at the top right) shows the picture too with **Picture and voice**. It comes once every 6 hours per browser, and signing in counts as one. The picture shows only when the site opens on Home (not a link to another page). |
| No **Listen** under the answers | It needs an ElevenLabs key of the player's own in `.env` (`ELEVEN_API_KEY_vaelor`, D.9); the everyone key doesn't read answers. Check **Answers read aloud** under **Sound**, and **Hear answers read aloud** for their role on **Privileges**. |
| **Listen** says the voice "isn't made yet", or fails with their own voice | Make the clone on the character's Voices page first. Their own voice needs a paid ElevenLabs plan; on the free plan, choose a ready-made voice under **Sound**. |
| Nothing plays at all | **Sound** (the menu at the top right) may be muted, or the volume at 0%. |
| **How the site is doing** (on People) says no AI calls are left | Every key's day is used up: answers come from Ollama if it runs (D.5), and the keys come back by themselves when Google's day turns. "Resting" means Google asked for a minute's pause; it passes by itself. |
| A session note "couldn't be compared" | Usually the AI was out of calls for the day, or busy. **Compare it again** on the Sessions page (or tomorrow). "It stopped when the site restarted" means `scribe serve` stopped during it. |
| A note added for a session isn't compared | Its session needs a number the site knows (on the Sessions page), and the note needs that number (**What is it?**, or "Session 7" in its name). The first note for a session with no recording has nothing to compare with. Only those with **Settle session notes** start one. |
| A player gets "You've asked your 25 questions for today" | Their share of the day's AI calls (D.11, Good to know). Raise it or set 0 on **People**, or give their role **Ask beyond the daily share** on Privileges. |
| A file in the Library won't go in as a session: "Say which session it is" | Give its number (or the day it was played) in **What is it?**, or put the number in its name ("Session 7.pdf"). |
| A phone doesn't offer **Add to Home screen** | Open the site on the phone by its `https://….ts.net` address (Tailscale Funnel, D.11); a plain `http://` address to your PC isn't allowed to install. In Safari it's under **Share**. |
| **How the site is doing** lists "A broken file" | Open that file and fix it at the line it names (often a comma before `}` or a missing quote), or take it from a backup. Until then its page leaves it out, and saving over it is refused. |
| "Another program has held data\lore\.lock" | `scribe update` (or another `scribe` command) was changing the lore for over two minutes, or hung. Wait for it, or stop it, and try again. |
| A task says "not emailed: Gmail refused the sign-in" | `GMAIL_APP_PASSWORD` in `.env` is wrong or was taken back: make a new one (D.16), press **Send a test email** on Tasks to check it, then **Email them again**. |
| A task says "not emailed: GMAIL_APP_PASSWORD in .env has 14 letters" (or "couldn't reach Gmail ... Connection unexpectedly closed") | That isn't an App Password, which is 16 letters: often it's the Gmail password itself, which Gmail won't take here, or letters were lost copying it. Make one at myaccount.google.com/apppasswords (D.16), put it in `.env`, then **Email them again**. |
| The Tasks page says emails are off | `GMAIL_ADDRESS` or `GMAIL_APP_PASSWORD` is missing from `.env` (D.16). The tasks still work on the site. |
| A link in a task's email doesn't open the site | Set `site_url` under `[server]` in `config\rag.toml` to the Funnel address (D.16). |
| The People page says the last backup didn't work | The reason follows it (often a full disk). Press **Back up now** to try again; the nightly one tries again too. |
| The moving picture doesn't move | Some phones don't start videos in power-saving mode; the still shows instead. Otherwise check the file plays in a browser: an `.mp4` made with the `ffmpeg` line in D.9 always does. |
| The spotlight on Home lights the wrong person | Fix their `banner_x` / `banner_y` in `config\party.toml` (percent from the picture's left and top). |
| Wrong name on a phone speaker | Listen to `speaker_samples\`, then fix it with B.3. Enrolling more Craig sessions (B.1) improves future matches. |
| UI says "No language model could answer" | Gemini is out of calls and Ollama isn't running. Start Ollama (D.5), or wait for the daily reset. The sources are still shown. |
| UI says "The archive is empty" | Add files to `data\documents\` and press **Re-index** (or `scribe rag ingest`). |
| A PDF gives 0 passages | It's scanned; see D.8. |
| A rulebook says "No text in this PDF" | It's a scan. OCR it (`ocrmypdf --skip-text in.pdf out.pdf`), replace the file, re-index. |
| No **Add** / **Edit** buttons on the Rules page | Their role may not change the rules: turn on **Change the rules** for it on **Privileges**, or give them a role that has it. |
| "Find the rules" stopped part way | The daily quota ran out. Press it again tomorrow (or run `scribe rules extract`); it carries on. The same goes for finding NPCs and places. |
| The same place is listed twice (e.g. Arabic and English spellings) | **Same place as…** on one of them, choose the other, **Merge them**. Adding the other spelling to the glossary's `## Other spellings` keeps it from happening again. |
| A member gets "an admin links your login to your character first" | Link them on **People** (**Plays**) or with `scribe users character NAME CHARACTER` (D.13). |
| The same NPC is listed twice (e.g. Arabic and English spellings) | Open one, choose the other under **For the DM and admins**, press **Merge** twice. |
| A player character is listed as an NPC ("Goliath" for Arnok) | Give the character a title with their race (D.13). Then open the entry, choose the character under **One of the party**, and press **Merge** twice. |
| Answers miss something you know is there | `scribe rag search "..."` to see what retrieval finds. Try the other mode (One-step / Multi-step), or name the thing exactly as it's written. |
| Answers take long to start | Google is usually the slow part: its free plan answers in 1 second or in 8, by how busy it is. A multi-step question waits for it up to three times; **One-step** (under **Advanced**) waits once. The site gives planning and the second look `wait_s` seconds each (`[multistep]` in `rag.toml`) and asks again when an answer hasn't started after `patience_s` (`[llm]`). |
| Friends get "This site has no logins yet" | Add logins (D.11, step 1). The site refuses tunnel traffic until there is one. |
| The site keeps sending you back to "Sign in" | The login expired (`session_days` in `rag.toml`), the password was changed, or cookies are blocked for the site. |
| Locked out after wrong passwords | **Forgot your password?** on the sign-in page, wait 15 minutes, or reset it: `scribe users passwd NAME`. |
| The ts.net address doesn't load | `scribe serve` isn't running, the PC is asleep, or Funnel is off (`tailscale funnel status`). |
| Transcribing while `scribe serve` runs is slow | The archive's models use about 2.5 GB of VRAM. Stop the server while transcribing. |

---

## Cheat sheet

```powershell
.\.venv-qwencleo\Scripts\Activate.ps1

# Everything after a session (zip in data\recordings first)
scribe update --dry-run           # then without --dry-run; --session 20 numbers the new recording

# Craig zip (put it in data\recordings first); --session: the campaign's session number
scribe craig "data\recordings\SESSION.zip" --session 19
scribe craig --rewrite-outputs -o data\transcripts\SESSION_ID [--session 19]

# Phone recording
scribe phone --enroll "data\recordings\CRAIG.zip" --speaker-map config\speaker_map.txt   # add voices (optional)
scribe phone "data\recordings\SESSION.m4a" --num-speakers 5
scribe phone --rewrite-outputs -o data\transcripts\phone-SESSION --speaker-map config\phone_names.txt

# Gemini correction (after either of the above; keys in .env)
scribe correct -o data\transcripts\SESSION_ID --audio "data\recordings\SESSION.zip"

# Archive
scribe import "OLD\transcript.txt"   # an old transcript as a session
scribe rag ingest         # after adding documents, books or transcripts
scribe serve              # chat UI on http://127.0.0.1:8000

# Rules (D.12)
scribe rules books                # how each rulebook was read
scribe rules extract --dry-run    # then without --dry-run: rules from new sessions

# NPCs and what the players write (D.13)
scribe npcs find --dry-run        # then without --dry-run: NPCs from new sessions
scribe places find --dry-run      # then without --dry-run: places from new sessions
scribe items find --dry-run       # then without --dry-run: items from new sessions (scribe items list: who has what)
scribe links find --dry-run       # then without --dry-run: who carries, serves, lives where (scribe links list)
# maps: put the pictures in data\Maps, then pin the places on the site's Maps page
scribe npcs names                 # then --apply: NPCs spelled as config\glossary.txt spells them
scribe stories read --dry-run     # then without --dry-run: each character's timeline and people (D.9)
scribe levels read --dry-run      # then without --dry-run: each class and level, read once from the sheets (D.9)
scribe recaps write --dry-run     # then without --dry-run: a Previously on... for each session (D.9)
scribe users character NAME vaelor   # who each login plays
scribe users email NAME seif@gmail.com   # where their tasks are emailed (D.16); none takes it away

# Sharing it (D.11)
scribe users add NAME [--admin|--dm|--editor]   # role NAME editor / passwd NAME / remove NAME / list
scribe users signout NAME         # a lost phone: signs them out everywhere, password unchanged
tailscale funnel --bg 8000        # once; tailscale funnel reset turns it off

# Before a change to the site goes in: every page on a computer's width and a phone's, on a copy of the data
python scripts\check_pages.py    # or: python scripts\check_pages.py maps people  (--flows: just the flows)
```
