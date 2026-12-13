# Sample runs

`samples/clear_request_data_analyst_bangalore/` is a live run: real postings from the multi-source jobs
layer (Adzuna first, then the key-free boards) and real model prose from Groq's `openai/gpt-oss-120b`.
It holds `brief.json`, `brief.md` and `questions.json`. The run asked no questions, because the request
was clear.

**Still to record live:** the ambiguous run ("Engineer, Texas", which pauses for two questions) and the
plan-review run. Both were recorded once against the offline stand-in while the keys were being sorted,
and those files were removed rather than shipped next to a live sample. Reproduce them with the commands
below; on Groq's free tier each takes roughly two minutes, most of it waiting for the token window.

```bash
# ambiguous request: pauses with two questions, then resumes on the same thread
python -m talent_scout.cli run --request "Engineer, Texas" \
  --answers samples/answers_ambiguous.json \
  --out samples/ambiguous_request_engineer_texas

# the second pause: plan shown for approval or edit before anything is fetched
python -m talent_scout.cli run --request "Data Analyst, Bangalore" --review-plan \
  --answers samples/answers_plan_review.json \
  --out samples/plan_review_edited_plan
```

`answers_ambiguous.json` answers by position, because the live model writes its own question ids.
`answers_plan_review.json` approves an edited plan (45-day window, three title variants).

Every brief names its own sources, model and assumptions in the run notes, so a reviewer can tell
exactly what produced the numbers in front of them.
