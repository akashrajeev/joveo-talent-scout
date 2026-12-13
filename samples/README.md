# Sample runs

Three live runs. Real postings from the multi-source jobs layer (Adzuna first, then Remotive, Jobicy,
Himalayas and Arbeitnow) and real model prose from Groq `openai/gpt-oss-120b`. Each folder holds
`brief.json`, `brief.md` and `questions.json`.

| Folder | Request | Real figures from the run |
|---|---|---|
| `clear_request_data_analyst_bangalore` | "Data Analyst, Bangalore" | 15 postings, 14 employers, no clarifying pause, 1 batch, 62.7s. Band not quoted: 1 of 15 postings stated pay. Outlook Favourable (`healthy_supply`). Skills led by SQL, Data visualisation, Python, ETL, Power BI. Served by adzuna 14, jobicy 1, arbeitnow 14. |
| `ambiguous_request_engineer_texas` | "Engineer, Texas" | Paused with two questions ("Which engineering discipline", "Which city in Texas"), resumed on the same thread to "Software Engineer, Austin, Texas, United States". 15 postings, 9 employers, 1 batch, 124.9s. Band $151,659 to $226,149 from the job board's own estimates (3 of 15 employers stated pay). Outlook Competitive (`concentrated_demand`). |
| `plan_review_edited_plan` | "Data Analyst, Bangalore" with the plan pause on | Plan edited to a 45-day window and three title variants before approval; the run notes show the edited plan. 12 postings, 11 employers, 64.7s. One 429 from the provider was retried and appears in the run notes. |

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

Two things worth knowing when reading the numbers: pay disclosure is thin in Indian postings (1 of 15
for the Bangalore runs), so no band is quoted rather than inventing one; and skill counts are low
because most of the corpus comes from Adzuna, whose descriptions are short snippets, while the key-free
boards carry much longer text.
