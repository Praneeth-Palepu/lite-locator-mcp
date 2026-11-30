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
