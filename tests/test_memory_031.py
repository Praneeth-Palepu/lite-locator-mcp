"""Live reasoning and a memory per site.

narrate: the run tells what failed, what the model concluded, what it will do and why, as it happens.
memory: what passed runs learned on a site (the element each kind of step took, elements proved wrong, repairs that held)
is kept in one file per site; the next case on that site starts from it."""
import json

from elem_rank.runner import TestRunner, _mem_key


def test_the_run_tells_its_reasoning_as_it_happens(page, site):
    said = []

    def llm(p):
        if p.startswith("A test runner is running"):
            return json.dumps({"diagnosis": "the basket is an icon button named Show the shopping cart",
                               "action": "click that button, it is the basket", "decision": "steps",
                               "steps": [{"step": "Open the basket", "op": "click", "target": "Show the shopping cart"}]})
        return "0" if p.startswith("Test step") else "{}"
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, restart=False, backtrack=0, replan=1, script_check=None,
                   narrate=said.append)
    page.goto(f"{site}/iconbasket.html")
    r.run(page, "c", steps=[{"step": "Open the basket", "op": "click", "target": "Basket link"},
                            {"step": "Basket open", "op": "verify_text", "value": "Basket open"}])
    text = "\n".join(said)
    assert "failed: 'Open the basket'" in text
    assert "diagnosis: the basket is an icon button" in text and "doing: click that button" in text
    assert all(x.startswith("[lite-locator] ") for x in said)


def _basket_run(page, site, folder, calls):
    def llm(p):
        calls.append(p[:20])
        if p.startswith("Test step"):
            return next((ln.split(".")[0].strip() for ln in p.splitlines()
                         if "shopping cart" in ln and ln.strip()[:1].isdigit()), "0")
        return "{}"
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, restart=False, backtrack=0, replan=0, script_check=None,
                   memory=folder, strict=True)
    page.goto(f"{site}/iconbasket.html")
    return r, r.run(page, f"1. Open {site}/iconbasket.html\n2. Open the basket | Basket open",
                    steps=[{"step": "Show the shopping cart", "op": "click", "target": "shopping cart button"},
                           {"step": "Basket open", "op": "verify_text", "value": "Basket open"}])


def test_a_passed_run_is_remembered_and_the_next_case_takes_the_element_without_asking(page, site, tmp_path):
    first, second = [], []
    r, res = _basket_run(page, site, str(tmp_path), first)
    assert res.passed, res.log
    mem = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert mem["elements"][_mem_key("click|shopping cart button")]["locator"]
    assert any(c.startswith("Test step") for c in first)          # the first run had to ask which element
    r, res = _basket_run(page, site, str(tmp_path), second)
    assert res.passed and res.log[0]["chosen_by"] == "memory", res.log
    assert not any(c.startswith("Test step") for c in second)     # the second did not


def test_a_failed_run_is_not_remembered(page, site, tmp_path):
    r = TestRunner(lambda p: "{}", wait=1, settle=0.3, validate=False, restart=False, backtrack=0, replan=0,
                   script_check=None, memory=str(tmp_path))
    page.goto(f"{site}/iconbasket.html")
    res = r.run(page, f"1. Open {site}/iconbasket.html\n2. x | Nothing like this", steps=[
        {"step": "Nothing", "op": "verify_text", "value": "Nothing like this"}])
    assert not res.passed and not list(tmp_path.glob("*.json"))


def test_a_step_kind_that_took_different_elements_is_not_answered_from_memory(tmp_path):
    from elem_rank.runner import Result
    r = TestRunner(lambda p: "{}", memory=str(tmp_path), script_check=None)
    log = [dict(step="Next", op="click", ok=True, key="click|next", locator='page.getByRole("button", { name: "Next" }).nth(0)'),  # noqa: E501
           dict(step="Next", op="click", ok=True, key="click|next", locator='page.getByRole("button", { name: "Next" }).nth(1)')]  # noqa: E501
    r._mem_save("1. Open https://a.test", Result(steps=[], log=log, lines=[]))
    mem = json.loads((tmp_path / "a.test.json").read_text())
    assert mem["elements"]["click|next"]["ambiguous"] is True


def test_lessons_of_repairs_that_held_reach_the_planner(tmp_path):
    from elem_rank.runner import Result
    seen = []
    r = TestRunner(lambda p: seen.append(p) or "[]", memory=str(tmp_path), script_check=None)
    res = Result(steps=[], log=[dict(step="x", ok=True)], lines=[],
                 events=["diagnosis: the Continue of the finished step is disabled", "doing: click the enabled Continue"])
    r._mem_save("1. Open https://a.test", res)
    r._mem_load("1. Open https://a.test")
    try:
        r.plan("1. Open https://a.test\n2. Continue | Done")
    except Exception:
        pass
    assert seen and "the Continue of the finished step is disabled -> click the enabled Continue" in seen[0]


def _plant(tmp_path, site, key, locator):
    host = site.split("//")[1].split(":")[0]
    (tmp_path / f"{host}.json").write_text(json.dumps({"elements": {key: {"locator": locator, "passes": 3}}}))


def test_a_remembered_element_that_does_not_carry_the_step_name_is_not_used(page, site, tmp_path):
    page.goto(f"{site}/iconbasket.html")
    r = TestRunner(lambda p: "{}", script_check=None)
    wrong = next(h["locator"] for h in r.loc.find(page, "shopping cart basket", max=20) if "Add to Basket" in h["doc"])
    _plant(tmp_path, site, _mem_key("click|shopping cart button"), wrong)
    asked = []
    r = TestRunner(lambda p: asked.append(p) or next((ln.split(".")[0].strip() for ln in p.splitlines()
                                                      if "shopping cart" in ln and ln.strip()[:1].isdigit()), "0"),
                   wait=1, settle=0.5, validate=False, restart=False, backtrack=0, replan=0, script_check=None,
                   memory=str(tmp_path))
    res = r.run(page, f"1. Open {site}/iconbasket.html\n2. Show the shopping cart | Basket open",
                steps=[{"step": "Show the shopping cart", "op": "click", "target": "shopping cart button"},
                       {"step": "Basket open", "op": "verify_text", "value": "Basket open"}])
    assert res.passed and res.log[0]["chosen_by"] != "memory", res.log


def test_a_remembered_element_that_fails_is_forgotten_and_the_step_done_the_normal_way(page, site, tmp_path):
    page.goto(f"{site}/twosave.html")
    r = TestRunner(lambda p: "{}", script_check=None)
    dead = next(h["locator"] for h in r.loc.find(page, "Save profile", max=10) if "Save profile" in h["doc"]
                and not page.locator("#a").is_enabled() and h["element"].get("attrs", {}).get("id") == "a"
                or ("#a" in h["locator"] or ".first()" in h["locator"] or "nth(0)" in h["locator"]))
    _plant(tmp_path, site, _mem_key("click|save profile button"), dead)
    r = TestRunner(lambda p: next((ln.split(".")[0].strip() for ln in p.splitlines() if "Profile" in ln and "Old" not in ln
                                   and ln.strip()[:1].isdigit()), "1"),
                   wait=1, settle=0.5, validate=False, restart=False, backtrack=0, replan=0, script_check=None,
                   memory=str(tmp_path), action_timeout=2)
    res = r.run(page, f"1. Open {site}/twosave.html\n2. Save profile | Profile saved",
                steps=[{"step": "Save the profile", "op": "click", "target": "Save profile button"},
                       {"step": "Saved", "op": "verify_text", "value": "Profile saved"}])
    assert res.passed, res.log
    assert any("forgotten" in e for e in res.events), res.events
    mem = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert mem["elements"].get(_mem_key("click|save profile button"), {}).get("locator") != dead
