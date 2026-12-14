"""A step that says how to answer a browser dialog ("and dismiss it", "type Zed then accept") is answered that way,
in the run and in the exported script."""
from elem_rank.runner import TestRunner, _dialog_answer


def test_the_sentence_names_the_answer():
    assert _dialog_answer("Click Launch confirm and dismiss it") == ("dismiss", None)
    assert _dialog_answer("Click Launch prompt and type Zed then accept") == ("accept", "Zed")
    assert _dialog_answer("Click Launch confirm") is None
    assert _dialog_answer("Click the Cancel button") is None


def _llm(prompt):
    if prompt.startswith("Test step"):
        for line in prompt.splitlines():
            if "Launch" in line and line[:1].isdigit():
                return line.split(".")[0]
        return "0"
    return "{}"


def test_dismiss_and_typed_answers_reach_the_page_and_the_script(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/dialogs.html"},
             {"step": "Click Launch confirm and dismiss it", "op": "click", "target": "Launch confirm"},
             {"step": "Chose false", "op": "verify_text", "value": "You chose: false"},
             {"step": "Click Launch prompt and type Zed then accept", "op": "click", "target": "Launch prompt"},
             {"step": "Typed", "op": "verify_text", "value": "You typed: Zed"}]
    res = TestRunner(_llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False).run(page, "c", steps=steps)
    assert res.passed, res
    js = res.spec()
    assert 'dialogAnswer = {"dismiss": true, "text": null}' in js and '"text": "Zed"' in js


def test_dialog_steps_the_planner_wrote_fold_into_the_click_that_opened_them():
    from elem_rank.runner import _fold_dialog_steps
    c = lambda t, tg: {"step": t, "op": "click", "target": tg}      # noqa: E731
    steps = [c("Click Launch alert", "Launch alert button"), c("Accept the alert", "OK button of the alert dialog"),
             c("Click Launch confirm", "Launch confirm button"),
             c("Dismiss the confirm dialog", "Cancel button of the confirm dialog"),
             c("Click Launch prompt", "Launch prompt button"),
             {"step": "Type Zed in the prompt dialog", "op": "type", "target": "text field of the prompt dialog", "value": "Zed"},  # noqa: E501
             c("Accept the prompt dialog", "OK button of the prompt dialog"),
             c("Click Launch modal", "Launch modal button"), c("Click Close", "Close button")]
    out = _fold_dialog_steps(steps)
    got = [x["step"] for x in out if not x.get("_answers_dialog")]
    assert got == ["Click Launch alert", "Click Launch confirm and dismiss it",
                   "Click Launch prompt and type Zed then accept", "Click Launch modal", "Click Close"]
    # 0.3.6: the answering steps stay in the plan (marked), for a popup that turns out to be drawn in the page
    assert [x["step"] for x in out if x.get("_answers_dialog")] == [
        "Accept the alert", "Dismiss the confirm dialog", "Type Zed in the prompt dialog", "Accept the prompt dialog"]
    assert not any("_typed" in x for x in out)


def test_select_with_a_radio_caption_as_value_checks_that_radio(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/radioselect.html"},
             {"step": "Select College as the highest level of education", "op": "select",
              "target": "highest level of education", "value": "College"},
             {"step": "Picked", "op": "verify_text", "value": "Picked c"}]

    def llm(prompt):
        if prompt.startswith("Test step"):
            for line in prompt.splitlines():
                if "College" in line and line[:1].isdigit():
                    return line.split(".")[0]
            return "0"
        return "{}"
    res = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, restart=False, replan=0).run(page, "c", steps=steps)  # noqa: E501
    assert res.passed, res
