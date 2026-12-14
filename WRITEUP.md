# Talent Market Scout Agent: design notes

## Architecture

A LangGraph `StateGraph` with ten nodes and two pauses. State (`models.ScoutState`) is a typed dict
grouped by phase: parsed request, questions and answers, plan, postings with their provenance, batch
results, then brief and run notes. Three fields carry reducers rather than values: `messages`
(`add_messages`), `batch_results` (`operator.add`, which is what lets parallel analysis branches merge),
and the audit lists `assumptions` and `model_retries`. Everything crossing a boundary is a Pydantic
model, so model output is validated at the edge instead of trusted downstream.

Two separations do the work. **Numbers are computed, prose is generated:** the model extracts per-posting
facts and writes the summary, while demand counts, medians, interquartile ranges, disclosure shares and
skill shares are computed in Python, so no figure can be a hallucination. **Every model-shaped decision
sits behind one interface** (`brain.Brain`) with a deterministic implementation, which makes the graph
testable without a key and is also the degradation path when a provider fails.

Above the batch size, postings are split and dispatched with `Send`, one node per batch, merging through
the reducer. Batches are sized by estimated tokens, not a posting count, and each batch goes to whichever
pooled model has the most budget left.

## Human-in-the-loop

Two `interrupt()` calls, resumed with `Command(resume=...)` on the same `thread_id` under a `MemorySaver`.

1. **Clarify** fires only when intake judges the request ambiguous ("Engineer, Texas": which discipline,
   which city). At most three questions, each with options and a default; answers merge into typed state.
2. **Plan review** is optional: title variants, location, window and target volume for approval or edit.
   Rejected plans return to planning with the user's feedback, capped at two revisions.

The decision I would defend: the agent asks once, then assumes. A vague answer ("not sure") takes the
documented default, records it in the run notes, and proceeds. A second round is worse than a stated
assumption, and a run that never starts is worse than both.

## Failure modes

- **A thin market reads as a finding.** Under eight postings the verdict is "Hard to fill", which
  conflates a rare role with one hired off job boards. The reason says so and the insight is tagged Low.
- **The outlook is a proxy.** Demand volume, employer concentration and posting depth stand in for talent
  scarcity; without supply data it cannot see what it is named after.
- **Pay disclosure is thin outside the US.** Two of 37 Bangalore postings stated pay in one run and one
  of 28 in the other, so those briefs refuse a band rather than inventing one. Five of 40 Austin postings
  stated pay, and that band is built from them; the nine board estimates in the same corpus are left out.
- **Skill counts follow the corpus text.** Sources are interleaved round-robin, so a corpus mixes
  Adzuna's short snippets with the boards' full adverts. Across the recorded set the share of postings
  naming a recognisable skill ran from 21 of 37 (SQL in 57% of them) to 13 of 40 in Austin to 2 of 28 in
  the third Bangalore run. The taxonomy scan reads the whole description, so the model's 900-character
  window is not what limits the count; the adverts' own text is.
- **Free-tier pacing dominates wall clock, and the binding limit is daily.** Each Groq model allows
  200,000 tokens a day, 600,000 across the pool; a 40-posting run costs 15,000 to 20,000. On fresh quota
  the recorded set ran from 61s to 71s, with a wait of 38s to 60s inside every run for the 8,000
  tokens/minute window; late in a heavy day the daily cap turns the same run into several minutes.
  `FETCH_LIMIT` trades corpus size for speed.
- **Dedupe can under-count.** Title plus company plus location is conservative: two different adverts
  from one employer for one title collapse into one.
- **Salary normalisation is an estimate.** Hourly at 2,080 hours, monthly at 12, fixed FX rates.
- **Model output can be wrong in ways validation cannot catch.** A plausible but incorrect extraction
  passes the schema; the numbers stay traceable to postings, but the extraction is not independently
  verified.
- **Paused runs do not survive a restart** (`MemorySaver`), so a recycled process loses the pause.

## What's next

- **Supply-side data**: candidate counts or time-to-fill per role and metro, which turns the outlook from
  a proxy into a measurement.
- **Durable checkpoints**: swap `MemorySaver` for the Postgres saver so a pause survives a deploy.
- **Evidence links per insight**: the posting ids behind each claim, so a CSM can click from a number to
  the adverts.
- **An evaluation set**: ten role/location pairs with hand-checked skill and pay figures, run on every
  prompt change. Prompt quality is argued today, not measured.
- **Cost and latency control**: prompt caching on the batch step and a cheaper extraction model than the
  one writing the prose.
