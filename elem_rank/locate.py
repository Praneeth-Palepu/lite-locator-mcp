"""Library API: shortlist the page elements for a test step, for agents that build their own LLM prompts.

    from lite_locator import Locator
    loc = Locator()                                   # loads the models once (a few seconds)
    hits = loc.find(page, "Enter standard_user in the username field")   # Playwright sync Page
    hits = await loc.afind(page, step)                # Playwright async Page
    hits = loc.find(snapshot_text, step)              # a Playwright MCP snapshot you already have

    hits[0]["locator"]   'page.getByTestId("username")' (Page input, checked on the live page) or hits[0]["ref"]
    hits.prompt          short text for the LLM prompt, instead of the whole accessibility tree
    hits.tokens, hits.full_tokens, hits.fallback_full_tree

No PyTorch and no MCP needed: onnxruntime + tokenizers + numpy, with the models bundled in the package.
"""
import inspect
import json

import numpy as np
from pathlib import Path

from .common import doc
from . import stable as _stable
from .frames import frame_list_async, frame_list_sync, frame_prefix, root_of, with_frame

JS = (Path(__file__).parent / "extract.js").read_text()
ARIA = {"button", "link", "textbox", "searchbox", "checkbox", "radio", "combobox", "heading", "img", "tab", "menuitem",
        "switch", "slider", "spinbutton", "option", "listitem", "cell", "columnheader"}
STABLE = ("plain", "card-scoped", "stable")


def locator(e):
    """A Playwright locator suggestion, most robust first (inside the frame_locator chain for elements in an iframe)."""
    return with_frame(_locator(e), e.get("frame"))


def _locator(e):
    a, name = e.get("attrs", {}), (e.get("name") or "").replace('"', '\\"')
    if a.get("testid"):
        # getByTestId only reads data-testid (Playwright's default); data-test / data-qa need a CSS attribute locator
        attr = a.get("testid_attr") or "data-testid"
        if attr == "data-testid":
            return f'page.getByTestId("{a["testid"]}")'
        return f"page.locator('[{attr}=\"{a['testid']}\"]')"
    if a.get("ce") and e.get("css"):      # a rich-text editor (contenteditable) is not a "textbox" to Playwright's roles
        return f'page.locator("{e["css"]}")'
    if e.get("role") in ARIA and name and len(name) <= 80:
        return f'page.getByRole("{e["role"]}", {{ name: "{name}", exact: true }})'
    if a.get("placeholder"):
        return f'page.getByPlaceholder("{a["placeholder"]}", {{ exact: true }})'
    if e.get("kind") == "text" and e.get("text") and len(e["text"]) <= 80:
        return f'page.getByText("{e["text"]}", {{ exact: true }})'
    return f'page.locator("{e.get("css", "")}")'


def _q(t):
    return json.dumps(t, ensure_ascii=False)


def py_locator(e, js=None, how="plain"):
    """The same locator in Playwright Python syntax, for generated test code (to act from Python use to_locator()).
    js/how: the resolved JavaScript locator and strategy from resolve(), to carry over card scoping and .nth(i)."""
    a, name = e.get("attrs", {}), e.get("name") or ""
    if a.get("testid"):
        attr = a.get("testid_attr") or "data-testid"
        css = "[" + attr + "=" + _q(a["testid"]) + "]"
        base = f'get_by_test_id({_q(a["testid"])})' if attr == "data-testid" else f"locator({_q(css)})"
    elif a.get("ce") and e.get("css"):
        base = f'locator({_q(e["css"])})'
    elif e.get("role") in ARIA and name and len(name) <= 80:
        base = f'get_by_role({_q(e["role"])}, name={_q(name)}, exact=True)'
    elif a.get("placeholder"):
        base = f'get_by_placeholder({_q(a["placeholder"])}, exact=True)'
    elif e.get("kind") == "text" and e.get("text") and len(e["text"]) <= 80:
        base = f'get_by_text({_q(e["text"])}, exact=True)'
    else:
        base = f'locator({_q(e.get("css", ""))})'
    root = frame_prefix(e.get("frame"), py=True)
    if how == "card-scoped":
        root = f'{root}.locator({_q(e["card_sel"])}).filter(has_text={_q(e["card"])})'
    out = f"{root}.{base}"
    if how.startswith("positional") and js and js.endswith(")") and ".nth(" in js:
        out += js[js.rindex(".nth("):]
    return out


def _base(root, e):
    """The plain locator (same preference order as locator()) under `root` (the page or a scoping locator)."""
    a, name = e.get("attrs", {}), e.get("name") or ""
    if a.get("testid"):
        attr = a.get("testid_attr") or "data-testid"
        return root.get_by_test_id(a["testid"]) if attr == "data-testid" else root.locator(f'[{attr}="{a["testid"]}"]')
    if a.get("ce") and e.get("css"):
        return root.locator(e["css"])
    if e.get("role") in ARIA and name and len(name) <= 80:
        return root.get_by_role(e["role"], name=name, exact=True)
    if a.get("placeholder"):
        return root.get_by_placeholder(a["placeholder"], exact=True)
    if e.get("kind") == "text" and e.get("text") and len(e["text"]) <= 80:
        return root.get_by_text(e["text"], exact=True)
    return root.locator(e["css"]) if e.get("css") else None


def _steps(page, e):
    """Generic locator fallbacks as a generator of Playwright calls, so one body serves the sync and async APIs:
    1. plain (test id / role+name / placeholder / text / css)
    2. card-scoped, for repeated labels: container.filter({hasText: card title}) + the plain locator inside it
    3. positional .nth(i) among the plain matches (always unique, but breaks if the page order changes)
    Yields awaitables/values to evaluate; returns (locator string, live match count, strategy)."""
    s = locator(e)
    fp = frame_prefix(e.get("frame"))      # "page", or page.frameLocator(...) for an element inside an iframe
    root = root_of(page, e)
    loc = _base(root, e)
    n = (yield loc.count()) if loc else 0
    if n == 1:
        return s, 1, "plain"
    if e.get("card") and e.get("card_sel"):
        scope = root.locator(e["card_sel"]).filter(has_text=e["card"])
        if (yield scope.count()) == 1 and (yield _base(scope, e).count()) == 1:
            card = e["card"].replace('"', '\\"')
            return f'{fp}.locator("{e["card_sel"]}").filter({{ hasText: "{card}" }})' + s[len(fp):], 1, "card-scoped"
    if n > 1:
        k = yield loc.evaluate_all("(els, idx) => els.findIndex(x => x.getAttribute('data-er-idx') === idx)", str(e["idx"]))
        if k >= 0:
            return f"{s}.nth({k})", 1, "positional (brittle)"
    return s, n, "unresolved"


def resolve(page, e):
    """(locator string, live match count, strategy) on a sync Playwright page."""
    g = _steps(page, e)
    try:
        v = next(g)
        while True:
            v = g.send(v)
    except StopIteration as r:
        return r.value
    except Exception:
        return locator(e), 0, "unresolved"


async def aresolve(page, e):
    """resolve() for an async Playwright page."""
    g = _steps(page, e)
    try:
        v = next(g)
        while True:
            v = g.send(await v)
    except StopIteration as r:
        return r.value
    except Exception:
        return locator(e), 0, "unresolved"


CLICK_EVENTS = {"click", "mousedown", "mouseup", "pointerdown", "pointerup", "touchstart", "touchend"}
CLICK_HOPS = 3  # a listener on the element or up to 3 parents (Disney's sits on the parent of the "English" div)


def _mark_clickable(els, listeners, tree):
    """Flag text elements that have a click listener on themselves or a near parent: JS-only controls the
    accessibility tree shows as plain text. Listeners on body / html / document (one handler for the whole page,
    common in React and Angular) are ignored, else everything would look clickable."""
    on = {x["backendNodeId"] for x in listeners if x.get("type") in CLICK_EVENTS and x.get("backendNodeId")}
    parent, idx, stack = {}, {}, [(tree["root"], None)]
    while stack:
        n, par = stack.pop()
        parent[n["backendNodeId"]] = par
        a = n.get("attributes") or []
        if "data-er-idx" in a:
            idx[int(a[a.index("data-er-idx") + 1])] = n
        for c in (n.get("children") or []) + (n.get("shadowRoots") or []):
            stack.append((c, n))
    for e in els:
        n = idx.get(e["idx"])
        if e["kind"] == "interactive" or n is None:
            continue
        for _ in range(CLICK_HOPS + 1):
            if n is None or n.get("nodeName") in ("BODY", "HTML", "#document"):
                break
            if n["backendNodeId"] in on:
                e["clickable"] = True
                break
            n = parent.get(n["backendNodeId"])


def _listeners_sync(page, els):
    try:  # Chromium only (CDP); other browsers simply skip the signal
        cdp = page.context.new_cdp_session(page)
        doc = cdp.send("Runtime.evaluate", {"expression": "document"})["result"]["objectId"]
        ls = cdp.send("DOMDebugger.getEventListeners", {"objectId": doc, "depth": -1, "pierce": True})["listeners"]
        _mark_clickable(els, ls, cdp.send("DOM.getDocument", {"depth": -1, "pierce": True}))
        cdp.detach()
    except Exception:
        pass


async def _listeners_async(page, els):
    try:
        cdp = await page.context.new_cdp_session(page)
        doc = (await cdp.send("Runtime.evaluate", {"expression": "document"}))["result"]["objectId"]
        ls = (await cdp.send("DOMDebugger.getEventListeners", {"objectId": doc, "depth": -1, "pierce": True}))["listeners"]
        _mark_clickable(els, ls, await cdp.send("DOM.getDocument", {"depth": -1, "pierce": True}))
        await cdp.detach()
    except Exception:
        pass


def _css_slot(e):
    """List key for page elements: links whose CSS paths differ only in :nth-of-type indexes are items of one list."""
    import re
    if e.get("role") != "link" or not e.get("css"):
        return None
    return re.sub(r":nth-of-type\(\d+\)", "", e["css"])


def _zin(s):
    """z-scores over the reranked top-k only; everything else just below their minimum (the ranker marks those with
    a large negative offset that must not dominate the statistics)."""
    s = np.asarray(s, dtype=float)
    inside = s > -500
    v = s[inside]
    out = np.full_like(s, 0.0)
    out[inside] = (v - v.mean()) / (v.std() + 1e-6)
    if (~inside).any():  # small pages: every element is in the top-k
        lo = out[inside].min() if inside.any() else 0.0
        out[~inside] = lo - 1.0 + (s[~inside] - s[~inside].max()) * 1e-3  # keep their order, below the top-k
    return out


def rank_step(rk, step, docs, key):
    """Scores for a step. Data-entry steps ("Type pliers in the search box") are scored by their target element AND
    as written, equally weighted: the target keeps a value that also appears on the page (a "Pliers" category) from
    winning, and the value still helps where it names an option of the dropdown or tells look-alike fields apart.
    Returns (scores, reranker logits for the cut policy)."""
    from .steps import target_of
    q = target_of(step)
    st, lg = rk.rank(q, docs, key)
    if q == step:
        return st, lg
    so, _ = rk.rank(step, docs, key)
    return _zin(st) + _zin(so), lg


def _extract_sync(page, max_elements):
    """The page's elements, then those of each visible iframe (tagged with their frame_locator chain)."""
    els = page.evaluate(JS, max_elements)["elements"]
    for fr, chain in frame_list_sync(page):
        try:
            more = fr.evaluate(JS, max(200, max_elements - len(els)))["elements"]
        except Exception:  # noqa: S112 - the frame navigated away
            continue
        els += [dict(e, frame=chain) for e in more]
    return els


async def _extract_async(page, max_elements):
    els = (await page.evaluate(JS, max_elements))["elements"]
    for fr, chain in await frame_list_async(page):
        try:
            more = (await fr.evaluate(JS, max(200, max_elements - len(els))))["elements"]
        except Exception:  # noqa: S112
            continue
        els += [dict(e, frame=chain) for e in more]
    return els


class Hits(list):
    """The shortlist (best first) plus what an agent needs to build its prompt."""
    prompt: str
    tokens: int
    full_tokens: int
    total: int
    fallback_full_tree: bool  # True: don't trust the shortlist alone for this step, send the LLM the full tree


class Locator:
    def __init__(self, lam=0.01, model_dir=None, per_element=False):
        """lam: the RL cut policy's price per candidate (0.005 = more candidates and higher recall, 0.02 = fewer).
        model_dir: an ONNX bundle folder; default is the one shipped in the package.
        per_element: embed each element alone and cache it by text across pages (faster, order-independent; see
        LiteRanker.first). Off by default: it changes about 9% of top-1 picks, so it waits for a site bench."""
        from .lite import LiteRanker, bundle_dir
        self.lam, self.rk = lam, LiteRanker(model_dir or bundle_dir())
        self.rk.per_element = per_element

    def _rank(self, step, docs, cap, els=None):
        s, lg = rank_step(self.rk, step, docs, ("page", hash(tuple(docs))))  # same page -> embeddings reused
        if els is not None:
            from .snapshot import demote_orphans
            s = demote_orphans(s.copy(), els)
        k = self.rk.cut(lg, self.lam) or 5
        k = min(k, cap) if cap else k
        return sorted(range(len(docs)), key=lambda i: -s[i])[:k], s

    @staticmethod
    def _ordinal_first(top, els, step, slot):
        """Ordinal steps ("open the first product"): the nth item of the page's main repeated list goes first."""
        from .steps import ordinal_of, pick_ordinal
        pos = ordinal_of(step)
        if pos is None:
            return top
        chrome = {"aside", "nav", "header", "footer", "navigation", "banner", "contentinfo", "complementary"}

        def grouped(skip):
            groups = {}
            for i, e in enumerate(els):
                key = slot(e)
                if key is not None and e.get("name") and not (skip and e.get("landmark") in chrome):
                    groups.setdefault(key, []).append(i)
            ident = lambda i: (els[i]["name"], (els[i].get("attrs") or {}).get("href", ""))     # noqa: E731
            return {k: v for k, v in groups.items() if len({ident(i) for i in v}) == len(v)}  # distinct items
        # "the first book": the main list, not the sidebar's category links or a menu (they are often longer)
        i = pick_ordinal(grouped(True), pos)
        if i is None:
            i = pick_ordinal(grouped(False), pos)
        if i is not None:
            els[i]["_ord"] = True       # picked by position: the runner needs no second opinion
        return top if i is None else [i] + [j for j in top if j != i][: max(len(top) - 1, 1)]

    def _snapshot(self, text, step, cap, details=None):
        from .snapshot import elements, line, merge_details
        els = merge_details(elements(text), details)
        docs = [doc(e) for e in els]
        top, s = self._rank(step, docs, cap, els) if els else ([], None)
        top = self._ordinal_first(top, els, step, lambda e: (e.get("list") or (None,))[0])
        hits = Hits({"rank": r + 1, "score": round(float(s[i]), 3), "ref": els[i]["ref"], "role": els[i]["role"],
                     "name": els[i]["name"], "card": els[i].get("card", ""), "line": line(els[i])}
                    for r, i in enumerate(top))
        best = els[top[0]] if top else None
        dup = best and not best.get("card") and sum(
            e["role"] == best["role"] and e["text"].lower() == best["text"].lower() for e in els) > 1
        return self._finish(hits, [h["line"] for h in hits], docs, not hits or bool(dup))

    def _finish(self, hits, lines, docs, fallback):
        hits.prompt = "\n".join(lines)
        hits.tokens, hits.full_tokens = len(hits.prompt) // 4, sum(len(d) for d in docs) // 4
        hits.total, hits.fallback_full_tree = len(docs), fallback
        return hits

    def _page_hits(self, els, top, s, resolved):
        hits = Hits()
        for r, (i, (loc, n, how)) in enumerate(zip(top, resolved, strict=True)):
            e = els[i]
            hits.append({"rank": r + 1, "score": round(float(s[i]), 3), "locator": loc, "py": py_locator(e, loc, how),
                         "element": e,
                         "matches": n, "strategy": how,
                         "role": e["role"], "name": e.get("name") or "", "card": e.get("card", ""),
                         "clickable": bool(e.get("clickable")), "doc": doc(e)})
        lines = [f'{h["rank"]}. {h["doc"]}\n   locator: {h["locator"]}' for h in hits]
        return hits, lines

    def find(self, page_or_snapshot, step, max=None, verify=True, max_elements=1500, details=None, roles=None):
        """Shortlist for one step. page_or_snapshot: a Playwright sync Page, or Playwright MCP snapshot text.
        verify: check each locator on the live page and fall back (card-scoped, then positional) when not unique.
        details: for snapshot text, DOM attributes of buttons / links (snapshot.DETAILS_JS) to describe unnamed ones."""
        if isinstance(page_or_snapshot, str):
            return self._snapshot(page_or_snapshot, step, max, details)
        page = page_or_snapshot
        if inspect.iscoroutinefunction(page.evaluate):
            raise TypeError("async Playwright page: use `await locator.afind(page, step)`")
        els = _extract_sync(page, max_elements)
        if roles:       # only elements that can take the action (a sort list among 60 product buttons)
            els = [e for e in els if e.get("role") in roles]
        _listeners_sync(page, [e for e in els if not e.get("frame")])
        docs = [doc(e) for e in els]
        if not els:
            return self._finish(Hits(), [], docs, True)
        top, s = self._rank(step, docs, max)
        top = self._ordinal_first(top, els, step, _css_slot)
        resolved = [resolve(page, els[i]) if verify else (locator(els[i]), None, "unverified") for i in top]
        hits, _ = self._page_hits(els, top, s, resolved)
        if verify:  # locators with database IDs / positional CSS -> label, card heading, row or text
            _stable.make_stable(page, hits, step, to_locator)
        lines = [f'{h["rank"]}. {h["doc"]}\n   locator: {h["locator"]}' for h in hits]
        return self._finish(hits, lines, docs, verify and hits[0]["strategy"] not in STABLE)

    async def afind(self, page_or_snapshot, step, max=None, verify=True, max_elements=1500):
        """find() for an async Playwright Page (snapshot text works too)."""
        if isinstance(page_or_snapshot, str):
            return self._snapshot(page_or_snapshot, step, max)
        page = page_or_snapshot
        els = await _extract_async(page, max_elements)
        await _listeners_async(page, [e for e in els if not e.get("frame")])
        docs = [doc(e) for e in els]
        if not els:
            return self._finish(Hits(), [], docs, True)
        top, s = self._rank(step, docs, max)
        top = self._ordinal_first(top, els, step, _css_slot)
        resolved = [await aresolve(page, els[i]) if verify else (locator(els[i]), None, "unverified") for i in top]
        hits, _ = self._page_hits(els, top, s, resolved)
        if verify:
            await _stable.amake_stable(page, hits, step, to_locator)
        lines = [f'{h["rank"]}. {h["doc"]}\n   locator: {h["locator"]}' for h in hits]
        return self._finish(hits, lines, docs, verify and hits[0]["strategy"] not in STABLE)


# ---------- what an action changed (instead of full snapshots) ----------

WAIT_MAX = 3.0   # seconds to keep checking for a late change (slow server responses) before reporting "no change"
POLL = 0.5


def to_locator(page, hit):
    """A live Playwright Locator for a find() hit (built with Playwright calls, never eval), or a Locator as is."""
    if not isinstance(hit, dict):
        return hit  # already a Locator
    e, how, js = hit["element"], hit.get("strategy", "plain"), hit.get("locator", "")
    if hit.get("stable"):
        return _stable.live(root_of(page, e), hit["stable"])
    root = root_of(page, e)
    if how == "card-scoped":
        root = root.locator(e["card_sel"]).filter(has_text=e["card"])
    loc = _base(root, e)
    if how.startswith("positional") and ".nth(" in js:
        loc = loc.nth(int(js[js.rindex(".nth(") + 5:-1]))
    return loc


def _with_frames(main, parts):
    """The page's accessibility snapshot followed by the snapshot of each iframe, indented under an iframe line, so
    a change inside a frame (a payment form, an embedded widget) is a change of the page."""
    out = [main]
    for chain, text in parts:
        out.append(f"- iframe {json.dumps(chain[-1])}:")
        out.append("\n".join("  " + ln for ln in text.splitlines()))
    return "\n".join(out)


def observe(page):
    """The page state to compare against after an action (sync Playwright page)."""
    from .diff import Snap
    parts = []
    for fr, chain in frame_list_sync(page):
        try:
            parts.append((chain, fr.locator("body").aria_snapshot()))
        except Exception:  # noqa: S112 - the frame went away
            continue
    try:
        main = page.locator("body").aria_snapshot(timeout=3000)
    except Exception:      # a frameset page has no body: its frames are the page
        main = ""
    return Snap(page.url, page.title(), _with_frames(main, parts))


async def aobserve(page):
    from .diff import Snap
    parts = []
    for fr, chain in await frame_list_async(page):
        try:
            parts.append((chain, await fr.locator("body").aria_snapshot()))
        except Exception:  # noqa: S112
            continue
    try:
        main = await page.locator("body").aria_snapshot(timeout=3000)
    except Exception:      # a frameset page has no body: its frames are the page
        main = ""
    return Snap(page.url, await page.title(), _with_frames(main, parts))


_OPTS_JS = "e => e.options ? [...e.options].map(o => [(o.label || o.text || '').trim(), o.value]) : null"


def _match_option(opts, value):
    """select_option keyword arguments for `value` among opts [(label, value)]: its label (any case), else its value
    attribute, else its 1-based position ("2", "#2", "2nd option"), else a label that contains it. Anything that is not
    a native <select> (opts is None) or has no such option keeps the plain label form."""
    import re
    v = str(value if value is not None else "").strip()
    if not opts:
        return {"label": value}
    for lab, _ in opts:
        if lab == v:
            return {"label": lab}
    for lab, _ in opts:
        if lab.lower() == v.lower():
            return {"label": lab}
    for _, val in opts:
        if val and val.lower() == v.lower():
            return {"value": val}
    m = re.fullmatch(r"#?(\d+)(?:st|nd|rd|th)?(?:\s+option)?", v.lower())
    if m and 1 <= int(m[1]) <= len(opts):
        return {"index": int(m[1]) - 1}
    for lab, _ in opts:
        if v and v.lower() in lab.lower():
            return {"label": lab}
    # the words of the wish, without filler, against the words of each label ("price from low to high" -> "Price (low to
    # high)"): the label that holds all of them; ties go to the one with the fewest extra words
    stop = {"the", "a", "an", "by", "from", "of", "in", "and", "option", "sort", "order", "choose", "select"}
    toks = lambda t: [w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in stop]      # noqa: E731

    def in_order(want, have):       # the wish's words appear in the label in the same order
        it = iter(have)
        return all(w in it for w in want)
    want = toks(v)
    if want:
        fits = [(len(toks(lab)) - len(want), lab) for lab, _ in opts if in_order(want, toks(lab))]
        if fits:
            return {"label": min(fits)[1]}
    return {"label": value}


def select_args(el, value):
    """How to choose `value` in a sync Locator (see _match_option)."""
    try:
        opts = el.evaluate(_OPTS_JS)
    except Exception:
        opts = None
    return _match_option(opts, value)


async def aselect_args(el, value):
    try:
        opts = await el.evaluate(_OPTS_JS)
    except Exception:
        opts = None
    return _match_option(opts, value)


def _do(el, action, value):
    def keys():     # real key presses (autocomplete, masked fields, search-as-you-type): clear first, then type
        el.fill("")
        el.press_sequentially(value or "", delay=40)
    return {"click": lambda: el.click(), "dblclick": lambda: el.dblclick(), "hover": lambda: el.hover(),
            "fill": lambda: el.fill(value or ""), "type": lambda: el.press_sequentially(value or ""),
            "keys": keys,
            "select": lambda: el.select_option(**select_args(el, value)), "check": lambda: el.check(),
            "uncheck": lambda: el.uncheck(), "press": lambda: el.press(value or "Enter")}[action]


async def _ado(el, action, value):
    """_do for an async Locator: the action is run here."""
    if action == "keys":
        await el.fill("")
        return await el.press_sequentially(value or "", delay=40)
    if action == "select":
        return await el.select_option(**await aselect_args(el, value))
    return await _do(el, action, value)()


def _extra(tabs, dialogs, dialog_choice):
    out = [f"A browser dialog appeared: {m!r} (it was {'accepted' if dialog_choice == 'accept' else 'dismissed'})."
           for m in dialogs]
    return out + [f"A new tab opened: {u}" for u in tabs]


def act(page, hit, action, value=None, wait_max=WAIT_MAX, dialog="dismiss", prompt_text=None):
    """Do one action on a find() hit (or a Playwright Locator) and return what changed, as a few lines: a navigation
    summary, the added/removed/changed elements, or "No change detected within N s" (after waiting for late
    responses). New tabs and browser dialogs are reported; dialog: "dismiss" (default) or "accept".
    action: click | dblclick | hover | fill | type | select | check | uncheck | press."""
    from .diff import VALIDATION_ACTIONS, VALIDATION_JS, noise, outcome, validation_lines
    import time
    b1 = observe(page)
    page.wait_for_timeout(300)
    before = observe(page)
    quiet = noise(b1.snapshot, before.snapshot) if b1.url == before.url else frozenset()
    tabs, dialogs = [], []
    on_page = lambda p: tabs.append(p.url)
    on_dialog = lambda d: (dialogs.append(d.message), d.accept(prompt_text) if dialog == "accept" and prompt_text is not None else d.accept() if dialog == "accept" else d.dismiss())  # noqa: E501
    page.context.on("page", on_page)
    page.on("dialog", on_dialog)
    try:
        _do(to_locator(page, hit), action, value)()
        t0 = time.time()
        try:    # a click that navigates: the new document first (fast when nothing navigates). Not "network idle":
            # analytics, ads and polling keep a shop's network busy forever, and the tree polling below sees the change
            page.wait_for_load_state("domcontentloaded", timeout=int(wait_max * 1000))
        except Exception:  # noqa: S110 - still navigating: the polling below waits for it
            pass
        page.wait_for_timeout(int(POLL * 1000))
        after, seen = observe(page), []
        while True:
            text = outcome(before, after, quiet, time.time() - t0, _extra(tabs, dialogs, dialog), seen)
            if time.time() - t0 >= wait_max:
                break
            page.wait_for_timeout(int(POLL * 1000))
            nxt = observe(page)
            if "No change detected" not in text and nxt.snapshot == after.snapshot:
                break  # changed, and settled
            seen.append(after.snapshot)
            after = nxt
        if "No change detected" in text and action in VALIDATION_ACTIONS:  # a submit the browser itself blocked?
            try:
                text += "\n" + validation_lines(page.evaluate(VALIDATION_JS))
            except Exception:  # page gone / navigated meanwhile
                pass
        return text.rstrip()
    finally:
        page.context.remove_listener("page", on_page)
        page.remove_listener("dialog", on_dialog)


async def aact(page, hit, action, value=None, wait_max=WAIT_MAX, dialog="dismiss", prompt_text=None):
    """act() for an async Playwright page."""
    from .diff import VALIDATION_ACTIONS, VALIDATION_JS, noise, outcome, validation_lines
    import time
    b1 = await aobserve(page)
    await page.wait_for_timeout(300)
    before = await aobserve(page)
    quiet = noise(b1.snapshot, before.snapshot) if b1.url == before.url else frozenset()
    tabs, dialogs = [], []
    on_page = lambda p: tabs.append(p.url)

    async def on_dialog(d):
        dialogs.append(d.message)
        await (d.accept(prompt_text) if dialog == "accept" and prompt_text is not None else d.accept() if dialog == "accept" else d.dismiss())  # noqa: E501
    page.context.on("page", on_page)
    page.on("dialog", on_dialog)
    try:
        await _ado(to_locator(page, hit), action, value)
        t0 = time.time()
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=int(wait_max * 1000))
        except Exception:  # noqa: S110 - still navigating: the polling below waits for it
            pass
        await page.wait_for_timeout(int(POLL * 1000))
        after, seen = await aobserve(page), []
        while True:
            text = outcome(before, after, quiet, time.time() - t0, _extra(tabs, dialogs, dialog), seen)
            if time.time() - t0 >= wait_max:
                break
            await page.wait_for_timeout(int(POLL * 1000))
            nxt = await aobserve(page)
            if "No change detected" not in text and nxt.snapshot == after.snapshot:
                break  # changed, and settled
            seen.append(after.snapshot)
            after = nxt
        if "No change detected" in text and action in VALIDATION_ACTIONS:  # a submit the browser itself blocked?
            try:
                text += "\n" + validation_lines(await page.evaluate(VALIDATION_JS))
            except Exception:  # page gone / navigated meanwhile
                pass
        return text.rstrip()
    finally:
        page.context.remove_listener("page", on_page)
        page.remove_listener("dialog", on_dialog)
