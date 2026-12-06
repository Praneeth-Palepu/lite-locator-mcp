"""The pattern catalogue: each entry is well formed, fits the texts it is meant for, stays small, and reaches the plan."""
import json
import re
from pathlib import Path

from elem_rank.patterns import catalogue, hints, relevant
from elem_rank.runner import TestRunner

ROOT = Path(__file__).resolve().parents[1]


def test_every_entry_is_complete_and_its_regexes_compile():
    ids = set()
    for p in catalogue():
        assert {"id", "layer", "when", "plan", "evidence", "runner"} <= set(p), p["id"]
        assert p["id"] not in ids
        ids.add(p["id"])
        assert p["layer"] in ("plan", "repair", "script")
        for w in p["when"]:
            re.compile(w)
        assert len(p["plan"].split()) <= 75, f"{p['id']} is too long for a prompt"
        for key in ("fixture", "test"):
            if p.get(key):
                assert (ROOT / p[key]).exists(), f"{p['id']}: {p[key]} is missing"


def test_entries_are_picked_for_the_cases_they_fit():
    def ids(text, layer="plan"):
        return [p["id"] for p in relevant(text, layer)]
    assert "dialog-answer" in ids("Click Launch confirm and dismiss it")
    assert "radio-caption" in ids("Select College as the highest level of education using the radio buttons")
    assert "custom-dropdown" in ids("Open the Select Country dropdown and search for Denmark")
    assert "visual-expectation" in ids("The selected nights are highlighted")
    assert "application-error" in ids("An internal error has occurred", "repair")


def test_a_plan_prompt_carries_few_patterns_and_a_small_block():
    text = "Open the page. Click Launch confirm and dismiss it. Select College as the education level."
    block = hints(text)
    assert 0 < len(block) // 4 < 450         # tokens, roughly
    assert block.count("\n- ") + block.startswith("- ") <= 6 or block.count("- ") <= 7


def test_the_planner_is_shown_the_matching_patterns():
    seen = []

    def llm(prompt):
        seen.append(prompt)
        return json.dumps({"steps": []})
    try:
        TestRunner(llm).plan("1. Open https://x.test | -\n2. Click Launch confirm and dismiss it | The page shows You chose: false")  # noqa: E501
    except Exception:
        pass
    assert seen and "browser dialog" in seen[0] and seen[0].index("browser dialog") < seen[0].index("Test case:")
