# Talent Market Scout Agent: design notes

## Architecture

The agent is a LangGraph `StateGraph` with ten nodes and two pauses. The shape follows the brief's
reference flow, with one addition: a plan-review pause between planning and fetching, because a search
plan is the cheapest place for a human to correct a wrong assumption.

The state (`models.ScoutState`) is a typed dict split by phase: the parsed request, the questions asked
and answered, the plan, the fetched postings and their provenance, the batch results, then the brief and
the run notes. Three fields carry reducers rather than plain values: `messages` (`add_messages`),
`batch_results` (`operator.add`, which is what lets parallel analysis branches merge), and the two audit
lists `assumptions` and `model_retries`. Everything that crosses a boundary is a Pydantic model, so the
LLM's output is validated at the edge instead of trusted downstream.

Two separations do most of the work:

- **Numbers are computed, prose is generated.** The model extracts per-posting facts (skills mentioned,
  seniority, stated pay) and writes the summary and recommendations. Demand counts, medians,
  interquartile ranges, disclosure shares and skill shares are computed in Python from the postings. No
  figure in a brief can be a hallucination, because no figure comes from the model.
- **Every model-shaped decision sits behind one interface** (`brain.Brain`) with a deterministic
  implementation (`offline.py`). That is what makes the whole graph, both pauses, the batching and the
  brief runnable and testable with no API key, and it is also the degradation path when a provider fails.

## Human-in-the-loop

Two `interrupt()` calls, both resumed with `Command(resume=...)` on the same `thread_id` under a
`MemorySaver` checkpointer.

1. **Clarify** fires only when intake judges the request ambiguous ("Engineer, Texas": which discipline,
   which city). It asks at most three questions, each with options and a default. On resume the answers
   are merged into the typed request and the run continues.
2. **Plan review** is optional and off by default. It shows the title variants, location, window and
   target volume for approval or edit; rejected plans return to planning with the user's feedback, capped
   at two revisions so a run cannot loop on a person.

One decision I would defend in review: the agent asks once, then assumes. If the answer is still vague
("not sure"), it takes the documented default, records it in the run notes as an assumption, and
proceeds. A second round of questions is worse than a stated assumption, and a run that never starts is
worse than both.

## Failure modes

These are the ones I know about, not a theoretical list.

- **A thin market reads as a finding.** Fewer than eight postings produces a "Hard to fill" verdict. That
  is honest about the evidence but conflates "rare role" with "not advertised on job boards". The brief
  says so in the reason, and the insight carrying it is tagged Low.
- **The outlook is a proxy, not a measurement.** Demand volume, employer concentration and posting depth
  stand in for talent scarcity. Without supply data (candidate counts, time-to-fill) it cannot see the
  thing it is named after.
- **Dedupe can under-count.** Title + company + location is conservative: two different adverts from one
  employer for one title collapse into one posting.
- **Salary normalisation is an estimate.** Hourly at 2,080 hours a year, monthly at 12, fixed FX rates.
  Each assumption is inside the noise of posting-level pay data, but it is an assumption.
- **Offline extraction misses skills** outside the taxonomy, and the confidence tags do not know that, so
  a skill share can be confidently wrong about a skill the dictionary does not contain.
- **A rate-limited call is retried, and the retry shows in the run notes.** One plan-review sample hit a
  429 and recovered; the record is in that brief.
- **Model output can be wrong in ways validation cannot catch.** A model that returns plausible but
  incorrect skill extraction passes the schema. The batch prompt constrains it to the posting text, and
  the numbers stay traceable to postings, but the extraction itself is not independently verified.
- **Paused runs do not survive a restart** (`MemorySaver`). On a free Space the process can be recycled
  and the pause is lost; the user simply starts again.
- **Pay disclosure is thin outside the US.** In the live Bangalore runs one posting in fifteen stated
  pay, so the brief declined to quote a band rather than inventing one. For the Austin run three in
  fifteen stated pay, so the band is the job board's own estimate and is labelled as such.
- **Skill counts are limited by the corpus, and the fix only partly worked.** Sources are interleaved
  round-robin so no single one dominates, plus the employers' own career boards, which lifted the Austin
  run from one posting with extractable skills to sixteen of forty. For the Bangalore data-analyst query the key-free boards returned almost nothing
  eligible for India, so the corpus stayed Adzuna-dominated and only four of fifteen postings yielded
  skills. Adzuna returns short snippets, and at the default 40 postings the Bangalore runs still found
  only 5 of 39 and 4 of 27 with extractable skills, while Austin reached 16 of 40. The difference is the
  corpus, not the pipeline: Indian data-analyst listings on these free sources are mostly short Adzuna
  snippets. Raising the posting count does not fix it.
- **Free-tier pacing dominates wall clock, and the binding limit is daily, not per minute.** Each Groq
  model allows 200,000 tokens a day; the pool of three gives 600,000. A 40-posting run costs 15,000 to
  20,000, so 30 to 40 runs a day across the pool, fewer after a day of testing. Once the primary model's
  daily cap is spent, stages fail over to the other models and a run takes longer: the recorded runs
  range from 195s to 478s, and most of that is waiting, not thinking. `FETCH_LIMIT` is the knob that
  trades corpus size for speed.

## What's next

- **Supply-side data.** The single biggest improvement to brief quality: candidate supply or
  time-to-fill per role and metro, which turns the outlook from a proxy into a measurement.
- **Durable checkpoints.** Swap `MemorySaver` for the Postgres saver and make the pause resumable across
  deploys; the graph does not change.
- **Evidence links per insight.** Each insight already carries its evidence count; the next step is the
  posting ids behind it, so a CSM can click from a claim to the adverts.
- **A proper evaluation set.** Ten role/location pairs with hand-checked skill and pay figures, run on
  every prompt change. Right now the prompt quality is argued, not measured.
- **Cost and latency controls.** Prompt caching on the batch step, and a cheaper extraction model than
  the one that writes the prose.
