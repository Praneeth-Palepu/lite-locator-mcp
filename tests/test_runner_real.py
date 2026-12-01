"""Fixes found by running larger cases on real sites: unnamed styled checkboxes, double click, kind words in a name,
icon glyphs in a button's name, and the state of a checkbox."""
import json

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps):
        self.steps = steps

    def __call__(self, prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner"):
            return json.dumps({"steps": []})
        return "1"


def why(res):
    return "\n".join(f"{x['op']} {x['ok']} {x['chosen_by']} {x['info'][:120]}" for x in res.log)


def go(page, site, name, steps, **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    r = TestRunner(LLM(steps), wait=2, settle=1.0, validate=False, **kw)
    return r, r.run(page, "case")


def add(*names):
    out = []
    for n in names:
        out += [{"step": f"Type {n}", "op": "type", "target": "new todo input", "value": n},
                {"step": "Press Enter", "op": "press", "value": "Enter"}]
    return out


def test_mark_done_ticks_the_checkbox_of_that_item(page, site):
    r, res = go(page, site, "todo.html", add("buy milk", "write report", "call mom") + [
        {"step": "Mark the report task as done", "op": "check", "target": "checkbox of the report task"},
        {"step": "Verify 2 items left", "op": "verify_text", "value": "2 items left"}])
    assert res.passed, why(res)
    assert page.locator("li", has_text="write report").locator("input.toggle").is_checked()
    assert not page.locator("li", has_text="call mom").locator("input.toggle").is_checked()


def test_double_click_edits_in_place(page, site):
    r, res = go(page, site, "todo.html", add("buy milk") + [
        {"step": "Double click buy milk", "op": "dblclick", "target": "buy milk task"},
        {"step": "Type buy oat milk", "op": "type", "target": "Edit todo input", "value": "buy oat milk"},
        {"step": "Press Enter", "op": "press", "value": "Enter"},
        {"step": "Verify buy oat milk", "op": "verify_text", "value": "buy oat milk"}])
    assert res.passed, why(res)
    assert any(".dblclick()" in x for x in res.lines)


def test_filter_link_is_accepted_by_its_name_alone(page, site):
    r, res = go(page, site, "todo.html", add("buy milk") + [
        {"step": "Click the All filter", "op": "click", "target": "All filter"}])
    assert res.passed, why(res)
    assert sum("click()" in x for x in res.lines) == 1


def test_checkbox_state_is_read_from_the_control(page, site):
    r, res = go(page, site, "todo.html", add("a one", "b two") + [
        {"step": "Tick the second checkbox", "op": "check", "target": "second checkbox"},
        {"step": "Verify the second checkbox is checked", "op": "verify_value", "target": "second checkbox",
         "value": "checked"},
        {"step": "Verify the first checkbox is not checked", "op": "verify_value", "target": "first checkbox",
         "value": "unchecked"}])
    assert res.passed, why(res)
    assert any("toBeChecked" in x for x in res.lines)


def test_icon_glyph_in_the_button_name_does_not_break_the_locator(page, site):
    r, res = go(page, site, "iconlogin.html", [
        {"step": "Type tom", "op": "type", "target": "username field", "value": "tom"},
        {"step": "Click the login button", "op": "click", "target": "login button"},
        {"step": "Verify secure area", "op": "verify_text", "value": "secure area"}])
    assert res.passed, why(res)


def test_text_only_in_a_removed_line_is_not_proof_it_is_shown(page, site):
    r, res = go(page, site, "todo.html", add("buy milk", "call mom") + [
        {"step": "Hover call mom", "op": "hover", "target": "call mom task"},
        {"step": "Delete call mom", "op": "click", "target": "delete button of call mom"},
        {"step": "Verify call mom is shown", "op": "verify_text", "value": "call mom"}], replan=0)
    assert not res.passed
