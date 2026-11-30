"""TestRunner operations beyond click / type / verify: hover, scroll, upload, drag, wait, verify_count."""
import json

from lite_locator.runner import TestRunner


class FakeLLM:
    def __init__(self, steps, choice="1"):
        self.steps, self.choice, self.prompts = steps, choice, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return json.dumps({"steps": self.steps}) if prompt.startswith("Convert") else self.choice


def run(page, site, steps, **kw):
    steps = [dict(s, step=s["step"].format(site=site), **({"value": s["value"].format(site=site)} if isinstance(s.get("value"), str) else {}))
             for s in [{"step": "Open {site}/ext.html", "op": "open", "value": "{site}/ext.html"}] + steps]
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
    return TestRunner(FakeLLM([first] + steps), wait=3).run(page, "case")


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
