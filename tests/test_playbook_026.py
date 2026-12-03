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
