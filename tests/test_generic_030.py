"""Generic gaps the fair A/B showed (made-up examples, no site's names):

1. new sign-up data keeps the original length: a site's length limit holds for the new value too;
2. "user ID" on a sign-up line is one-time data like a username;
3. a repair of a check that writes no check is run, and the case's check runs after it (never skipped, never refused);
4. a retarget on a text check is used: the named element must show the case's text, unchanged."""
import json

from elem_rank.runner import Result, TestRunner, _fresh_value, _one_time


def test_new_sign_up_data_keeps_the_original_length():
    for v in ["writer1", "abcdefghijklmno", "asha.1@example.com", "x9@a.test"]:
        new = _fresh_value(v, "k3f9")
        assert len(new) == len(v) or len(v.split("@")[0]) <= 4, (v, new)
        assert new != v and new.endswith(v.split("@", 1)[1]) if "@" in v else new != v
    assert len(_fresh_value("abcdefghijklmno", "k3f9")) == 15


def test_the_exported_script_keeps_the_length_too():
    res = Result(steps=[], log=[dict(step="x", ok=True)], lines=['await page.getByLabel("User").fill("abcdefghijklmno");'],
                 once=["abcdefghijklmno"])
    js = res.spec("t")
    assert "slice(-4)" in js and 'const once1 = "abcdefghijk" + RUN;' in js, js


def test_a_user_id_on_a_sign_up_line_is_one_time_data():
    assert _one_time("1. Open https://a.test\n2. Register with user ID tester77 and password Pw1! | Welcome") == ["tester77"]


def _replan(page, site, llm, steps, k, why, check=True):
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, backtrack=0, restart=False)
    log = [dict(step=x["step"], op=x["op"], ok=True, info="", chosen_by="-", code=[], locator=None, key=str(i))
           for i, x in enumerate(steps[:k])]
    log.append(dict(step=steps[k]["step"], op=steps[k]["op"], ok=False, info="", chosen_by="-", code=[], locator=None, key="f"))  # noqa: E501
    return r, r._replan(page, "1. Open\n2. Open the order | The total USD 42.50 is shown", steps, k, log, why, check=check)


def test_a_check_repair_with_no_check_runs_and_the_case_check_runs_after_it(page, site):
    def llm(prompt):
        return json.dumps({"diagnosis": "the order panel must be opened first", "decision": "steps",
                           "steps": [{"step": "Open the order panel", "op": "click", "target": "Your order"}]})
    page.goto(f"{site}/splittotal.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "The total USD 42.50 is shown", "op": "verify_text", "value": "USD 42.50"}]
    r, new = _replan(page, site, llm, steps, 1, "not shown")
    assert [x["op"] for x in new] == ["click", "verify_text"]
    assert new[1]["value"] == "USD 42.50" and new[1]["step"] == steps[1]["step"]
    assert any("runs again after its steps" in e for e in r.events)


def test_a_retarget_on_a_text_check_checks_the_named_element_for_the_case_text(page, site):
    page.goto(f"{site}/splittotal.html")

    def llm(prompt):
        n = next((ln.split(".")[0] for ln in prompt.splitlines() if "Order total" in ln and ln[:1].isdigit()), None)
        return json.dumps({"diagnosis": "the total is split over elements", "decision": "retarget", "candidate": int(n)}) \
            if n else "{}"
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "The order total USD 42.50 is shown", "op": "verify_text", "value": "USD 42.50"}]
    r, new = _replan(page, site, llm, steps, 1, "not shown")
    assert new and new[0].get("_pin_hit") and new[0]["value"] == "USD 42.50"
    ok, info, _ = r._exec(page, dict(steps[1]), [])
    assert not ok       # a text search does not see a read-only field's value: the retarget is what finds it
    lines = []
    ok, info, _ = r._exec(page, new[0], lines)
    assert ok, info
    assert "toHaveValue(new RegExp(" in lines[-1] and "42" in lines[-1], lines
    # the text itself stays the case's: the same element does not pass for a value it does not show
    lines = []
    ok, info, _ = r._exec(page, dict(new[0], value="USD 99.00"), lines)
    assert not ok
