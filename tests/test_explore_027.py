"""Self-healing by reasoning: the model states a hypothesis, acts, predicts; a falsified one is not repeated; a check step is
done only when its own check passes."""
import json

from elem_rank.runner import TestRunner


def _plan(site):
    return [{"step": "Open", "op": "open", "value": f"{site}/exploreme.html"},
            {"step": "Frobnicate the widget", "op": "click", "target": "frobnicate widget"}]


def test_a_stuck_step_is_healed_by_reasoning_and_the_script_holds_the_action(page, site):
    seen = []

    def llm(prompt):
        if prompt.startswith("Test step"):
            return "0"
        seen.append(prompt)
        if "You are healing one stuck step" in prompt:
            if "happened:" not in prompt:
                return json.dumps({"hypothesis": "the control exists but the words do not name it", "action":
                                   {"do": "read", "target": "button"}, "why": "reading the page shows its controls",
                                   "prediction": "a button is shown"})
            if "Go" in prompt.split("What you did in this healing so far")[-1] and "click text=Go" in prompt:
                return json.dumps({"done": True, "evidence": "the page now shows Sent"})
            return json.dumps({"hypothesis": "the only control is the Go button", "action": {"do": "click", "target": "text=Go"},  # noqa: E501
                               "why": "it is the only thing to press", "prediction": "Sent appears"})
        return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False, replan=0, explore=3)
    res = r.run(page, "case", steps=_plan(site))
    assert any("hypothesis" in e for e in res.events), res.events
    assert any("happened:" in p for p in seen)           # the second round was shown what the first one did
    assert 'page.locator("text=Go").click()' in res.spec()


def _check_case(site, proof):
    def llm(prompt):
        if prompt.startswith("Test step"):
            return "0"
        if "You are healing one stuck step" in prompt:
            return json.dumps({"done": True, "evidence": "the page is the panel", "proof": proof})
        return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
    return TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False, replan=0, explore=2)


def test_a_check_whose_words_are_not_on_the_page_is_met_by_a_proof_that_is(page, site):
    res = _check_case(site, "Panel").run(page, "case", steps=[{"step": "Open", "op": "open", "value": f"{site}/exploreme.html"},  # noqa: E501
                                                           {"step": "The panel screen is shown", "op": "verify_text",
                                                            "value": "panel screen words"}])
    assert res.passed and 'getByText("Panel"' in res.spec()


def test_a_proof_that_is_not_about_the_step_is_refused(page, site):
    res = _check_case(site, "Go").run(page, "case", steps=[{"step": "Open", "op": "open", "value": f"{site}/exploreme.html"},
                                                         {"step": "The panel screen is shown", "op": "verify_text",
                                                          "value": "panel screen words"}])
    assert not res.passed
