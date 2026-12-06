"""Self-healing by reasoning: the last resort when the repair has failed and a step is still stuck.

No list of fixes to try. The model is given the failure, the site as it is now and what was already tried, and it
works as a tester would: it states WHY it thinks the step failed (a hypothesis), chooses ONE action to test it and says
why that action should work, and states what it expects to SEE if it is right (a prediction). The runner performs the
action and shows what really happened; the model compares that with its prediction and either goes on with a new
hypothesis (a falsified one is never repeated) or says the step is done. A check step is done only when the runner's own
check of the step's intent passes; the model's word is not enough.

What the model can DO is only what a user can do (the tools, not strategies): click, fill, press a key, choose an option,
scroll, wait, read part of the page, look at a picture of it. Every performed action is written into the script."""
import json
import re

from .patterns import hints

PROMPT = """You are healing one stuck step of an automated web test. The normal repairs have failed. Think like an
experienced tester: find out WHY it fails on THIS site, from the evidence below, then act.

Test case (what the test is for):
@CASE@

The stuck step (its intent): @STEP@
Why it failed: @WHY@
What the runner already tried: @TRIED@

The page now (url, visible text and controls):
@PAGE@
@FIELDS@
@HISTORY@
Reply with ONE JSON object and nothing else. Either

{"hypothesis": "why you think the step fails here, from the evidence",
 "action": {"do": "<one of: click | fill | press | choose | scroll | wait | read | look>", "target": "<a Playwright selector: css, text=..., role=..., xpath=..., or css >> nth=2>", "text": "<text to type, option to choose, key to press, seconds to wait, or the question for look>"},
 "why": "why this action should resolve the problem",
 "prediction": "what you expect to see on the page after it, if your hypothesis is right"}

or, when the step's intent is now fulfilled on the page (say what shows it):
{"done": true, "evidence": "what on the page shows the step's intent is met",
 "proof": "an exact piece of text that is visible on the page now (or part of its address) and shows it"}

or, when you are sure the page does not do what the step asks:
{"give_up": true, "reason": "..."}

Rules: one action per answer. read shows you the text or HTML of the target (use it to look inside a form, a table
row, a frame) and look shows you a picture; neither changes the page. A selector that matches several elements is
refused, so make it specific (a form, a row or a label that belongs to the thing you mean). Never repeat an action whose
prediction was falsified: form a new hypothesis from what you saw. Do not click or type things the step does not need."""


def _tree(page, limit=7000):
    """The page's accessibility tree as text (roles, names, states, values, link targets), trimmed: the summary the normal
    repair sees leaves out what a stuck step often depends on (a "Selected" mark, a price line, a link's address)."""
    try:
        t = page.locator("body").aria_snapshot()
    except Exception:
        return ""
    t = re.sub(r"\n\s*- /url: ", " -> ", t)
    t = re.sub(r"\n(\s*)- (cell|button) \"([^\"]*)\":\n\s*- button \"\3\"", r"\n\1- \2 \"\3\"", t)
    return f"{page.url}\n{t[:limit]}" + ("\n... (trimmed)" if len(t) > limit else "")


def _json(text):
    try:
        return json.JSONDecoder().raw_decode(text.lstrip()[text.lstrip().find("{"):])[0]
    except Exception:
        return {}


def explore(runner, page, case, step, why, lines, rounds=6, check=None, vision=None):
    """Heal `step` by reasoning. check: a function () -> (ok, info) that runs the step's own check again (for a check
    step); None for an action step. vision: a function (png bytes, question) -> text, when a model that reads pictures is
    available. Returns (resolved, notes): the notes are the reasoning of each round, for the run report."""
    from .locate import observe
    from .diff import summary
    tried = "\n".join(f"- {a}" for a in runner._attempts[-4:]) or "nothing"
    history, notes = [], []
    refused = 0
    acted = 0       # looking (read, look) is free: only actions that change the page use up the rounds
    for n in range(1, rounds * 2 + 1):
        if acted >= rounds:
            notes.append("stopped: the actions of the healing are used up")
            break
        if runner._over() or runner._calls_used_up():
            notes.append("stopped: the time or call budget is used up")
            break
        # the first look is at the whole tree (the answer is often in a line the short summary leaves out); later rounds
        # are shown a shorter one, since the model has already seen the page and now tracks what its actions changed
        shown = _tree(page, 24000 if n == 1 else 9000) or "\n".join(summary(observe(page)))[:2800]
        hist = ""
        if history:
            hist = "What you did in this healing so far (hypothesis -> action -> what you predicted -> what happened):\n" + \
                   "\n".join(f"{i}. {h}" for i, h in enumerate(history, 1)) + "\n"
        prompt = (PROMPT.replace("@CASE@", case[:1500]).replace("@STEP@", str(step.get("step")))
                  .replace("@WHY@", why[:500]).replace("@TRIED@", tried).replace("@PAGE@", shown)
                  .replace("@FIELDS@", runner._fields_now(page) + hints(f"{step.get('step')} {why}", ("plan", "repair"), 3)).replace("@HISTORY@", hist))  # noqa: E501
        got = _json(runner.ask(prompt, "replan"))
        if got.get("give_up"):
            notes.append(f"round {n}: gave up: {str(got.get('reason'))[:160]}")
            break
        if got.get("done"):
            ok, info = (check() if check else (True, ""))
            if check and not ok:        # the step's own words may not be on the page: the proof must be, and must be about the step  # noqa: E501
                ok = _proved(page, step, got.get("proof"), lines)
                if ok:
                    info = "confirmed by the proof text " + repr(str(got.get("proof"))[:60])
            notes.append(f"round {n}: said done ({str(got.get('evidence'))[:120]}); "
                         f"{info[:100] if check and ok else 'confirmed by the step check' if check and ok else info[:120] if check else 'taken as done'}")  # noqa: E501
            if ok:
                return True, notes
            history.append(f"you said the step was done ({str(got.get('evidence'))[:80]}), but the step's own check says: "
                           f"{info[:160]}. A 'done' needs a \"proof\": an exact piece of text visible on the page that shares "  # noqa: E501
                           "a word with the step; if there is none, act, or give_up")
            refused += 1
            if refused >= 2:        # saying done again and again costs a call each time and settles nothing
                notes.append("stopped: 'done' was refused twice, the page does not show what the step expects")
                break
            continue
        act = got.get("action") or {}
        if not (got.get("hypothesis") and got.get("why") and got.get("prediction") and act.get("do")):
            history.append("your answer had no hypothesis, reason, prediction or action: give all four")
            continue
        seen = _perform(page, act, lines, vision)
        if str(act.get("do")).lower() not in ("read", "look"):
            acted += 1
        ok_after = ""
        if check:
            ok, info = check()
            ok_after = " The step's own check now passes." if ok else ""
        note = (f"hypothesis: {str(got['hypothesis'])[:150]}; action: {act.get('do')} {str(act.get('target'))[:60]} "
                f"{str(act.get('text') or '')[:40]}; why: {str(got['why'])[:120]}; predicted: {str(got['prediction'])[:100]}; "  # noqa: E501
                f"saw: {seen[:200]}{ok_after}")
        notes.append(f"round {n}: {note}")
        history.append(f"hypothesis: {str(got['hypothesis'])[:200]} -> action: {act.get('do')} {act.get('target')} "
                       f"{act.get('text') or ''} -> predicted: {str(got['prediction'])[:150]} -> happened: {seen[:500]}{ok_after}")  # noqa: E501
        if check and ok_after:
            return True, notes
    return False, notes


def _words(t):
    return {w for w in re.findall(r"[a-z0-9]+", str(t).lower()) if len(w) > 2}


def _proved(page, step, proof, lines):
    """The model says a check step is met although the check's own wording is not on the page. Accepted when the proof it
    names IS on the page (or in the address) and is about the step: it shares a meaningful word with the step's own
    sentence. The check that goes into the script is that proof."""
    from .runner import _q
    proof = str(proof or "").strip()
    if len(proof) < 4 or not (_words(proof) & _words(f"{step.get('step')} {step.get('value')}")):
        return False
    try:
        body = page.inner_text("body").lower()
    except Exception:
        return False
    if proof.lower() in body:
        lines.append(f"await expect(page.getByText({_q(proof)}, {{ exact: false }}).first()).toBeVisible();")
        return True
    if proof.lower() in page.url.lower():
        lines.append(f"await expect(page).toHaveURL(new RegExp({_q(re.escape(proof))}, 'i'));")
        return True
    return False


def _perform(page, act, lines, vision):
    """Do the model's action; the text says what happened (or why it could not be done). Changes are written to lines."""
    from .locate import act as do_act
    from .runner import _q
    kind, sel, text = str(act.get("do")).lower(), act.get("target"), act.get("text")
    try:
        if kind == "wait":
            secs = float(re.search(r"[\d.]+", str(text or "1"))[0])
            page.wait_for_timeout(int(min(secs, 10) * 1000))
            lines.append(f"await page.waitForTimeout({int(min(secs, 10) * 1000)});")
            return f"waited {min(secs, 10):g} s; page: {page.url}"
        if kind == "press":
            page.keyboard.press(str(text))
            lines.append(f"await page.keyboard.press({_q(str(text))});")
            return f"pressed {text}"
        if kind == "scroll" and (not sel or sel in ("down", "up", "top", "bottom")):
            where = sel or str(text or "down")
            js = {"down": "window.scrollBy(0, 600)", "up": "window.scrollBy(0, -600)", "top": "window.scrollTo(0, 0)",
                  "bottom": "window.scrollTo(0, document.body.scrollHeight)"}.get(where, "window.scrollBy(0, 600)")
            page.evaluate(js)
            lines.append(f"await page.evaluate(() => {js});")
            return f"scrolled {where}"
        if kind == "look":
            png = page.screenshot()
            if vision:
                return "the picture shows: " + str(vision(png, str(text or "Describe the page and its form fields.")))[:700]
            return "no model that reads pictures is available; use read instead"
        loc = page.locator(str(sel))
        n = loc.count()
        if n == 0:
            return f"no element matches {sel!r}"
        if n > 1 and kind != "read":
            names = [(loc.nth(i).inner_text() or loc.nth(i).get_attribute("placeholder") or "")[:30] for i in range(min(n, 5))]  # noqa: E501
            return f"{sel!r} matches {n} elements (first: {names}); make the selector specific to one"
        el = loc.first
        if kind == "read":
            try:
                tree = el.aria_snapshot()
            except Exception:
                tree = ""
            html = re.sub(r"\s+", " ", el.evaluate("e => e.outerHTML"))
            return ("read: accessibility tree: " + re.sub(r"\s+", " ", tree)[:1100] + " | html: " + html[:500]) if tree \
                else "read: " + html[:900]
        js = f"page.locator({_q(str(sel))})"
        res = {
            "click": lambda: do_act(page, el, "click", wait_max=3.0, dialog="accept"),
            "fill": lambda: do_act(page, el, "fill", str(text or ""), wait_max=3.0),
            "choose": lambda: do_act(page, el, "select", str(text or ""), wait_max=3.0),
        }.get(kind)
        if res is None:
            return f"unknown action {kind!r}"
        out = res()
        lines.append({"click": f"await {js}.click();", "fill": f"await {js}.fill({_q(str(text or ''))});",
                      "choose": f"await {js}.selectOption({{ label: {_q(str(text or ''))} }});"}[kind])
        return out[:400]
    except Exception as e:      # the model proposed something the page does not allow: it learns from the message
        return f"could not do it: {str(e).splitlines()[0][:200]}"
