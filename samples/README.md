# Sample runs

Three live runs. Real postings from the multi-source jobs layer (Adzuna when its key is present, plus
Remotive, Jobicy, Himalayas, Arbeitnow and a few company career boards) and Groq `openai/gpt-oss-120b`
for the prose, except where a run's own notes record a fallback to the deterministic rules. Each folder
holds `brief.json`, `brief.md` and `questions.json`.

| Folder | Request | Figures from the run |
|---|---|---|
| `clear_request_data_analyst_bangalore` | "Data Analyst, Bangalore" | 31 postings from 23 employers, 2 batches, 195s, no clarifying pause. Served adzuna 11, arbeitnow 15, jobicy 1, company-boards 1 (remotive 0, himalayas 0). Batch routing recorded: batch 0 to qwen/qwen3.8-27b, batch 1 to openai/gpt-oss-20b, because gpt-oss-120b had hit its daily token cap from earlier testing. 8 provider retries. Band refused: 2 of 31 postings state pay, and a band needs 4. Competitive (`crowded_market`). Skills: Data visualisation, Python, SQL, ETL, SAS, extractable from 4 of 31 postings. |
| `ambiguous_request_engineer_texas` | "Engineer, Texas" | Paused with two questions ("Which engineering discipline", "Which city in Texas"), resumed on the same thread to "Software Engineer, Austin, Texas, United States". 40 postings from 17 employers, 2 batches, 302s. Served adzuna 23, company-boards 50, arbeitnow 38, himalayas 2. Band $165,538 to $232,552, built from the 5 of 40 postings that state pay (median $183,400); 10 more carry only a board estimate and are left out of it. Competitive (`crowded_market`). Skills: Java, JavaScript, CI/CD, SQL, Git, extractable from 16 of 40 postings. 2 retries. |
| `plan_review_edited_plan` | "Data Analyst, Bangalore" with the plan pause on | Plan approved after edit; the first fetch came back thin, so the broaden loop widened it to 60 days. 40 postings fetched, 27 after dedupe (13 duplicates), 2 batches, 478s, 10 provider retries recorded. Intake, the plan and the summary fell back to the deterministic rules in this run, and its notes say so. Band refused: 1 of 27 postings states pay. Competitive (`crowded_market`). Skills: Data visualisation, Python, SQL, ETL, Spark, extractable from 4 of 27 postings. |

Only the first run's notes carry per-batch routing, because it was re-recorded after the model pool
landed; the second and third predate it and show none. `scripts/record_samples.sh` re-records all three
with the current code, which is the way to get a consistent set.

The per-insight sentences in these briefs are the code's own wording for each statistic, because the
model's rewrites of them did not come back in these runs. The summary, title and rationale are model
prose in the first two runs and the deterministic template in the third, which its notes record.

Reproduce them:

```bash
# clear request
python -m talent_scout.cli run --request "Data Analyst, Bangalore" --out samples/clear_request_data_analyst_bangalore

# ambiguous request: answers by position, because the live model writes its own question ids
python -m talent_scout.cli run --request "Engineer, Texas" \
  --answers samples/answers_ambiguous.json --out samples/ambiguous_request_engineer_texas

# the second pause: plan shown for approval or edit before anything is fetched
python -m talent_scout.cli run --request "Data Analyst, Bangalore" --review-plan \
  --answers samples/answers_plan_review.json --out samples/plan_review_edited_plan
```

Two things worth knowing when reading the numbers.

Pay disclosure is thin in Indian postings: 2 of 31 and 1 of 27 in the two Bangalore runs, both short of
the 4 disclosures a band needs, so no band is quoted rather than inventing one. The Austin run found 5
of 40 postings stating pay, which is what its band is built from.

Skill counts are low because of where the text comes from, not because extraction failed. The jobs layer
interleaves its sources round-robin, so each corpus mixes Adzuna's city-accurate postings with the
boards' full adverts. In the clear-request Bangalore run the served counts are adzuna 11, arbeitnow 15,
jobicy 1 and one company board, and 4 of the 31 postings carry a skill the taxonomy recognises. The
Austin run served adzuna 23, company-boards 50, arbeitnow 38 and himalayas 2, and reached 16 of 40.
Adzuna returns short snippets and the boards return full adverts, so how much there is to extract
follows the mix; the count is honest about the text, not about the market.

These recordings use the product defaults, `FETCH_LIMIT=40` and `MIN_POSTINGS=15`, so the corpus is the
one the agent would build in normal use. Batch extraction is dispatched across a pool of Groq models
(`LLM_BATCH_MODELS`), each with its own token window, and every batch's model is named in the run notes.

Run times of three to eight minutes are the free tier, not the agent: the three runs took 195s, 302s and
478s for 31, 40 and 27 postings. A 40-posting corpus took two batches, and the binding limit is 200,000
tokens per day per model rather than tokens per minute. Late in a heavy day the primary model's
daily cap is spent, stages fail over to the other models, and a run takes longer. `FETCH_LIMIT` trades
corpus size for speed. Every wait for the 8,000 tokens/minute window, and every rate-limit retry, is
printed in the brief's run notes.

What the larger corpus showed: the Austin run reached 16 of 40 postings with extractable skills and a
usable skills list. The Bangalore corpora did not improve with size, 4 of 31 and 4 of 27, because the
India-eligible postings there carry short Adzuna text more often than full adverts. That is a corpus
fact about Indian data-analyst listings on free sources, not a limit the posting count can fix.
