"""segment_heal: a segment (steps up to a check) must pass before the next starts; a repair rewrites only that segment."""
import json

from elem_rank.runner import TestRunner


def _plan(site, n1):
    return [{"step": "Open", "op": "open", "value": f"{site}/shopwrong.html"},
            {"step": "Click the Add to cart button of the first product", "op": "click",
             "target": "Add to cart button of the first product"},
            {"step": "Check the cart", "op": "verify_text", "value": f"Items in cart: {n1}"},
            {"step": "Click the Add to cart button of the first product again", "op": "click",
             "target": "Add to cart button of the first product"},
            {"step": "Check the cart again", "op": "verify_text", "value": "Items in cart: 2"}]


def _llm(site, seen, n1, replan_answer):
    def llm(prompt):
        if prompt.startswith("Test step"):
            for line in prompt.splitlines():
                if "Add to cart" in line and line[:1].isdigit():
                    return line.split(".")[0]
            return "0"
        seen.append(prompt)
        return json.dumps(replan_answer)
    return llm


def _run(page, site, **kw):
    seen = []
    fail = {"diagnosis": "the page does not do that", "decision": "fail", "steps": []}
    r = TestRunner(_llm(site, seen, 9, fail), wait=1, settle=0.8, validate=False, backtrack=0, restart=False, **kw)
    res = r.run(page, "case", steps=_plan(site, 9))
    return res, seen


def test_a_failed_check_stops_the_run_in_segment_mode(page, site):
    res, _ = _run(page, site, segment_heal=True)
    assert not res.passed
    assert len(res.log) == 3 and res.not_run         # the second segment never ran on the wrong state


def test_default_still_carries_on_after_a_failed_check(page, site):
    res, _ = _run(page, site)
    assert len(res.log) == 5


def test_a_repair_rewrites_only_its_segment_and_the_later_segment_stays(page, site):
    seen = []
    fix = {"diagnosis": "wrong expected count", "decision": "steps",
           "steps": [{"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 1"}]}
    r = TestRunner(_llm(site, seen, 9, fix), wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                   segment_heal=True)
    res = r.run(page, "case", steps=_plan(site, 9))
    assert res.passed, res
    assert "Check the cart again" not in seen[0]       # the repair prompt shows this segment, not the whole tail
    assert "segments" in seen[0]
    assert [x["step"] for x in res.log][-2:] == ["Click the Add to cart button of the first product again",
                                                 "Check the cart again"]


def test_each_segment_has_its_own_repair_budget(page, site):
    res, seen = _run(page, site, segment_heal=True, segment_replans=1)
    assert len(seen) == 1


def test_a_checkbox_without_a_label_is_found_by_the_bare_text_after_it(page, site):
    """<input type=checkbox>Weekly digest: the caption is a text node, and the case words it differently ('Weekly digest
    newsletter'): the shortlist offers the controls with their captions and the model chooses."""
    from elem_rank.runner import TestRunner

    def llm(prompt):        # a model that reads the numbered list and takes the line whose caption the step names
        for line in prompt.splitlines():
            if line[:1].isdigit() and "near: " + WANT[0] in line:
                return line.split(".")[0]
        return "0"
    WANT = [""]
    page.goto(f"{site}/barecaption.html")
    r = TestRunner(llm, wait=1, settle=0.8, validate=False)
    for want, step in (("Weekly digest", "Tick Weekly digest newsletter"), ("Phone", "Choose the Phone option")):
        WANT[0] = want
        hit, _ = r.pick(page, {"step": step, "op": "check", "target": step.split(" ", 1)[1]}, "check")
        assert hit and f"near: {want}" in hit["doc"], step


def test_a_click_on_content_that_changes_the_page_is_not_the_pager(page, site):
    """The model chose a picture in the list for 'next page': the page changed ('Showing details') but the element is
    not named like the step, so it is not success; another element is chosen and the check passes."""
    from elem_rank.runner import TestRunner

    def llm(prompt):
        if prompt.startswith("Test step"):
            lines = [x for x in prompt.splitlines() if x[:1].isdigit()]
            first_img = next((x.split(".")[0] for x in lines if "[img]" in x), None)
            seen_img = getattr(llm, "img", False)
            if first_img and not seen_img:
                llm.img = True
                return first_img          # the wrong choice, first
            nxt = next((x.split(".")[0] for x in lines if "[link]" in x), None)
            return nxt or "0"
        return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
    steps = [{"step": "Open", "op": "open", "value": f"{site}/contentpager.html"},
             {"step": "Click the next page control", "op": "click", "target": "next page control"},
             {"step": "Check the page", "op": "verify_text", "value": "Page 2 of 2"}]
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False)
    res = r.run(page, "case", steps=steps)
    assert res.passed, res



def test_max_calls_stops_repairs_and_the_restart(page, site):
    seen = []
    fail = {"diagnosis": "x", "decision": "steps",
            "steps": [{"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 9"}]}
    r = TestRunner(_llm(site, seen, 9, fail), wait=1, settle=0.8, validate=False, backtrack=0, max_calls=1)
    res = r.run(page, "case", steps=_plan(site, 9))
    assert not res.passed
    assert len(seen) <= 2        # one repair at most, then no more repairs and no restart



def test_a_repeated_action_line_in_a_healed_script_only_runs_if_its_element_is_still_there():
    from elem_rank.runner import Result
    login = ['await page.getByRole("textbox", { name: "Username", exact: true }).fill("Admin");',
             'await page.getByRole("button", { name: "Login", exact: true }).click();']
    ok = {"step": "x", "ok": True}
    healed = {"step": "y", "ok": False, "healed": True}
    r = Result(steps=[], log=[healed, ok], lines=login + login + ['await expect(page).toHaveTitle("Home");'])
    js = r.spec("t")
    assert js.count("fill(") == 2 and js.count("if (await page.getByRole") == 2     # the repeats are guarded
    assert js.index("if (await") > js.index('.click();')                              # the first copies are not
    plain = Result(steps=[], log=[ok], lines=login + login)
    assert "if (await" not in plain.spec("t")       # a run that was not healed is written as it ran


def test_a_field_that_renders_late_is_waited_for_not_blamed_on_an_earlier_click(page, site):
    """The page keeps changing for ~11 s before the field exists: the runner waits for it to settle and finds it."""
    from elem_rank.runner import TestRunner
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=1, restart=False, replan=0)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/latefield.html"},
             {"step": "Type Ann in the Staff member field", "op": "type", "target": "Staff member field", "value": "Ann"}]
    res = r.run(page, "case", steps=steps)
    assert res.passed, (res.log[-1], res.events)
