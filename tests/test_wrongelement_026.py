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
