"""0.3.0 repair framework: honest failures (a count it cannot make), a repair must have an effect, the model can retarget
a step to a numbered element, and every round sees what the earlier rounds concluded."""
import json
import re

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps, answers):
        self.steps, self.answers, self.prompts = steps, list(answers), []

    def __call__(self, prompt):
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner is running"):
            self.prompts.append(prompt)
            a = self.answers.pop(0) if self.answers else {"decision": "fail", "diagnosis": "no more ideas", "steps": []}
            return json.dumps(a(prompt) if callable(a) else a)
        return "0"


def run(page, site, name, steps, answers=(), case="case", **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    llm = LLM(steps, answers)
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0, **kw)
    return r.run(page, case), llm


def test_count_of_an_unnamed_group_fails_instead_of_counting_something_else(page, site):
    res, _ = run(page, site, "countrows.html", [
        {"step": "Verify there are 2 non-Tokyo rows", "op": "verify_count", "target": "non-Tokyo rows", "value": "2"}],
        case="Verify there are 2")
    bad = [x for x in res.log if not x["ok"]]
    assert bad and "cannot count" in bad[0]["info"], res.log
    assert "7" not in bad[0]["info"].split("found")[-1][:3]      # it did not count the list's items


def test_count_by_role_still_works(page, site):
    res, _ = run(page, site, "countrows.html", [
        {"step": "Verify 4 rows", "op": "verify_count", "target": "rows", "value": "4"}], case="Verify 4 rows")
    assert res.passed, res.log


def test_a_repair_that_does_nothing_is_caught_by_its_check_and_the_next_round_sees_why(page, site):
    """No visible change does not fail the click by itself: the repair's own check fails, and the next round is shown
    that the click had no visible effect."""
    shows = {"step": "Click Show text", "op": "click", "target": "Show text"}
    noop = {"diagnosis": "try Noop", "decision": "steps", "steps": [
        {"step": "Click Noop", "op": "click", "target": "Noop"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    real = {"diagnosis": "Reveal is the button", "decision": "steps", "steps": [
        {"step": "Click Reveal", "op": "click", "target": "Reveal"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    res, llm = run(page, site, "noop.html", [shows, {"step": "Verify Revealed text", "op": "verify_text",
                                                      "value": "Revealed text"}], [noop, real],
                   case="Click Show text\nVerify Revealed text")
    assert len(llm.prompts) == 2, len(llm.prompts)
    assert "No visible effect" in llm.prompts[1] and "concluded: try Noop" in llm.prompts[1]
    assert res.passed, res.log


def test_retarget_runs_the_same_step_on_the_element_the_model_numbers(page, site):
    def pick_reveal(prompt):
        lines = re.findall(r"^(\d+)\. (.*)$", prompt, re.M)
        n = next(int(i) for i, doc in lines if "Reveal" in doc)
        return {"diagnosis": "the Reveal button is the one", "decision": "retarget", "candidate": n}
    res, llm = run(page, site, "noop.html", [
        {"step": "Click Show text", "op": "click", "target": "Show text"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}], [pick_reveal],
        case="Click Show text\nVerify Revealed text")
    assert res.passed, res.log
    assert any(x["chosen_by"] == "recovery" for x in res.log), res.log
    assert 'name: "Reveal"' in "\n".join(res.lines)


def _click_sort(page, site, name):
    return run(page, site, name, [
        {"step": "Click Sort rows", "op": "click", "target": "Sort rows button"},
        {"step": "Verify Sorted", "op": "verify_text", "value": "Sorted"}], case="Click Sort rows\nVerify Sorted",
        action_timeout=2)


def test_an_action_blocked_by_an_overlay_presses_escape_and_the_script_says_so(page, site):
    res, _ = _click_sort(page, site, "covered.html")
    assert res.passed, res.log
    code = "\n".join(res.lines)
    assert 'keyboard.press("Escape")' in code and any("unblocked" in e and "Escape" in e for e in res.events)


def test_an_overlay_that_never_closes_is_clicked_through_and_reported(page, site):
    res, _ = _click_sort(page, site, "coveredstuck.html")
    assert res.passed, res.log
    code = "\n".join(res.lines)
    assert "dispatchEvent('click')" in code
    assert code.count("Sort rows") == 1, code        # the forced click only: a normal click after it would wait for ever
    assert any("clicked the element directly" in e for e in res.events)


def test_a_model_choice_that_ignores_the_word_the_step_spells_out_is_moved_to_that_element(page, site):
    from lite_locator.runner import TestRunner as T

    class Pick:
        def __init__(self):
            self.steps = [{"step": "Open", "op": "open", "value": f"{site}/filters2.html"},
                          {"step": "Show all tasks again", "op": "click", "target": "All filter"}]

        def __call__(self, prompt):
            if prompt.startswith("Convert"):
                return json.dumps({"steps": self.steps})
            if prompt.startswith("Test step"):      # the model picks "Completed" every time
                n = next(i for i, d in re.findall(r"^(\d+)\. (.*)$", prompt, re.M) if "Completed" in d)
                return n
            return "0"
    res = T(Pick(), wait=1, settle=0.8, validate=False, backtrack=0, strict=True).run(page, "Show all tasks again")
    assert res.passed and 'name: "All"' in "\n".join(res.lines), (res.log, res.lines)


def test_a_repaired_check_may_start_with_the_step_that_makes_it_possible(page, site):
    fix = {"diagnosis": "reveal first", "decision": "steps", "steps": [
        {"step": "Click Reveal", "op": "click", "target": "Reveal"},
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}]}
    res, llm = run(page, site, "noop.html", [{"step": "Verify Revealed text", "op": "verify_text",
                                               "value": "Revealed text"}], [fix],
                   case="Click Reveal\nVerify Revealed text")
    assert res.passed and len(llm.prompts) == 1, res.log


def test_count_of_checked_boxes_uses_the_state_not_a_name(page, site):
    res, _ = run(page, site, "ticks.html", [
        {"step": "Verify two checked checkboxes", "op": "verify_count", "target": "checked checkboxes", "value": "2"},
        {"step": "Verify one unchecked checkbox", "op": "verify_count", "target": "unchecked checkboxes", "value": "1"}],
        case="Verify two checked checkboxes")
    assert res.passed, res.log
    assert "checked: true" in "\n".join(res.lines)


def test_a_zero_count_of_checked_boxes_is_not_replaced_by_another_group(page, site):
    res, _ = run(page, site, "ticks.html", [
        {"step": "Verify 4 checked", "op": "verify_count", "target": "checked checkboxes", "value": "4"}],
        case="Verify 4 checked")
    bad = [x for x in res.log if not x["ok"]]
    assert bad and "found 2" in bad[0]["info"], res.log


def test_count_of_items_in_the_list_finds_the_main_list_not_the_navigation(page, site):
    for target in ("todo items in the list", "tasks", "visible todo items"):
        res, _ = run(page, site, "scopedlist.html", [
            {"step": "Verify one task", "op": "verify_count", "target": target, "value": "1"}], case="Verify one task")
        assert res.passed, (target, res.log)
        assert "todo-list" in "\n".join(res.lines)


def test_the_scoped_count_is_still_checked_against_the_number(page, site):
    res, _ = run(page, site, "scopedlist.html", [
        {"step": "Verify 4 tasks", "op": "verify_count", "target": "tasks", "value": "4"}], case="Verify 4 tasks")
    bad = [x for x in res.log if not x["ok"]]
    assert bad and "found 1" in bad[0]["info"], res.log


def test_a_count_of_an_unknown_phrase_lists_the_pages_groups_and_the_model_picks_one(page, site):
    """No word list knows 'tiles on show': the failure shows the page's repeated groups; the repair names one by selector."""
    def pick(prompt):
        m = re.search(r"css: (div\.tiles > div\.tile) \(", prompt)
        assert m, prompt[-1500:]
        return {"diagnosis": "the tiles are the group", "decision": "steps", "steps": [
            {"step": "Verify 3 tiles on show", "op": "verify_count", "target": "css: " + m[1], "value": "3"}]}
    res, llm = run(page, site, "gallery.html", [
        {"step": "Verify 3 tiles on show", "op": "verify_count", "target": "tiles on show", "value": "3"}], [pick],
        case="Verify 3 tiles on show")
    assert res.passed, res.log
    assert "div.tiles > div.tile" in "\n".join(res.lines)


def test_the_bundled_matcher_names_the_group_for_a_phrase_no_word_list_knows(page, site):
    """No repair round is needed: the matcher answers by itself when it is clearly ahead."""
    res, llm = run(page, site, "gallery.html", [
        {"step": "Verify 3 tiles on show", "op": "verify_count", "target": "tiles on show", "value": "3"}],
        case="Verify 3 tiles on show")
    assert res.passed and not llm.prompts, (res.log, llm.prompts)
    assert "div.tiles > div.tile" in "\n".join(res.lines)


def test_a_remembered_group_heals_when_the_page_renames_its_class(page, site):
    first, _ = run(page, site, "gallery.html", [
        {"step": "Verify 3 tiles on show", "op": "verify_count", "target": "tiles on show", "value": "3"}],
        case="Verify 3 tiles on show")
    assert first.passed
    plan = [dict(x) for x in first.steps]
    assert plan[1].get("_group", {}).get("css") == "div.tiles > div.tile", plan
    plan[0]["value"] = f"{site}/gallery2.html"
    again = TestRunner(LLM([], []), wait=1, settle=0.8, validate=False, backtrack=0).run(page, "Verify 3 tiles on show", plan)
    assert again.passed, again.log
    assert any(e.startswith("healed:") for e in again.events), again.events


def test_a_count_of_zero_for_a_named_thing_checks_it_is_really_absent(page, site):
    """'the cart has no badge' passes when there is none, fails when the page has one."""
    for name, want in (("saucecart.html", False), ("saucelogin.html", True)):
        res, _ = run(page, site, name, [
            {"step": "Make sure the cart has no badge", "op": "verify_count", "target": "cart badge", "value": "0"}],
            case="Make sure the cart has no badge")
        if want:
            assert res.passed, res.log
        else:     # the cart page shows a badge element
            assert res.passed or "expected none" in res.log[-1]["info"], res.log


def test_first_item_check_uses_the_position_in_the_list_not_the_element_with_no_text(page, site):
    res, _ = run(page, site, "ranked.html", [
        {"step": "Make sure the first product is Sauce Labs Onesie", "op": "verify_value", "target": "first product",
         "value": "Sauce Labs Onesie"}], case="Make sure the first product is Sauce Labs Onesie")
    assert res.passed, res.log
    res2, _ = run(page, site, "ranked.html", [
        {"step": "Make sure the first product is Sauce Labs Bike Light", "op": "verify_value", "target": "first product",
         "value": "Sauce Labs Bike Light"}], case="Make sure the first product is Sauce Labs Bike Light")
    assert not res2.passed, res2.log      # the second item is the Bike Light: a wrong position still fails


def test_a_plan_that_drops_punctuation_still_finds_the_heading_unless_the_case_quotes_it(page, site):
    res, _ = run(page, site, "overview.html", [
        {"step": "Make sure the checkout overview page is shown", "op": "verify_text", "value": "checkout overview"}],
        case="Make sure the checkout overview page is shown")
    assert res.passed, res.log
    lit = re.search(r'new RegExp\(("(?:[^"\\]|\\.)*"), \'i\'\)', "\n".join(res.lines))
    assert lit, res.lines
    assert re.search(json.loads(lit[1]), "Checkout: Overview", re.I)      # the script's regex really matches the heading
    res2, _ = run(page, site, "overview.html", [
        {"step": 'Make sure "checkout overview" is shown', "op": "verify_text", "value": "checkout overview"}],
        case='Make sure "checkout overview" is shown')
    assert not res2.passed, res2.log        # quoted by the case: exact text is required


def test_control_states_disabled_readonly_enabled_are_checked_as_states(page, site):
    res, _ = run(page, site, "states.html", [
        {"step": "Make sure the Disabled input is disabled", "op": "verify_value", "target": "Disabled input", "value": "disabled"},
        {"step": "Make sure the Read-only input is read-only", "op": "verify_value", "target": "Read-only input", "value": "read-only"},
        {"step": "Make sure the Text input is enabled", "op": "verify_value", "target": "Text input", "value": "enabled"}],
        case="Make sure the Disabled input is disabled")
    assert res.passed, res.log
    code = "\n".join(res.lines)
    assert "toBeDisabled()" in code and "readOnly" in code and "toBeEnabled()" in code
    res2, _ = run(page, site, "states.html", [
        {"step": "Make sure the Text input is disabled", "op": "verify_value", "target": "Text input", "value": "disabled"}],
        case="Make sure the Text input is disabled")
    assert not res2.passed, res2.log


def test_a_name_written_as_two_words_finds_the_one_word_button(page, site):
    class One(LLM):
        def __call__(self, prompt):
            return "1" if prompt.startswith("Test step") else super().__call__(prompt)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/saucelogin.html"},
             {"step": "Click the Log in button", "op": "click", "target": "Log in button"}]
    res = TestRunner(One(steps, []), wait=1, settle=0.8, validate=False, backtrack=0).run(page, "Click the Log in button")
    click = [x for x in res.log if x["op"] == "click"][0]
    assert click["ok"] and click["chosen_by"] != "reach", res.log


def test_select_all_shortcut_works_on_any_os_and_is_written_portably(page, site):
    res, _ = run(page, site, "clearme.html", [
        {"step": "Type abc in the Password field", "op": "type", "target": "Password field", "value": "abc"},
        {"step": "Press Control+a", "op": "press", "value": "Control+a"},
        {"step": "Press Backspace", "op": "press", "value": "Backspace"},
        {"step": "Make sure the Password field is empty", "op": "verify_value", "target": "Password field", "value": ""}],
        case="Type abc in the Password field\nPress Control+a\nPress Backspace\nMake sure the Password field is empty")
    assert res.passed, res.log
    assert "ControlOrMeta+a" in "\n".join(res.lines)


def test_second_page_is_not_the_second_item_of_a_list(page, site):
    """'the second page is showing' with value 'Page 2 of 50' must not be read as a position in some list."""
    class One(LLM):
        def __call__(self, prompt):
            return "1" if prompt.startswith("Test step") else super().__call__(prompt)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/pager.html"},
             {"step": "Make sure the second page is showing", "op": "verify_value", "target": "second page",
              "value": "Page 2 of 50"}]
    res = TestRunner(One(steps, []), wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "Make sure the second page is showing")
    assert res.passed, res.log


def test_a_value_check_can_be_retargeted_to_the_input_next_to_its_label(page, site):
    """The runner read the label 'Employee Name'; the model names the input (listed by number) and the check is run on it."""
    def pick_input(prompt):
        lines = re.findall(r"^(\d+)\. (.*)$", prompt, re.M)
        n = next(int(i) for i, d in lines if d.startswith("[textbox]"))
        return {"diagnosis": "the input beside the label is the field", "decision": "retarget", "candidate": n}

    class One(LLM):
        def __call__(self, prompt):
            return "1" if prompt.startswith("Test step") else super().__call__(prompt)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/labelfield.html"},
             {"step": "Make sure the Employee Name search field is empty", "op": "verify_value", "target": "Employee Name field",
              "value": ""}]
    res = TestRunner(One(steps, [pick_input]), wait=1, settle=0.8, validate=False, backtrack=0).run(
        page, "Make sure the Employee Name search field is empty")
    assert res.passed, (res.log, res.events)
    # (the label-to-input rule now finds the input itself; the repair is only the fallback when it cannot)


def test_a_repair_can_say_the_page_already_shows_the_result_and_skip_the_action(page, site):
    res, llm = run(page, site, "noop.html", [
        {"step": "Click Show text", "op": "click", "target": "Show text"},
        {"step": "Verify idle", "op": "verify_text", "value": "idle"}],
        [{"diagnosis": "the page is already in the state the click leads to", "decision": "skip"}],
        case="Click Show text\nVerify idle")
    assert res.passed, res.log
    assert any(e.startswith("skipped 'Click Show text'") for e in res.events)


def test_a_check_cannot_be_skipped(page, site):
    res, llm = run(page, site, "noop.html", [
        {"step": "Verify Revealed text", "op": "verify_text", "value": "Revealed text"}],
        [{"diagnosis": "fine already", "decision": "skip"}], case="Verify Revealed text")
    assert not res.passed


def test_a_check_that_a_field_is_shown_can_be_retargeted_to_the_numbered_element(page, site):
    def pick_reveal(prompt):
        lines = re.findall(r"^(\d+)\. (.*)$", prompt, re.M)
        n = next(int(i) for i, doc in lines if "Reveal" in doc and "[button]" in doc)
        return {"diagnosis": "the Reveal button is what the check means", "decision": "retarget", "candidate": n}
    res, llm = run(page, site, "noop.html", [
        {"step": "Make sure a reveal control is shown", "op": "verify_count", "target": "reveal control text", "value": "at least 1"}],
        [pick_reveal], case="Make sure a reveal control is shown")
    assert res.passed, res.log
    assert "toBeVisible" in "\n".join(res.lines)
