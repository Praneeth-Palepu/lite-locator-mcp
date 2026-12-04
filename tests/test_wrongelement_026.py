"""A click that lands on an unrelated element must not be auto-picked, and a repair can blame the earlier step."""
import json

from elem_rank.runner import TestRunner

PLAN = [{"step": "Open", "op": "open", "value": "@SITE@/shopwrong.html"},
        {"step": "Click the Add to cart button of the first product", "op": "click",
         "target": "Add to cart button of the first product"},
        {"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 1"}]


def _llm(site, seen):
    def llm(prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": [dict(s, value=s.get("value", "").replace("@SITE@", site)) for s in PLAN]})
        seen.append(prompt)
        if prompt.startswith("Test step"):      # the element choice: the one named Add to cart
            for line in prompt.splitlines():
                if "Add to cart" in line and line[:1].isdigit():
                    return line.split(".")[0]
            return "0"
        return json.dumps({"diagnosis": "x", "decision": "fail", "steps": []})
    return llm


def test_a_lone_button_whose_text_does_not_name_the_step_is_not_auto_picked(page, site):
    seen = []
    r = TestRunner(_llm(site, seen), wait=1, settle=0.8, validate=False, backtrack=0)
    res = r.run(page, "Open the shop\nClick the Add to cart button of the first product\nCheck the cart")
    assert res.passed, res
    assert any(p.startswith("Test step") for p in seen)     # the LLM was asked, the library did not take #subscribe
    assert page.locator("#n").text_content() == "1"


def test_names_it_needs_a_shared_word():
    h = {"doc": "[button] | type=submit id=subscribe | icon=arrow | near: SUBSCRIPTION | section: SUBSCRIPTION | in: form"}
    g = {"doc": "[generic] Add to cart | card: Rs. 1530 | near: Blue Dress"}
    s = {"step": "Click Add to cart", "target": "Add to cart button of the first product"}
    assert not TestRunner._names_it(s, h) and TestRunner._names_it(s, g)
    assert TestRunner._names_it({"step": "Click Search", "target": "search button"}, {"doc": "[button] | id=search_button"})


def test_a_repair_that_blames_an_earlier_step_bans_its_element(page, site):
    """The earlier click was OK but hit the wrong element; the repair says so and that element is not chosen again."""
    seen = []

    def llm(prompt):
        seen.append(prompt)
        return json.dumps({"diagnosis": "step 2 clicked the wrong element", "decision": "steps", "wrong_step": 2,
                           "steps": [{"step": "Click Add to cart", "op": "click", "target": "Add to cart button"},
                                     {"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 1"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/shopwrong.html")
    sub = page.locator("#subscribe")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "Click Add to cart", "op": "click", "target": "Add to cart button"},
             {"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 1"}]
    css = next(h["locator"] for h in r.loc.find(page, "subscribe button", max=8) if "subscribe" in h["doc"])
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step="Click Add to cart", op="click", ok=True, info="", chosen_by="library", code=[], locator=css,
                key=r._key(steps[1])),
           dict(step="Check the cart", op="verify_text", ok=False, info="'1' is not shown", chosen_by="-", code=[],
                locator=None, key="x")]
    new = r._replan(page, "Click Add to cart\nCheck the cart", steps, 2, log, "'Items in cart: 1' is not shown", check=True)
    assert "wrong_step" in seen[0] and any("wrong element" in e for e in r.events), r.events
    assert new and new[0]["op"] == "click"      # the click is written again: not cut as a repeat of a done step
    again, who = r.pick(page, steps[1], "click")
    assert again is None or again["locator"] != css


def test_a_click_blocked_for_role_lookups_is_reached_by_its_css_path(page, site):
    """An overlay marks the page aria-hidden: getByRole finds nothing, the element is still there."""
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/shopwrong.html")
    h = next(h for h in r.loc.find(page, "Add to cart", max=8) if "Add to cart" in h["doc"])
    page.evaluate("document.body.setAttribute('aria-hidden','true')")
    lines = []
    lv = page.get_by_role("button", name="Nothing like this", exact=True)       # what the role lookup now returns
    res = r._unblock(page, lv, 'page.getByRole("button", { name: "x" })', {"step": "Add"}, "click", "", lines,
                     RuntimeError("Timeout"), h)
    assert page.locator("#n").text_content() == "1" and "page.locator(" in lines[-1]


def test_a_validation_run_keeps_the_banned_elements_but_a_new_run_does_not(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/shopwrong.html"}]
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    r._banned = [("click", {"cart"}, 'css:#subscribe')]
    r._validating = True
    r._run_once(page, "Open", steps)
    assert r._banned
    r._validating = False
    r._run_once(page, "Open", steps)
    assert r._banned == []


def test_a_validation_that_heals_again_is_replayed_and_not_called_clean(page, site):
    """run(): the first run healed; the validation run heals too, so it is run once more and the event says so."""
    calls = {"n": 0}

    class R(TestRunner):
        def _run_once(self, pg, case, steps=None):
            calls["n"] += 1
            res = super()._run_once(pg, case, steps)
            res.log = ([{"healed": True, "ok": False, "step": "x"}] if calls["n"] < 3 else []) + res.log        # the first two runs healed, the third did not
            return res
    steps = [{"step": "Open", "op": "open", "value": f"{site}/shopwrong.html"}]
    r = R(lambda p: "0", wait=1, settle=0.8, validate=True, backtrack=0)
    res = r.run(page, "Open the shop", steps)
    assert calls["n"] == 3 and any(e.startswith("validated") for e in res.events)
    assert any("heal again" in e for e in res.events)


def test_a_blame_on_an_element_that_names_the_step_is_refused(page, site):
    """"Open the cart" went to the Cart link: a repair that blames it has misread the failure."""
    def llm(prompt):
        return json.dumps({"diagnosis": "x", "decision": "steps", "wrong_step": 2,
                           "steps": [{"step": "Check", "op": "verify_text", "value": "Items in cart: 1"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/shopwrong.html")
    steps = [{"step": "Open", "op": "open", "value": "x"}, {"step": "Click Add to cart", "op": "click",
             "target": "Add to cart button"}, {"step": "Check", "op": "verify_text", "value": "Items in cart: 1"}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step="Click Add to cart", op="click", ok=True, info="", chosen_by="library", code=[],
                locator="css:#n", key="click|add to cart button", named=True),
           dict(step="Check", op="verify_text", ok=False, info="no", chosen_by="-", code=[], locator=None, key="x")]
    r._replan(page, "Click Add to cart\nCheck", steps, 2, log, "'Items in cart: 1' is not shown", check=True)
    assert r._banned == []


def test_optional_repeats_of_the_same_step_are_collapsed(page, site):
    def llm(prompt):
        rep = {"step": "Remove it", "op": "click", "target": "Remove link", "optional": True}
        return json.dumps({"diagnosis": "x", "decision": "steps", "steps": [
            {"step": "Remove it", "op": "click", "target": "Remove link"}, dict(rep), dict(rep), dict(rep)]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/shopwrong.html")
    steps = [{"step": "Remove it", "op": "click", "target": "Remove link"}]
    new = r._replan(page, "Remove it", steps, 0, [], "no matching element")
    assert [x["op"] for x in new] == ["click"]


def test_a_link_with_a_hidden_twin_is_exported_with_first(page, site):
    """At another window size the twin is shown and the script would break on "resolved to 2 elements"."""
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/twin.html")
    h = next(h for h in r.loc.find(page, "Read", max=8) if h["doc"].startswith("[link] Read"))
    js, _ = r.code_loc(page, h, "Click Read")
    assert js.endswith(".first()") and js.startswith("page.getByRole(")
    h2 = next(h for h in r.loc.find(page, "Other", max=8) if "Other" in h["doc"])
    assert not r.code_loc(page, h2, "Click Other")[0].endswith(".first()")


def test_a_failed_run_starts_over_in_a_fresh_browser_with_what_it_learned(page, site):
    seen = []

    def llm(prompt):
        if prompt.startswith("Convert"):
            seen.append(prompt)
            tgt = "Add to cart" if "A first attempt" in prompt else "Zorblax widget"
            return json.dumps({"steps": [
                {"step": "Open the shop", "op": "open", "value": f"{site}/shopwrong.html"},
                {"step": "Click Add to cart", "op": "click", "target": tgt},
                {"step": "Check the cart", "op": "verify_text", "value": "Items in cart: 1"}]})
        if prompt.startswith("A test runner is running"):
            return json.dumps({"diagnosis": "the page really shows one", "decision": "fail", "steps": []})
        return "1" if "Add to cart" in prompt and not prompt.startswith("Test step that") else "0"
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, replan=0)
    res = r.run(page, "Open the shop\nClick Add to cart\nCheck the cart shows Items in cart: 1")
    assert res.passed, res.events
    assert len(seen) == 2 and "A first attempt" in seen[1] and "Check the cart" in seen[1]
    assert any(e.startswith("restart:") and e.endswith("and passed") for e in res.events)
    r2 = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, replan=0, restart=False)
    seen.clear()
    assert not r2.run(page, "Open the shop\nClick Add to cart\nCheck the cart shows Items in cart: 1").passed
    assert len(seen) == 1


def test_no_restart_when_the_planner_judged_the_page_itself_wrong(page, site):
    seen = []

    def llm(prompt):
        if prompt.startswith("Convert"):
            seen.append(prompt)
            return json.dumps({"steps": [{"step": "Open the shop", "op": "open", "value": f"{site}/shopwrong.html"},
                                         {"step": "Check", "op": "verify_text", "value": "Items in cart: 9"}]})
        if prompt.startswith("A test runner is running"):
            return json.dumps({"diagnosis": "the page shows 0", "decision": "fail", "steps": []})
        return "0"
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    res = r.run(page, "Open the shop\nCheck the cart shows Items in cart: 9")
    assert not res.passed and len(seen) == 1 and not any(e.startswith("restart:") for e in res.events)


def test_a_field_that_is_not_empty_is_checked_for_any_value(page, site):
    from elem_rank.runner import NOT_EMPTY, EMPTY_WORDS
    assert NOT_EMPTY.search("Make sure the date field is not empty") and not NOT_EMPTY.search("Make sure the field is empty")
    assert EMPTY_WORDS.search("Make sure the field is empty")
    s = {"step": "Make sure the date field is not empty", "op": "verify_value", "target": "date field", "value": "x"}
    assert TestRunner._state_value(s, s["step"], s["step"]) == "not empty"
    page.goto(f"{site}/form.html")
    r = TestRunner(lambda p: "1", wait=1, settle=0.8, validate=False, backtrack=0)
    page.locator("#f").fill("hello")
    lines = []
    ok, info, _ = r._verify_state(page, {"step": "Check the First name field is not empty", "target": "First name field", "op": "verify_value"},
                                  "not empty", lines)
    assert ok and "not.toHaveValue" in lines[-1]
    page.locator("#f").fill("")
    ok2, _, _ = r._verify_state(page, {"step": "Check the First name field is not empty", "target": "First name field", "op": "verify_value"},
                                "not empty", lines)
    assert not ok2


def test_the_repair_is_told_what_the_runner_changed_in_what_it_wrote(page, site):
    """The repair writes a check that the field is not empty with a value; the runner's rules change it. The next
    attempt (and the restart) must be told "you wrote X, the runner ran Y"."""
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    text = json.dumps({"steps": [{"step": "Make sure the date field is empty", "op": "verify_value",
                                  "target": "date field", "value": "12/15/2026"}]})
    got = r._steps_from(text, "Make sure the date field is empty", numbered=False)
    assert got[0]["value"] == "" and "you wrote verify_value" in got[0]["_wrote"] and "'12/15/2026'" in got[0]["_wrote"]
    assert "the runner ran verify_value" in got[0]["_wrote"] and "value=''" in got[0]["_wrote"]


def test_a_replan_records_the_change_and_the_next_prompt_carries_it(page, site):
    seen = []

    def llm(prompt):
        seen.append(prompt)
        return json.dumps({"diagnosis": "x", "decision": "steps", "steps": [
            {"step": "Make sure the field is empty", "op": "verify_value", "target": "First name field", "value": "abc"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/form.html")
    steps = [{"step": "Make sure the field is empty", "op": "verify_value", "target": "First name field", "value": "abc"}]
    r._replan(page, "Make sure the field is empty", steps, 0, [], "'abc' is not shown")
    assert any(e.startswith("runner changed a repair step") for e in r.events)
    assert "the runner changed a step" in r._attempts[-1]
    r._replan(page, "Make sure the field is empty", steps, 0, [], "'' is not shown")
    assert "the runner changed a step" in seen[-1]


def test_a_field_named_by_its_label_but_without_a_name_of_its_own_is_found(page, site):
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/typeahead.html")
    hit, who = r.pick(page, {"step": "Type Linda in the Employee Name filter", "op": "type",
                             "target": "Employee Name filter", "value": "Linda"}, "type")
    assert hit and "Type for hints" in hit["doc"]


def test_rules_that_read_first_last_empty_ignore_the_expected_text():
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    got = r._steps_from(json.dumps({"steps": [{"step": "Verify the error Last name is required is shown",
                                               "op": "verify_text", "value": "Last name is required"}]}),
                        "Verify the error Last name is required is shown")
    assert got[0]["op"] == "verify_text"
    assert TestRunner._without_value("the Last name is required message", "Last name is required").strip() == "the   message"


def test_the_same_element_question_is_asked_once(page, site):
    calls = []

    def llm(p):
        calls.append(p)
        return "1"
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    assert r.ask("Test step: x\nCandidates 1. a", "choose") == "1" and r.ask("Test step: x\nCandidates 1. a", "choose") == "1"
    assert len(calls) == 1 and r.usage["choose"]["calls"] == 1


def test_a_count_that_found_the_wrong_group_lets_the_model_pick_the_group(page, site):
    page.set_content("<nav><ul><li>a</li><li>b</li><li>c</li></ul></nav><table><tbody><tr><td>x</td></tr><tr><td>y</td></tr>"
                     "</tbody></table><footer><p>f</p><p>g</p></footer>")
    seen = []

    def llm(p):
        seen.append(p)
        for line in p.splitlines():
            if line[:1].isdigit() and "tr" in line.split("(")[0]:
                return line.split(".")[0]
        return "0"
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    ok, info, who = r._op_verify_count(page, {"step": "Make sure the table lists 2 entries", "target": "zorblax", "op": "verify_count"},
                                       "2", [])
    assert ok and who == "llm" and seen and "never by how many it has" in seen[0]


def test_a_link_to_a_place_in_the_same_page_counts_as_an_effect(page, site):
    def llm(p):
        return next((ln.split(".")[0] for ln in p.splitlines() if ln[:1].isdigit() and "[link]" in ln), "0")
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/anchors.html")
    ok, info, who = r._exec(page, {"step": "Click Death in the contents list", "op": "click", "target": "Death link",
                                   "_repair": True, "query": "Click Death in the contents list"}, [])
    assert ok and "scrolled" in info, info


def test_the_expected_text_is_removed_from_the_step_even_with_a_full_stop(page, site):
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0)
    got = r._steps_from(json.dumps({"steps": [{"step": "Then an error says First name is required", "op": "verify_text",
                                               "value": "First name is required."}]}),
                        "Then an error says First name is required", numbered=False)
    assert got[0]["op"] == "verify_text"


def test_an_element_that_vanished_while_the_page_replaced_its_content_is_chosen_again(page, site):
    """The first product was chosen from the old results; the new results replace them before the click."""
    r = TestRunner(lambda p: "0", wait=1, settle=0.8, validate=False, backtrack=0, action_timeout=2.0)
    page.goto(f"{site}/swap.html")
    page.wait_for_timeout(1800)       # the new list is in place
    stale = next(h for h in r.loc.find(page, "Claw hammer", max=4) if "hammer" in h["doc"].lower())
    page.evaluate("document.getElementById('list').innerHTML = '<a href=\"#\" id=\"old1\" onclick=\"return false\">Old pliers</a>'")
    old = next(h for h in r.loc.find(page, "Old pliers", max=4) if "pliers" in h["doc"].lower())
    page.evaluate("setTimeout(() => { document.getElementById('list').innerHTML = '<a href=\"#\" id=\"new1\" "
                  "onclick=\"document.getElementById(\\'s\\').textContent=\\'opened hammer\\';return false\">Claw hammer</a>' }, 500)")
    calls = []
    real = r.pick

    def pick(pg, s, op, **kw):
        calls.append(1)
        return (old, "library") if len(calls) == 1 else real(pg, s, op, **kw)
    r.pick = pick
    page.evaluate("document.getElementById('old1') && document.getElementById('old1').remove()")
    ok, info, who = r._exec(page, {"step": "Open the first product in the results", "op": "click",
                                   "target": "Claw hammer link", "query": "Open the first product in the results"}, [])
    assert len(calls) >= 2 and ok, (calls, ok, info)


def test_a_click_the_case_asks_for_again_is_not_dropped_as_a_repeat(page, site):
    def llm(prompt):
        return json.dumps({"diagnosis": "x", "decision": "steps", "steps": [
            {"step": "Click Add to cart again", "op": "click", "target": "Add to cart"},
            {"step": "Check", "op": "verify_text", "value": "Items in cart: 2"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/shopwrong.html")
    steps = [{"step": "Click Add to cart", "op": "click", "target": "Add to cart"},
             {"step": "Check", "op": "verify_text", "value": "Items in cart: 1"},
             {"step": "Click Add to cart again", "op": "click", "target": "Add to cart"},
             {"step": "Check", "op": "verify_text", "value": "Items in cart: 2"}]
    new = r._replan(page, "Click Add to cart\nCheck\nClick Add to cart again\nCheck", steps, 2, [
        dict(step="Click Add to cart", op="click", ok=True, info="", chosen_by="x", code=[]),
        dict(step="Check", op="verify_text", ok=True, info="", chosen_by="x", code=[]),
        dict(step="Click Add to cart again", op="click", ok=False, info="no matching element", chosen_by="-", code=[])],
        "no matching element")
    assert new and new[0]["op"] == "click"


def test_a_check_on_a_field_by_its_label_reads_the_input_not_the_label(page, site):
    r = TestRunner(lambda p: "1", wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/typeahead.html")
    page.locator("input").fill("Linda")
    lines = []
    ok, info, _ = r._verify_value(page, {"step": "Verify the Employee Name filter shows Linda", "op": "verify_value",
                                         "target": "Employee Name filter"}, "Linda", lines)
    assert ok, info
    page.locator("input").fill("")
    ok2, info2, _ = r._verify_value(page, {"step": "Verify the Employee Name filter is empty", "op": "verify_value",
                                           "target": "Employee Name filter"}, "", [])
    assert ok2, info2


def test_a_value_is_not_shortened_to_a_piece_that_loses_its_number():
    from elem_rank.runner import _respan
    assert _respan("radio 2", "Choose Radio Item 2 and tick Checkbox Item 1") == "radio 2"
    assert _respan("$28. 30", "the total is $28.30 today") == "$28.30"
    assert _respan("Slip Joint P's", "add Slip Joint Pliers to the cart").startswith("Slip Joint")
