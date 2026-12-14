"""0.3.5: an expected result no fixed check proves as written is checked by a check the model writes for the page
(verify_condition), run on the real page and written into the script as it ran; only what the page's data cannot show
is judged from a screenshot. The planner says what each check proves; nothing is decided by words in the step."""
import json
import os
import shutil
import subprocess

import pytest

from elem_rank.runner import TestRunner

EVERY_HAMMER = ("() => { const n = [...document.querySelectorAll('a.card h5')].filter(e => e.offsetParent)"
                ".map(e => e.textContent); return {pass: n.length > 0 && n.every(t => /hammer/i.test(t)), "
                "checked: n.length, detail: n.join(', ')}; }")
NOTHING = "() => ({pass: true, checked: 0, detail: 'looked at nothing'})"
WRONG = ("() => { const n = [...document.querySelectorAll('.product-title')].map(e => e.textContent); "
         "return {pass: n.length > 0, checked: n.length, detail: 'titles ' + n.length}; }")
SUM = ("() => { const v = s => parseFloat(s.replace(/[^0-9.]/g, '')); "
       "const l = [...document.querySelectorAll('#cart td.line')].map(e => v(e.textContent)); "
       "const t = v(document.querySelector('#total').textContent); "
       "return {pass: Math.abs(l.reduce((a, b) => a + b, 0) - t) < 0.005, checked: l.length + 1, "
       "detail: l.join('+') + '=' + t}; }")
SORTED = ("() => { const n = [...document.querySelectorAll('#sorted li')].map(e => e.textContent); "
          "return {pass: n.length > 1 && n.every((x, i) => i === 0 || n[i - 1].localeCompare(x) <= 0), "
          "checked: n.length, detail: n.join(',')}; }")
NOT_SORTED = SORTED.replace("<= 0", ">= 0")


def checker(*answers, seen=None):
    """A model that writes checks: the given answers in turn, for the check questions only."""
    q = list(answers)

    def llm(prompt):
        if prompt.startswith("A test runner is checking"):
            if seen is not None:
                seen.append(prompt)
            return json.dumps(q.pop(0)) if q else "{}"
        return "{}"
    return llm


def run(page, site, steps, llm, **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/conditions.html"}] + steps
    return TestRunner(llm, wait=1, settle=0.5, validate=False, backtrack=0, restart=False, replan=0,
                      script_check=False, **kw).run(page, "c", steps=steps)


def cond(want, target="the page"):
    return {"step": want, "op": "verify_condition", "target": target, "value": want}


def test_every_item_check_runs_on_the_page_and_goes_into_the_script(page, site):
    seen = []
    res = run(page, site, [cond("Expected: every product shown is a hammer", "products")],
              checker({"kind": "code", "code": EVERY_HAMMER}, seen=seen))
    assert res.passed, res.log
    assert "a.card" in seen[0] and "Claw Hammer" in seen[0]        # the model was shown the page, not asked to guess
    js = res.spec()
    assert "// check: Expected: every product shown is a hammer" in js and "page.evaluate(() =>" in js
    assert "toMatchVisualExpectation" not in js                      # no AI needed when the script runs


@pytest.mark.parametrize("want, code", [("the cart total is the sum of its lines", SUM),
                                        ("the fruit list is in alphabetical order", SORTED)])
def test_the_same_op_covers_other_kinds_of_expectation(page, site, want, code):
    res = run(page, site, [cond(want)], checker({"kind": "code", "code": code}))
    assert res.passed, res.log


def test_a_check_that_looked_at_nothing_does_not_pass(page, site):
    res = run(page, site, [cond("every product shown is a hammer")],
              checker({"kind": "code", "code": NOTHING}, {"kind": "code", "code": NOTHING}))
    assert not res.passed
    assert "checked 0" in res.log[-1]["info"] or "looked at no element" in res.log[-1]["info"], res.log[-1]


def test_a_wrong_check_is_corrected_once_with_what_it_returned(page, site):
    seen = []
    res = run(page, site, [cond("every product shown is a hammer")],
              checker({"kind": "code", "code": WRONG}, {"kind": "code", "code": EVERY_HAMMER}, seen=seen))
    assert res.passed, res.log
    assert len(seen) == 2 and "Your check returned" in seen[1]


def test_the_model_can_say_the_page_does_not_meet_it(page, site):
    res = run(page, site, [cond("the fruit list is in reverse order")],
              checker({"kind": "code", "code": NOT_SORTED},
                      {"kind": "fails", "why": "the list is Apple, Banana, Cherry: alphabetical, not reversed"}))
    assert not res.passed and "alphabetical, not reversed" in res.log[-1]["info"]


def test_visual_expectation_needs_a_model_that_reads_pictures(page, site):
    res = run(page, site, [cond("the Thor Hammer card is highlighted in yellow")],
              checker({"kind": "visual", "why": "only the colour says it"}))
    assert not res.passed and "vision=" in res.log[-1]["info"]


def test_visual_expectation_with_a_vision_model_writes_the_matcher_into_the_script(page, site):
    asked = []

    def vision(png, q):
        asked.append((len(png), q))
        return json.dumps({"verdict": "pass", "reason": "the card is yellow"})
    res = run(page, site, [cond("the Thor Hammer card is highlighted in yellow")],
              checker({"kind": "visual", "why": "only the colour says it"}), vision=vision)
    assert res.passed, res.log
    assert asked and asked[0][0] > 1000 and "highlighted in yellow" in asked[0][1]
    js = res.spec()
    assert "expect.extend({" in js and 'toMatchVisualExpectation("the Thor Hammer card is highlighted in yellow")' in js
    assert js.index("expect.extend") < js.index("test(")


def test_an_unclear_visual_verdict_fails(page, site):
    res = run(page, site, [cond("the logo looks friendly")], checker({"kind": "visual", "why": "a look"}),
              vision=lambda png, q: json.dumps({"verdict": "unclear", "reason": "cannot tell"}))
    assert not res.passed and "unclear" in res.log[-1]["info"]


def test_a_replay_reuses_the_check_that_held_without_asking_again(page, site):
    seen = []
    llm = checker({"kind": "code", "code": EVERY_HAMMER}, seen=seen)
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, backtrack=0, restart=False, replan=0, script_check=False)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/conditions.html"}, cond("every product shown is a hammer")]
    assert r.run(page, "c", steps=steps).passed
    page.goto("about:blank")
    again = r.run(page, "c", steps=steps)        # the same steps: the check code is kept on the step
    assert again.passed and len(seen) == 1


def test_the_planner_says_what_a_check_proves_and_the_rest_is_checked(page, site):
    """No word decides it: "proves": "part" on a count adds a check of the whole expected result; "all" adds nothing,
    even for a step that says "All"."""
    plan = json.dumps({"steps": [
        {"step": "Open the page", "op": "open", "value": f"{site}/conditions.html"},
        {"step": "Click All Runs", "op": "click", "target": "All Runs button"},
        {"step": "Expected: all runs are shown", "op": "verify_text", "value": "Showing all runs", "proves": "all"},
        {"step": "Expected: every product shown is a hammer", "op": "verify_count", "target": "products",
         "value": "at least 1", "proves": "part"}]})
    r = TestRunner(lambda p: plan, validate=False)
    case = ("1. Open the page\n2. Click All Runs\n3. Expected: all runs are shown\n"
            "4. Expected: every product shown is a hammer")
    steps = r.plan(case)
    ops = [x["op"] for x in steps]
    assert ops == ["open", "click", "verify_text", "verify_count", "verify_condition"], ops
    assert steps[-1]["value"] == "Expected: every product shown is a hammer"


def _node_ready(folder):
    if not (os.path.isdir(folder) and shutil.which("node") and shutil.which("npx")):
        return False
    return subprocess.run(["node", "-e", "require.resolve('@playwright/test')"], cwd=folder,  # noqa: S603,S607
                          capture_output=True, timeout=30).returncode == 0


REPLAY = "/private/tmp/claude-501/replay"


@pytest.mark.skipif(not _node_ready(REPLAY), reason="no Node Playwright")
def test_the_exported_check_passes_and_fails_on_its_own_in_playwright(page, site, tmp_path):
    res = run(page, site, [cond("every product shown is a hammer")], checker({"kind": "code", "code": EVERY_HAMMER}))
    ok_js = res.spec("hammers")
    bad_js = ok_js.replace("/hammer/i", "/pliers/i")
    for name, js, want in (("ok", ok_js, 0), ("bad", bad_js, 1)):
        f = os.path.join(REPLAY, f"cond035_{name}.spec.js")
        open(f, "w").write(js)
        try:
            p = subprocess.run(["npx", "playwright", "test", os.path.basename(f), "--reporter=line", "--timeout=30000"],  # noqa: S603,S607
                               cwd=REPLAY, capture_output=True, text=True, timeout=180)
        finally:
            os.remove(f)
        assert (p.returncode != 0) == bool(want), (name, p.stdout[-800:])
