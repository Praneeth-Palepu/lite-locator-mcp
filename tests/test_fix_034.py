"""0.3.4: a repair never silently shortens the case, a pop-up's typed value is the value only, and "cancel the pop-up"
dismisses it. Found in Locator Studio runs: a repair that rewrote the steps still to run stopped early and the run
passed without the case's last eight steps; "type Asha in the pop-up, then accept it" typed "Asha in the pop-up,";
"cancel the pop-up" accepted the confirm."""
import json

import pytest

from elem_rank.runner import TestRunner, _dialog_answer, _left_out


@pytest.mark.parametrize("step, want", [
    ("Click 'Click for JS Prompt' and type Asha in the pop-up, then accept it", ("accept", "Asha")),
    ("Click Launch prompt and type Zed into the prompt and accept", ("accept", "Zed")),
    ("Click Launch prompt and type 'Hello world' in the dialog, then accept", ("accept", "Hello world")),
    ("click Launch prompt and type Zed then accept", ("accept", "Zed")),                 # as before
    ("Click 'Click for JS Confirm' and cancel the pop-up", ("dismiss", None)),
    ("Click Delete and cancel the confirm dialog", ("dismiss", None)),
    ("Click Launch confirm and dismiss it", ("dismiss", None)),                         # as before
    ("Click Submit", None),
])
def test_dialog_answer_is_the_value_and_cancel_wording_dismisses(step, want):
    assert _dialog_answer(step) == want


def test_a_prompt_answered_in_a_full_sentence_gets_the_value_only(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/dialogs.html"},
             {"step": "Click Launch prompt and type Zed in the pop-up, then accept it", "op": "click",
              "target": "Launch prompt"},
             {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"},
             {"step": "Click Launch confirm and cancel the pop-up", "op": "click", "target": "Launch confirm"},
             {"step": "Chose false", "op": "verify_text", "value": "You chose: false"}]
    res = TestRunner(lambda p: "{}", wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     script_check=False).run(page, "c", steps=steps)
    assert res.passed, res.events
    js = res.spec()
    assert '"text": "Zed"' in js and "in the pop-up" not in js.split("dialogAnswer = ")[1][:60]
    assert 'dialogAnswer = {"dismiss": true, "text": null}' in js


def test_left_out_keeps_case_steps_after_the_last_one_the_repair_still_does():
    c = lambda st, op="click", **k: dict(step=st, op=op, _case=True, **k)       # noqa: E731
    old = [c("Click A"), c("A shown", "verify_text", value="A"), c("Open tabs", "open", value="u/tabs"),
           c("Tick box 1", "check", target="box 1")]
    assert [x["step"] for x in _left_out(old, [dict(step="Click A again", op="click"),
                                                dict(step="A shown", op="verify_text", value="A")])] \
        == ["Open tabs", "Tick box 1"]
    # a repair that still does the last step dropped the middle on purpose (it rewrote that part): nothing is added
    assert _left_out(old, [dict(step="Tick box 1", op="check", target="box 1")]) == []
    # a step added by an earlier repair (not from the case) is the model's own and may go
    assert _left_out([dict(step="Extra wait", op="wait", value="1")], [dict(step="x", op="click")]) == []
    # the same action written in other words counts as done
    assert _left_out([c("Open the tabs page", "open", value="u/tabs")],
                     [dict(step="Go to tabs", op="open", value="u/tabs")]) == []


def test_a_repair_that_stops_early_does_not_drop_the_rest_of_the_case(page, site):
    """The click fails; the repair rewrites the steps still to run but writes only the first of them. The case's later
    check must still run (and here it holds), so the run passes having done the whole case."""
    def llm(prompt):
        if prompt.startswith("A test runner"):
            return json.dumps({"diagnosis": "the button is called Launch prompt", "decision": "steps",
                               "steps": [{"step": "Click Launch prompt and type Zed then accept", "op": "click",
                                          "target": "Launch prompt"}]})
        return "0"
    steps = [{"step": "Open", "op": "open", "value": f"{site}/dialogs.html"},
             {"step": "Click Launch question and type Zed then accept", "op": "click", "target": "Launch question box"},
             {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"},
             {"step": "Click Launch confirm and dismiss it", "op": "click", "target": "Launch confirm"},
             {"step": "Chose false", "op": "verify_text", "value": "You chose: false"}]
    for s in steps:
        s["_case"] = True
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     script_check=False).run(page, "c", steps=steps)
    done = [x["step"] for x in res.log if x["ok"]]
    assert "Chose false" in done and "Typed" in done, (done, res.events)
    assert any(e.startswith("replan kept") for e in res.events), res.events
    assert res.passed


def test_the_first_plan_marks_its_steps_as_from_the_case():
    plan = json.dumps({"steps": [{"step": "Open", "op": "open", "value": "https://x.test"},
                                 {"step": "Hello shown", "op": "verify_text", "value": "Hello"}]})
    r = TestRunner(lambda p: plan, validate=False)
    steps = r.plan("1. Open https://x.test\n2. Expected: Hello is shown")
    assert steps and all(s.get("_case") for s in steps)
