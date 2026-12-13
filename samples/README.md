# Sample runs

Three live runs. Real postings from the multi-source jobs layer (Adzuna first, then Remotive, Jobicy,
Himalayas and Arbeitnow) and real model prose from Groq `openai/gpt-oss-120b`. Each folder holds
`brief.json`, `brief.md` and `questions.json`.

| Folder | Request | Real figures from the run |
|---|---|---|
| `clear_request_data_analyst_bangalore` | "Data Analyst, Bangalore" | 31 postings, 2 batches, 195s, no clarifying pause. Batch extraction routed across models (batch 0 to qwen/qwen3.8-27b, batch 1 to openai/gpt-oss-20b) because gpt-oss-120b had hit its daily token cap from earlier testing; the reroute is in the run notes. Band refused: too few postings stated pay. Competitive (`crowded_market`). Skills: Data visualisation, Python, SQL, ETL, SAS. |
| `ambiguous_request_engineer_texas` | "Engineer, Texas" | Paused with two questions ("Which engineering discipline", "Which city in Texas"), resumed on the same thread to "Software Engineer, Austin, Texas, United States". 40 postings, 2 batches, 302s. Served adzuna 23, company-boards 50, arbeitnow 38, himalayas 2. Band $165,538 to $232,552, labelled as the board's estimates. Competitive (`crowded_market`). Skills: Java 40%, JavaScript 22%, CI/CD 15%, SQL 12%, Git 10%, extractable from 16 of 40 postings. Two provider retries recorded. |
| `plan_review_edited_plan` | "Data Analyst, Bangalore" with the plan pause on | Plan approved after edit; the first fetch came back thin, so the broaden loop widened it to 60 days and 27 postings, which the run notes show. 2 batches, 478s, ten provider retries (rate limits) recorded. Band refused. Competitive. Skills: Data visualisation 15%, Python 15%, SQL 15%, ETL 7%, Spark 7%, extractable from 4 of 27 postings. |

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

On Groq's free tier (8,000 tokens/minute) a run of 12 to 15 postings takes about a minute, and the
ambiguous run takes about two because the extra question-and-answer round uses another call. Most of that
is waiting for the token window, and the wait is printed in each brief's run notes.

Two things worth knowing when reading the numbers.

Pay disclosure is thin in Indian postings: 1 of 15 for the Bangalore runs, so no band is quoted rather
than inventing one. The Austin run had 3 of 15 employers stating pay, so its band is the job board's own
estimate and is labelled as such.

Skill counts are low because of where the text comes from, not because extraction failed. The jobs layer
now interleaves its sources round-robin, so each corpus mixes Adzuna's city-accurate postings with the
key-free boards' full descriptions. That lifted the Austin run from one posting with extractable skills
to three (Python, BigQuery, CI/CD, JavaScript, Kubernetes). For the Bangalore data-analyst query the
key-free boards returned almost nothing eligible for India (Remotive 0, Arbeitnow 0, Jobicy 1), and the
company-board source added one Bengaluru posting (Stripe), so those corpora are still Adzuna-dominated and
carry four postings with extractable skills. Those employers' India roles are mostly engineering, not
analytics. Adzuna returns short
snippets, so there is little to extract; the number is honest about the text, not about the market.

These recordings use the product defaults, `FETCH_LIMIT=40` and `MIN_POSTINGS=15`, so the corpus is the
one the agent would build in normal use. Batch extraction is dispatched across a pool of Groq models
(`LLM_BATCH_MODELS`), each with its own token window, and every batch's model is named in the run notes. Runs take three to eight minutes on Groq's free tier, and most
of that is waiting for the 8,000 tokens/minute window; the waits and any rate-limit retries are printed
in each brief's run notes.

What 40 postings showed: the Austin corpus reached 16 of 40 postings with extractable skills and a
usable skills list. The Bangalore corpora did not improve with size, 5 of 39 and 4 of 27, because the
India-eligible postings there come mostly from Adzuna's short snippets rather than from the boards with
full adverts. That is a corpus fact about Indian data-analyst listings on free sources, not a limit I
can raise the posting count to fix.
