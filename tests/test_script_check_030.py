"""The exported script is the deliverable: a run counts as passed only when its script passes on its own, in a new
browser. When it fails, the model gets the script's error and plans once more; a second failure fails the run."""
import os

import pytest

from elem_rank.runner import Result, TestRunner, _first_error

PW = os.environ.get("LITE_LOCATOR_PW", os.path.join(os.path.dirname(__file__), "..", "..", "qa"))


def _passing(case_url):
    log = [dict(step="Open", op="open", ok=True, info="", code=[], healed=False)]
    return Result(steps=[{"step": "Open", "op": "open", "value": case_url}], log=log,
                  lines=[f'await page.goto("{case_url}");'])


def test_a_script_that_fails_on_its_own_sends_the_run_back_to_the_model_once(page, monkeypatch):
    seen, plans = [], []
    r = TestRunner(lambda p: "{}", validate=False, script_check="/somewhere")
    monkeypatch.setattr(TestRunner, "_script_folder", lambda self: "/somewhere")
    monkeypatch.setattr(TestRunner, "_run_case", lambda self, pg, c, st=None: _passing("https://a.test"))
    errs = ["Error: locator.click: strict mode violation: getByRole('button', { name: 'Next' }) resolved to 2 elements\n"
            "  > 5 |   await page.getByRole('button', { name: 'Next' }).click();\n\n  1 failed", ""]
    monkeypatch.setattr(TestRunner, "_run_script", lambda self, res, f: seen.append(res) or errs[len(seen) - 1])

    def restart(self, browser, case, res):
        plans.append(self._lessons(res))
        return _passing("https://a.test")
    monkeypatch.setattr(TestRunner, "_restart", restart)
    res = r.run(page, "1. Open https://a.test")
    assert len(seen) == 2 and len(plans) == 1
    assert "strict mode violation" in plans[0] and "resolved to 2 elements" in plans[0]
    assert "failed" in plans[0] and "await page.goto" in " ".join(plans[0].split())
    assert res.passed and any("script of the new plan passed" in e for e in res.events)


def test_a_script_that_fails_twice_fails_the_run_with_its_error(page, monkeypatch):
    r = TestRunner(lambda p: "{}", validate=False, script_check="/somewhere")
    monkeypatch.setattr(TestRunner, "_script_folder", lambda self: "/somewhere")
    monkeypatch.setattr(TestRunner, "_run_case", lambda self, pg, c, st=None: _passing("https://a.test"))
    monkeypatch.setattr(TestRunner, "_run_script", lambda self, res, f: "Error: expect(locator).toBeVisible() failed\n 1 failed")  # noqa: E501
    monkeypatch.setattr(TestRunner, "_restart", lambda self, b, c, res: _passing("https://a.test"))
    res = r.run(page, "1. Open https://a.test")
    assert not res.passed
    assert res.log[-1]["op"] == "script" and "toBeVisible" in res.log[-1]["info"]
    assert "test.fixme" in res.spec("t")


def test_no_node_is_said_not_hidden(page, monkeypatch):
    r = TestRunner(lambda p: "{}", validate=False)
    monkeypatch.setattr(TestRunner, "_script_folder", lambda self: None)
    monkeypatch.setattr(TestRunner, "_run_case", lambda self, pg, c, st=None: _passing("https://a.test"))
    res = r.run(page, "1. Open https://a.test")
    assert res.passed and res.script.startswith("not checked") and not res.events


def test_the_error_part_of_a_report_is_kept():
    out = "\x1b[31mRunning 1 test\x1b[0m\n  1) case.spec.js:3:1\n    Error: boom\n      > 4 | await x;\n\n  1 failed\n"
    assert _first_error(out) == "Error: boom\n      > 4 | await x;"


@pytest.mark.skipif(not os.path.isdir(os.path.join(PW, "node_modules", "@playwright", "test")), reason="no Node Playwright")
def test_the_script_really_runs_on_its_own(site):
    r = TestRunner(lambda p: "{}", script_check=PW)
    assert r._script_folder() == PW
    good = _passing(f"{site}/twonext.html")
    good.lines.append('await page.getByRole("button", { name: "Next" }).last().click();')
    good.lines.append('await expect(page.getByText("Payment saved")).toBeVisible();')
    assert r._run_script(good, PW) == ""
    bad = _passing(f"{site}/twonext.html")
    bad.lines.append('await page.getByRole("button", { name: "Next" }).click({ timeout: 3000 });')
    err = r._run_script(bad, PW)
    assert "strict mode violation" in _first_error(err)
    assert not [x for x in os.listdir(PW) if x.startswith(".lite_locator_check_")]      # nothing left behind
