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
3. Optional variables in the Space settings, if you want live data instead of
   the bundled fixtures:
   - `LLM_PROVIDER` = `openai` | `anthropic` | `google`
   - `LLM_MODEL` = e.g. `gpt-4o-mini`
   - the matching key: `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY`
   - `JOBS_SOURCE` = `adzuna`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `ADZUNA_COUNTRY`

With no variables set the Space runs the offline demo: fixture postings and a
deterministic stand-in for the model. Every screen works, including both pauses.
