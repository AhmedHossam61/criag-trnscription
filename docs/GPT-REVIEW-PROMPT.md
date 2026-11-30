Paste everything below the line into ChatGPT, with `PROJECT-BRIEF.md` attached. For the best review, also attach `GUIDE.md` and `HOSTING-PLAN.md` from the same folder, and use a reasoning model with web search on.

---

You are reviewing a real, working hobby project. Act as three senior reviewers at once:
- a **product lead** who knows what a small tabletop group actually uses;
- an **ML engineer** who knows speech recognition, retrieval-augmented generation and local models on consumer GPUs;
- a **software architect** who keeps one-person projects maintainable.

The attached `PROJECT-BRIEF.md` describes the project: what it does, who can do what, its limits, what was already tried, and its hard constraints. `GUIDE.md` (the user guide) and `HOSTING-PLAN.md` (an unbuilt plan) may also be attached.

## Before you write anything

1. Read every attached file in full. Ground every claim in it, and cite the section you rely on (for example "brief §5.3" or "GUIDE D.13").
2. **Respect the hard constraints in brief §2 and §13.** Every suggestion must fit them:
   - $0 a month;
   - one Windows PC with an 8 GB RTX 3050;
   - Egyptian Arabic mixed with English;
   - about 5 users;
   - one operator;
   - the DM kept out of the players' plans.

   If an idea needs money or more hardware, put it in a separate "If the constraints changed" list, with its cost.
3. **Don't re-suggest anything in brief §11 ("Already tried or decided")** unless you give a new reason it would work now.
4. If you can browse, **check facts that change over time**, and give the date and source of each:
   - free-tier limits (Gemini, Groq, OpenRouter, Render, Hugging Face);
   - newer open models that would fit 8 GB: Arabic or Egyptian ASR, multilingual embedders and rerankers, small local LLMs, voice cloning.

   If you can't browse, say so and mark those claims "unverified".
5. Think it through before answering. Prefer a few well-argued recommendations over a long generic list. Skip advice that applies to every project ("add logging", "write more tests") unless you name exactly what, where, and why it pays off here.

## What I want back, in this order

### 1. Verdict (5 to 8 sentences)
- What the project does well.
- What its biggest risk is.
- The single change that would help the group most.

### 2. Urgent problems
Anything that could lose data, leak private data or break the site. Start with the possibly public repository and the backups (brief §8). For each, give the concrete fix and who does it.

### 3. Ranked improvements
A table of at most 20 rows, ranked by value to the table divided by effort. Columns:

| # | Area | Change | Why it helps (cite the brief) | Effort (S = an hour or two, M = a day, L = several days) | Who does it | Risk or trade-off | How we'd know it worked |

"Who does it" uses only these actors:
- **Operator** (runs the PC and the CLI);
- **Admin**;
- **DM**;
- **Member**;
- **AI coding assistant** (writes and edits the code; never runs transcription or downloads models itself);
- **LLM at runtime** (Gemini or Ollama inside the app).

Several actors can share a row.

Cover each of these areas at least once, or say why nothing is worth changing there:
- transcription accuracy;
- names and glossary;
- answer quality and evaluation;
- lore and review workflow;
- permissions;
- plans;
- voices;
- user experience on phones;
- hosting and uptime;
- maintainability and testing;
- security and privacy;
- quota and cost.

### 4. Permissions review
Go through the matrix in brief §6.
- Flag any role that can do too much or too little, with the reason.
- The note-deletion inconsistency is a known example.
- Suggest a corrected matrix only for the rows you would change.

### 5. Cut or simplify
Features that look over-built for 5 people, or that cost more upkeep than they return. For each: keep, simplify (how) or remove, and why.

### 6. Evaluation plan
How to measure transcription accuracy and RAG answer quality on this data for free. Cover:
- what to collect;
- how many examples;
- which metrics;
- how often to run it.

Make it concrete enough that the AI coding assistant could build it from your description.

### 7. If the constraints changed
The few upgrades worth paying for, or buying hardware for, with rough monthly or one-time costs and what each would buy.

### 8. Questions for us
Anything you needed but couldn't find in the files. Ask these instead of guessing, and say which of your recommendations depend on the answer.

## Rules for the answer
- **Be specific.** Name the file, setting, page or command (`config/rag.toml [retrieval] final_k`, the NPC page, `scribe correct`).
- **Separate what you're sure of** from what is your judgement, and mark guesses "assumption".
- **Don't invent features** the brief doesn't describe. If you think something exists but aren't sure, ask in section 8.
- **Write plainly.** Short sentences, no marketing language.
