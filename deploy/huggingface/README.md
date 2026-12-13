---
title: Talent Market Scout
colorFrom: blue
colorTo: orange
sdk: docker
app_port: 7860
pinned: false
---

# Talent Market Scout (Hugging Face Docker Space)

This folder holds the Space-specific metadata. The application itself is the
repository root: `Dockerfile` builds a FastAPI app that serves a static front end
on port 7860.

To create the Space:

1. Create a new Space at huggingface.co/new, SDK = **Docker**, hardware = CPU basic (free).
2. Push this repository to the Space remote, with this file as the Space's
   `README.md` (the assessment README is for GitHub; the Space needs the YAML
   block above).
3. Variables in the Space settings. The image defaults to Groq for the model
   and to `JOBS_SOURCE=multi` for postings, so the useful ones are:
   - `GROQ_API_KEY` = your key; without it every model stage degrades to the
     deterministic rules and the brief says so
   - `LLM_MODEL` = e.g. `openai/gpt-oss-120b` (the default), `LLM_BATCH_MODELS`
   - `LLM_PROVIDER` = `groq` (default) | `openai` | `anthropic` | `google`
   - `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` / `ADZUNA_COUNTRY`, if you have them;
     the key-free boards serve the run without them

With no variables set the Space still runs: postings come from the key-free
boards (Remotive, Jobicy, Himalayas, Arbeitnow and a few company career boards)
and every model stage falls back to the deterministic rules. Every screen works,
including both pauses.

The app has no sign-in and the preference store is one JSON file shared by every
visitor, holding the last role searched, its location, the currency and a run
count. That is the point of the demo - it shows the agent remembering between
runs - but it means a request is not private, and anyone who finds the Space can
start runs against your key. Keep it to a demo.
