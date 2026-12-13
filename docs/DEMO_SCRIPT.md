# Demo walkthrough script (2 to 3 minutes)

Record the screen with your voice. Do not read this word for word: it is a shot list with the point of
each shot. Keep the repo open in one window and the app in another.

Before recording: `uvicorn web.app:app --port 7860`, open `http://127.0.0.1:7860`, and have
`src/talent_scout/graph.py` open in the editor.

---

**Shot 1 - 0:00 to 0:20. What it is.**
Browser on the empty app.

> "This is a talent market scout. It takes a hiring request and produces a market brief a customer
> success manager could hand to a client. It is a LangGraph graph with two human-in-the-loop pauses. I
> will run it, then show the graph."

**Shot 2 - 0:20 to 0:55. The clear request, and the first pause that does not happen.**
Type `Data Analyst, Bangalore`, leave "pause for plan approval" off, click Run.

> "This request is clear, so the graph skips the clarifying pause and goes straight to planning and
> fetching. That routing decision is a conditional edge, not an if-statement inside a node."

Point at the pipeline strip moving to Brief, then at the insights table.

> "Every insight carries a confidence tag, the number of postings behind it, and a one-line reason for
> the tag. The thresholds are 20 postings and 70 percent consistency for High, 8 and 45 for Medium. This
> run found thirty-one real postings, and it declines to quote a salary band because too few of them
> stated pay, which is the honest answer rather than an invented one."

**Shot 3 - 0:55 to 1:35. The ambiguous request and the pause.**
Back to the request field, type `Engineer, Texas`, tick "pause for plan approval", click Run.

> "Now an ambiguous one. Engineer could be software, mechanical or civil; Texas could be a state or a
> city. The graph stopped at the clarify node with an interrupt."

Answer: pick "Software engineer", pick "Austin", click Continue. The plan screen appears.

> "This is the second pause. Nothing has been fetched yet. I can edit the titles, the window, the target
> volume, or send it back with feedback. The Austin run ended at forty postings with a band of 166 to
> 233 thousand dollars built from the job board's estimates, because too few employers stated pay."

Change the days back to 45, click Approve plan. Wait for the brief.

> "Approving resumes the same thread with Command resume. The plan I edited is what the run used, and the
> run notes show it."

**Shot 4 - 1:35 to 2:10. The code.**
Editor on `graph.py`.

> "This file is the whole agent. Intake routes to clarify or plan. Clarify routes back to plan. Fetch goes
> to assess, which either broadens, at most twice, or fans out. Above the batch size the postings are
> split and dispatched with Send, one node per batch, and the batch results merge through a reducer."

Switch to `models.py`, scroll to `ScoutState`. If asked about speed: batch extraction is dispatched
across three Groq models because the free tier's limits are per model, and each batch's model is named
in the run notes.

> "The state is typed and grouped by phase. Three fields have reducers: messages, batch results, and the
> audit lists."

**Shot 5 - 2:10 to 2:40. Honesty.**
Back to the browser, scroll the brief to Run notes.

> "The run notes carry what was asked, what was answered, how many postings were fetched and deduped,
> which sources served the run, whether the search was widened, every assumption, API errors, and any
> model retry, including retries that succeeded. One of my recorded runs hit a rate limit, retried and
> recovered, and that record is in the brief. If a number is questioned, the answer is here."

> "Two limitations worth naming. Pay disclosure is thin outside the US, so some briefs refuse to quote a
> band. And the hiring outlook is a heuristic over demand volume and employer concentration, not a
> measurement of talent supply."

**Shot 6 - 2:40 to 2:55. Close.**
> "Minimum bar is all there: typed state, both pauses with a checkpointer, both routing decisions, tool
> calling, Pydantic output. On top: the plan pause, Send-based batching, a fallback model with retries in
> the notes, and a LangGraph store that remembers currency and location between runs. Thanks."

---

If you have to cut, cut Shot 4 to fifteen seconds: show `graph.py` only, and say "this file is the
agent".
