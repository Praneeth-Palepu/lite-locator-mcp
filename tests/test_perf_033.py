"""0.3.3 cost work: usage with cached tokens and USD, the script check in place of the replay, pinned elements in
replays (no new CHOOSE calls)."""
import json
import os
import shutil
import subprocess

import numpy as np
import pytest

from elem_rank import prices
from lite_locator.runner import TestRunner

REPLAY_DIR = "/private/tmp/claude-501/replay"      # a folder where Node can load @playwright/test (bench machine)


def _node_ready(folder):
    if not (os.path.isdir(folder) and shutil.which("node") and shutil.which("npx")):
        return False
    return subprocess.run(["node", "-e", "require.resolve('@playwright/test')"], cwd=folder,  # noqa: S603,S607
                          capture_output=True, timeout=30).returncode == 0


# ---------- prices ----------
def test_model_names_map_to_the_table_exactly():
    assert prices.model_key("claude-haiku-4-5") == "claude-haiku-4-5"
    assert prices.model_key("claude-haiku-4-5-20251001") == "claude-haiku-4-5"
    assert prices.model_key("us.anthropic.claude-haiku-4-5-20251001-v1:0") == "claude-haiku-4-5"
    assert prices.model_key("claude-opus-4-5@20251101") is None        # not in the table
    assert prices.model_key("claude-opus-5-5") == "claude-opus-5-5"
    assert prices.model_key("claude-opus-5") == "claude-opus-5"
    assert prices.model_key("claude-opus-5-9") is None                  # an unknown model is not priced as a neighbour
    assert prices.model_key("haiku") is None                            # an alias names different models over time
    assert prices.model_key("gpt-4o-mini") is None


def test_usd_counts_fresh_cached_and_written_input_at_their_own_rates():
    # haiku 4.5: 1.00 in, 0.10 cache read, 1.25 cache write, 5.00 out per million
    cost = prices.usd("claude-haiku-4-5", input_tokens=10_000, output_tokens=1_000, cache_read=6_000, cache_write=2_000)
    assert cost == pytest.approx((2_000 * 1.00 + 6_000 * 0.10 + 2_000 * 1.25 + 1_000 * 5.00) / 1e6)
    assert prices.usd("gpt-4o-mini", 1000, 100) is None
    assert prices.usd("gpt-4o-mini", 1_000_000, 0, prices={"gpt-4o-mini": (0.15, 0.075, 0.15, 0.6)}) == pytest.approx(0.15)
    assert prices.usd("anything", 1_000_000, 0, prices=(2.0, 0.2, 2.5, 10.0)) == pytest.approx(2.0)


# ---------- usage from the model's reply ----------
class Msg:
    def __init__(self, content, usage_metadata=None, response_metadata=None, usage=None):
        self.content, self.usage_metadata = content, usage_metadata
        self.response_metadata, self.usage = response_metadata or {}, usage


class LangChainLike:
    """A LangChain chat model: input_tokens is the whole prompt, input_token_details says what the cache did."""
    model = "claude-haiku-4-5-20251001"

    def invoke(self, messages):
        return Msg("1", usage_metadata={"input_tokens": 1000, "output_tokens": 10,
                                        "input_token_details": {"cache_read": 800, "cache_creation": 100}})


def test_langchain_usage_keeps_cached_tokens_and_prices_the_call():
    r = TestRunner(LangChainLike(), script_check=None)
    assert r._ask("pick one", "choose") == "1"
    u = r.usage["choose"]
    assert (u["calls"], u["input_tokens"], u["output_tokens"]) == (1, 1000, 10)
    assert (u["cached_input_tokens"], u["cache_write_tokens"], u["unpriced_calls"]) == (800, 100, 0)
    assert u["usd"] == pytest.approx((100 * 1.00 + 800 * 0.10 + 100 * 1.25 + 10 * 5.00) / 1e6)


def test_anthropic_sdk_style_usage_counts_the_uncached_remainder_plus_the_cache():
    class U:
        input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 50, 5, 900, 0

    def fn(prompt):
        return Msg([{"type": "text", "text": "2"}], response_metadata={"model_name": "claude-sonnet-5-5"}, usage=U())
    r = TestRunner(fn, script_check=None)
    assert r._ask("pick one", "choose") == "2"
    u = r.usage["choose"]
    assert (u["input_tokens"], u["cached_input_tokens"]) == (950, 900)
    assert u["usd"] == pytest.approx((50 * 2.00 + 900 * 0.10 + 5 * 10.00) / 1e6)


def test_a_model_without_usage_is_estimated_and_not_priced():
    r = TestRunner(lambda p: "1", script_check=None)
    r._ask("x" * 400, "choose")
    u = r.usage["choose"]
    assert u["input_tokens"] == 100 and u["unpriced_calls"] == 1 and u["usd"] == 0.0


# ---------- whole runs (local pages) ----------
class LLM:
    def __init__(self, first, again=()):
        self.first, self.again, self.prompts = first, list(again), []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("Convert"):
            return json.dumps({"steps": self.first})
        if prompt.startswith("A test runner"):
            return json.dumps({"steps": self.again})
        return "1"

    def chooses(self):
        return [p for p in self.prompts if not p.startswith(("Convert", "A test runner"))]


def healed_case(site):
    first = [{"step": "Open", "op": "open", "value": f"{site}/wrong.html"},
             {"step": "Click Nothing here", "op": "click", "target": "Nothing here"}]
    again = [{"step": "Click Search products", "op": "click", "target": "Search products"}]
    return first, again


def test_result_usd_is_none_when_any_call_is_unpriced(page, site):
    first, again = healed_case(site)
    res = TestRunner(LLM(first, again), wait=1, settle=1.0, replan=1, backtrack=0, script_check=None).run(page, "case")
    assert res.usage and res.usd is None
    priced = TestRunner(LLM(first, again), wait=1, settle=1.0, replan=1, backtrack=0, script_check=None,
                        prices=(1.0, 0.1, 1.25, 5.0)).run(page, "case")
    assert priced.usd and priced.usd > 0


@pytest.mark.parametrize("memo", ["kept", "cleared"])
def test_a_replay_pins_the_elements_and_asks_no_new_choice(page, site, monkeypatch, memo):
    """strict=True: the model chooses every element of the first run. The replay of the healed plan (a fresh browser)
    takes the same elements, pinned, and asks no CHOOSE question. memo="cleared" empties the CHOOSE memo before each
    attempt (0.3.2's behaviour), so the pins alone must keep the replay free of questions."""
    if memo == "cleared":
        real_once = TestRunner._run_once

        def once(self, *a, **k):
            self._memo = {}
            return real_once(self, *a, **k)
        monkeypatch.setattr(TestRunner, "_run_once", once)
    first, again = healed_case(site)
    llm = LLM(first, again)
    r = TestRunner(llm, wait=1, settle=1.0, replan=1, backtrack=0, strict=True, script_check=None)
    during = []
    real = llm.__call__

    class Spy(LLM):
        def __call__(self, prompt):
            during.append((r._validating, prompt.startswith(("Convert", "A test runner"))))
            return real(prompt)
    r.llm = r.planner = Spy.__new__(Spy)
    r.llm.__dict__ = llm.__dict__
    res = r.run(page, "case")
    assert res.passed and any("validated" in e for e in res.events), res.events
    chooses_first = [v for v, plan in during if not plan and not v]
    chooses_replay = [v for v, plan in during if not plan and v]
    assert chooses_first, "strict mode should have asked the model in the first run"
    assert chooses_replay == [], f"the replay asked {len(chooses_replay)} CHOOSE question(s)"


def test_the_memo_lives_for_the_whole_case_not_one_attempt(page, site):
    r = TestRunner(LLM([]), wait=1, settle=1.0, script_check=None)
    r._memo["the same question"] = "3"
    r._run_once(page, "case", [{"step": "Open", "op": "open", "value": f"{site}/wrong.html"}])
    assert r._memo.get("the same question") == "3"      # a replay is one more attempt of the same case


@pytest.mark.skipif(not _node_ready(REPLAY_DIR), reason="needs Node with @playwright/test in " + REPLAY_DIR)
def test_the_script_check_takes_the_place_of_the_replay(page, site):
    first, again = healed_case(site)
    llm = LLM(first, again)
    r = TestRunner(llm, wait=1, settle=1.0, replan=1, backtrack=0, script_check=REPLAY_DIR)
    res = r.run(page, "case")
    assert res.passed and res.script == "passed", (res.script, res.events)
    assert not any("validated" in e or "replay in a fresh" in e for e in res.events), res.events
    assert any(e.startswith("script check: the exported script passed") for e in res.events)


@pytest.mark.skipif(not _node_ready(REPLAY_DIR), reason="needs Node with @playwright/test in " + REPLAY_DIR)
def test_the_replay_is_the_fallback_when_the_script_fails(page, site, monkeypatch):
    first, again = healed_case(site)
    r = TestRunner(LLM(first, again), wait=1, settle=1.0, replan=1, backtrack=0, script_check=REPLAY_DIR, restart=False)
    calls = []
    real = TestRunner._run_script

    def script(self, res, folder):
        calls.append(1)
        return "Error: first script failed at line 3" if len(calls) == 1 else real(self, res, folder)
    monkeypatch.setattr(TestRunner, "_run_script", script)
    res = r.run(page, "case")
    assert len(calls) == 2, res.events
    assert any("validated" in e for e in res.events), res.events
    assert res.passed and res.script == "passed"
    assert any("the replayed plan's script passed" in e for e in res.events)


def test_a_restart_carries_over_only_named_unambiguous_choices():
    from elem_rank.runner import _chosen_by_key, _pinned
    key = TestRunner._key
    steps = [
        {"op": "click", "target": "Add to cart", "_chosen": "#add1", "_chosen_named": True},
        {"op": "click", "target": "Add to cart", "_chosen": "#add2", "_chosen_named": True},     # same kind, 2 elements
        {"op": "type", "target": "Email", "_chosen": "#email", "_chosen_named": True},
        {"op": "click", "target": "Basket", "_chosen": "img.icon", "_chosen_named": False},      # a guess: not carried
        {"op": "click", "target": "Nothing here", "_chosen": "#x", "_chosen_named": True, "_healed": True},
    ]
    known = _chosen_by_key(steps, key)
    assert set(known) == {"type|email"}
    p = _pinned(dict({"op": "type", "target": "Email"}, **known["type|email"]))
    assert p["_pin"] == "#email"
    assert _pinned({"op": "click", "_chosen": "#a", "_pin": "#b"})["_pin"] == "#b"       # a repair's pin is kept


# --- per-element embedding cache (opt-in) ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def ranker():
    from elem_rank.lite import LiteRanker
    return LiteRanker()


DOCS = ["button Add to cart", "link Home", "textbox Search products", "button Checkout", "link Sign in"]


def test_default_first_matches_032_batched(ranker):
    ranker.per_element = False
    s = ranker.first("click checkout", DOCS, ("page", 1))
    ref = ranker.embed(DOCS) @ ranker.embed([ranker.cfg["query_prefix"] + "click checkout"])[0]
    assert np.allclose(s, ref)


def test_per_element_vectors_do_not_depend_on_neighbours(ranker):
    ranker.per_element, ranker.vec = True, {}
    a = dict(zip(DOCS, ranker.first("click checkout", DOCS, None), strict=True))
    ranker.vec = {}
    rev = DOCS[::-1] + ["heading Your basket", "link Help"]
    b = dict(zip(rev, ranker.first("click checkout", rev, None), strict=True))
    assert all(abs(a[d] - b[d]) < 1e-6 for d in DOCS)   # equal up to matmul rounding
    ranker.per_element = False


def test_per_element_cache_is_bounded_and_reuses(ranker, monkeypatch):
    ranker.per_element, ranker.vec = True, {}
    monkeypatch.setattr(type(ranker), "VEC_CAP", 3)
    calls = []
    real = ranker.embed
    monkeypatch.setattr(ranker, "embed", lambda t, bs=64: calls.append(list(t)) or real(t, bs))
    ranker.first("q", DOCS[:2], None)
    ranker.first("q", DOCS[:2], None)
    assert [c for c in calls if c[0] in DOCS] == [[DOCS[0]], [DOCS[1]]]   # second page view embeds nothing new
    ranker.first("q", DOCS, None)
    assert len(ranker.vec) == 3 and list(ranker.vec) == DOCS[2:]
    ranker.per_element = False


def test_locator_flag_reaches_ranker():
    from elem_rank.locate import Locator
    assert Locator().rk.per_element is False
    assert Locator(per_element=True).rk.per_element is True
