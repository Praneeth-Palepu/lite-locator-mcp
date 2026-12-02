"""0.3.0 repair framework: honest failures (a count it cannot make), a repair must have an effect, the model can retarget
a step to a numbered element, and every round sees what the earlier rounds concluded."""
import json
import re

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps, answers):
        self.steps, self.answers, self.prompts = steps, list(answers), []

    def __call__(self, prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner is running"):
            self.prompts.append(prompt)
            a = self.answers.pop(0) if self.answers else {"decision": "fail", "diagnosis": "no more ideas", "steps": []}
            return json.dumps(a(prompt) if callable(a) else a)
        return "0"


def run(page, site, name, steps, answers=(), case="case", **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    llm = LLM(steps, answers)
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, **kw)
    return r.run(page, case), llm


def test_count_of_an_unnamed_group_fails_instead_of_counting_something_else(page, site):
    res, _ = run(page, site, "countrows.html", [
        {"step": "Verify there are 2 non-Tokyo rows", "op": "verify_count", "target": "non-Tokyo rows", "value": "2"}],
        case="Verify there are 2")
    bad = [x for x in res.log if not x["ok"]]
    assert bad and "cannot count" in bad[0]["info"], res.log
    assert "7" not in bad[0]["info"].split("found")[-1][:3]      # it did not count the list's items


def test_count_by_role_still_works(page, site):
    res, _ = run(page, site, "countrows.html", [
        {"step": "Verify 4 rows", "op": "verify_count", "target": "rows", "value": "4"}], case="Verify 4 rows")
    assert res.passed, res.log


def test_a_repair_that_does_nothing_is_not_accepted_and_the_next_round_sees_why(page, site):
    shows = {"step": "Click Show text", "op": "click", "target": "Show text"}
    noop = {"diagnosis": "try Noop", "decision": "steps", "steps": [
        {"step": "Click Noop", "op": "click", "target": "Noop"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    real = {"diagnosis": "Reveal is the button", "decision": "steps", "steps": [
        {"step": "Click Reveal", "op": "click", "target": "Reveal"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    res, llm = run(page, site, "noop.html", [shows, {"step": "Verify Revealed text", "op": "verify_text",
                                                      "value": "Revealed text"}], [noop, real],
                   case="Click Show text\nVerify Revealed text")
    assert len(llm.prompts) == 2, len(llm.prompts)
    assert "changed nothing" in llm.prompts[1] and "concluded: try Noop" in llm.prompts[1]
    assert res.passed, res.log


def test_retarget_runs_the_same_step_on_the_element_the_model_numbers(page, site):
    def pick_reveal(prompt):
        lines = re.findall(r"^(\d+)\. (.*)$", prompt, re.M)
        n = next(int(i) for i, doc in lines if "Reveal" in doc)
        return {"diagnosis": "the Reveal button is the one", "decision": "retarget", "candidate": n}
    res, llm = run(page, site, "noop.html", [
        {"step": "Click Show text", "op": "click", "target": "Show text"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}], [pick_reveal],
        case="Click Show text\nVerify Revealed text")
    assert res.passed, res.log
    assert any(x["chosen_by"] == "recovery" for x in res.log), res.log
    assert 'name: "Reveal"' in "\n".join(res.lines)


def _click_sort(page, site, name):
    return run(page, site, name, [
        {"step": "Click Sort rows", "op": "click", "target": "Sort rows button"},
        {"step": "Verify Sorted", "op": "verify_text", "value": "Sorted"}], case="Click Sort rows\nVerify Sorted",
        action_timeout=2)


def test_an_action_blocked_by_an_overlay_presses_escape_and_the_script_says_so(page, site):
    res, _ = _click_sort(page, site, "covered.html")
    assert res.passed, res.log
    code = "\n".join(res.lines)
    assert 'keyboard.press("Escape")' in code and any("unblocked" in e and "Escape" in e for e in res.events)


def test_an_overlay_that_never_closes_is_clicked_through_and_reported(page, site):
    res, _ = _click_sort(page, site, "coveredstuck.html")
    assert res.passed, res.log
    assert "dispatchEvent('click')" in "\n".join(res.lines)
    assert any("clicked the element directly" in e for e in res.events)


def test_a_model_choice_that_ignores_the_word_the_step_spells_out_is_moved_to_that_element(page, site):
    from lite_locator.runner import TestRunner as T

    class Pick:
        def __init__(self):
            self.steps = [{"step": "Open", "op": "open", "value": f"{site}/filters2.html"},
                          {"step": "Show all tasks again", "op": "click", "target": "All filter"}]

        def __call__(self, prompt):
            if prompt.startswith("Convert"):
                return json.dumps({"steps": self.steps})
            if prompt.startswith("Test step"):      # the model picks "Completed" every time
                n = next(i for i, d in re.findall(r"^(\d+)\. (.*)$", prompt, re.M) if "Completed" in d)
                return n
            return "0"
    res = T(Pick(), wait=1, settle=0.8, validate=False, backtrack=0, strict=True).run(page, "Show all tasks again")
    assert res.passed and 'name: "All"' in "\n".join(res.lines), (res.log, res.lines)


def test_a_repaired_check_may_start_with_the_step_that_makes_it_possible(page, site):
    fix = {"diagnosis": "reveal first", "decision": "steps", "steps": [
        {"step": "Click Reveal", "op": "click", "target": "Reveal"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    res, llm = run(page, site, "noop.html", [{"step": "Verify Revealed text", "op": "verify_text",
                                               "value": "Revealed text"}], [fix],
                   case="Click Reveal\nVerify Revealed text")
    assert res.passed and len(llm.prompts) == 1, res.log


def test_count_of_checked_boxes_uses_the_state_not_a_name(page, site):
    res, _ = run(page, site, "ticks.html", [
        {"step": "Verify two checked checkboxes", "op": "verify_count", "target": "checked checkboxes", "value": "2"},
        {"step": "Verify one unchecked checkbox", "op": "verify_count", "target": "unchecked checkboxes", "value": "1"}],
        case="Verify two checked checkboxes")
    assert res.passed, res.log
    assert "checked: true" in "\n".join(res.lines)


def test_a_zero_count_of_checked_boxes_is_not_replaced_by_another_group(page, site):
    res, _ = run(page, site, "ticks.html", [
        {"step": "Verify 4 checked", "op": "verify_count", "target": "checked checkboxes", "value": "4"}],
        case="Verify 4 checked")
    bad = [x for x in res.log if not x["ok"]]
    assert bad and "found 2" in bad[0]["info"], res.log
