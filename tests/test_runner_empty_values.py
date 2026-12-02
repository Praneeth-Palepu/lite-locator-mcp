"""An explicit empty string or false is an expectation, not a missing value (found by the DEV benchmark of 0.2.4):
"Username is empty after logout" must keep value "", and "checkbox is unchecked" must stay unchecked."""
import json

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps):
        self.steps = steps

    def __call__(self, prompt):
        return json.dumps({"steps": self.steps})


def plan(steps, case):
    return TestRunner(LLM(steps), validate=False).plan(case)


def test_empty_string_value_is_kept():
    s = plan([{"step": "Verify Username is empty", "op": "verify_value", "target": "Username", "value": ""}],
             "Verify Username is empty")[0]
    assert s["value"] == ""


def test_label_in_place_of_empty_is_repaired():
    case = "Verify Username is empty after logout\nVerify Password is empty after logout"
    steps = plan([{"step": "Verify Username is empty after logout", "op": "verify_value", "target": "Username",
                   "value": "Username field"},
                  {"step": "Verify Password is empty after logout", "op": "verify_value", "target": "Password",
                   "value": "Password field"}], case)
    assert [x["value"] for x in steps] == ["", ""]


def test_label_in_place_of_unchecked_is_repaired():
    s = plan([{"step": "Verify Checked checkbox is unchecked after unchecking it", "op": "verify_value",
               "target": "Checked checkbox", "value": "Checked checkbox"}],
             "Verify Checked checkbox is unchecked after unchecking it")[0]
    assert s["value"] == "unchecked"


def test_false_value_means_unchecked():
    s = plan([{"step": "Verify the box is off", "op": "verify_value", "target": "box", "value": False}],
             "Verify the box is off")[0]
    assert s["value"] == "unchecked"


def test_quoted_value_is_not_touched():
    s = plan([{"step": 'Verify the message is "Cart is empty"', "op": "verify_value", "target": "message",
               "value": "Cart is empty"}], 'Verify the message is "Cart is empty"')[0]
    assert s["value"] == "Cart is empty"


def run_on_page(page, site, steps):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/emptyfields.html"}] + steps
    return TestRunner(LLM(steps), wait=2, settle=1.0, validate=False).run(page, "case")


def test_empty_expectation_passes_on_an_empty_field(page, site):
    res = run_on_page(page, site, [{"step": "Verify Username is empty", "op": "verify_value", "target": "Username",
                                    "value": ""}])
    assert res.passed, res.log
    assert 'toHaveValue("")' in "\n".join(res.lines) or "toHaveValue('')" in "\n".join(res.lines)


def test_empty_expectation_fails_on_a_filled_field_and_does_not_switch_field(page, site):
    res = run_on_page(page, site, [{"step": "Verify Password is empty", "op": "verify_value", "target": "Password",
                                    "value": ""}])
    assert not res.passed
    assert "username" not in "\n".join(res.lines).lower()


def test_ticked_with_a_wrong_word_means_checked():
    s = plan([{"step": "Verify the first box is ticked", "op": "verify_value", "target": "first box", "value": "check"}],
             "Verify the first box is ticked")[0]
    assert s["value"] == "checked"


def test_a_state_word_the_case_does_not_use_is_kept():
    """The case says "ticked"; the planner writes the state as "checked". It must not be 'repaired' into "check"."""
    s = plan([{"step": "Make sure the first box is ticked", "op": "verify_value", "target": "first checkbox",
               "value": "checked"}], "1. Tick the first box\n2. Make sure the first box is ticked")[0]
    assert s["value"] == "checked"
