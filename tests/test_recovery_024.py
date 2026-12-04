"""The backup when a step fails: the planner is shown the steps performed (with the code recorded and what happened), the
error, what was already tried and the page, reasons about the cause, and either repairs the rest of the run or says the
page really does not do what the case says. A repaired CHECK must keep its expected value."""
import json

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps, recovery):
        self.steps, self.recovery, self.recover_prompts = steps, recovery, []

    def __call__(self, prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner is running"):
            self.recover_prompts.append(prompt)
            return json.dumps(self.recovery)
        return "0"


def run(page, site, name, steps, recovery, **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    llm = LLM(steps, recovery)
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, **kw)
    return r, r.run(page, "Open the page\nClick Gizmo\nVerify the page says Gizmo opened"), llm


GIZMO = {"step": "Click Gizmo", "op": "click", "target": "Gizmo"}
CHECK = {"step": "Verify the page says Gizmo opened", "op": "verify_text", "target": "result", "value": "Gizmo opened"}


def test_the_planner_sees_the_trace_and_the_error_and_repairs_the_run(page, site):
    fix = {"diagnosis": "Gizmo is inside the closed menu: open it first", "decision": "steps", "steps": [
        {"step": "Click Menu", "op": "click", "target": "Menu"}, GIZMO, CHECK]}
    r, res, llm = run(page, site, "gizmomenu.html", [GIZMO, CHECK], fix)
    assert res.passed and res.healed, res.log
    p = llm.recover_prompts[0]
    assert "What the runner did so far" in p and "OK 'Open'" in p and "page.goto" in p      # steps performed + their code
    assert "Error: no matching element" in p and "The step that failed: Click Gizmo" in p
    assert any(e.startswith("diagnosis: Gizmo is inside") for e in res.events)
    assert any("Menu" in x for x in res.lines)


def test_the_planner_can_say_the_page_really_fails(page, site):
    r, res, llm = run(page, site, "gizmomenu.html", [GIZMO, CHECK], {"diagnosis": "no Gizmo on this page",
                                                                        "decision": "fail", "steps": []})
    assert not res.passed and not res.healed
    assert len(llm.recover_prompts) == 1 and res.not_run == ["Verify the page says Gizmo opened"]


def test_a_failed_check_is_never_repaired_into_a_weaker_check(page, site):
    weaker = {"diagnosis": "expect something else", "decision": "steps", "steps": [
        {"step": "Verify the page says idle", "op": "verify_text", "target": "result", "value": "idle"}]}
    steps = [{"step": "Verify the page says Gizmo opened", "op": "verify_text", "target": "result",
              "value": "Gizmo opened"}]
    r, res, llm = run(page, site, "gizmomenu.html", steps, weaker)
    assert not res.passed, res.log          # the page says "idle": the case's expectation is not met


def test_the_same_failure_is_sent_at_most_twice_and_the_second_prompt_lists_the_first(page, site):
    r, res, llm = run(page, site, "gizmomenu.html", [GIZMO, CHECK],
                      {"diagnosis": "try again", "decision": "steps", "steps": [GIZMO, CHECK]}, replan=5, restart=False)
    assert not res.passed
    assert len(llm.recover_prompts) == 2, len(llm.recover_prompts)
    assert "concluded: try again" in llm.recover_prompts[1]     # the second round sees the first round's conclusion
