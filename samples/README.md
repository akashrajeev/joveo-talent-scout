# Sample runs

Three live runs. Real postings from the multi-source jobs layer (Adzuna when its key is present, plus
Remotive, Jobicy, Himalayas, Arbeitnow and a few company career boards) and Groq `openai/gpt-oss-120b`
for the prose. Each folder holds `brief.json`, `brief.md` and `questions.json`.

| Folder | Request | Figures from the run |
|---|---|---|
| `clear_request_data_analyst_bangalore` | "Data Analyst, Bangalore" | 37 postings from 27 employers, 2 batches, 71s, no clarifying pause. Served adzuna 15, arbeitnow 15, jobicy 1, company-boards 1 (remotive 0, himalayas 0). Batch routing: batch 0 to openai/gpt-oss-20b, batch 1 to qwen/qwen3.8-27b, after Groq rejected the first batch's structured call (400, tool choice required) and the run rerouted. 1 provider retry. Band refused: 2 of 37 postings state pay, and a band needs 4. Competitive (`crowded_market`). Skills: SQL, Power BI, Python, Spark, SAS, extractable from 21 of 37 postings, which is the one insight tagged Medium. |
| `ambiguous_request_engineer_texas` | "Engineer, Texas" | Paused with two questions ("Which engineering discipline are you looking for?", "Which city in Texas should the role be based in?"), resumed on the same thread to "Software Engineer, Austin, Texas, United States". 40 postings from 20 employers, 2 batches, 70s. Served adzuna 17, company-boards 50, arbeitnow 38, himalayas 5, jobicy 3. Band $132,875 to $158,125, built from the 5 of 40 postings that state pay (median $151,500); 9 more carry only a board estimate and are left out of it. Competitive (`crowded_market`). Skills: Java, JavaScript, CI/CD, SQL, Docker, extractable from 13 of 40 postings. 1 provider retry. |
| `plan_review_edited_plan` | "Data Analyst, Bangalore" with the plan pause on | Plan shown for approval and approved after an edit: 3 titles, 45 days, target 40. 28 postings from 19 employers, 2 batches, 61s, no widening needed. Served adzuna 9, arbeitnow 15, jobicy 1, company-boards 1. Batch routing: batch 0 to openai/gpt-oss-20b, batch 1 to openai/gpt-oss-120b. 2 provider retries, both 429s that recovered. Band refused: 1 of 28 postings states pay. Competitive (`crowded_market`). Skills: Data visualisation, Python, SQL, SAS, Spark, extractable from only 2 of 28 postings, so this brief carries six insights instead of seven. |

All three were recorded with the model pool in place, so every run's notes carry its per-batch routing.
`scripts/record_samples.sh` re-records the set.

The per-insight sentences in these briefs are the code's own wording for each statistic, because the
model's rewrites of them did not come back; the summary, title and recommendations are model prose in
all three runs. One decision did fall back: in the Austin run the tool-calling turn itself hit a 429, so
the deterministic policy issued the two searches instead of the model, and the run notes say so.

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

Pay disclosure is thin in Indian postings: 2 of 37 and 1 of 28 in the two Bangalore runs, both short of
the 4 disclosures a band needs, so no band is quoted rather than inventing one. The Austin run found 5
of 40 postings stating pay, and that is what its band is built from.

Skill coverage follows the corpus text and varies run to run. The jobs layer interleaves its sources
round-robin, so each corpus mixes Adzuna's short snippets with the boards' full adverts. In the
clear-request Bangalore run 21 of 37 postings named a skill the taxonomy recognises, with SQL in 57% of
them; the Austin run reached 13 of 40; the plan-review Bangalore run reached 2 of 28. The taxonomy scan
reads the whole description, so the count is honest about the text, not about the market.

These recordings use the product defaults, `FETCH_LIMIT=40` and `MIN_POSTINGS=15`, so the corpus is the
one the agent would build in normal use. Batch extraction is dispatched across a pool of Groq models
(`LLM_BATCH_MODELS`), each with its own token window, and every batch's model is named in the run notes.

Run times on the free tier are set by the token window, not by the agent: this set took 61s to 71s, with
one or two retries each and a wait of 38s to 60s inside every run for the 8,000 tokens/minute window. The
binding limit is 200,000 tokens per day per model rather than tokens per minute, so a set recorded late
in a heavy day takes longer. `FETCH_LIMIT` trades corpus size for speed, and every wait and retry is
printed in the brief's run notes.

The three runs share one preference store, so the run count climbs 1, 2, 3 across the set and each
brief's notes show the currency and location that run saved for the next.
