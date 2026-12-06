"""One rule: on a failure the runner does what the model's repair says, as written. The model has seen the page and the
failure; no runner rule rewords, retypes or drops its steps, and a step it writes again (or a restart from "open") is
done again. The only refusal (a check that would expect something else than the case states) is told to the model.

The examples below are instances of the rule, not cases of their own: a value read from the page, a state word on a
dropdown, a dialog answered by a key, a click redone to answer differently, a target scoped to a form."""
import json

from elem_rank.runner import TestRunner, _fold_dialog_steps, _scope_split


def _pick_line(word):
    def llm(prompt):
        if prompt.startswith("Test step"):
            for line in prompt.splitlines():
                if word in line and line[:1].isdigit():
                    return line.split(".")[0]
            return "0"
        return "{}"
    return llm


def test_a_repair_keeps_the_value_it_read_from_the_page():
    r = TestRunner(lambda p: "{}", validate=False)
    case = "1. Open the site\n2. The jQuery dropdown search page is shown"
    reply = json.dumps({"steps": [{"step": "The page is shown", "op": "verify_url", "value": "jquery-dropdown-search-demo"},
                                  {"step": "Its heading", "op": "verify_text", "value": "Dropdown Search Demo"}]})
    got = r._steps_from(reply, case, numbered=False)
    assert got[0]["value"] == "jquery-dropdown-search-demo"
    assert got[1]["value"] == "Dropdown Search Demo"
    # the planner's own garbled copy of a case value is still mended (spacing)
    plan = json.dumps({"steps": [{"op": "open", "value": "https://x.test"},
                                 {"op": "verify_text", "value": "$28. 30"}]})
    assert r._steps_from(plan, "1. Open https://x.test\n2. The total is $28.30", numbered=True)[1]["value"] == "$28.30"


def test_no_runner_rule_rewrites_a_repair_step():
    """The same reply, parsed as the first plan and as a repair: the plan gets the clean-up, the repair stays as written."""
    r = TestRunner(lambda p: "{}", validate=False)
    case = "1. Remember me is checked\n2. The first product is Hammer\n3. Total"
    reply = json.dumps({"steps": [{"step": "Remember me is checked", "op": "verify_count", "target": "Remember me", "value": "1"},  # noqa: E501
                                  {"step": "The first product is Hammer", "op": "verify_text", "value": "Hammer"},
                                  {"step": "Total", "op": "verify_text", "value": "Total: 3 items"}]})
    plan = r._steps_from(reply, case, numbered=True)
    fix = r._steps_from(reply, case, numbered=False)
    assert [x["op"] for x in plan][:2] == ["verify_value", "verify_value"]      # the plan's clean-up did change them
    assert [(x["op"], x["value"]) for x in fix] == [("verify_count", "1"), ("verify_text", "Hammer"),
                                                    ("verify_text", "Total: 3 items")]


def test_a_repair_that_repeats_a_done_step_does_it_again(page, site):
    """Nothing says "again": the model wrote the done click once more, so it runs once more."""
    def llm(prompt):
        return json.dumps({"diagnosis": "x", "decision": "steps",
                           "steps": [{"step": "Click Launch prompt", "op": "click", "target": "Launch prompt"},
                                     {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/dialogs.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "Click Launch prompt", "op": "click", "target": "Launch prompt"},
             {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"}]
    log = [dict(step=x["step"], op=x["op"], ok=True, info="", chosen_by="-", code=[], locator=None, key=r._key(x))
           for x in steps[:2]] + [dict(step="Typed", op="verify_text", ok=False, info="", chosen_by="-", code=[],
                                       locator=None, key="x")]
    new = r._replan(page, "c", steps, 2, log, "not shown", check=True)
    assert [x["op"] for x in new] == ["click", "verify_text"] and all(x["_model"] for x in new)


def test_a_refused_repair_is_explained_to_the_next_attempt(page, site):
    def llm(prompt):
        return json.dumps({"diagnosis": "x", "decision": "steps",
                           "steps": [{"step": "Typed", "op": "verify_text", "value": "You typed: Bob"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/dialogs.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "It shows You typed: Zed", "op": "verify_text", "value": "You typed: Zed"}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step=steps[1]["step"], op="verify_text", ok=False, info="", chosen_by="-", code=[], locator=None, key="x")]
    assert r._replan(page, "1. Open\n2. It shows You typed: Zed", steps, 1, log, "not shown", check=True) == []
    assert "refused this repair" in r._attempts[-1]


def test_press_escape_after_a_dialog_click_answers_the_dialog():
    steps = [{"step": "Click Launch confirm", "op": "click", "target": "Launch confirm button"},
             {"step": "Press Escape to dismiss the confirm", "op": "press", "value": "Escape"},
             {"step": "Press Enter", "op": "press", "value": "Enter"}]
    got = _fold_dialog_steps([dict(x) for x in steps])
    assert [x["step"] for x in got] == ["Click Launch confirm and dismiss it", "Press Enter"]
    assert got[0]["_key"] == "Escape"


def test_folded_escape_dismisses_a_browser_dialog(page, site):
    steps = _fold_dialog_steps([{"step": "Open", "op": "open", "value": f"{site}/dialogs.html"},
                                {"step": "Click Launch confirm", "op": "click", "target": "Launch confirm"},
                                {"step": "Press Escape on the confirm dialog", "op": "press", "value": "Escape"},
                                {"step": "Chose false", "op": "verify_text", "value": "You chose: false"}])
    res = TestRunner(_pick_line("Launch"), wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     replan=0).run(page, "c", steps=steps)
    assert res.passed, res
    assert '"dismiss": true' in res.spec()


def test_folded_escape_still_presses_the_key_for_an_in_page_popup(page, site):
    steps = _fold_dialog_steps([{"step": "Open", "op": "open", "value": f"{site}/escmodal.html"},
                                {"step": "Click Open popup", "op": "click", "target": "Open popup"},
                                {"step": "Press Escape to close the popup", "op": "press", "value": "Escape"},
                                {"step": "Closed", "op": "verify_text", "value": "Closed with Escape"}])
    res = TestRunner(_pick_line("Open popup"), wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     replan=0).run(page, "c", steps=steps)
    assert res.passed, res
    js = res.spec()
    assert 'page.keyboard.press("Escape")' in js and "dialogAnswer =" not in js


def test_a_repair_that_clicks_again_to_answer_differently_is_kept(page, site):
    def llm(prompt):
        return json.dumps({"diagnosis": "the confirm was accepted; it must be dismissed", "decision": "steps",
                           "steps": [{"step": "Click Launch confirm", "op": "click", "target": "Launch confirm"},
                                     {"step": "Press Escape", "op": "press", "value": "Escape"},
                                     {"step": "Chose false", "op": "verify_text", "value": "You chose: false"}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/dialogs.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "Click Launch confirm", "op": "click", "target": "Launch confirm"},
             {"step": "Chose false", "op": "verify_text", "value": "You chose: false"}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step="Click Launch confirm", op="click", ok=True, info="", chosen_by="library", code=[], locator=None,
                key=r._key(steps[1])),
           dict(step="Chose false", op="verify_text", ok=False, info="not shown", chosen_by="-", code=[], locator=None,
                key="x")]
    new = r._replan(page, "Click Launch confirm and cancel it\nIt shows You chose: false", steps, 2, log,
                    "'You chose: false' is not shown", check=True)
    assert new and new[0]["op"] == "click" and new[0]["step"].endswith("and dismiss it"), new
    assert not any("already done" in e for e in r.events), r.events


def test_yes_in_a_dropdown_is_its_value_not_a_checkbox_state(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/yesdropdown.html"},
             {"step": "Select Yes for sports", "op": "select", "target": "Do you play sports? dropdown", "value": "Yes"},
             {"step": "The sports dropdown shows Yes", "op": "verify_value", "target": "Do you play sports? dropdown",
              "value": "Yes"},
             {"step": "Tick Newsletter", "op": "check", "target": "Newsletter checkbox"},
             {"step": "The Newsletter checkbox is selected", "op": "verify_value", "target": "Newsletter checkbox",
              "value": "selected"}]
    res = TestRunner(_pick_line("sports"), wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     replan=0).run(page, "c", steps=steps)
    assert res.passed, res
    js = res.spec()
    assert "toBeChecked" in js and js.count("toBeChecked") == 1


def test_a_scope_in_the_target_is_not_taken_for_the_name():
    assert _scope_split("Address field of the Signing up is easy! form") == ("Address field", "of the Signing up is easy! form")  # noqa: E501
    assert _scope_split("Terms of Service link") == ("Terms of Service link", "")
    assert _scope_split("Delete button in the row of Bob")[0] == "Delete button"


def test_a_form_scoped_field_is_found_not_called_missing(page, site):
    r = TestRunner(_pick_line("Address"), wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/twoforms.html")
    # the scope words are the planner's own ("Signing Up"), not the page's heading: they must not be taken for the name
    s = {"step": "Type 12 Main St in Address", "op": "type", "target": "Address field of the Signing Up Registration form",
         "value": "12 Main St"}
    hit, who = r.pick(page, s, "type")
    assert hit is not None, who
    assert "Address" in hit["doc"] or "ad" in hit["locator"], hit


def test_the_reasoning_calls_carry_the_system_prompt_and_the_choices_do_not():
    from elem_rank.runner import SYSTEM_PROMPT
    seen = []

    def with_system(prompt, system=None):
        seen.append(("kw", system))
        return "{}"
    r = TestRunner(with_system, validate=False)
    r.ask("Convert this", "plan")
    r.ask("Test step: which one?", "choose")
    assert seen == [("kw", SYSTEM_PROMPT), ("kw", None)]
    plain = []
    r = TestRunner(lambda p: plain.append(p) or "{}", validate=False)
    r.ask("Convert this", "plan")
    r.ask("Test step: which one?", "choose")
    assert plain[0].startswith("Convert this") and plain[0].endswith(SYSTEM_PROMPT) and plain[1] == "Test step: which one?"
    off = []
    TestRunner(lambda p: off.append(p) or "{}", validate=False, system=None).ask("Convert this", "plan")
    assert off == ["Convert this"]


def _choose(word):
    """An LLM that picks the listed element whose line has `word`, else the first one listed."""
    def llm(prompt):
        if prompt.startswith("Test step"):
            for line in prompt.splitlines():
                if word.lower() in line.lower() and line[:1].isdigit():
                    return line.split(".")[0]
            return "1"
        return "{}"
    return llm


def test_a_model_step_is_resolved_by_the_target_the_model_wrote(page, site):
    """The case says "Open the basket"; the page's basket is an icon button named only by its label. The repair's
    target names it; the runner must search by those words, not by the sentence (which ranks the Add to Basket buttons)."""
    r = TestRunner(_choose("shopping cart"), wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/iconbasket.html")
    s = {"step": "Open the basket", "op": "click", "target": "Show the shopping cart button in the header", "_model": True}
    hit, who = r.pick(page, s, "click")
    assert hit and "shopping cart" in hit["doc"].lower(), (hit, who)


def test_the_element_the_model_retargeted_to_is_used_even_when_the_words_do_not_rank_it(page, site):
    r = TestRunner(_choose("zzz"), wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/iconbasket.html")
    toggle = next(h for h in r.loc.find(page, "Open sidenav", max=8) if "sidenav" in h["doc"].lower())
    # a long page: the step's words rank 60 product links and buttons above an icon that has none of them
    page.evaluate("""() => { const m = document.querySelector('main');
        for (let i = 0; i < 60; i++) m.insertAdjacentHTML('beforeend',
            `<div><a href="#p${i}">Top bar icon ${i}</a><button>Icon at the top ${i}</button></div>`); }""")
    words = "bars icon at the top left"
    s = {"step": "Open the side menu", "op": "click", "target": words, "_pin": toggle["locator"], "_pin_hit": toggle,
         "_model": True}
    assert toggle["locator"] not in [h["locator"] for h in r.loc.find(page, words, max=40)]
    hit, who = r.pick(page, s, "click")
    assert who == "recovery" and hit["locator"] == toggle["locator"]


def test_a_click_with_no_visible_change_is_not_a_failure(page, site):
    """Clicking a text field only gives it the cursor: nothing on the page changes. That is not a failed click; the
    next steps decide (here: typing into it and posting)."""
    steps = [{"step": "Open", "op": "open", "value": f"{site}/commentbox.html"},
             {"step": "Click the comment field on the article", "op": "click", "target": "comment field on the article"},
             {"step": "Type Lovely read in the comment field", "op": "type", "target": "Write a comment...", "value": "Lovely read"},  # noqa: E501
             {"step": "Click Post Comment", "op": "click", "target": "Post Comment button"},
             {"step": "The comment is shown", "op": "verify_text", "value": "Lovely read"}]
    pick = _choose("comment")

    def llm(prompt):    # as in the real run: told the click "changed nothing", the model finds no other element
        return "0" if "changed nothing" in prompt else pick(prompt)
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False,
                     replan=0).run(page, "c", steps=steps)
    assert res.passed, res.log


def test_a_button_scoped_to_a_form_is_not_called_missing(page, site):
    """The gate "is the named thing on the page at all" must read the link's own name ("Terms"), not the place the
    planner adds ("of the Signing Up Registration form": words the page does not carry)."""
    r = TestRunner(_choose("Terms"), wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/twoforms.html")
    s = {"step": "Open the terms", "op": "click", "target": "Terms link of the Signing Up Registration form"}
    hit, who = r.pick(page, s, "click")
    assert hit is not None and "Terms" in hit["doc"], (hit, who)


def test_a_target_the_model_wrote_is_not_called_missing_on_a_name_match(page, site):
    """The model, having seen the page, calls the basket button "Show the shopping cart button (Trolley icon)": "Trolley"
    is its description, not a name the element carries. The model chooses; the runner does not say "not on the page"."""
    r = TestRunner(_choose("shopping cart"), wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/iconbasket.html")
    s = {"step": "Open the basket", "op": "click", "target": "Show the shopping cart button (Trolley icon)", "_model": True}
    hit, who = r.pick(page, s, "click")
    assert hit is not None and "shopping cart" in hit["doc"].lower(), (hit, who)
