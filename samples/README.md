# Sample runs

Three live runs. Real postings from the multi-source jobs layer (Adzuna first, then Remotive, Jobicy,
Himalayas and Arbeitnow) and real model prose from Groq `openai/gpt-oss-120b`. Each folder holds
`brief.json`, `brief.md` and `questions.json`.

| Folder | Request | Real figures from the run |
|---|---|---|
| `clear_request_data_analyst_bangalore` | "Data Analyst, Bangalore" | 15 postings, 14 employers, no clarifying pause, 1 batch, 62.7s. Served by adzuna 14, jobicy 1, arbeitnow 14. Band not quoted: 1 of 15 postings stated pay. Outlook Favourable (`healthy_supply`). Skills: SQL 27%, Data visualisation 20%, Python 20%, ETL 13%, Spark 13%. |
| `ambiguous_request_engineer_texas` | "Engineer, Texas" | Paused with two questions ("Which engineering discipline", "Which city in Texas"), resumed on the same thread to "Software Engineer, Austin, Texas, United States". 15 postings, 125.5s. Served by adzuna 23, company-boards 50, himalayas 2, arbeitnow 38. Band $197,725 to $242,482 from the job board's own estimates (employer-stated pay was too thin). Outlook Competitive (`concentrated_demand`). Skills: Machine learning 27%, CI/CD 13%, Java 13%, JavaScript 13%, Python 13%. |
| `plan_review_edited_plan` | "Data Analyst, Bangalore" with the plan pause on | Plan edited to a 45-day window and three title variants before approval; the run notes show the edited plan. 12 postings, 11 employers, 61.4s. Served by adzuna 11, jobicy 1. One 429 from the provider was retried and appears in the run notes. Skills: SQL 33%, Data visualisation 25%, Python 25%, ETL 17%, Spark 17%. |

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

The bigger reason the skill counts look thin is the corpus size. These recordings use `FETCH_LIMIT=15`
so that each one finishes inside a minute of free-tier tokens; the product default is 40 postings, which
puts two to three times more descriptions in front of the extractor and takes two to four minutes of
pacing. The samples show the machinery working, not the best corpus the agent can build.
