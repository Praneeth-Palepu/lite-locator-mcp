"""What the project has learned about web pages and how to plan for them, kept as data (patterns.json) and used at run time.

Every failure that turned out to be a PATTERN (a way pages are built that a plan keeps getting wrong) is an entry:
when it applies (regular expressions over the case text), what to write in the plan, what the runner does about it, and the
fixture page and test that hold it. relevant() picks the few entries that fit a text, so a plan call carries only the
lines that matter to its case (about 250 tokens), not the whole catalogue."""
import json
import re
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def catalogue():
    return json.loads((Path(__file__).with_name("patterns.json")).read_text(encoding="utf-8"))


def relevant(text, layer="plan", k=5):
    """The entries of this layer that fit the text, best first: score = how many of an entry's patterns match.
    An entry that matches everything (when: .*) only fills what is left."""
    scored, layers = [], (layer,) if isinstance(layer, str) else tuple(layer)
    for p in catalogue():
        if p.get("layer") not in layers:
            continue
        hits = 0
        for w in p.get("when", []):
            if w != ".*" and re.search(w, text or "", re.I):
                hits += 1
        scored.append((hits, p))
    always = [p for h, p in scored if h == 0 and ".*" in p.get("when", [])]
    chosen = [p for h, p in sorted(scored, key=lambda x: -x[0]) if h > 0][:k]
    return chosen + always[: max(0, k - len(chosen)) or 1]


def hints(text, layer="plan", k=5):
    """A short block for a prompt: the lines of the entries that fit, or '' when none do."""
    ps = relevant(text, layer, k)
    if not ps:
        return ""
    return ("Experience from earlier runs on other sites: what was met there and what worked. It is for your judgement,"
            " not a list to follow; use it only where this page and case are like it:\n" +
            "\n".join(f"- Met: {p['evidence'][:170]} Worked: {p['plan']}" if p.get("evidence") else f"- {p['plan']}"
                      for p in ps) + "\n\n")
