"""Command line runner.

    python -m talent_scout.cli run --request "Data Analyst, Bangalore" --out samples/clear_request

Answers to the clarifying questions can come from the terminal or from a JSON
file (``--answers``), which is how the bundled sample runs are reproduced
without typing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .render import brief_to_markdown
from .service import RunView, ScoutService


def _print_interrupt(payload: dict) -> None:
    kind = payload.get("type")
    if kind == "clarification":
        print(f"\nClarifying questions for: {payload.get('request_summary', '')}")
        for index, question in enumerate(payload.get("questions", []), start=1):
            print(f"\n  {index}. {question['question']}")
            print(f"     why it matters: {question['why_it_matters']}")
            if question.get("options"):
                print(f"     options: {', '.join(question['options'])}")
            if question.get("default_if_unanswered"):
                print(f"     default if left blank: {question['default_if_unanswered']}")
    elif kind == "plan_review":
        plan = payload.get("plan", {})
        print("\nProposed search plan")
        print(f"  titles: {', '.join(plan.get('titles', []))}")
        print(f"  location: {plan.get('location')}")
        print(f"  window: last {plan.get('days_back')} days")
        print(f"  target: {plan.get('target_postings')} postings")
        if plan.get("rationale"):
            print(f"  rationale: {plan['rationale']}")


def _answer_clarification(payload: dict, preset: dict[str, str] | list[str] | None) -> dict:
    """Collect answers by question id, or by position when a list is supplied.

    Position matters because the live model writes its own question ids, so a
    recorded answers file keyed by the offline ids would not match.
    """
    questions = payload.get("questions", [])
    answers: dict[str, str] = {}
    for index, question in enumerate(questions):
        if isinstance(preset, dict) and preset.get(question["id"]) is not None:
            answers[question["id"]] = str(preset[question["id"]])
            continue
        if isinstance(preset, list) and index < len(preset) and str(preset[index]).strip():
            answers[question["id"]] = str(preset[index])
            continue
        try:
            raw = input("  answer (blank accepts the default): ").strip()
        except EOFError:
            raw = ""
        answers[question["id"]] = raw or question.get("default_if_unanswered", "")
    return {"answers": answers}


def _answer_plan(payload: dict, preset: dict | None, auto_approve: bool) -> dict:
    if preset:
        return preset
    if auto_approve:
        return {"approved": True}
    choice = input("  approve this plan? [Y/n, or type feedback]: ").strip()
    if choice.lower() in {"", "y", "yes"}:
        return {"approved": True}
    if choice.lower() in {"n", "no"}:
        return {"approved": False, "feedback": input("  what should change? ").strip()}
    return {"approved": False, "feedback": choice}


def _save(out: Path, view: RunView, payload_questions: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    brief = view.brief
    assert brief is not None
    (out / "brief.json").write_text(brief.model_dump_json(indent=2) + "\n")
    (out / "brief.md").write_text(brief_to_markdown(brief) + "\n")
    questions = {
        "questions_asked": [qa.model_dump() for qa in brief.run_notes.questions_asked],
        "answers_given": [qa.model_dump() for qa in brief.run_notes.answers_given],
        "interrupts": payload_questions,
    }
    (out / "questions.json").write_text(json.dumps(questions, indent=2) + "\n")
    print(f"\nWrote {out / 'brief.json'}, {out / 'brief.md'}, {out / 'questions.json'}")


def run(args: argparse.Namespace) -> int:
    overrides: dict = {}
    if args.source:
        overrides["jobs_source"] = args.source
    if args.provider:
        overrides["llm_provider"] = args.provider
    if args.model:
        overrides["llm_model"] = args.model
    settings = Settings.from_env(**overrides)

    preset = {}
    if args.answers:
        preset = json.loads(Path(args.answers).read_text())

    service = ScoutService(settings)
    view = service.start(args.request, user_id=args.user, review_plan=args.review_plan)
    seen: list[dict] = []

    while view.awaiting:
        payload = view.interrupt or {}
        seen.append(payload)
        _print_interrupt(payload)
        if payload.get("type") == "clarification":
            resume = _answer_clarification(payload, preset.get("answers"))
        elif payload.get("type") == "plan_review":
            resume = _answer_plan(payload, preset.get("plan_review"), args.auto_approve)
        else:
            print(f"Unexpected interrupt: {payload}", file=sys.stderr)
            return 1
        view = service.resume(view.thread_id, resume)

    if view.error:
        print(f"Run failed: {view.error}", file=sys.stderr)
        return 1

    brief = view.brief
    if brief is None:
        print("Run finished without a brief", file=sys.stderr)
        return 1

    print()
    print(brief_to_markdown(brief))
    if args.out:
        _save(Path(args.out), view, seen)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="talent-scout", description="Talent Market Scout Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="run the agent on one hiring request")
    run_p.add_argument("--request", required=True, help='e.g. "Data Analyst, Bangalore"')
    run_p.add_argument("--user", default="local", help="user id for remembered preferences")
    run_p.add_argument("--review-plan", action="store_true", help="pause for plan approval before fetching")
    run_p.add_argument("--auto-approve", action="store_true", help="approve the plan automatically")
    run_p.add_argument("--answers", help="JSON file with preset answers for non-interactive runs")
    run_p.add_argument("--out", help="directory to write brief.json / brief.md / questions.json")
    run_p.add_argument("--source", choices=["fixture", "adzuna"], help="override JOBS_SOURCE")
    run_p.add_argument("--provider", choices=["offline", "openai", "anthropic", "google"], help="override LLM_PROVIDER")
    run_p.add_argument("--model", help="override LLM_MODEL")
    run_p.set_defaults(func=run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
