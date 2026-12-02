"""TestRunner operations beyond click / type / verify: hover, scroll, upload, drag, wait, verify_count."""
import json
import re

from lite_locator.runner import TestRunner


class FakeLLM:
    def __init__(self, steps, choice="1"):
        self.steps, self.choice, self.prompts = steps, choice, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return json.dumps({"steps": self.steps}) if prompt.startswith("Convert") else self.choice


def run(page, site, steps, **kw):
    def fill(s):
        s = dict(s, step=s["step"].format(site=site))
        if isinstance(s.get("value"), str):
            s["value"] = s["value"].format(site=site)
        return s
    steps = [fill(s) for s in [{"step": "Open {site}/ext.html", "op": "open", "value": "{site}/ext.html"}] + steps]
    return TestRunner(FakeLLM(steps), wait=2, **kw).run(page, "case")


def why(res):
    return "\n".join(f"{x['op']} {x['ok']} {x['chosen_by']} {x['info'][:150]}" for x in res.log)


def test_hover_opens_a_menu_then_click(page, site):
    res = run(page, site, [
        {"step": "Hover over Products", "op": "hover", "target": "Products button"},
        {"step": "Click Tools", "op": "click", "target": "Tools link"},
        {"step": "Verify Tools chosen", "op": "verify_text", "value": "Tools chosen"}])
    assert res.passed, why(res)
    assert ".hover();" in "\n".join(res.lines)


def test_scroll_to_element_and_page(page, site):
    res = run(page, site, [
        {"step": "Scroll to the Load more button", "op": "scroll", "target": "Load more button"},
        {"step": "Click Load more", "op": "click", "target": "Load more button"},
        {"step": "Verify Loaded more results", "op": "verify_text", "value": "Loaded more results"},
        {"step": "Scroll to the top", "op": "scroll", "value": "top"}])
    assert res.passed, why(res)
    assert "scrollIntoViewIfNeeded" in "\n".join(res.lines) and page.evaluate("window.scrollY") == 0


def test_upload_to_a_file_field(page, site, tmp_path):
    f = tmp_path / "cv.pdf"
    f.write_bytes(b"%PDF-1.4")
    res = run(page, site, [
        {"step": "Upload the resume", "op": "upload", "target": "resume field", "value": str(f)},
        {"step": "Verify File: cv.pdf", "op": "verify_text", "value": "File: cv.pdf"}])
    assert res.passed, why(res)
    assert "setInputFiles" in "\n".join(res.lines)


def test_upload_without_a_file_field_fails_clearly(page, site):
    page.goto(f"{site}/shop.html")
    steps = [{"step": "Upload x", "op": "upload", "target": "file", "value": "/tmp/x.txt"}]
    res = TestRunner(FakeLLM(steps)).run(page, "case")
    assert not res.passed and "no file field" in res.log[0]["info"]


def test_drag_and_drop(page, site):
    res = run(page, site, [
        {"step": "Drag Card A to the Done column", "op": "drag", "target": "Card A", "value": "Done column"},
        {"step": "Verify Dropped: Card A", "op": "verify_text", "value": "Dropped: Card A"}])
    assert res.passed, why(res)
    assert "dragTo" in "\n".join(res.lines)


def test_wait_for_seconds_and_for_text(page, site):
    res = run(page, site, [
        {"step": "Click Start export", "op": "click", "target": "Start export button"},
        {"step": "Wait for Export ready", "op": "wait", "value": "Export ready"},
        {"step": "Wait 1 second", "op": "wait", "value": "1"}])
    assert res.passed, why(res)


def test_wait_for_text_that_never_comes_fails(page, site):
    runner = TestRunner(FakeLLM([{"step": "Wait for Never", "op": "wait", "value": "Never shows"}]))
    runner.wait_text = 0.6      # keep the test fast
    page.goto(f"{site}/ext.html")
    res = runner.run(page, "case")
    assert not res.passed and "did not appear" in res.log[0]["info"]


def test_verify_count_variants(page, site):
    res = run(page, site, [
        {"step": "Verify 4 list items", "op": "verify_count", "target": "list items", "value": "4"},
        {"step": "Verify at least 3 list items", "op": "verify_count", "target": "list items", "value": "at least 3"},
        {"step": "Verify at most 5 list items", "op": "verify_count", "target": "list items", "value": "at most 5"},
        {"step": "Verify 4 list items again", "op": "verify_count", "target": "list items", "value": 4},
        {"step": "Verify 1 Item 2", "op": "verify_count", "target": "Item 2", "value": "1"}])
    assert res.passed, why(res)
    bad = run(page, site, [{"step": "Verify 7 list items", "op": "verify_count", "target": "list items", "value": "7"}])
    assert not bad.passed and "found 4" in bad.log[-1]["info"]


def test_plan_prompt_lists_the_new_ops():
    llm = FakeLLM([])
    TestRunner(llm).plan("1. x")
    p = llm.prompts[0]
    assert all(w in p for w in ("hover(", "scroll(", "upload(", "drag(", "wait(", "verify_count("))


def _tabs(page, site, steps):
    s0 = [{"step": "Open {site}/tabs.html", "op": "open", "value": "{site}/tabs.html"}]
    steps = [dict(x, step=x["step"].format(site=site)) for x in s0 + steps]
    steps[0]["value"] = f"{site}/tabs.html"
    return TestRunner(FakeLLM(steps), wait=2).run(page, "case")


def test_link_opening_a_new_tab_is_followed(page, site):
    res = _tabs(page, site, [
        {"step": "Click Open the report", "op": "click", "target": "Open the report link"},
        {"step": "Verify Quarterly report", "op": "verify_text", "value": "Quarterly report"},
        {"step": "Switch to the first tab", "op": "switch_tab", "value": "first"},
        {"step": "Verify Home page", "op": "verify_text", "value": "Home page"},
        {"step": "Switch to the tab titled Report", "op": "switch_tab", "value": "report"},
        {"step": "Close the tab", "op": "close_tab"},
        {"step": "Verify Home page again", "op": "verify_text", "value": "Home page"}])
    assert res.passed, why(res)
    code = "\n".join(res.lines)
    assert "waitForEvent('popup')" in code and "page = await popupPromise" in code
    assert "await page.close();" in code and "pages()[0]" in code
    assert len(page.context.pages) == 1          # the report tab was closed


def test_window_open_button_is_followed(page, site):
    res = _tabs(page, site, [
        {"step": "Click Open report in popup", "op": "click", "target": "Open report in popup button"},
        {"step": "Verify Report body text", "op": "verify_text", "value": "Report body text"}])
    assert res.passed, why(res)


def test_switch_to_a_missing_tab_fails_clearly(page, site):
    res = _tabs(page, site, [{"step": "Switch to the Invoice tab", "op": "switch_tab", "value": "invoice"}])
    assert not res.passed and "no open tab matches" in res.log[-1]["info"]
    only = _tabs(page, site, [{"step": "Close the tab", "op": "close_tab"}])
    assert not only.passed and "only tab" in only.log[-1]["info"]


def _page(page, site, name, steps):
    first = {"step": f"Open {site}/{name}", "op": "open", "value": f"{site}/{name}"}
    return TestRunner(FakeLLM([first] + steps), wait=3).run(page, "case " + " ".join(str(s.get("value")) for s in steps))


def test_element_inside_an_iframe(page, site):
    res = _page(page, site, "frames.html", [
        {"step": "Type 4242 in the card number field", "op": "type", "target": "card number field", "value": "4242"},
        {"step": "Click Pay now", "op": "click", "target": "Pay now button"},
        {"step": "Verify Payment accepted 4242", "op": "verify_text", "value": "Payment accepted 4242"}])
    assert res.passed, why(res)
    code = "\n".join(res.lines)
    assert 'frameLocator("#pay")' in code            # the script reaches into the frame
    assert code.count("frameLocator") >= 3           # type, click, and the text check


def test_main_page_element_still_found_next_to_frames(page, site):
    res = _page(page, site, "frames.html", [
        {"step": "Click Place order on main", "op": "click", "target": "Place order on main button"},
        {"step": "Verify Main page button clicked", "op": "verify_text", "value": "Main page button clicked"}])
    assert res.passed, why(res)
    assert "frameLocator" not in "\n".join(res.lines)


def test_nested_iframes(page, site):
    res = _page(page, site, "frames.html", [
        {"step": "Click Apply voucher", "op": "click", "target": "Apply voucher button"},
        {"step": "Verify Voucher applied", "op": "verify_text", "value": "Voucher applied"}])
    assert res.passed, why(res)
    assert 'frameLocator("iframe[name=\\"ads\\"]").frameLocator(' in "\n".join(res.lines)


def test_verify_absent_looks_in_frames_too(page, site):
    res = _page(page, site, "frames.html", [
        {"step": "Verify Payment accepted is not shown", "op": "verify_absent", "value": "Payment accepted"}])
    assert res.passed, why(res)
    res = _page(page, site, "frames.html", [
        {"step": "Click Pay now", "op": "click", "target": "Pay now button"},
        {"step": "Verify Payment accepted is not shown", "op": "verify_absent", "value": "Payment accepted"}])
    assert not res.passed


def test_shadow_dom_elements(page, site):
    res = _page(page, site, "shadow.html", [
        {"step": "Type a@b.co in the work email field", "op": "type", "target": "work email field", "value": "a@b.co"},
        {"step": "Click Subscribe now", "op": "click", "target": "Subscribe now button"},
        {"step": "Verify Subscribed a@b.co", "op": "verify_text", "value": "Subscribed a@b.co"}])
    assert res.passed, why(res)


class Scripted:
    """Plans from `steps`; answers a replan request with `again`; element choices with '1'. Records prompts."""

    def __init__(self, steps, again=None):
        self.steps, self.again, self.prompts = steps, again, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner is running"):
            return json.dumps({"steps": self.again or []})
        return self.choose(prompt)

    @staticmethod
    def choose(prompt):
        """What a sensible model does: the first candidate that shares a meaningful word with the step, else none."""
        step = re.match(r"Test step: (.*)", prompt)
        if not step:
            return "1"
        stop = {"the", "click", "button", "verify", "open", "type", "with", "link", "field", "for", "and"}
        want = set(re.findall(r"[a-z]{3,}", step[1].lower())) - stop
        if not want:
            return "1"
        for line in prompt.splitlines():
            m = re.match(r"(\d+)\. (.*)", line)
            if m and want & set(re.findall(r"[a-z]{3,}", m[2].lower())):
                return m[1]
        return "0"


def _dyn(page, site, steps, query="", again=None, **kw):
    first = {"step": f"Open {site}/dyn.html{query}", "op": "open", "value": f"{site}/dyn.html{query}"}
    llm = Scripted([first] + steps, again)
    return TestRunner(llm, wait=3, **kw).run(page, "case"), llm


def test_saved_value_is_used_later_and_is_a_variable_in_the_script(page, site):
    res, _ = _dyn(page, site, [
        {"step": "Click Place order", "op": "click", "target": "Place order button"},
        {"step": "Save the order number", "op": "save", "target": "A1234 order number", "value": "oid"},
        {"step": "Type the order number in Track order", "op": "type", "target": "Track order field", "value": "{oid}"},
        {"step": "Click Track", "op": "click", "target": "Track button"},
        {"step": "Verify Tracking A1234", "op": "verify_text", "value": "Tracking {oid}"}])
    assert res.passed, why(res)
    code = "\n".join(res.lines)
    assert "let oid = (await" in code and ".fill(`${oid}`)" in code and "`Tracking ${oid}`" in code


def test_variable_used_before_it_is_saved_fails_clearly(page, site):
    res, _ = _dyn(page, site, [
        {"step": "Type it", "op": "type", "target": "Track order field", "value": "{x}"},
        {"step": "Save x", "op": "save", "target": "Shop heading", "value": "x"}])
    assert not res.passed and "has not been saved" in res.log[1]["info"]
    literal, _ = _dyn(page, site, [        # braces that are not a planned variable stay literal text
        {"step": "Type it", "op": "type", "target": "Track order field", "value": "{braces}"}])
    assert literal.passed, why(literal)


def test_if_text_runs_only_when_shown(page, site):
    steps = [{"step": "If cookies banner, accept", "op": "click", "target": "Accept cookies button",
              "if_text": "We use cookies"},
             {"step": "Verify Shop", "op": "verify_text", "value": "Shop"}]
    shown, _ = _dyn(page, site, steps, query="?banner=1")
    assert shown.passed, why(shown)
    assert any(x["info"].startswith("Same page") or "Cookies" in x["info"] for x in shown.log[1:2])
    code = "\n".join(shown.lines)
    assert "if (await page.getByText(\"We use cookies\")" in code
    absent, _ = _dyn(page, site, steps)
    assert absent.passed and "skipped" in absent.log[1]["info"]
    assert "We use cookies" not in "\n".join(absent.lines)


def test_optional_step_never_fails_the_run(page, site):
    res, _ = _dyn(page, site, [
        {"step": "Close the newsletter popup if it appears", "op": "click", "target": "Close newsletter button",
         "optional": True},
        {"step": "Verify Shop", "op": "verify_text", "value": "Shop"}])
    assert res.passed, why(res)
    assert "skipped (optional)" in res.log[1]["info"]


def test_times_repeats_a_step(page, site):
    res, _ = _dyn(page, site, [
        {"step": "Click Add one 3 times", "op": "click", "target": "Add one button", "times": 3},
        {"step": "Verify Clicked 3 times", "op": "verify_text", "value": "Clicked 3 times"}])
    assert res.passed, why(res)
    assert sum("Add one" in x or ".click()" in x for x in res.lines) >= 3


def test_replan_repairs_a_wrong_step(page, site):
    wrong = [{"step": "Click Buy now", "op": "click", "target": "Buy now button"},
             {"step": "Verify Your order number is A1234", "op": "verify_text", "value": "Your order number is A1234"}]
    fixed = [{"step": "Click Place order", "op": "click", "target": "Place order button"},
             {"step": "Verify Your order number is A1234", "op": "verify_text", "value": "Your order number is A1234"}]
    res, llm = _dyn(page, site, wrong, again=fixed, replan=1, validate=False)
    assert res.passed or all(x["ok"] for x in res.log[2:]), why(res)
    assert any("replanned" in x["info"] for x in res.log)
    assert res.usage["replan"]["calls"] == 1
    assert "The step that failed: Click Buy now" in next(p for p in llm.prompts if p.startswith("A test runner"))
    # without replanning the same plan stops at the wrong step
    plain, _ = _dyn(page, site, wrong)
    assert not plain.passed and len(plain.log) == 2


def _inputs(page, site, steps):
    first = {"step": f"Open {site}/inputs.html", "op": "open", "value": f"{site}/inputs.html"}
    return TestRunner(Scripted([first] + steps), wait=3).run(page, "case")


def test_type_keys_triggers_key_events(page, site):
    plain = _inputs(page, site, [
        {"step": "Type Pune in the City field", "op": "type", "target": "City field", "value": "Pune"},
        {"step": "Verify Suggestion for Pune", "op": "verify_text", "value": "Suggestion for Pune"}])
    assert not plain.passed        # fill() sets the value without key events: no suggestion list
    res = _inputs(page, site, [
        {"step": "Type Pune in the City field", "op": "type_keys", "target": "City field", "value": "Pune"},
        {"step": "Verify Suggestion for Pune", "op": "verify_text", "value": "Suggestion for Pune"}])
    assert res.passed, why(res)
    assert "pressSequentially" in "\n".join(res.lines)


def test_select_by_label_value_and_position(page, site):
    for value, shown, key in (("Large", "Size is l", "label"), ("m", "Size is m", "value"),
                              ("1st option", "Size is s", "index"), ("medium", "Size is m", "label")):
        page.goto(f"{site}/inputs.html")
        res = _inputs(page, site, [
            {"step": f"Select {value} in Size", "op": "select", "target": "Size dropdown", "value": value},
            {"step": f"Verify {shown}", "op": "verify_text", "value": shown}])
        assert res.passed, f"{value}: {why(res)}"
        assert f"selectOption({{ {key}:" in "\n".join(res.lines), (value, res.lines)


def test_select_in_a_custom_dropdown(page, site):
    res = _inputs(page, site, [
        {"step": "Select Japan in Country", "op": "select", "target": "Country dropdown", "value": "Japan"},
        {"step": "Verify Country is Japan", "op": "verify_text", "value": "Country is Japan"}])
    assert res.passed, why(res)
    assert "getByRole('option'" in "\n".join(res.lines)


def test_select_of_a_missing_option_fails_fast(page, site):
    import time
    t0 = time.time()
    res = _inputs(page, site, [{"step": "Select Huge in Size", "op": "select", "target": "Size dropdown", "value": "Huge"}])
    assert not res.passed and time.time() - t0 < 60


def _noids(page, site, steps):
    first = {"step": f"Open {site}/noids.html", "op": "open", "value": f"{site}/noids.html"}
    return TestRunner(Scripted([first] + steps), wait=3).run(page, "case")


def test_wait_on_an_element_with_a_plain_id(page, site):
    res = _noids(page, site, [
        {"step": "Click Increase", "op": "click", "target": "Increase button"},
        {"step": "Verify 1", "op": "verify_value", "target": "counter", "value": "1"}])
    assert res.passed or res.log[1]["op"] == "verify_value", why(res)
    code = "\n".join(res.lines)
    assert 'id=\\"cnt\\"' in code and 'toHaveText("1")' in code       # waits for the counter, not a test id
    assert "clock" not in code                                       # the ticking clock is not a wait


def test_wait_on_a_message_without_any_id(page, site):
    res = _noids(page, site, [
        {"step": "Click Save settings", "op": "click", "target": "Save settings button"},
        {"step": "Verify Settings saved", "op": "verify_text", "value": "Settings saved"}])
    assert res.passed, why(res)
    code = "\n".join(res.lines)
    # waits on the message (its wrapper has a plain id here), before the explicit verify step
    first_wait = code.split(".click();")[1].split("\n")[1]
    assert "Settings saved" in first_wait and "expect" in first_wait, code


def test_navigation_without_a_title_waits_on_the_address(page, site):
    res = _noids(page, site, [
        {"step": "Click Go next", "op": "click", "target": "Go next link"},
        {"step": "Verify Next page body", "op": "verify_text", "value": "Next page body"}])
    assert res.passed, why(res)
    assert "toHaveURL" in "\n".join(res.lines) and "notitle" in "\n".join(res.lines)


def test_wait_on_a_message_with_no_id_anywhere(page, site):
    res = _noids(page, site, [
        {"step": "Click Update profile", "op": "click", "target": "Update profile button"},
        {"step": "Verify Profile updated", "op": "verify_text", "value": "Profile updated"}])
    assert res.passed, why(res)
    wait = "\n".join(res.lines).split(".click();")[1].split("\n")[1]
    assert 'getByText("Profile updated", { exact: true })' in wait and "toBeVisible" in wait


def _loading(page, site, steps, **kw):
    first = {"step": f"Open {site}/loading.html", "op": "open", "value": f"{site}/loading.html"}
    return TestRunner(Scripted([first] + steps), wait=4, **kw).run(page, "case")


def test_verify_absent_does_not_pass_while_the_page_is_still_loading(page, site):
    res = _loading(page, site, [
        {"step": "Click Search", "op": "click", "target": "Search button"},
        {"step": "Verify Widget is not listed", "op": "verify_absent", "value": "Widget"}])
    assert not res.passed
    assert "Widget" in res.log[-1]["info"] or "loading" in res.log[-1]["info"]


def test_verify_absent_passes_when_really_absent(page, site):
    res = _loading(page, site, [
        {"step": "Click Search gadgets", "op": "click", "target": "Search gadgets button"},
        {"step": "Verify Widget is not listed", "op": "verify_absent", "value": "Widget"}])
    assert res.passed, why(res)


def test_verify_text_prefers_an_element_that_is_exactly_the_text(page, site):
    res = _loading(page, site, [
        {"step": "Verify Catalog is shown", "op": "verify_text", "value": "Catalog"},
        {"step": "Verify Order total is shown", "op": "verify_text", "value": "Order total"}])
    assert res.passed, why(res)
    code = "\n".join(res.lines)
    assert 'getByText("Catalog", { exact: true })' in code        # the heading is exactly "Catalog"
    assert 'getByText("Order total").filter' in code               # only part of a longer text: substring


def test_model_number_in_a_target_must_match_the_candidate(page, site):
    res = _loading(page, site, [
        {"step": "Click Compare XJ-200", "op": "click", "target": "Compare XJ-200 link"},
        {"step": "Verify Opened XJ-200", "op": "verify_text", "value": "Opened XJ-200"}])
    assert res.passed, why(res)


def test_settle_time_is_configurable(page, site):
    r = TestRunner(Scripted([]), settle=1.5)
    assert r.settle == 1.5 and TestRunner(Scripted([])).settle == 3.0
