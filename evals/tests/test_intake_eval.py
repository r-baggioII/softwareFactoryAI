"""The intake eval with a scripted model: the loop, the scores and the report. No model calls."""

from typing import Any

from sfai_evals.dataset import load_tasks
from sfai_evals.intake_eval import exact_texts, kept, report, run_task, summary
from sfai_schemas import Spec

TASK = next(t for t in load_tasks("whiteboard-v1") if t.id == "wb-001")


class Scripted:
    def __init__(self, **answers: list[dict[str, Any]]) -> None:
        self.answers = {name: list(items) for name, items in answers.items()}
        self.prompts: dict[str, list[list[dict[str, str]]]] = {}

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 1200,
    ) -> dict[str, Any]:
        self.prompts.setdefault(name, []).append(messages)
        return self.answers[name].pop(0)


def turn(reply: str = "", summary: str | None = None, confirmed: bool = False) -> dict[str, Any]:
    return {"reply": reply, "summary": summary, "confirmed": confirmed, "language": "es"}


FIELDS = {
    "type": "bug",
    "title": "Falta el violeta oscuro",
    "acceptance_criteria": [
        {"given": None, "when": None, "then": "Los 8 colores de la paleta se pueden asignar."},
        {"given": None, "when": None, "then": "Cada tablero tiene un sombrero."},
    ],
    "reproduction_steps": ["Crear muchos tableros", "Mirar los colores"],
    "out_of_scope": [],
    "affected_area": "Lista de tableros",
}


def test_a_simulated_client_reaches_a_confirmed_spec_and_is_scored() -> None:
    model = Scripted(
        client_turn=[
            {"say": "los colores de los tableros andan raros"},
            {"say": "nunca sale el violeta oscuro, #5f3dc4"},
            {"say": "sí"},
        ],
        intake_turn=[
            turn("¿Qué notás raro?"),
            turn("", "Nunca aparece el violeta oscuro #5f3dc4 en los tableros."),
            turn("", confirmed=True),
        ],
        spec_fields=[FIELDS],
        judge=[
            {
                "covered": [{"id": "AC1", "covered": True}, {"id": "AC2", "covered": False}],
                "invented": ["AC2"],
                "contradicts": False,
            }
        ],
    )
    run = run_task(TASK, model)
    assert run.confirmed and run.client_turns == 3 and run.error is None
    assert run.intake_calls == 4  # three turns and one Spec
    assert run.type_right is True
    assert (run.covered, run.original_criteria, run.invented) == (1, 2, 1)
    assert [m["role"] for m in run.transcript] == ["agent", "client"] * 3 + ["agent"]
    # The client gets the task's Spec, never its setup or hidden tests.
    client_prompt = model.prompts["client_turn"][0][0]["content"]
    assert TASK.spec.title in client_prompt
    assert all(edit.old not in client_prompt for edit in TASK.setup)
    assert all(name not in client_prompt for name in TASK.hidden_tests)


def test_turns_run_out_without_a_confirmation() -> None:
    model = Scripted(client_turn=[{"say": "hola"}] * 2, intake_turn=[turn("¿Qué pasa?")] * 2)
    run = run_task(TASK, model, max_turns=2)
    assert not run.confirmed and run.client_turns == 2 and run.spec is None


def test_exact_texts_are_found_case_and_accents_aside() -> None:
    gold = Spec.model_validate(
        {
            "type": "feature",
            "title": "t",
            "description": "Un campo #board-search.",
            "acceptance_criteria": [{"id": "AC1", "then": "se ve «Ningún tablero coincide»"}],
        }
    )
    assert exact_texts(gold) == {"#board-search", "Ningún tablero coincide"}
    produced = Spec.model_validate(
        {
            "type": "feature",
            "title": "t",
            "description": "Campo #board-search.",
            "acceptance_criteria": [{"id": "AC1", "then": "dice ningun tablero coincide"}],
        }
    )
    assert kept(exact_texts(gold), produced) == 2


def test_the_report_adds_up() -> None:
    model = Scripted(client_turn=[{"say": "hola"}], intake_turn=[turn("¿Qué pasa?")])
    runs = [run_task(TASK, model, max_turns=1)]
    s = summary(runs)
    assert s["tasks"] == 1 and s["confirmed_rate"] == 0
    assert "| wb-001 | no | 1 |" in report("whiteboard-v1", runs, "medium")
