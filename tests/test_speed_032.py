"""A site whose network never goes idle (analytics, ads, polling) must not cost a fixed wait on every step: the runner
waits for the page to stop changing, not for the network."""
import time

from elem_rank.runner import TestRunner


def test_a_step_on_a_page_whose_network_never_goes_idle_does_not_wait_for_it(page, site):
    page.goto(f"{site}/busynet.html")
    r = TestRunner(lambda p: "1", wait=2, settle=3.0, validate=False, restart=False, backtrack=0, replan=0, script_check=None)  # noqa: E501
    t0 = time.time()
    res = r.run(page, "c", steps=[{"step": "Add to cart", "op": "click", "target": "Add to cart button"},
                                  {"step": "Added", "op": "verify_text", "value": "Added to cart"}])
    took = time.time() - t0
    assert res.passed, res.log
    assert took < 3.0, f"{took:.1f} s: the steps waited for a network that never goes idle"
