"""False negatives (a right click with no visible change) and false positives (a wrong click that changes the page)."""
import json

from lite_locator.runner import TestRunner


class LLM:
    def __init__(self, steps, choose=None):
        self.steps, self.choose, self.prompts = steps, choose, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.steps})
        if prompt.startswith("A test runner"):
            return json.dumps({"steps": []})
        return self.choose(prompt) if self.choose else "1"


def why(res):
    return "\n".join(f"{x['op']} {x['ok']} {x['chosen_by']} {x['info'][:120]}" for x in res.log)


def go(page, site, name, steps, choose=None, **kw):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/{name}"}] + steps
    r = TestRunner(LLM(steps, choose), wait=2, settle=1.0, **kw)
    return r, r.run(page, "case")


def test_copy_button_with_no_page_change_is_accepted(page, site):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    r, res = go(page, site, "fx.html", [{"step": "Click Copy coupon code", "op": "click", "target": "Copy coupon code button"}])
    assert res.passed, why(res)
    assert "clipboard" in res.log[-1]["info"]
    assert sum("click()" in x for x in res.lines) == 1       # clicked once, no second element tried


def test_click_that_only_sends_a_request_is_accepted(page, site):
    r, res = go(page, site, "fx.html", [{"step": "Click Track interest", "op": "click", "target": "Track interest button"}])
    assert res.passed, why(res)
    assert "network" in res.log[-1]["info"]


def test_element_that_changes_itself_is_accepted(page, site):
    r, res = go(page, site, "fx.html", [{"step": "Click Favourite", "op": "click", "target": "Favourite button"}])
    assert res.passed, why(res)
    assert "itself" in res.log[-1]["info"]


def test_exact_name_with_no_effect_is_accepted_once_and_flagged(page, site):
    r, res = go(page, site, "fx.html", [{"step": "Click Do nothing", "op": "click", "target": "Do nothing button"}])
    assert res.passed, why(res)
    assert sum("click()" in x for x in res.lines) == 1 and r.unverified == ["Click Do nothing"]


def test_plan_can_say_a_click_has_no_effect(page, site):
    r, res = go(page, site, "fx.html", [{"step": "Click the second button", "op": "click", "target": "Track",
                                         "no_effect": True}])
    assert res.passed, why(res)


def _wrong_first(prompt):
    if "must be opened first" in prompt:       # the REACH question: no way to get there from this page
        return "0"
    if prompt.startswith("Test step that found no element"):
        return "1"
    lines = [x for x in prompt.splitlines() if x[:2].strip(". ").isdigit() or x[:1].isdigit()]
    if "wrong page" in prompt:
        want = lambda x: "products" in x.lower()          # noqa: E731
    else:
        want = lambda x: "help" in x.lower()              # noqa: E731
    for x in lines:
        if want(x):
            return x.split(".")[0]
    return "0"


STEPS = [{"step": "Click Search", "op": "click", "target": "Search"},
         {"step": "Click Gadget One", "op": "click", "target": "Gadget One"},
         {"step": "Verify Gadget page", "op": "verify_text", "value": "Gadget page"}]


def test_wrong_click_that_changes_the_page_is_backtracked(page, site):
    r, res = go(page, site, "wrong.html", STEPS, _wrong_first)
    assert res.passed, why(res)
    assert page.url.endswith("gadget.html")
    js = "\n".join(res.lines)
    assert "help" not in js.lower() and "products" in js.lower()      # the script has only the right path
    assert [x["op"] for x in res.log].count("click") == 2


def test_backtrack_off_keeps_the_old_behaviour(page, site):
    r, res = go(page, site, "wrong.html", STEPS, _wrong_first, backtrack=0)
    assert not res.passed and "no matching element" in why(res)


def test_backtrack_happens_once_only(page, site):
    steps = [STEPS[0], {"step": "Click Gadget Two", "op": "click", "target": "Gadget Two"}]     # exists nowhere
    # restart=False: this is about one attempt (0.3.3's restart pins the corrected click, so its log differs)
    r, res = go(page, site, "wrong.html", steps, _wrong_first, restart=False)
    assert not res.passed
    assert [x["ok"] for x in res.log] == [True, True, False]      # open, re-picked click, the step that is not there
    assert page.url.endswith("products.html")


def test_replan_is_capped_and_told_about_the_wrong_page(page, site):
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/wrong.html"}] + STEPS, _wrong_first)
    r = TestRunner(llm, wait=2, settle=1.0, replan=1, backtrack=0)
    r.run(page, "case")
    p = next(x for x in llm.prompts if x.startswith("A test runner"))
    assert "Write at most" in p and "the first step is back" in p


DEEP = [STEPS[0], {"step": "Click Home", "op": "click", "target": "Home"}] + STEPS[1:]


def test_wrong_click_found_several_steps_later(page, site):
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/wrong.html"}] + DEEP, _wrong_first)
    res = TestRunner(llm, wait=2, settle=1.0).run(page, "case")
    assert res.passed, why(res)
    assert page.url.endswith("gadget.html")
    js = "\n".join(res.lines)
    assert "help" not in js.lower() and "products" in js.lower()
    asked = [p for p in llm.prompts if p.startswith("Test step that found no element")]
    assert len(asked) == 1 and "Click Search" in asked[0]


def test_llm_can_say_the_page_is_right(page, site):
    def choose(p):
        return "0" if p.startswith("Test step that found no element") else _wrong_first(p)
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/wrong.html"}] + DEEP, choose)
    res = TestRunner(llm, wait=2, settle=1.0).run(page, "case")
    assert not res.passed and page.url.endswith("wrong.html")


def test_effectless_click_that_was_wrong_is_redone_when_a_later_check_fails(page, site):
    steps = [{"step": "Click Apply coupon", "op": "click", "target": "Apply coupon"},
             {"step": "Verify Discount applied", "op": "verify_text", "value": "Discount applied"}]
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/quiet.html"}] + steps)
    res = TestRunner(llm, wait=1, settle=1.0).run(page, "case")
    assert res.passed, why(res)
    assert "Apply coupon code" in "\n".join(res.lines) and "Apply coupon\"" not in "\n".join(res.lines)
    assert sum(p.startswith("Test step that found no element") for p in llm.prompts) == 1


def test_failed_check_after_a_click_with_a_visible_effect_is_not_blamed_on_it(page, site):
    page.goto(f"{site}/fx.html")
    steps = [{"step": "Click Favourite", "op": "click", "target": "Favourite button"},
             {"step": "Verify Never shown", "op": "verify_text", "value": "Never shown"}]
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/fx.html"}] + steps)
    res = TestRunner(llm, wait=1, settle=1.0, backtrack=1).run(page, "case")
    assert not res.passed          # the click had a quiet effect, so it is a checkpoint; the LLM says 0 (stub: 1)


# ---- the weaknesses a vague, long case showed: no base URL, role words, a replan that restarts, guessed values ----
def test_case_without_a_url_opens_the_given_base_url(page, site):
    llm = LLM([{"step": "Go to the shop", "op": "open", "value": "the shop"},
               {"step": "Verify Shop", "op": "verify_text", "value": "Shop"}])
    res = TestRunner(llm, wait=2, base_url=f"{site}/filters.html").run(page, "1. Go to the shop\n2. Verify Shop")
    assert res.passed, why(res)
    assert page.url.endswith("filters.html") and f"{site}/filters.html" in "\n".join(res.lines)


def test_case_without_a_url_and_no_base_url_says_so(page, site):
    llm = LLM([{"step": "Click Pliers", "op": "click", "target": "Pliers link"}])
    res = TestRunner(llm, wait=1).run(page, "1. Click Pliers")
    assert not res.passed and "no URL" in why(res)


def test_link_in_the_target_is_not_a_checkbox(page, site):
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/filters.html"},
               {"step": "Click the Pliers product link", "op": "click", "target": "Pliers product link"}])
    res = TestRunner(llm, wait=2).run(page, "case")
    assert res.passed and page.url.endswith("gadget.html"), why(res)


def test_guessed_expected_value_is_not_asserted(page, site):
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/filters.html"},
               {"step": "Check the total looks right", "op": "verify_text", "value": "$30.00"}])
    r = TestRunner(llm, wait=1)
    res = r.run(page, "1. Open it\n2. Check the total looks right")
    assert res.passed and "not checked" in res.log[-1]["info"] and "30.00" not in "\n".join(res.lines)
    assert r.unverified == ["Check the total looks right"]


def test_value_from_the_case_is_still_asserted(page, site):
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/filters.html"},
               {"step": "Verify $30.00 is shown", "op": "verify_text", "value": "$30.00"}])
    res = TestRunner(llm, wait=1).run(page, "1. Open it\n2. Verify $30.00 is shown")
    assert not res.passed


def test_replan_that_restarts_from_the_top_runs_as_written(page, site):
    first = [{"step": "Open", "op": "open", "value": f"{site}/wrong.html"},
             {"step": "Click Search products", "op": "click", "target": "Search products"},
             {"step": "Click Nothing here", "op": "click", "target": "Nothing here"}]
    again = [dict(first[0]), dict(first[1]), {"step": "Click Gadget One", "op": "click", "target": "Gadget One"}]

    class L(LLM):
        def __call__(self, prompt):
            self.prompts.append(prompt)
            if prompt.startswith("Convert"):
                return json.dumps({"steps": first})
            if prompt.startswith("A test runner"):
                return json.dumps({"steps": again})
            return "1"
    res = TestRunner(L([]), wait=1, settle=1.0, replan=1, backtrack=0).run(page, "case")
    assert res.passed and page.url.endswith("gadget.html"), why(res)          # healed: the failed try is not in the script
    assert sum(x["op"] == "open" for x in res.log) == 2       # the model chose to start over: the runner did so
    assert "test.fixme" not in res.spec("t") and "NOT RECORDED" not in res.spec("t")


class FormLLM(LLM):
    def __call__(self, prompt):
        if prompt.startswith("A test fills in a form"):
            self.prompts.append(prompt)
            return json.dumps({"First name": "Asha", "Street": "12 Park Road", "City": "Pune", "Country": "India"})
        return super().__call__(prompt)


def test_fill_form_fills_the_required_fields_with_one_llm_call(page, site):
    llm = FormLLM([{"step": "Open", "op": "open", "value": f"{site}/form.html"},
                   {"step": "Fill in the address details", "op": "fill_form"},
                   {"step": "Click Proceed", "op": "click", "target": "Proceed button"},
                   {"step": "Verify Next step", "op": "verify_text", "value": "Next step"}])
    res = TestRunner(llm, wait=2, settle=1.0).run(page, "1. Open\n2. Fill in the address details\n3. Click Proceed\n4. Verify Next step")
    assert res.passed, why(res)
    js = "\n".join(res.lines)
    assert "Asha" in js and "India" in js and "Notes" not in js       # required fields only, one script line each
    assert sum(p.startswith("A test fills in a form") for p in llm.prompts) == 1


def test_disabled_button_fails_fast_with_the_reason(page, site):
    import time
    llm = LLM([{"step": "Open", "op": "open", "value": f"{site}/form.html"},
               {"step": "Click Proceed", "op": "click", "target": "Proceed button"}])
    t0 = time.time()
    res = TestRunner(llm, wait=1).run(page, "case")
    assert not res.passed and "disabled" in why(res) and time.time() - t0 < 15


def test_element_behind_a_collapsed_menu_with_another_name_is_reached(page, site):
    """The step says "German language link"; the page has a collapsed "12 languages" button and, inside, "Deutsch"."""
    seen = {"reach": 0, "choose_reach": 0}

    class Think(LLM):
        def __call__(self, prompt):
            self.prompts.append(prompt)
            if "must be opened first" in prompt:
                seen["reach"] += 1
                return next(x.split(".")[0] for x in prompt.splitlines() if "languages" in x.lower() and x[:1].isdigit())
            if prompt.startswith("A test runner"):
                return json.dumps({"steps": [{"step": "Click Deutsch", "op": "click", "target": "Deutsch link"}]})
            return super().__call__(prompt)

    steps = [{"step": "Open", "op": "open", "value": f"{site}/lang.html"},
             {"step": "Switch the article language to German", "op": "click", "target": "German language link"},
             {"step": "Verify Artikel auf Deutsch", "op": "verify_text", "value": "Artikel auf Deutsch"}]
    llm = Think(steps)
    res = TestRunner(llm, wait=1, settle=1.0, backtrack=0).run(page, "1. Open\n2. Switch the article language to German\n3. Verify Artikel auf Deutsch")
    assert seen["reach"] >= 1, why(res)
    assert page.url.endswith("de.html") and res.log[-1]["ok"], why(res)


def test_stale_click_is_not_blamed_after_going_back(page, site):
    """A click led to another page, the run went back, and a later step finds nothing: that click is not the culprit."""
    steps = [{"step": "Click Search products", "op": "click", "target": "Search products"},
             {"step": "Go back", "op": "back"},
             {"step": "Click Nothing here", "op": "click", "target": "Nothing here"}]
    res = TestRunner(LLM([{"step": "Open", "op": "open", "value": f"{site}/wrong.html"}] + steps, _wrong_first),
                     wait=1, settle=1.0, replan=0).run(page, "case")
    assert not res.passed
    assert not any("redoing" in e for e in res.events)


def _german(prompt):
    lines = [x for x in prompt.splitlines() if x[:1].isdigit()]
    want = "deutsch" if "changed nothing" in prompt else "german"
    return next((x.split(".")[0] for x in lines if want in x.lower()), "0")


def test_link_that_only_closed_a_dialog_is_not_a_success(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/dlg.html"},
             {"step": "Switch to the German edition", "op": "click", "target": "German edition link"},
             {"step": "Verify Auf Deutsch", "op": "verify_text", "value": "Auf Deutsch"}]
    res = TestRunner(LLM(steps, _german), wait=2, settle=1.0, backtrack=0).run(page, "1. Open\n2. Switch to the German edition\n3. Verify Auf Deutsch")
    assert res.passed and page.url.endswith("de.html"), why(res)
    assert "Deutsch edition" in "\n".join(res.lines) and "German edition" not in "\n".join(res.lines)


def test_click_that_closes_things_is_fine_when_the_step_says_so(page, site):
    steps = [{"step": "Open", "op": "open", "value": f"{site}/dlg.html"},
             {"step": "Dismiss the dialog", "op": "click", "target": "German edition link"}]
    res = TestRunner(LLM(steps), wait=2, settle=1.0).run(page, "case")
    assert res.passed, why(res)


def test_badge_next_to_a_link_is_not_the_link(page, site):
    """"Sign in" is only the badge's neighbour in the description ("near: Sign in"): it must not be picked for it."""
    steps = [{"step": "Open", "op": "open", "value": f"{site}/badge.html"},
             {"step": "Click Sign in", "op": "click", "target": "Sign in link"}]
    res = TestRunner(LLM(steps), wait=2, settle=1.0).run(page, "case")
    assert res.passed and page.url.endswith("de.html"), why(res)
    assert 'name: "2"' not in "\n".join(res.lines)


def test_reach_answer_in_json_mode_is_understood(page, site):
    class J(LLM):
        def __call__(self, prompt):
            self.prompts.append(prompt)
            if "must be opened first" in prompt:
                n = next(x.split(".")[0] for x in prompt.splitlines() if "languages" in x.lower() and x[:1].isdigit())
                return json.dumps([int(n), "Deutsch"])
            if prompt.startswith("A test runner"):
                return json.dumps({"steps": []})
            return super().__call__(prompt)
    steps = [{"step": "Open", "op": "open", "value": f"{site}/lang.html"},
             {"step": "Switch the article language to German", "op": "click", "target": "German language link"},
             {"step": "Verify Artikel auf Deutsch", "op": "verify_text", "value": "Artikel auf Deutsch"}]
    res = TestRunner(J(steps), wait=1, settle=1.0, backtrack=0).run(page, "1. Open\n2. Switch the article language to German\n3. Verify Artikel auf Deutsch")
    assert res.passed and page.url.endswith("de.html"), why(res)
    assert any("Deutsch" in e for e in res.events)


def test_button_target_accepts_a_link_with_that_exact_name_only(page, site):
    ok = [{"step": "Open", "op": "open", "value": f"{site}/anchor.html"},
          {"step": "Click the Add to cart button", "op": "click", "target": "Add to cart button"}]
    res = TestRunner(LLM(ok), wait=1, settle=1.0).run(page, "case")
    assert res.passed and page.url.endswith("gadget.html"), why(res)       # an anchor styled as a button still works
    bad = [{"step": "Open", "op": "open", "value": f"{site}/anchor.html"},
           {"step": "Click the Languages button", "op": "click", "target": "Languages button"}]
    res = TestRunner(LLM(bad, lambda p: "0" if "must be opened first" in p else "1"), wait=1, settle=1.0, replan=0,
                     backtrack=0).run(page, "case")
    assert not res.passed and page.url.endswith("anchor.html")          # not the link "programming languages"


def test_a_healed_script_says_so(page, site):
    first = [{"step": "Open", "op": "open", "value": f"{site}/wrong.html"},
             {"step": "Click Nothing here", "op": "click", "target": "Nothing here"}]
    again = [{"step": "Click Search products", "op": "click", "target": "Search products"}]

    class L(LLM):
        def __call__(self, prompt):
            if prompt.startswith("Convert"):
                return json.dumps({"steps": first})
            if prompt.startswith("A test runner"):
                return json.dumps({"steps": again})
            return "1"
    res = TestRunner(L([]), wait=1, settle=1.0, replan=1, backtrack=0, validate=False).run(page, "case")
    assert res.passed and res.healed == ["Click Nothing here"]
    assert "// healed:" in res.spec("t")


def test_a_healed_run_is_replayed_in_a_fresh_context(page, site):
    first = [{"step": "Open", "op": "open", "value": f"{site}/wrong.html"},
             {"step": "Click Nothing here", "op": "click", "target": "Nothing here"}]
    again = [{"step": "Click Search products", "op": "click", "target": "Search products"}]

    class L(LLM):
        def __call__(self, prompt):
            if prompt.startswith("Convert"):
                return json.dumps({"steps": first})
            if prompt.startswith("A test runner"):
                return json.dumps({"steps": again})
            return "1"
    res = TestRunner(L([]), wait=1, settle=1.0, replan=1, backtrack=0).run(page, "case")
    assert res.passed and not res.healed and any("validated" in e for e in res.events)
    js = res.spec("t")
    assert "Nothing here" not in js and "Search products" in js and "test.fixme" not in js


def test_click_after_typing_prefers_that_forms_button(page, site):
    def choose(p):
        if "submits that form" in p:
            return next((x.split(".")[0] for x in p.splitlines() if x[:1].isdigit() and "login" in x.lower()), "1")
        return "1"
    steps = [{"step": "Open", "op": "open", "value": f"{site}/formlogin.html"},
             {"step": "Type a@b.co in the email field", "op": "type", "target": "email field", "value": "a@b.co"},
             {"step": "Type pw in the password field", "op": "type", "target": "password field", "value": "pw"},
             {"step": "Click Sign in", "op": "click", "target": "Sign in"},
             {"step": "Verify Welcome back", "op": "verify_text", "value": "Welcome back"}]
    res = TestRunner(LLM(steps, choose), wait=2, settle=1.0).run(page, "1. a\n2. Type a@b.co in the email field\n3. Type pw in the password field\n4. Click Sign in\n5. Verify Welcome back")
    assert res.passed and page.url.endswith("formlogin.html"), why(res)
    assert 'name: "Login"' in "\n".join(res.lines) or "Login" in "\n".join(res.lines)
