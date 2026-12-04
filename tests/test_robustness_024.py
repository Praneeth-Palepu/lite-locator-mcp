"""Failures of 0.2.4 found by the DEV benchmark (6 of 8 trials), reproduced offline on pages shaped like the sites that
failed. Each test is about a class of failure, not a site: names compared as words and through the item card,
recovery that never acts twice, a value mismatch that never switches field, plans completed from the test case only,
and a run that stops on its own time budget and says where it was."""
import json

from elem_rank.runner import _has_name
from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps, fill=None):
        self.steps, self.fill, self.prompts = steps, fill, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test case was turned into steps"):
            return json.dumps(self.fill or {})
        if prompt.startswith("A test runner"):
            return json.dumps({"steps": []})
        return "1"


def go(page, site, name, steps, case="case", fill=None, **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    llm = LLM(steps, fill)
    r = TestRunner(llm, wait=2, settle=1.0, validate=False, **kw)
    return r, r.run(page, case), llm


def test_names_compare_as_words_and_through_the_card():
    card = "[button] Add to cart | id=add to cart sauce labs bolt t shirt | card: Sauce Labs Bolt T-Shirt $15.99"
    assert _has_name(card, "T-Shirt") and _has_name(card, "Sauce Labs Bolt T-Shirt")
    assert not _has_name(card, "Backpack")
    assert _has_name("[button] Add to cart | card: Sauce Labs Backpack", "Backpack")
    assert not _has_name("[button] Add to cart | card: Sauce Labs Backpack", "Bolt")


def test_add_to_cart_for_a_named_item_acts_once(page, site):
    r, res, _ = go(page, site, "saucecart.html", [
        {"step": "Click Add to cart for Sauce Labs Bolt T-Shirt", "op": "click",
         "target": "Add to cart for Sauce Labs Bolt T-Shirt"},
        {"step": "Verify the cart shows 1", "op": "verify_text", "target": "cart", "value": "cart 1"}])
    assert res.passed, res.log
    clicks = [x for x in res.lines if ".click()" in x]
    assert len(clicks) == 1 and "bolt-t-shirt" in clicks[0], res.lines
    assert not res.events, res.events


def test_empty_checks_on_a_login_page(page, site):
    r, res, _ = go(page, site, "saucelogin.html", [
        {"step": "Verify Username field is empty", "op": "verify_value", "target": "Username", "value": "Username field"},
        {"step": "Verify Password field is empty", "op": "verify_value", "target": "Password", "value": ""}],
        case="Verify Username field is empty\nVerify Password field is empty")
    assert res.passed, res.log
    assert sum('toHaveValue("")' in x for x in res.lines) == 2, res.lines


def test_a_wrong_value_fails_instead_of_switching_to_another_field(page, site):
    """Username is empty; Password shows "x". Expecting "x" on Username must FAIL, not pass by reading Password."""
    r, res, _ = go(page, site, "loginfilled.html", [
        {"step": 'Verify the Username shows "x"', "op": "verify_value", "target": "Username", "value": "x"}],
        case='Verify the Username shows "x"')
    assert not res.passed, res.log
    assert "password" not in "\n".join(res.lines).lower()


def test_missing_value_is_read_from_the_case_or_the_step_fails(page, site):
    steps = [{"step": "Type the username standard_user", "op": "type", "target": "Username"},
             {"step": "Type the password", "op": "type", "target": "Password"}]
    case = "Type the username standard_user\nType the password secret_sauce"
    r, res, llm = go(page, site, "saucelogin.html", steps, case=case,
                     fill={"1": "standard_user", "2": "invented_guess"}, restart=False)
    vals = [s.get("value") for s in res.steps[1:]]
    assert vals == ["standard_user", None], vals           # a value the case never states is not accepted
    assert res.plan_issues and res.plan_issues[1]["reason"] == "no value in the test case"
    assert not res.passed and "no value to enter" in res.log[-1]["info"]
    assert sum(p.startswith("A test case was turned") for p in llm.prompts) == 1     # one call, for those rows only


def test_a_complete_plan_costs_no_extra_call(page, site):
    r, res, llm = go(page, site, "saucelogin.html", [
        {"step": "Type standard_user in Username", "op": "type", "target": "Username", "value": "standard_user"}],
        case="Type standard_user in Username")
    assert not any(p.startswith("A test case was turned") for p in llm.prompts)


def test_budget_stops_the_run_cleanly_and_says_where(page, site, tmp_path):
    prog = tmp_path / "progress.jsonl"
    r, res, _ = go(page, site, "saucelogin.html", [
        {"step": "Type a in Username", "op": "type", "target": "Username", "value": "a"},
        {"step": "Type b in Password", "op": "type", "target": "Password", "value": "b"}],
        budget=0.0001, progress=str(prog))
    assert not res.passed and "time budget" in res.log[-1]["info"]
    assert res.not_run and res.not_run[0] in ("Open", "Type a in Username", "Type b in Password")
    spec = res.spec("t")
    assert "test.fixme" in spec and "NOT RUN" in spec
    events = [json.loads(x) for x in prog.read_text().splitlines()]
    assert any(e["kind"] == "budget" for e in events)


def test_progress_file_records_every_step_start_and_end(page, site, tmp_path):
    prog = tmp_path / "p.jsonl"
    r, res, _ = go(page, site, "saucelogin.html", [
        {"step": "Type a in Username", "op": "type", "target": "Username", "value": "a"}], progress=str(prog))
    kinds = [json.loads(x)["kind"] for x in prog.read_text().splitlines()]
    assert kinds.count("start") == 2 and kinds.count("end") == 2 and kinds[0] == "plan", kinds


def test_failed_step_lists_what_was_not_run(page, site):
    r, res, _ = go(page, site, "saucelogin.html", [
        {"step": "Click the Nonexistent Gizmo", "op": "click", "target": "Nonexistent Gizmo"},
        {"step": "Type a in Username", "op": "type", "target": "Username", "value": "a"}], replan=0, backtrack=0)
    assert not res.passed and res.not_run == ["Type a in Username"]
    assert "// NOT RUN: Type a in Username" in res.spec("t")
