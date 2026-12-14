# Talent Market Scout Agent

Turns a hiring request into an evidence-backed talent market brief: how many postings are open,
what they pay, which skills employers ask for, and how hard the role will be to fill.

Built as an explicit LangGraph graph with two human-in-the-loop pauses, tool calling against a jobs
API, batched analysis, and a Pydantic brief rendered as JSON and Markdown.

![The brief screen](docs/screenshots/ui-4-brief.png)

## What it does

```
hiring request
      |
   intake          parse role, location, currency into typed state
      |
  clear? --no--> clarify  (PAUSE 1: 1-3 questions, resumes with Command(resume=...))
      |             |
     yes <---------+
      |
   plan             title variants, location, date window, target volume
      |
  plan_review?  (PAUSE 2, optional: approve or edit the search plan)
      |
   fetch            the model calls the jobs API through a bound @tool; results deduped
      |
  enough postings? --no--> broaden (max 2 retries) --> fetch
      |                        |
     yes <---------------------+
      |
  analyse           batches above BATCH_SIZE, fanned out in parallel with LangGraph's Send API
      |
  write_brief       numbers computed in Python, prose written by the model, Pydantic Brief out
      |
  brief (JSON + Markdown)
```

Two decisions the graph makes on its own: whether to ask the user anything, and whether it has
enough postings or should widen the search.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # or: pip install -e ".[web]"
cp .env.example .env                     # then add GROQ_API_KEY
```

Run it live:

```bash
python -m talent_scout.cli run --request "Data Analyst, Bangalore" --out /tmp/run
python -m talent_scout.cli run --request "Engineer, Texas" --out /tmp/run2     # pauses to ask
```

Run the web UI:

```bash
uvicorn web.app:app --port 7860
# open http://127.0.0.1:7860
```

To use a real model and real postings, set in `.env`:

```ini
LLM_PROVIDER=openai            # or anthropic / google
LLM_MODEL=gpt-4o-mini
OPENAI_API_KEY=sk-...
JOBS_SOURCE=adzuna
ADZUNA_APP_ID=...
ADZUNA_APP_KEY=...
ADZUNA_COUNTRY=in
```

`pip install langchain-openai` (or the matching provider package) is required for a live model; the
app runs without any of them in offline mode.

## Jobs sources

The jobs layer is multi-source behind one LangChain tool, and the run notes name
which sources served each run.

| Source | Key | What it is good for |
|---|---|---|
| Adzuna | free key | the only source that searches a city directly; the card-free tier allows 25 hits a month, so it is used first when present and every response is cached |
| Remotive | none | role search, reports the location a candidate must be in |
| Jobicy | none | geo-filtered remote roles |
| Himalayas | none | structured salary, filtered client-side by title and country |
| Arbeitnow | none | a full European board, filtered client-side |
| Company boards | none | employers' own Greenhouse, Lever and Ashby boards: full descriptions and real India locations, which the remote-only aggregators lack |

Every source is asked on every search and the results are interleaved round-robin,
so a corpus mixes Adzuna's city-accurate postings with the boards' full
descriptions and no single source dominates. Every response is cached under
`JOBS_CACHE_DIR` keyed by the query, so a re-run or a demo replay costs no calls. `data/fixtures/` and the fixture adapter remain
for the test suite only; the live path never falls back to them.

The bundled clear-request sample was recorded live: real postings from those
sources and real model prose from Groq. Each brief states its sources and
extraction mode in its own run notes. `samples/README.md` records which runs are
live and how to reproduce the rest.

## Free-tier shaping (Groq: 8,000 tokens/minute)

Batches are sized by estimated tokens, not by a fixed posting count, and calls are
paced through a rolling one-minute window. Groq's limits are per model, so batch
extraction is dispatched across a pool (`LLM_BATCH_MODELS`, default
`openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b`): each batch goes to the
model with the most budget left, and a 429 puts that model in cooldown and reroutes
the work immediately instead of sleeping. The final brief synthesis stays on
`LLM_MODEL` so prose quality is predictable. Every batch's model appears in the run
notes. A large corpus becomes more, smaller
batches that wait their turn; **no posting, insight or dimension is dropped to
fit**. Every wait and every rate-limit retry appears in the brief's run notes.

## The graph

| Node | What it does | Routes to |
|---|---|---|
| `intake` | One structured call parses the request and decides whether it is clear | `clarify` or `plan` |
| `clarify` | `interrupt()` with 1-3 questions; on resume merges answers into state | `plan` |
| `plan` | Title variants, location, date window, target volume | `plan_review` or `fetch` |
| `plan_review` | Optional `interrupt()` showing the plan for approval or edit | `plan` or `fetch` |
| `fetch` | Tool-calling loop (max 2 turns) over `fetch_job_postings`, then dedupe | `assess` |
| `assess` | Compares postings against `MIN_POSTINGS` | `broaden` or `fan_out` |
| `broaden` | Widens titles, then window, then geography; capped at 2 retries | `fetch` |
| `fan_out` | Splits postings into batches and dispatches `Send` per batch | `analyse_batch` xN or `analyse_inline` |
| `analyse_batch` | Extracts per-posting signals for one batch (parallel) | `write_brief` |
| `write_brief` | Computes stats, tags confidence, writes the Pydantic brief | `END` |

### State, field by field

`src/talent_scout/models.py::ScoutState`

| Group | Fields | Why |
|---|---|---|
| Input | `request_text`, `user_id`, `review_plan`, `started_at` | what the run was asked to do |
| Intake | `request: HiringRequest`, `questions`, `questions_asked`, `answers_given` | typed request plus the audit trail of what was asked |
| Planning | `plan: SearchPlan`, `plan_approved`, `plan_feedback`, `plan_revisions` | the plan is state, not a local variable, so a pause can return to it |
| Fetch | `postings`, `fetch_attempts`, `fetch_errors`, `broaden_notes`, `duplicates_removed` | enough to explain why the corpus is the size it is |
| Analysis | `batch_results` (reducer: append), `analysis` | `operator.add` is what lets parallel batches merge |
| Output | `brief`, `assumptions` (reducer), `model_retries` (reducer), `preferences` | the deliverable and the honest caveats |
| Conversation | `messages` (`add_messages`) | tool-call transcript for the model |

## Human-in-the-loop

Both pauses are LangGraph `interrupt()` calls inside a node, resumed with `Command(resume=...)` on the
same `thread_id`, with a `MemorySaver` checkpointer.

```python
view = service.start("Engineer, Texas")           # stops at clarify
view.interrupt["questions"]                        # 2 questions, each with options and a default
view = service.resume(view.thread_id, {"answers": {"role_discipline": "Software engineer",
                                                  "location_scope": "Austin"}})
view.brief                                         # runs on to the brief
```

Design decisions worth knowing:

- **One clarification round, then assumptions.** If the answers are still vague ("not sure"), the agent
  picks the documented default, records the assumption in the run notes, and proceeds. It never asks a
  third time; a run that cannot start is worse than a run that states what it assumed.
- **The pause payload is data, not prose.** `{"type": "clarification", "questions": [...]}` with ids,
  options and defaults, so the CLI and the web UI render the same thing without parsing text.
- **`MemorySaver` is in-process.** A paused run survives within a process, not a restart. For real
  deployment, swap in `SqliteSaver` or the Postgres saver; the interface is the same.

## Structured output

The brief is `Brief` in `models.py`, produced field by field. `brief.model_dump_json()` is the JSON
deliverable, and `render.brief_to_markdown()` is a pure function of the same object, so JSON and
Markdown can never disagree.

Numbers are computed in Python from the collected postings (`analysis.py`); the model only extracts
per-posting facts and writes prose (`BriefNarrative`). No number in a brief can be a hallucination,
because no number comes from the model.

### Confidence thresholds (and why these)

`insights.py`

| Tag | Rule | Justification |
|---|---|---|
| High | >= 20 postings **and** >= 70% consistency | at n=20 a 70% share has a 95% interval of roughly +/-20 points, so the direction is safe |
| Medium | >= 8 postings **and** >= 45% consistency | enough to say "several postings suggest", clearly marked as needing a caveat |
| Low | anything else | under 8 postings, one posting moves a share by more than 12 points |

Every insight carries `evidence_count`, `agreement` and a `confidence_reason` string, so a reviewer can
recompute any tag by hand.

### Hiring outlook

One verdict per brief, chosen by a decision table (`insights.decide_outlook`), first match wins:

| Rule | Verdict |
|---|---|
| fewer than 8 postings | Hard to fill (thin market; either rare or hired off job boards) |
| top-3 employers >= 60% of postings | Competitive (few buyers, pay and ad quality decide) |
| >= 25 postings from >= 10 employers | Competitive (many buyers chasing the same profile) |
| >= 12 postings | Favourable (depth without concentration) |
| otherwise | Competitive (thin but real) |

The model writes the one-line reason; it does not choose the verdict. The rule that fired is printed in
the brief, so the call can be checked rather than trusted.

## Edge cases

| Case from the brief | What the agent does |
|---|---|
| More than 200 postings | Splits into `BATCH_SIZE` batches and fans out with `Send` (tested at 240 postings / 10 batches) |
| Niche role, small location | Widens titles, then date window, then geography; after two retries it continues and states the thin evidence in the brief |
| Vague request or vague answer | Asks 1-3 questions; if the answer is still vague it applies the default, records the assumption, and proceeds |
| Missing or inconsistent salary | Annualises hourly/daily/monthly, converts to one currency, excludes job-board estimates, drops 3x outliers, and reports the disclosure share. Under 4 disclosed salaries it refuses to quote a band |
| API rate limits, timeouts, errors | Retries with backoff inside the source; if it still fails, the error lands in the run notes and the run finishes with what it has |

## Batched analysis with the Send API

`nodes.route_batches` returns either a single batch (small corpus) or a list of `Send` objects, one per
batch. Each `analyse_batch` writes into `batch_results`, which is declared as
`Annotated[list[BatchSignals], operator.add]`, so parallel branches merge instead of overwriting.

## Model retries and the fallback model

`llm.ScoutLLM.structured` tries the primary model `LLM_ATTEMPTS_PER_MODEL` times (2), then the fallback
provider, then gives up. Every attempt is recorded as a `ModelRetry` and appears in the brief's run
notes, including retries that then succeeded, because a silent retry would make the brief look more
reliable than the run was. If every attempt fails, `brain.py` degrades to the deterministic rules and
records that in the assumptions.

## Long-term memory (LangGraph Store)

The graph is compiled with a store. `store.JsonFileStore` subclasses LangGraph's `InMemoryStore` and
mirrors writes to JSON, so preferences survive a process restart.

```python
save_preferences(store, user_id, {"currency": "INR", "default_location": "Bangalore",
                                  "last_role": "Data Analyst", "run_count": 1})
```

What changes on the next run: a request with no location ("Data Analyst") is searched in the remembered
location, and the currency it implies, instead of asking. The remembered values are printed in the run
notes under "preferences used", and the panel on the left of the UI shows what is stored. A currency the
new location implies always beats the remembered one, so memory fills gaps rather than overriding the
request.

## Web UI

FastAPI (`web/app.py`) serving a hand-written page (`web/static/`): no framework, no build step.
One screen carries the whole flow: request in, clarifying questions inline, plan approve or edit, then
the brief as a document with a confidence tag on every insight and the run notes underneath.

| Endpoint | Purpose |
|---|---|
| `POST /api/runs` | start a run, returns the pause payload or the brief |
| `POST /api/runs/{thread_id}/resume` | answer questions or approve/edit the plan |
| `GET /api/runs/{thread_id}` | current state of a run |
| `GET /api/runs/{thread_id}/brief.md` | download the Markdown brief |
| `GET /api/meta` | source, model mode, stored preferences |

### Deploying

`Dockerfile` builds the app on port 7860 for a Hugging Face Docker Space; see
`deploy/huggingface/README.md` for the Space metadata and the environment variables. With no variables
set it serves the offline demo, which is fully interactive.

## Tests

```bash
python -m pytest -q      # 48 tests
```

They cover: routing on a clear vs ambiguous request, both pauses and resume-on-the-same-thread, plan
edits and their bounds, the revision cap, 240-posting batching through `Send`, API failure degradation,
a rejected tool call and a source that raises (both recorded, neither fatal), the two-retry broaden
loop, one graph per run, remembered preferences changing a second run, pay normalisation
(hourly/monthly/annual, LPA, currency direction, predicted salaries), skill canonicalisation, and the
model retry/fallback path including the run-notes record of every attempt.

## Layout

```
src/talent_scout/
  models.py      Pydantic models and the graph state
  nodes.py       the graph's nodes
  graph.py       graph assembly (read this first)
  service.py     shared by the CLI and the web app
  brain.py       every model-shaped decision, with an offline fallback
  llm.py         provider construction, structured output, retries, fallback model
  offline.py     deterministic stand-in used by the demo and the tests
  sources.py     every jobs source: Adzuna, the key-free boards, company boards, fixtures
  tools.py       the jobs API as a LangChain @tool
  analysis.py    demand, pay and skill statistics
  insights.py    confidence thresholds and the outlook decision table
  brief.py       brief assembly
  render.py      Markdown rendering
  pay.py         salary parsing and annualisation
  skills.py      skill taxonomy and canonicalisation
  store.py       LangGraph store with JSON persistence
web/             FastAPI app and the static front end
data/fixtures/   synthetic postings (generated by scripts/make_fixtures.py)
samples/         three recorded runs
docs/            write-up, demo script, screenshots
```

## Known limitations

- **The Docker image has not been built.** Docker was not available in the build environment. The
  requirements file was verified by installing it into a clean virtualenv, and the app was run under
  uvicorn on port 7860 exactly as the image does.
- **The free tier's binding limit is daily, not per minute.** Each Groq model allows 200,000 tokens a
  day; the batch pool of three models gives 600,000. A 40-posting run costs 15,000 to 20,000 tokens, so
  roughly 30 to 40 runs a day across the pool, and fewer after a day of testing. Late in a heavy day the
  primary model's daily cap is spent, stages fail over to the other models, and a run takes longer: the
  recorded set ran from 61s to 71s on fresh quota, most of it waiting rather than thinking.
  `FETCH_LIMIT` is the knob that trades corpus size for speed, and the per-minute window is `TPM_LIMIT`.
- **Pay disclosure is thin outside the US.** Most Indian postings in the sampled sources state no
  salary, so a Bangalore brief often reports a disclosure share of a few percent and declines to quote
  a band. That is the data, not a gap in the agent, and the brief says so.
- **Skill extraction on live postings is sparser than on fixtures.** The model sees the first 900
  characters of each description, and a taxonomy scan over the full text is unioned in to recover
  skills named later in the advert.
- **An optional local model path exists and is unused.** `LLM_PROVIDER=openai_compatible` with
  `LLM_BASE_URL` points the agent at any OpenAI-compatible endpoint, so a local model could be dropped
  in. Nothing depends on it, no sample or demo uses it, and it needs `pip install langchain-openai`.
- **Checkpoints are in memory.** A paused run does not survive a process restart.
- **FX rates are a fixed table** in `pay.py`, not live rates. A few percent error on a converted band is
  well inside posting-level noise, but it is an assumption, not a measurement.
- **Dedupe is title + company + location.** Two genuinely different adverts from one employer for one
  title collapse into one. Conservative: it can under-count, never double-count.
- **Skill extraction is dictionary-based in offline mode.** A skill outside `skills.py` is only captured
  when a live model returns it.
- **The outlook is a heuristic.** Demand volume, employer concentration and posting depth are proxies;
  without supply-side data (candidate counts, time-to-fill) it cannot measure scarcity directly.
