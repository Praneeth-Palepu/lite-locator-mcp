"""The replanner is told what kind of failure it is looking at, with the recipe for that kind."""
import json

from elem_rank.runner import PLAYBOOK, TestRunner, failure_class


def test_errors_are_classified_by_kind():
    c = failure_class
    assert c("no matching element") == "missing" and c("no option 'X' (options: [])") == "missing"
    assert c("found 3, expected exactly 5") == "count" and c("cannot count: no match") == "count"
    assert c("'idle' is shown, not 'Gizmo opened'; the other") == "text"
    assert c("the plan has no expected value for this check") == "missing_value"
    assert c("cannot confirm 'x' is absent: the page is still loading") == "loading"
    assert c("the click had no effect on the page") == "blocked"
    assert c("something odd") == "other" and set(map(c, ["a", "no matching element"])) <= set(PLAYBOOK)


def test_the_prompt_carries_only_the_recipe_of_its_class(page, site):
    seen = []

    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [
                {"step": "Open", "op": "open", "value": f"{site}/gizmomenu.html"},
                {"step": "Click Gizmo", "op": "click", "target": "Gizmo"}]})
        if prompt.startswith("A test runner is running"):
            seen.append(prompt)
            return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
        return "0"
    TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(page, "Open the page\nClick Gizmo")
    assert seen and "the element was not found" in seen[0] and "Recipe for it" in seen[0]
    assert "a count did not match" not in seen[0]


def test_the_repair_sees_what_the_form_fields_hold_now(page, site):
    seen = []

    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [
                {"step": "Open", "op": "open", "value": f"{site}/gizmomenu.html"},
                {"step": "Click Gizmo", "op": "click", "target": "Gizmo"}]})
        if prompt.startswith("A test runner is running"):
            seen.append(prompt)
            return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
        return "0"
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/gizmomenu.html")
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<label>Name <input id=n value=ann></label>"
                  "<label>Secret <input type=password value=x></label>')")
    assert "Name = 'ann'" in r._fields_now(page) and "Secret = '(filled)'" in r._fields_now(page)


def test_a_repair_that_types_a_value_again_is_not_cut_short_as_repeated_work(page, site):
    """The page clears both fields after a submit. The repair types the same values again: they were typed before in this
    run, but the page no longer holds them, so they must run."""
    login = [{"step": "Open", "op": "open", "value": f"{site}/clearsubmit.html"},
             {"step": "Type student in User", "op": "type", "target": "User", "value": "student"},
             {"step": "Type secret in Pass", "op": "type", "target": "Pass", "value": "secret"},
             {"step": "Click Login", "op": "click", "target": "Login"},
             {"step": "Verify the page says Welcome student", "op": "verify_text", "value": "Welcome student"}]
    redo = {"diagnosis": "the page cleared the fields", "decision": "steps", "steps": login[1:]}

    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": login})
        if prompt.startswith("A test runner is running"):
            return json.dumps(redo)
        return "0"
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "Open the page\nType student in User\nType secret in Pass\nClick Login\nVerify the page says Welcome student")
    assert res.passed, res.log


def _pizza(page, site, checks):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/pizza.html"},
             {"step": "Choose the Large size", "op": "check", "target": "Large size radio button"},
             {"step": "Tick the Bacon topping", "op": "check", "target": "Bacon checkbox"},
             {"step": "Tick the Onion topping", "op": "check", "target": "Onion checkbox"}] + checks
    llm = lambda p: json.dumps({"steps": steps}) if p.startswith("Convert") else "0"        # noqa: E731
    return TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(page, "Open\nChoose Large\nTick Bacon\nTick Onion\nChecks")


def test_a_choice_is_verified_by_its_label_whatever_the_case_of_the_value_behind_it(page, site):
    res = _pizza(page, site, [{"step": "Make sure the Large size is selected", "op": "verify_value",
                               "target": "size radio group", "value": "Large"}])
    assert res.passed, res.log
    assert "toBeChecked" in "\n".join(res.lines)
    res = _pizza(page, site, [{"step": "Make sure the Small size is selected", "op": "verify_value",
                               "target": "size radio group", "value": "Small"}])
    assert not res.passed


def test_ticked_toppings_are_counted_by_their_state_not_by_a_name(page, site):
    ok = _pizza(page, site, [{"step": "Make sure 2 toppings are ticked", "op": "verify_count",
                              "target": "ticked topping checkboxes", "value": "2"}])
    assert ok.passed, ok.log
    bad = _pizza(page, site, [{"step": "Make sure 3 toppings are ticked", "op": "verify_count",
                               "target": "ticked topping checkboxes", "value": "3"}])
    assert not bad.passed


def test_login_after_typing_the_fields_means_the_forms_submit_not_the_navigation_link(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/quoteslogin.html"},
             {"step": "Type admin in Username", "op": "type", "target": "Username", "value": "admin"},
             {"step": "Type pw in Password", "op": "type", "target": "Password", "value": "pw"},
             {"step": "Click Login", "op": "click", "target": "Login"},
             {"step": "Make sure the page says Logged in", "op": "verify_text", "value": "Logged in"}]
    llm = lambda p: json.dumps({"steps": steps}) if p.startswith("Convert") else "0"        # noqa: E731
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(page, "Open\nType\nType\nClick Login\nCheck")
    assert res.passed, res.log


def test_a_state_planned_as_a_count_is_checked_as_a_state(page, site):
    """"the Large size is selected" planned as verify_count 1 or 0 is one control's state, not a count."""
    res = _pizza(page, site, [{"step": "Make sure the Small size is not selected", "op": "verify_count",
                               "target": "Small radio", "value": "0"}])
    assert res.passed, res.log
    res = _pizza(page, site, [{"step": "Make sure the Large size is not selected", "op": "verify_count",
                               "target": "Large radio", "value": "0"}])
    assert not res.passed, "the Large size is selected, so 'not selected' must fail"


def test_a_count_the_planner_made_up_for_a_vague_check_may_be_repaired_into_a_text_check(page, site):
    """"Check it has a title" planned as a count of 1: the 1 is not the case's claim, so the repair may check the title."""
    count = {"step": "Check it has a title", "op": "verify_count", "target": "title", "value": "1"}
    fix = {"diagnosis": "the title is the heading", "decision": "steps", "steps": [
        {"step": "Check it has a title", "op": "verify_text", "value": "Size"}]}

    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [{"step": "Open", "op": "open", "value": f"{site}/pizza.html"}, count]})
        if prompt.startswith("A test runner is running"):
            return json.dumps(fix)
        return "0"
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "1. Open the page\n2. Check it has a title")
    assert res.passed, res.log


def test_only_the_repaired_check_is_held_to_its_value_not_the_later_steps_of_the_plan(page, site):
    """The repair rewrites the failed count and the steps after it; a later check with its own made-up value ("at least 1")
    must not make the whole repair look like a weaker check."""
    first = {"step": "Make sure 3 sizes are listed", "op": "verify_count", "target": "nothing here", "value": "3"}
    fix = {"diagnosis": "count the radios", "decision": "steps", "steps": [
        {"step": "Make sure 3 sizes are listed", "op": "verify_count", "target": "radios", "value": "2"},
        {"step": "Make sure toppings are listed", "op": "verify_count", "target": "checkboxes", "value": "at least 1"}]}
    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [{"step": "Open", "op": "open", "value": f"{site}/pizza.html"}, first]})
        return json.dumps(fix) if prompt.startswith("A test runner is running") else "0"
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "1. Open the page\n2. Make sure 3 sizes are listed")
    assert any("replan" in e and "2 new step" in e for e in res.events), res.events


def test_a_word_that_only_describes_the_thing_is_not_the_text_the_case_demands(page, site):
    """"an error message is shown" planned as the text "error": the repair may check the message the page really shows."""
    first = {"step": "Make sure an error message is shown", "op": "verify_text", "value": "error"}
    fix = {"diagnosis": "the page shows its own wording", "decision": "steps", "steps": [
        {"step": "Make sure an error message is shown", "op": "verify_text", "value": "Size"}]}

    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [{"step": "Open", "op": "open", "value": f"{site}/pizza.html"}, first]})
        return json.dumps(fix) if prompt.startswith("A test runner is running") else "0"
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "1. Open the page\n2. Make sure an error message is shown")
    assert res.passed, res.log
