"""0.3.6, three generic fixes found by reviewing exported scripts:
1. a popup drawn inside the page (an offer, a notice) is answered by clicking it, even when the planner wrote it like a
   browser dialog; a real browser dialog is still answered by the click that opened it;
2. a check of exact texts in named elements is written as plain toHaveText lines, not as page.evaluate code;
3. only visible text names a card: a hidden caption (shown on hover) never scopes a locator, so an element is not found
   through the result the test expects to see afterwards."""
import json
import os
import subprocess

import pytest

from elem_rank.runner import TestRunner, _fold_dialog_steps

from test_conditions_035 import REPLAY, _node_ready, checker


def _picker(*words, **by_step):
    """A chooser that picks the first shortlist line holding a word: by_step maps a word of the step to the line's word
    (Decline="No thanks"); else the first of `words` found in the step."""
    def llm(prompt):
        if prompt.startswith("Test step"):
            head = prompt.splitlines()[0]
            word = next((v for k, v in by_step.items() if k.lower() in head.lower()), None) or \
                next((w for w in words if w.lower() in head.lower()), None)
            for line in prompt.splitlines()[1:]:
                if word and word in line and line[:1].isdigit():
                    return line.split(".")[0]
            return "0"
        return "{}"
    return llm


def _run(page, steps, llm, **kw):
    return TestRunner(llm, wait=1, settle=0.6, validate=False, backtrack=0, restart=False, replan=0,
                      script_check=False, **kw).run(page, "c", steps=steps)


# 1. in-page popups ----------------------------------------------------------------------------------------------------

def _offer_steps(site, answer):
    return _fold_dialog_steps([{"step": "Open", "op": "open", "value": f"{site}/offer.html"},
                               {"step": "Click Add coffee", "op": "click", "target": "Add coffee button"},
                               answer,
                               {"step": "Declined", "op": "verify_text", "value": "Offer declined"}])


def test_a_decline_step_the_planner_wrote_as_a_dialog_clicks_the_in_page_popup(page, site):
    steps = _offer_steps(site, {"step": "Decline the offer pop-up", "op": "click",
                                "target": "No thanks button of the offer pop-up"})
    assert len(steps) == 4 and steps[2].get("_answers_dialog")          # kept in the plan, not folded away
    res = _run(page, steps, _picker("Add coffee", Decline="No thanks"))
    assert res.passed, res.log
    js = res.spec()
    assert "No thanks" in js and "dialogAnswer = {\"dismiss\": true" not in js.split("No thanks")[1]


def test_a_real_browser_dialog_is_still_answered_by_the_click_that_opened_it(page, site):
    steps = _fold_dialog_steps([{"step": "Open", "op": "open", "value": f"{site}/offer.html"},
                                {"step": "Click Remove coffee", "op": "click", "target": "Remove coffee button"},
                                {"step": "Cancel the confirm dialog", "op": "click",
                                 "target": "Cancel button of the dialog"},
                                {"step": "Cancelled", "op": "verify_text", "value": "Cancelled"}])
    res = _run(page, steps, _picker("Remove coffee"))
    assert res.passed, res.log
    assert res.log[2]["info"].startswith("answered in the browser dialog"), res.log[2]
    js = res.spec()
    assert '"dismiss": true' in js and "Cancel button" not in js


def test_typed_answer_and_accept_both_ride_on_the_opening_click(page, site):
    steps = _fold_dialog_steps([{"step": "Open", "op": "open", "value": f"{site}/dialogs.html"},
                                {"step": "Click Launch prompt", "op": "click", "target": "Launch prompt button"},
                                {"step": "Type Zed in the prompt dialog", "op": "type", "value": "Zed",
                                 "target": "text field of the prompt dialog"},
                                {"step": "Accept the prompt dialog", "op": "click", "target": "OK of the prompt dialog"},
                                {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"}])
    assert steps[1]["step"] == "Click Launch prompt and type Zed then accept"
    res = _run(page, steps, _picker("Launch prompt"))
    assert res.passed, res.log
    assert all(x["info"].startswith("answered in the browser dialog") for x in res.log[2:4]), res.log


# 2. readable checks ---------------------------------------------------------------------------------------------------

FIRST_ROW = {"kind": "texts", "checks": [{"css": "#t1 tbody tr:first-child td:nth-child(1)", "text": "Bach"},
                                         {"css": "#t1 tbody tr:first-child td:nth-child(2)", "text": "Frank"}]}


def _cond(site, want):
    return [{"step": "Open", "op": "open", "value": f"{site}/people.html"},
            {"step": want, "op": "verify_condition", "target": "Example 1", "value": want}]


def test_an_exact_text_check_is_written_as_plain_to_have_text(page, site):
    seen = []
    res = _run(page, _cond(site, "the first row is Bach, Frank"), checker(FIRST_ROW, seen=seen))
    assert res.passed, res.log
    assert '"kind": "texts"' in seen[0]                                   # the model was offered the plain form
    js = res.spec()
    assert "toHaveText('Bach')" in js.replace('"', "'") and "page.evaluate" not in js


def test_a_wrong_text_is_told_to_the_model_and_can_fail(page, site):
    wrong = {"kind": "texts", "checks": [{"css": "#t1 tbody tr:first-child td:nth-child(1)", "text": "Smith"}]}
    seen = []
    res = _run(page, _cond(site, "the first row is Smith, John"),
               checker(wrong, {"kind": "fails", "why": "the first row is Bach, Frank"}, seen=seen))
    assert not res.passed
    assert "shows 'Bach', not 'Smith'" in seen[1]
    assert "Bach, Frank" in res.log[-1]["info"]


def test_a_selector_matching_several_elements_is_not_a_check(page, site):
    vague = {"kind": "texts", "checks": [{"css": "tbody tr:first-child td:nth-child(1)", "text": "Bach"}]}
    seen = []
    res = _run(page, _cond(site, "the first row is Bach"), checker(vague, FIRST_ROW, seen=seen))
    assert res.passed, res.log
    assert "matches 2 visible elements, not one" in seen[1]


def test_a_replay_reuses_the_text_check_without_asking(page, site):
    seen = []
    steps = _cond(site, "the first row is Bach, Frank")
    r = TestRunner(checker(FIRST_ROW, seen=seen), wait=1, settle=0.6, validate=False, backtrack=0, restart=False,
                   replan=0, script_check=False)
    assert r.run(page, "c", steps=steps).passed
    res = r.run(page, "c", steps=steps)
    assert res.passed and len(seen) == 1 and res.log[-1]["chosen_by"] == "recovery"


@pytest.mark.skipif(not _node_ready(REPLAY), reason="no Node Playwright")
def test_the_exported_text_check_passes_and_fails_on_its_own(page, site):
    res = _run(page, _cond(site, "the first row is Bach, Frank"), checker(FIRST_ROW))
    ok_js = res.spec("first row")
    bad_js = ok_js.replace("'Frank'", "'Jason'").replace('"Frank"', '"Jason"')
    assert ok_js != bad_js
    for name, js, want in (("ok", ok_js, 0), ("bad", bad_js, 1)):
        f = os.path.join(REPLAY, f"fix036_{name}.spec.js")
        open(f, "w").write(js)
        try:
            p = subprocess.run(["npx", "playwright", "test", os.path.basename(f), "--reporter=line", "--timeout=30000"],  # noqa: S603,S607
                               cwd=REPLAY, capture_output=True, text=True, timeout=180)
        finally:
            os.remove(f)
        assert (p.returncode != 0) == bool(want), (name, p.stdout[-800:])


# 3. hidden text never names a card ------------------------------------------------------------------------------------

def test_a_hidden_caption_does_not_scope_the_hover(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/avatars.html"},
             {"step": "Hover over the first user picture", "op": "hover", "target": "first user picture"},
             {"step": "name: user1 is shown", "op": "verify_text", "value": "name: user1"}]
    res = _run(page, steps, _picker(picture="User Avatar"))
    assert res.passed, res.log
    hover = next(x for x in res.spec().splitlines() if ".hover()" in x)
    assert "user1" not in hover and "hasText" not in hover, hover


def test_extract_names_cards_only_by_visible_text(page, site):
    from elem_rank.locate import JS
    page.goto(f"{site}/avatars.html")
    out = page.evaluate(JS, 400)
    imgs = [e for e in out["elements"] if e.get("name") == "User Avatar"]
    assert len(imgs) == 3 and not any("user" in (e.get("card") or "") for e in imgs), imgs


def test_fold_keeps_answering_steps_in_order():
    c = lambda t, tg: {"step": t, "op": "click", "target": tg}      # noqa: E731
    got = _fold_dialog_steps([c("Click Add", "Add"), c("Decline the offer popup", "No thanks in the popup"),
                              c("Click Next", "Next")])
    assert [x["step"] for x in got] == ["Click Add and dismiss it", "Decline the offer popup", "Click Next"]
    assert [bool(x.get("_answers_dialog")) for x in got] == [False, True, False]
    assert json.dumps(got)          # still plain data (saved in memory files)


# 4. a conditional step whose popup comes later --------------------------------------------------------------------------

def test_a_skipped_if_shown_step_runs_when_a_later_action_brings_its_popup(page, site):
    """The decline step comes before the action that brings the offer (as a repair wrote it): skipped at its turn, it
    runs right after the third item is added, before the next check."""
    steps = [{"step": "Open", "op": "open", "value": f"{site}/lateoffer.html"},
             {"step": "Add Tea", "op": "click", "target": "Add Tea"},
             {"step": "Add Latte", "op": "click", "target": "Add Latte"},
             {"step": "Decline the extra Mocha offer if it is shown", "op": "click", "target": "Nah button",
              "if_text": "extra Mocha"},
             {"step": "Add Mocha", "op": "click", "target": "Add Mocha"},
             {"step": "Cart has 3", "op": "verify_text", "value": "cart (3)"},
             {"step": "Declined", "op": "verify_text", "value": "Offer declined"}]
    res = _run(page, steps, _picker("Add Tea", "Add Latte", "Add Mocha", Decline="Nah"))
    assert res.passed, res.log
    assert [x["step"] for x in res.log].count("Decline the extra Mocha offer if it is shown") == 2   # skipped, then ran
    js = res.spec()
    assert js.index("Add Mocha") < js.index("Nah, skip") < js.index("Offer declined")


def test_a_skipped_if_shown_step_stops_watching_at_the_next_check(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/lateoffer.html"},
             {"step": "Decline the extra Mocha offer if it is shown", "op": "click", "target": "Nah button",
              "if_text": "extra Mocha"},
             {"step": "Nothing yet", "op": "verify_text", "value": "cart (0)"},
             {"step": "Add Tea", "op": "click", "target": "Add Tea"},
             {"step": "Add Latte", "op": "click", "target": "Add Latte"},
             {"step": "Add Mocha", "op": "click", "target": "Add Mocha"},
             {"step": "Offer still open", "op": "verify_text", "value": "No answer yet"}]
    res = _run(page, steps, _picker("Add Tea", "Add Latte", "Add Mocha", Decline="Nah"))
    assert res.passed, res.log
    assert "Nah, skip" not in res.spec()


def test_an_answering_click_never_opens_a_dialog_itself():
    c = lambda t, tg: {"step": t, "op": "click", "target": tg}      # noqa: E731
    got = _fold_dialog_steps([c("Add a Mocha and dismiss it", "Mocha cup"), c("Dismiss it", "close of the pop-up"),
                              c("Decline the promotion pop-up", "Nah button of the pop-up")])
    assert [x["step"] for x in got][1] == "Dismiss it"


def test_a_check_asked_for_twice_in_a_row_is_written_once(page, site):
    want = "the first row is Bach, Frank"
    steps = _cond(site, want) + [{"step": want, "op": "verify_condition", "target": "Example 1", "value": want}]
    res = _run(page, steps, checker(FIRST_ROW, FIRST_ROW))
    assert res.passed, res.log
    assert res.spec().count(f"// check: {want}") == 1
