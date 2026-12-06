"""Three generic gaps a blind run showed (no site's names in the code or here; the examples are made up):

1. a URL check keeps the value the model wrote: the case's wording of a page ("the My Account page") is not an address;
2. the honesty guard compares the claim, not its spelling: "the My Account page is shown" claims a page, so a repair
   may correct the address part; and "myaccount" / "my-account" / "My Account" are the same claim;
3. a sign-up registers its email and username once: a restart, a replay and the exported script each use fresh ones,
   the same fresh value everywhere (checks included)."""
import json
import shutil
import subprocess


from elem_rank.runner import Result, TestRunner, _fresh_value, _one_time, _swap


def test_a_url_check_value_is_not_rewritten_from_the_case_wording():
    r = TestRunner(lambda p: "{}", validate=False)
    case = "1. Open https://shop.test\n2. Click My Account | The My Account page is shown"
    plan = json.dumps({"steps": [{"step": "Open", "op": "open", "value": "https://shop.test"},
                                 {"step": "The My Account page is shown", "op": "verify_url", "value": "myaccount"}]})
    got = r._steps_from(plan, case, numbered=True)
    assert got[1]["value"] == "myaccount"


def _replan_check(page, site, case, old, new):
    def llm(prompt):
        return json.dumps({"diagnosis": "the page is right; the address part was written wrong", "decision": "steps",
                           "steps": [{"step": "The My Account page is shown", "op": "verify_url", "value": new}]})
    r = TestRunner(llm, wait=1, settle=0.8, validate=False, backtrack=0)
    page.goto(f"{site}/dialogs.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "The My Account page is shown", "op": "verify_url", "value": old}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step=steps[1]["step"], op="verify_url", ok=False, info="", chosen_by="-", code=[], locator=None, key="x")]
    return r._replan(page, case, steps, 1, log, "url is https://shop.test/account/overview", check=True)


def test_a_page_claim_lets_a_repair_correct_the_address(page, site):
    case = "1. Open https://shop.test\n2. Click My Account | The My Account page is shown"
    got = _replan_check(page, site, case, "my account", "/account/overview")
    assert [x["value"] for x in got] == ["/account/overview"]


def test_an_address_the_case_writes_is_the_same_claim_however_it_is_spelled(page, site):
    case = "1. Open https://shop.test\n2. Click My Account | The page /my-account is shown"
    got = _replan_check(page, site, case, "/my-account", "myaccount")
    assert [x["value"] for x in got] == ["myaccount"]


def test_an_address_the_case_writes_is_still_held(page, site):
    """The guard stays: a stated address can not be swapped for another one."""
    case = "1. Open https://shop.test\n2. Click My Account | The page /my-account is shown"
    assert _replan_check(page, site, case, "/my-account", "/orders") == []


def test_the_sign_up_data_is_found_in_any_case():
    case = ("1. Open https://a.test\n2. Sign up with username dev42, email dev42@mail.test and password Pw!12345 | Home\n"
            "3. Register as Bo with email bo.x@corp.test | Welcome Bo\n4. Log in as dev42 | dev42 is in the menu")
    assert _one_time(case) == ["dev42@mail.test", "dev42", "bo.x@corp.test"]
    assert _one_time("1. Open https://a.test\n2. Log in with email a@b.test | Home") == []     # a log-in is not a sign-up


def test_fresh_data_is_the_same_everywhere_and_an_email_is_replaced_whole():
    m = {v: _fresh_value(v, "k3f") for v in ["dev42@mail.test", "dev42"]}
    assert _swap("email dev42@mail.test, user dev42; dev42 is shown", m) == \
        "email dek3f@mail.test, user dek3f; dek3f is shown"


def test_a_replay_in_a_fresh_browser_uses_fresh_sign_up_data(page, monkeypatch):
    case = "1. Open https://a.test\n2. Sign up with username dev42 and email dev42@mail.test | dev42 is in the menu"
    steps = [{"step": "Open", "op": "open", "value": "https://a.test"},
             {"step": "Type dev42", "op": "type", "target": "Username", "value": "dev42"},
             {"step": "Type the email", "op": "type", "target": "Email", "value": "dev42@mail.test"},
             {"step": "dev42 is in the menu", "op": "verify_text", "value": "dev42"}]
    seen = []

    def fake(self, pg, c, st=None):
        seen.append((c, [dict(x) for x in (st or steps)]))
        log = [dict(step=x["step"], ok=True, healed=(len(seen) == 1 and i == 1)) for i, x in enumerate(st or steps)]
        return Result(steps=[dict(x) for x in (st or steps)], log=log, lines=[])
    monkeypatch.setattr(TestRunner, "_run_once", fake)
    res = TestRunner(lambda p: "{}", validate=True).run(page, case, steps)
    assert len(seen) == 2
    c2, s2 = seen[1]
    assert "dev42@mail.test" not in c2 and "dev42" not in [x.get("value") for x in s2]
    new_user = s2[1]["value"]
    assert len(new_user) == 5 and new_user[0] == "d" and s2[3]["value"] == new_user and s2[2]["value"] == new_user + "@mail.test"  # noqa: E501
    assert any(e.startswith("fresh sign-up data") for e in res.events)


def test_the_exported_script_signs_up_with_fresh_data_on_every_run():
    lines = ['await page.getByLabel("Username").fill("dev42");',
             'await page.getByLabel("Email").fill("dev42@mail.test");',
             'await expect(page.getByText("Hello dev42!")).toBeVisible();']
    res = Result(steps=[], log=[dict(step="x", ok=True)], lines=lines, once=["dev42@mail.test", "dev42"])
    js = res.spec("t")
    body = js.split("const once2 = ", 1)[1].split("\n", 1)[1]
    assert "dev42@mail.test" not in body and '"dev42"' not in body
    assert 'getByText(("Hello " + once2 + "!"))' in js and 'fill((once1))' in js
    if shutil.which("node"):
        f = "/tmp/_once_check.mjs"
        open(f, "w").write(js.replace("import { test, expect } from '@playwright/test';",
                                      "const test = (n, f) => f; const expect = 0;"))
        assert subprocess.run(["node", "--check", f], capture_output=True).returncode == 0


def test_an_icon_link_is_clicked_by_its_whole_name_when_a_loose_match_is_ambiguous(page, site):
    """The link's name includes an icon glyph, so an exact "Cart" finds nothing, and a loose "Cart" also takes
    "View Cart" and an ad's "Product Cart Management". The whole name with only glyphs around it is the one."""
    page.goto(f"{site}/iconlink.html")
    assert page.get_by_role("link", name="Cart", exact=True).count() == 0
    r = TestRunner(lambda q: "1" if q.startswith("Test step") else "{}", validate=False, restart=False, replan=0,
                   wait=1, settle=0.5, backtrack=0)
    res = r.run(page, "c", steps=[{"step": "Click the Cart link", "op": "click", "target": "Cart link", "_model": True},
                                  {"step": "Cart page", "op": "verify_text", "value": "Shopping Cart page"}])
    assert res.passed, res.log
    assert "name: /^[\\W_]*Cart[\\W_]*$/" in res.lines[0], res.lines


def test_a_repair_step_that_names_a_listed_element_acts_on_exactly_that_element(page, site):
    """Two "Next" buttons: the words alone can not tell them apart. The repair says element 2: that one is clicked."""
    def llm(prompt):
        if prompt.startswith("A test runner is running"):
            n = next(ln.split(".")[0] for ln in prompt.splitlines() if "Payment" in ln and ln[:1].isdigit())
            return json.dumps({"diagnosis": "the Next of the Payment section", "decision": "steps",
                               "steps": [{"step": "Click Next", "op": "click", "target": "Next button", "element": int(n)},
                                         {"step": "Saved", "op": "verify_text", "value": "Payment saved"}]})
        return "{}"
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, backtrack=0, restart=False)
    page.goto(f"{site}/twonext.html")
    steps = [{"step": "Open", "op": "open", "value": f"{site}/twonext.html"},
             {"step": "Click Next", "op": "click", "target": "Next button"},
             {"step": "Saved", "op": "verify_text", "value": "Payment saved"}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x")]
    new = r._replan(page, "1. Open\n2. Click Next | Payment saved", steps, 1, log, "not found")
    assert new[0].get("_pin_hit") and "element" not in new[0]
    ok, info, _ = r._exec(page, new[0], [])
    assert ok and page.locator("#o").inner_text() == "Payment saved", info


def test_a_button_with_collapsed_twins_is_exported_as_the_visible_one(page, site):
    """A step-by-step checkout: every step has its own Continue. A done step's Continue is disabled at once and hidden a
    moment later, so the script must click the enabled, visible Continue, not the first one in the page."""
    r = TestRunner(lambda p: "1" if p.startswith("Test step") else "{}", wait=1, settle=0.8, validate=False, backtrack=0,
                   restart=False, replan=0)
    page.goto(f"{site}/stepcheckout.html")
    steps = [{"step": "Continue billing", "op": "click", "target": "Continue button"},
             {"step": "Step 1 done", "op": "verify_text", "value": "Step 1 done"},
             {"step": "Continue shipping", "op": "click", "target": "Continue button"},
             {"step": "Step 2 done", "op": "verify_text", "value": "Step 2 done"}]
    res = r.run(page, "c", steps=steps)
    assert res.passed, res.log
    cont = [x for x in res.lines if "Continue" in x]
    assert cont and not any("exact: true }).first()" in x for x in cont), res.lines     # never the DOM-first twin
    assert any('.and(page.locator(":enabled")).filter({ visible: true }).first()' in x for x in cont), res.lines
    # what the script does, on a fresh page: two clicks in a row, the second while the first step is still closing
    page.goto(f"{site}/stepcheckout.html")
    loc = page.get_by_role("button", name="Continue", exact=True).and_(page.locator(":enabled")).filter(visible=True).first
    loc.click()
    loc.click(timeout=5000)
    page.get_by_text("Step 2 done").wait_for(timeout=5000)
