"""Intake eval with simulated clients (spec §15; ADR 19, M4 part 2).

For each task, a model plays a client whose hidden intent is the task's Spec: never its
setup, hidden tests or expected results. It opens vaguely, answers only what it is asked,
and says yes only to a proposal that matches what it wants. The intake runs in process,
as in the API (`sfai_intake.Intake`), until the client confirms or the turns run out.

Scores:
- deterministic: confirmed or not, turns, model calls, time, the type right, and how many
  of the Spec's exact texts (quoted texts, element ids, colours) the produced Spec keeps;
- a judge (spec §15: "LLM-as-judge"): which of the original criteria the produced Spec
  covers, and which produced criteria ask for something the client never wanted.

One LiteLLM tier plays the client, runs the intake and judges (the owner: one model). That
the same model judges its own work is a known bias; the transcripts are kept for spot checks.
It calls the model about a dozen times per task: it refuses to run without
`--allow-model-calls`.
"""

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sfai_developer.prompt import render_spec
from sfai_developer.settings import get_settings as developer_settings
from sfai_intake import ChatModel, Intake, LiteLLMChat, ModelError, SessionState
from sfai_schemas import Spec

from sfai_evals.dataset import EvalTask, load_tasks
from sfai_evals.expander_eval import REPORTS
from sfai_evals.workspace import WORK

CLIENT = """You are playing a client of a software factory, to test its intake assistant. You
use a web application (a whiteboard: boards, notes, shapes, arrows, a list of boards) and you
are not technical. What you want is the request below; the assistant does not know it.

How to behave:
- Your first message is one short, vague sentence about the problem or the wish, the way a
  real person would open: no details, no lists.
- Then answer each question briefly, only with what was asked, in your own words. Give an
  exact text, name, number or colour from the request only when the assistant asks for it
  or proposes something close to it.
- Never recite or paste the request. Never ask for anything that is not in it.
- When the assistant reads a proposal back and asks if it is right: say yes if it matches
  what you want and adds nothing you do not want; otherwise say, in one or two sentences,
  what is wrong or missing.
- Write in the request's language, informally, like a chat message.

Answer as JSON: {"say": "..."}.

<request>
{request}
</request>"""

CLIENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"say": {"type": "string"}},
    "required": ["say"],
    "additionalProperties": False,
}

JUDGE = """You compare two specifications of the same change: the original, which is what the
client wanted, and the produced one, which an assistant wrote after talking with the client.
Answer with JSON only.

- covered: for each criterion of the original, whether the produced specification asks for
  the same observable outcome (in any words, in one or several of its criteria).
- invented: the ids of produced criteria that ask for something the original does not ask
  for and does not imply. Rewording, splitting or merging the original's criteria is not
  inventing.
- contradicts: true if the produced specification asks for something the original rules
  out or contradicts.

<original>
{original}
</original>

<produced>
{produced}
</produced>"""

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "covered": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "covered": {"type": "boolean"}},
                "required": ["id", "covered"],
                "additionalProperties": False,
            },
        },
        "invented": {"type": "array", "items": {"type": "string"}},
        "contradicts": {"type": "boolean"},
    },
    "required": ["covered", "invented", "contradicts"],
    "additionalProperties": False,
}

# Exact texts a Spec carries: quoted texts, element ids (#board-search), colours (#5f3dc4).
EXACT = re.compile(r"«([^»]{2,})»|\"([^\"]{2,})\"|(#[0-9A-Za-z][\w-]{2,})")


class Counted:
    """Counts the calls a model gets, per role."""

    def __init__(self, model: ChatModel) -> None:
        self.model = model
        self.calls = 0

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 4000,
    ) -> dict[str, Any]:
        self.calls += 1
        return self.model.complete_json(messages, name=name, schema=schema, max_tokens=max_tokens)


@dataclass
class IntakeRun:
    task: str
    confirmed: bool
    client_turns: int
    intake_calls: int
    seconds: float
    type_right: bool | None = None
    exact_texts: int = 0
    exact_kept: int = 0
    original_criteria: int = 0
    produced_criteria: int = 0
    covered: int = 0
    invented: int = 0
    contradicts: bool = False
    error: str | None = None
    transcript: list[dict[str, str]] = field(default_factory=list)
    spec: dict[str, Any] | None = None


def exact_texts(spec: Spec) -> set[str]:
    """The texts a client would expect to see word for word."""
    text = "\n".join(
        [
            spec.description,
            *(c.then for c in spec.acceptance_criteria),
            *(c.when or "" for c in spec.acceptance_criteria),
        ]
    )
    return {next(g for g in m.groups() if g).strip() for m in EXACT.finditer(text)}


def kept(texts: set[str], spec: Spec) -> int:
    """How many of `texts` the produced Spec contains, case and accents aside."""
    haystack = _fold(spec.model_dump_json())
    return sum(_fold(t) in haystack for t in texts)


def _fold(text: str) -> str:
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def client_say(model: ChatModel, gold: Spec, conversation: list[tuple[str, str]]) -> str:
    """The simulated client's next message; `conversation` is (role, text) from its side."""
    messages = [{"role": "system", "content": CLIENT.replace("{request}", render_spec(gold))}]
    if not conversation:
        messages.append({"role": "user", "content": "(The assistant is waiting: open.)"})
    for role, text in conversation:
        # From the client's side, the intake assistant is the "user" it answers.
        messages.append({"role": "user" if role == "agent" else "assistant", "content": text})
    answer = model.complete_json(
        messages, name="client_turn", schema=CLIENT_SCHEMA, max_tokens=2000
    )
    say = str(answer.get("say", "")).strip()
    if not say:
        raise ModelError("client_turn: empty")
    return say


def judge(model: ChatModel, gold: Spec, produced: Spec) -> dict[str, Any]:
    prompt = JUDGE.replace("{original}", render_spec(gold)).replace(
        "{produced}", render_spec(produced)
    )
    return model.complete_json(
        [{"role": "user", "content": prompt}], name="judge", schema=JUDGE_SCHEMA, max_tokens=4000
    )


def run_task(task: EvalTask, model: ChatModel, max_turns: int = 10) -> IntakeRun:
    intake_model, client_model = Counted(model), Counted(model)
    intake = Intake(intake_model)
    state = SessionState(repo="r-baggioII/whiteabord", language=task.spec.language)
    conversation: list[tuple[str, str]] = [("agent", Intake.greeting(task.spec.language))]
    start = time.monotonic()
    turns, confirmed, error = 0, None, None
    try:
        while turns < max_turns:
            said = client_say(client_model, task.spec, conversation)
            turns += 1
            conversation.append(("client", said))
            outcome = intake.handle(state, said)
            state = outcome.session
            conversation.append(("agent", outcome.reply))
            if outcome.confirmed is not None:
                confirmed = outcome.confirmed
                break
    except ModelError as exc:
        error = str(exc)
    run = IntakeRun(
        task=task.id,
        confirmed=confirmed is not None,
        client_turns=turns,
        intake_calls=intake_model.calls,
        seconds=round(time.monotonic() - start, 1),
        error=error,
        transcript=[{"role": r, "text": t} for r, t in conversation],
        original_criteria=len(task.spec.acceptance_criteria),
    )
    produced = confirmed or state.spec  # an unconfirmed proposal is still scored
    if produced is None:
        return run
    texts = exact_texts(task.spec)
    run.spec = produced.model_dump(mode="json")
    run.type_right = produced.type == task.spec.type
    run.exact_texts, run.exact_kept = len(texts), kept(texts, produced)
    run.produced_criteria = len(produced.acceptance_criteria)
    try:
        verdict = judge(model, task.spec, produced)
        ids = {c.id for c in task.spec.acceptance_criteria}
        run.covered = sum(1 for c in verdict["covered"] if c["id"] in ids and c["covered"])
        produced_ids = {c.id for c in produced.acceptance_criteria}
        run.invented = len(set(verdict["invented"]) & produced_ids)
        run.contradicts = bool(verdict["contradicts"])
    except (ModelError, KeyError, TypeError) as exc:
        run.error = f"judge: {exc}"
    return run


def summary(runs: list[IntakeRun]) -> dict[str, float]:
    n = len(runs) or 1
    scored = [r for r in runs if r.spec is not None]
    criteria = sum(r.original_criteria for r in scored) or 1
    texts = sum(r.exact_texts for r in scored) or 1
    return {
        "tasks": len(runs),
        "confirmed_rate": sum(r.confirmed for r in runs) / n,
        "mean_client_turns": sum(r.client_turns for r in runs) / n,
        "mean_seconds": sum(r.seconds for r in runs) / n,
        "type_right_rate": sum(bool(r.type_right) for r in scored) / (len(scored) or 1),
        "criteria_coverage": sum(r.covered for r in scored) / criteria,
        "invented_per_task": sum(r.invented for r in scored) / (len(scored) or 1),
        "contradiction_rate": sum(r.contradicts for r in scored) / (len(scored) or 1),
        "exact_texts_kept": sum(r.exact_kept for r in scored) / texts,
    }


def report(dataset: str, runs: list[IntakeRun], tier: str) -> str:
    s = summary(runs)
    lines = [
        f"# Intake on {dataset}, simulated clients (tier `{tier}`)",
        "",
        "A model plays each task's client, with the task's Spec as its hidden intent; the",
        "intake talks with it until it confirms. Coverage and invented criteria come from a",
        "judge on the same tier; the rest is counted.",
        "",
        "| Tasks | Confirmed | Turns | Time | Type right | Criteria covered | Invented per task "
        "| Contradictions | Exact texts kept |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| {s['tasks']:.0f} | {s['confirmed_rate']:.0%} | {s['mean_client_turns']:.1f} | "
        f"{s['mean_seconds']:.0f} s | {s['type_right_rate']:.0%} | {s['criteria_coverage']:.0%} | "
        f"{s['invented_per_task']:.1f} | {s['contradiction_rate']:.0%} | "
        f"{s['exact_texts_kept']:.0%} |",
        "",
        "| Task | Confirmed | Turns | Type | Covered | Invented | Exact texts | Error |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in runs:
        type_ok = "-" if r.type_right is None else ("yes" if r.type_right else "no")
        lines.append(
            f"| {r.task} | {'yes' if r.confirmed else 'no'} | {r.client_turns} | {type_ok} | "
            f"{r.covered}/{r.original_criteria} | {r.invented} | "
            f"{r.exact_kept}/{r.exact_texts} | {r.error or ''} |"
        )
    return "\n".join(lines) + "\n"


def results_path(dataset: str) -> Path:
    return REPORTS / f"intake-{dataset}.json"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--task", action="append", help="only these task ids")
    parser.add_argument(
        "--tier", choices=["classifier", "small", "medium", "frontier"], default="medium"
    )
    parser.add_argument("--max-turns", type=int, default=10)
    parser.add_argument("--allow-model-calls", action="store_true")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report")
    args = parser.parse_args(argv)

    REPORTS.mkdir(exist_ok=True)
    path = results_path(args.dataset)
    done = (
        {r["task"]: IntakeRun(**r) for r in json.loads(path.read_text())} if path.exists() else {}
    )
    if not args.report_only:
        if not args.allow_model_calls:
            sys.exit(
                "this eval calls the model about a dozen times a task; pass --allow-model-calls"
            )
        dev = developer_settings()
        model = LiteLLMChat(
            dev.litellm_url,
            dev.litellm_master_key.get_secret_value(),
            tier=args.tier,
            timeout_s=300,
        )
        transcripts = WORK / "intake-eval"
        transcripts.mkdir(parents=True, exist_ok=True)
        for task in [t for t in load_tasks(args.dataset) if not args.task or t.id in args.task]:
            run = run_task(task, model, args.max_turns)
            done[task.id] = run
            (transcripts / f"{task.id}.json").write_text(
                json.dumps(asdict(run), ensure_ascii=False, indent=2)
            )
            print(
                f"{task.id}: confirmed={run.confirmed} turns={run.client_turns} "
                f"covered={run.covered}/{run.original_criteria} invented={run.invented} "
                f"{run.seconds:.0f}s {run.error or ''}",
                flush=True,
            )
            ordered = [asdict(done[k]) for k in sorted(done)]
            path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2))
    runs = [done[k] for k in sorted(done)]
    (REPORTS / f"intake-{args.dataset}.md").write_text(report(args.dataset, runs, args.tier))
    print(json.dumps(summary(runs)))
