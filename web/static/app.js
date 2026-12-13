/* Talent market scout - one screen, three states: request, pause, brief. */

const STAGES = ["Intake", "Clarify", "Plan", "Fetch", "Analyse", "Brief"];
const state = { view: null, meta: null, busy: false };

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function api(path, body) {
  const options = body
    ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }
    : {};
  const response = await fetch(path, options);
  let data = null;
  try { data = await response.json(); } catch (err) { data = null; }
  if (!response.ok) {
    const detail = data && data.detail ? JSON.stringify(data.detail) : response.statusText;
    throw new Error(detail);
  }
  return data;
}

/* ---------------- chrome ---------------- */

function renderChrome() {
  const meta = state.meta;
  if (!meta) return;
  $("topmeta").innerHTML = [
    ["Jobs source", meta.jobs_source],
    ["Model", meta.llm_mode],
    ["Thread", state.view ? state.view.thread_id : "-"],
  ].map(([term, value]) => `<div><dt>${esc(term)}</dt><dd>${esc(value)}</dd></div>`).join("");

  const prefs = meta.preferences || {};
  $("memory").innerHTML = Object.keys(prefs).length
    ? `<dl class="kv">${Object.entries(prefs).map(([k, v]) =>
        `<dt>${esc(k.replace(/_/g, " "))}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`
      ).join("")}</dl>`
    : `<p class="hint">Nothing stored yet. The first run saves currency, location and a run count in the LangGraph Store.</p>`;

  $("settings-kv").innerHTML = [
    ["Min postings", meta.min_postings],
    ["Batch size", meta.batch_size],
    ["Plan pause", meta.review_plan_default ? "on by default" : "optional"],
  ].map(([term, value]) => `<dt>${esc(term)}</dt><dd>${esc(value)}</dd>`).join("");

  $("review-plan").checked = Boolean(meta.review_plan_default);
}

function renderPipeline(status, interruptType) {
  if (!status && !interruptType) {
    $("pipeline").innerHTML = STAGES.map((name) => `<span>${esc(name)}</span>`).join("");
    return;
  }
  const byStatus = {
    awaiting_clarification: 1,
    awaiting_plan: 2,
    fetching: 3,
    assessing: 3,
    broadening: 3,
    analysing: 4,
    complete: 5,
  };
  const byInterrupt = { clarification: 1, plan_review: 2 };
  const active = interruptType ? byInterrupt[interruptType] : (byStatus[status] ?? 3);
  $("pipeline").innerHTML = STAGES.map((name, index) => {
    const cls = index === active ? "active" : index < active ? "done" : "";
    return `<span class="${cls}">${esc(name)}</span>`;
  }).join("");
}

function setBusy(isBusy, message) {
  state.busy = isBusy;
  $("run-button").disabled = isBusy;
  $("form-status").textContent = isBusy ? message || "Running" : "";
}

/* ---------------- states ---------------- */

function renderClarification(payload) {
  const questions = payload.questions || [];
  const rows = questions.map((question, index) => {
    const chips = (question.options || []).map((option) =>
      `<button type="button" class="chip" data-target="${esc(question.id)}" data-value="${esc(option)}">${esc(option)}</button>`
    ).join("");
    return `
      <div class="question">
        <div class="q-index">${String(index + 1).padStart(2, "0")}</div>
        <div class="q-body">
          <p class="q-text">${esc(question.question)}</p>
          <p class="q-why">${esc(question.why_it_matters)}</p>
          ${chips ? `<div class="chips">${chips}</div>` : ""}
          <input type="text" id="answer-${esc(question.id)}" value="${esc(question.default_if_unanswered)}"
                 aria-label="${esc(question.question)}">
        </div>
      </div>`;
  }).join("");

  $("flow").innerHTML = `
    <section class="block">
      <header class="block-head">
        <h2>Clarifying questions</h2>
        <p class="block-sub">${esc(payload.request_summary)} · the graph is paused on this thread and resumes with your answers</p>
      </header>
      <div class="block-body">
        <form id="clarify-form">
          ${rows}
          <div class="actions">
            <button class="primary" type="submit">Continue</button>
            <span class="hint">Leave a field as it is to accept the default shown.</span>
          </div>
        </form>
      </div>
    </section>`;

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const target = chip.dataset.target;
      const input = $(`answer-${target}`);
      if (input) input.value = chip.dataset.value;
      document.querySelectorAll(".chip").forEach((sibling) => {
        if (sibling.dataset.target === target) sibling.classList.remove("selected");
      });
      chip.classList.add("selected");
    });
  });

  $("clarify-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const answers = {};
    questions.forEach((question) => {
      const input = $(`answer-${question.id}`);
      answers[question.id] = input ? input.value.trim() : "";
    });
    setBusy(true, "Resuming the run");
    try {
      const view = await api(`/api/runs/${state.view.thread_id}/resume`, { answers });
      render(view);
    } catch (error) {
      setBusy(false, `Failed: ${error.message}`);
    }
  });
}

function renderPlan(payload) {
  const plan = payload.plan || {};
  $("flow").innerHTML = `
    <section class="block">
      <header class="block-head">
        <h2>Search plan</h2>
        <p class="block-sub">Edit anything, then approve. Nothing is fetched until you approve.</p>
      </header>
      <div class="block-body">
        <form id="plan-form">
          <div class="plan-grid">
            <div class="field wide">
              <label class="label" for="plan-titles">Title variants</label>
              <input type="text" id="plan-titles" value="${esc((plan.titles || []).join(", "))}">
              <p class="hint">Comma separated. The tool is called once per title.</p>
            </div>
            <div class="field">
              <label class="label" for="plan-location">Location</label>
              <input type="text" id="plan-location" value="${esc(plan.location || "")}">
            </div>
            <div class="field">
              <label class="label" for="plan-days">Days back</label>
              <input type="number" id="plan-days" min="1" max="365" value="${esc(plan.days_back || 30)}">
            </div>
            <div class="field">
              <label class="label" for="plan-target">Target postings</label>
              <input type="number" id="plan-target" min="5" max="300" value="${esc(plan.target_postings || 50)}">
            </div>
            <div class="field">
              <label class="label" for="plan-country">Country code</label>
              <input type="text" id="plan-country" value="${esc(plan.country_code || "in")}">
            </div>
            <div class="wide">
              <p class="label">Why the agent proposed this plan</p>
              <p class="rationale">${esc(plan.rationale || "")}</p>
            </div>
          </div>
          <div class="field">
            <label class="label" for="plan-feedback">Ask for changes instead</label>
            <textarea id="plan-feedback" rows="2" spellcheck="false"></textarea>
            <p class="hint">Feedback sends the plan back for revision rather than approving it.</p>
          </div>
          <div class="actions">
            <button class="primary" type="submit">Approve plan</button>
            <button class="secondary" type="button" id="revise-button">Send feedback</button>
          </div>
        </form>
      </div>
    </section>`;

  const editedPlan = () => ({
    titles: $("plan-titles").value.split(",").map((t) => t.trim()).filter(Boolean),
    location: $("plan-location").value.trim(),
    days_back: Number($("plan-days").value),
    target_postings: Number($("plan-target").value),
    country_code: $("plan-country").value.trim(),
  });

  const send = async (body) => {
    setBusy(true, "Fetching postings and analysing");
    try {
      const view = await api(`/api/runs/${state.view.thread_id}/resume`, body);
      render(view);
    } catch (error) {
      setBusy(false, `Failed: ${error.message}`);
    }
  };

  $("plan-form").addEventListener("submit", (event) => {
    event.preventDefault();
    send({ approved: true, plan: editedPlan() });
  });
  $("revise-button").addEventListener("click", () => {
    const feedback = $("plan-feedback").value.trim();
    if (!feedback) { $("plan-feedback").focus(); return; }
    send({ approved: false, feedback });
  });
}

function renderBrief(brief, threadId) {
  const band = brief.recommendations.salary_band;
  const bandText = band.display || "not recommended";
  const notes = brief.run_notes;

  const insightRows = brief.insights.map((insight, index) => `
    <tr>
      <td class="idx">${String(index + 1).padStart(2, "0")}</td>
      <td>${esc(insight.text)}</td>
      <td><span class="tag ${insight.confidence.toLowerCase()}">${esc(insight.confidence)}</span></td>
      <td class="num">${esc(insight.evidence_count)}</td>
      <td class="num">${Math.round(insight.agreement * 100)}%</td>
    </tr>`).join("");

  const reasons = brief.insights.map((insight, index) =>
    `<li><span>${String(index + 1).padStart(2, "0")}</span><span>${esc(insight.confidence_reason)}</span></li>`
  ).join("");

  const list = (items) => (items && items.length
    ? `<ul>${items.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : "none");

  const qa = (items) => (items && items.length
    ? `<ul>${items.map((item) => `<li>${esc(item.question)} → ${esc(item.answer || "(blank)")}</li>`).join("")}</ul>`
    : "none");

  const retries = (items) => (items && items.length
    ? `<ul>${items.map((item) => `<li><span class="mono">${esc(item.stage)}</span> ${esc(item.provider)}:${esc(item.model)} attempt ${esc(item.attempt)} - ${esc(item.error)}</li>`).join("")}</ul>`
    : "none");

  $("flow").innerHTML = `
    <article class="brief">
      <header class="brief-head">
        <p class="brief-kicker">Talent market brief</p>
        <h2 class="brief-title">${esc(brief.role_title)}, ${esc(brief.location)}</h2>
        <dl class="brief-meta">
          <div><dt>Postings analysed</dt><dd>${esc(brief.postings_analysed)}</dd></div>
          <div><dt>Currency</dt><dd>${esc(brief.currency)}</dd></div>
          <div><dt>Generated</dt><dd>${esc(new Date(brief.generated_at).toLocaleString())}</dd></div>
          <div><dt>Extraction</dt><dd>${esc(notes.llm_provider)}</dd></div>
          <div><dt>Batches</dt><dd>${esc(notes.batches)}</dd></div>
        </dl>
      </header>

      <section class="brief-section">
        <p class="section-label">Summary</p>
        <p class="summary-text">${esc(brief.summary)}</p>
      </section>

      <section class="brief-section">
        <p class="section-label">Insights</p>
        <table>
          <thead><tr><th></th><th>Finding</th><th>Confidence</th><th class="num">Postings</th><th class="num">Consistency</th></tr></thead>
          <tbody>${insightRows}</tbody>
        </table>
        <ul class="reasons">${reasons}</ul>
      </section>

      <section class="brief-section">
        <p class="section-label">Recommendations</p>
        <dl class="rec-grid">
          <div class="rec"><dt>Title to advertise</dt><dd>${esc(brief.recommendations.job_title)}</dd></div>
          <div class="rec"><dt>Salary band</dt><dd class="figure">${esc(bandText)}</dd>
            ${band.note ? `<p class="aside">${esc(band.note)}</p>` : ""}</div>
          <div class="rec"><dt>Lead the job description with</dt>
            <dd><div class="skill-list">${(brief.recommendations.skills_to_lead || []).map((s) => `<span class="skill">${esc(s)}</span>`).join("")}</div></dd></div>
        </dl>
        ${brief.recommendations.rationale ? `<p class="aside" style="margin-top:10px">${esc(brief.recommendations.rationale)}</p>` : ""}
      </section>

      <section class="brief-section">
        <p class="section-label">Hiring outlook</p>
        <div class="outlook">
          <span class="outlook-verdict">${esc(brief.hiring_outlook.outlook)}</span>
          <span class="outlook-rule">${esc(brief.hiring_outlook.rule)}</span>
        </div>
        <p class="outlook-reason">${esc(brief.hiring_outlook.reason)}</p>
      </section>

      <section class="brief-section">
        <p class="section-label">Run notes</p>
        <dl class="notes">
          <dt>Source</dt><dd>${esc(notes.source_mode)} · extraction ${esc(notes.llm_provider)} (${esc(notes.llm_model)})</dd>
          <dt>Postings</dt><dd>${esc(notes.postings_fetched)} fetched · ${esc(notes.postings_after_dedupe)} after dedupe · ${esc(notes.duplicates_removed)} duplicates removed · ${esc(notes.fetch_attempts)} fetch attempts</dd>
          <dt>Questions asked</dt><dd>${qa(notes.questions_asked)}</dd>
          <dt>Search widened</dt><dd>${list(notes.broaden_notes)}</dd>
          <dt>Assumptions</dt><dd>${list(notes.assumptions)}</dd>
          <dt>API problems</dt><dd>${list(notes.api_errors)}</dd>
          <dt>Model retries</dt><dd>${retries(notes.model_retries)}</dd>
          <dt>Preferences used</dt><dd class="mono">${esc(JSON.stringify(notes.preferences_used))}</dd>
          <dt>Preferences saved</dt><dd class="mono">${esc(JSON.stringify(notes.preferences_saved))}</dd>
          <dt>Search plan</dt><dd class="mono">${notes.plan ? esc(notes.plan.titles.join(" · ") + " · " + notes.plan.location + " · " + notes.plan.days_back + " days") : "none"}</dd>
          <dt>Wall clock</dt><dd class="mono">${notes.duration_seconds != null ? notes.duration_seconds + "s" : "n/a"}</dd>
        </dl>
      </section>

      <footer class="brief-foot">
        <a class="secondary" href="/api/runs/${esc(threadId)}/brief.md" download="brief.md">Download brief.md</a>
        <button class="linkish" type="button" id="new-run">Start another run</button>
      </footer>
    </article>`;

  $("new-run").addEventListener("click", () => {
    state.view = null;
    $("flow").innerHTML = `<div class="empty"><p class="empty-title">Ready for the next request</p>
      <p class="empty-body">Enter another hiring request on the left. Preferences saved by this run are shown in the panel.</p></div>`;
    renderPipeline(null);
    renderChrome();
    $("request-input").focus();
  });
}

function renderError(message) {
  $("flow").innerHTML = `
    <div class="error">
      <h2>The run stopped</h2>
      <p>${esc(message)}</p>
    </div>`;
}

function render(view) {
  state.view = view;
  setBusy(false);
  renderChrome();
  const interruptType = view.interrupt ? view.interrupt.type : null;
  renderPipeline(view.status, interruptType);
  if (view.error) { renderError(view.error); return; }
  if (view.interrupt && view.interrupt.type === "clarification") { renderClarification(view.interrupt); return; }
  if (view.interrupt && view.interrupt.type === "plan_review") { renderPlan(view.interrupt); return; }
  if (view.brief) { renderBrief(view.brief, view.thread_id); return; }
  renderError("Unexpected response from the agent");
}

/* ---------------- boot ---------------- */

$("run-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const request = $("request-input").value.trim();
  if (request.length < 3) { $("request-input").focus(); return; }
  setBusy(true, "Running the graph");
  try {
    const view = await api("/api/runs", { request, review_plan: $("review-plan").checked });
    render(view);
  } catch (error) {
    setBusy(false, `Failed: ${error.message}`);
  }
});

(async function init() {
  try {
    state.meta = await api("/api/meta");
    renderChrome();
    renderPipeline(null);
  } catch (error) {
    renderError(`Could not reach the backend: ${error.message}`);
  }
})();
