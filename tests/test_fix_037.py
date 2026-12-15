"""0.3.7: repairs that keep failing get the page's text and a look at it, a second redo of passed steps stops the
loop, and a 'the case may be wrong' finding is kept only when its quote is on the page."""
from lite_locator.runner import Result, TestRunner


class Page:
    def __init__(self, text):
        self.text = text

    def inner_text(self, sel, timeout=None):
        return self.text

    def screenshot(self, full_page=False):
        return b"png"


def runner(vision=None):
    r = TestRunner(lambda p, system=None: "{}", locator=object(), vision=vision)
    r.events = []
    return r


LOG = [dict(step="Click Next on Enter Insurant Data", op="click", ok=True, info="Same URL, but most of the page changed"),
       dict(step="Choose Merit Rating Bonus 1", op="select", ok=True, info="No change detected within 3.1 s."),
       dict(step="Expected: tab shows 0", op="verify_value", ok=True, info="shows 0")]


def test_redo_of_a_passed_step_is_seen():
    assert TestRunner._redoes([dict(op="click", step="Click Next on Enter Insurant Data")], LOG)


def test_restart_and_new_steps_are_not_redos():
    restart = [dict(op="open", step="Open x"), dict(op="click", step="Click Next on Enter Insurant Data")]
    assert not TestRunner._redoes(restart, LOG)
    assert not TestRunner._redoes([dict(op="click", step="Click Automobile")], LOG)


def test_a_step_that_had_no_visible_effect_may_be_redone():
    assert not TestRunner._redoes([dict(op="select", step="Choose Merit Rating Bonus 1")], LOG)
    log = [dict(step="Add a Mocha", op="click", ok=True, info="No visible effect (accepted: no other element fits)")]
    assert not TestRunner._redoes([dict(op="click", step="Add a Mocha")], log)


def test_checks_are_not_redos():
    assert not TestRunner._redoes([dict(op="verify_value", step="Expected: tab shows 0")], LOG)


def test_case_issue_kept_only_with_a_quote_on_the_page():
    r = runner()
    page = Page("Home → undefined Insurance  Please, complete the first three steps to see the price table.")
    r._case_issue(page, 'The breadcrumb reads "undefined Insurance": the case opens the app without choosing a product.')
    assert len(r.case_issues) == 1 and r.events[-1].startswith("case issue:")
    r._case_issue(page, 'The page says "your session expired".')
    assert len(r.case_issues) == 1 and r.events[-1].startswith("case issue not kept")
    r._case_issue(page, "The start page doesn't set the product type.")      # no quote at all: not kept
    assert len(r.case_issues) == 1


def test_single_quotes_and_apostrophes():
    r = runner()
    page = Page("Home undefined Insurance")
    r._case_issue(page, "The page doesn't know the type: it shows 'undefined Insurance'.")
    assert r.case_issues


def test_look_gives_text_and_at_most_two_screenshots():
    asked = []
    r = runner(vision=lambda png, q: asked.append(q) or 'It shows "undefined Insurance".')
    page = Page("Please, complete the first three steps")
    s = dict(step="Wait for Silver")
    for _ in range(3):
        out = r._look(page, s, "text did not appear")
        assert "complete the first three steps" in out
    assert len(asked) == 2 and "Wait for Silver" in asked[0]


def test_look_without_vision_is_text_only():
    r = runner()
    out = r._look(Page("hello there"), dict(step="x"), "y")
    assert "hello there" in out and "screenshot" not in out


def test_result_carries_case_issues():
    res = Result([], [], [], case_issues=["x"])
    assert res.case_issues == ["x"]


def test_remaining_steps_are_never_cut_mid_sentence():
    steps = [dict(step=f"Verify the price table shows plan number {i} with a price per year") for i in range(200)]
    text = TestRunner._remaining(steps, 0)
    rows = text.splitlines()
    assert all(r.endswith("per year") for r in rows[:-1])
    assert rows[-1].startswith("- ... and ") and len(text) < 4200
    short = TestRunner._remaining(steps[:30], 0)
    assert len(short.splitlines()) == 30 and short.endswith("per year")
