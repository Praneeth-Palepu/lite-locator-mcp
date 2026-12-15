"""Plan once, execute with the library: a manual test case is run with a handful of small LLM calls instead of an
agent loop that re-sends the whole conversation on every step.

1. plan: one LLM call turns the test case into structured steps (open / click / type / select / check / press /
   back / verify_*). Values are taken from the test case text, never from the model's copy of it.
2. execute: for each action the library finds the element itself (find + rank) and acts when it is sure: the top
   match is clearly ahead of the second, fits the action (type -> a text box) and resolves to one element, or its
   own title appears in the step ("Claw Hammer", not "Claw Hammer with Shock Reduction Grip"). Otherwise the LLM
   picks from the shortlist (a ~300-token prompt). A click that changes nothing goes back to the LLM once.
3. verify steps are checked in the browser by code; a value mismatch is shown to the LLM before the step fails, in
   case the wrong element was read.
4. the result carries a Playwright test (JavaScript) with stable locators and waits on what each action changed
   (new page title, a badge that went from 1 to 2), plus the LLM usage.

    from lite_locator.runner import TestRunner
    runner = TestRunner(llm)                    # a LangChain chat model, or any function: prompt -> text
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        result = runner.run(page, open("case.txt").read())
    print(result.passed, result.usage)
    open("case.spec.js", "w").write(result.spec("Login and add to cart"))

A failed case can be run again with the LLM choosing every element: TestRunner(llm, strict=True).
"""
import difflib
import json
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

from .frames import roots as frame_roots
from .locate import _OPTS_JS, Locator, _match_option, act, to_locator
from . import prices as _prices
from .patterns import hints as _pattern_hints
from .stable import ORDINAL, VOLATILE, stable_for

PLAN = """Convert the manual test case into JSON steps for a test runner. Ops:
open(value=url) | click(target) | dblclick(target) = double click (edit in place) | type(target, value) |
select(target, value=option text, its value or its position such as 2nd; custom dropdowns too) | check(target) |
uncheck(target) | press(value=key, e.g. Enter, Tab) | back | verify_text(value=text that must be visible) |
verify_absent(value=text that must not be shown) | verify_url(value=part of the URL) |
verify_value(target, value=expected value or text of that one element) |
type_keys(target, value) = type with real key presses, for search-as-you-type, autocomplete and masked fields |
hover(target) | scroll(target=element to bring into view, or value=down|up|top|bottom) |
upload(target=the file field, value=file path) | drag(target=what to drag, value=where to drop it) |
wait(value=seconds, or the text to wait for) | switch_tab(value=first|last|previous|text in the tab title or URL) |
close_tab | verify_count(target=what is counted, value=number, "at least N" or "at most N") |
verify_condition(target=the part of the page it is about, value=the expected result in the test case's own words) =
an expected result none of the other checks can prove as written; the runner works out on the page how to check it |
fill_form(target=which form, optional; value=the details the test case gives, if any) = "fill in the address /
details / the required fields" when the test case does not list each field
"step" is the original sentence. target describes the element in plain words. "X is listed / shown" -> verify_text
with X; "is not listed" / "no longer listed" -> verify_absent; an exact message in quotes -> verify_text with that
message; "the field / badge / first item shows N" -> verify_value. A verify value is only the text expected on the page
(a message, a name, a price such as $28.30), never words that say where it is ("line total", "the cart shows"),
copied word for word from the test case; one verify step per expected text ("name X, price Y" = two steps).
Test cases come in any format ("Steps | Expected Result" rows, Gherkin Given/When/Then, prose, abbreviations): turn
every action and every expected result into steps, in order. Preconditions ("Pre-req: X is in the cart", "Given I have
opened X") become the steps that create that state. Every step is ONE action on ONE element, so a sentence that does
several things becomes several steps, with nothing left out:
- "Add X to the cart" = click the product X, then click the Add to cart button (then accept a popup if one is mentioned)
- "Login as U / P" = click the login link, type U in the username field, type P in the password field, click the
  Log in button
- "Send the message M" or "submit the form" = type each field, then click the send / submit button
- "Go to checkout" = click the cart link, then click the checkout / place order button
- "any" / "some" item (no name given) = the first one listed
- a position word (first, second, last) stays in the target of the step it applies to: "start booking the first room"
  = click "Book now button of the first room"
- "mark / tick / complete an item as done" = check its checkbox: target "checkbox of <item>"; "delete / remove an
  item" with a delete icon = hover the item if the icon only shows on hover, then click its delete button
- "go to the next / previous page" = click the pagination link; "verify X is shown" = verify_text with the exact text
  the page shows, never a descriptive phrase such as "a description" or "the price" (use verify_count or skip it)
Use open only with a full URL; going to a page by its link ("open the cart") is a click.
Example (made-up values; take every real value from the test case, never from this example):
{"steps": [{"step": "Type blue widget in the search box", "op": "type", "target": "search box", "value": "blue widget"},
{"step": "Verify the product Example Item is not listed", "op": "verify_absent", "value": "Example Item"}]}
A step may also carry "times": N (do it N times: "click Next 3 times"), "optional": true (only needed sometimes:
"if a cookie banner appears, accept it") or "if_text": "text" (do it only when that text is shown). To use a value
the page shows (an order number) in a later step, add save(target=where it is shown, value=variable name) and write
{variable name} in the later step's value. A click whose effect is not visible on the page (copy a coupon code, track
an event) carries "no_effect": true, so the runner does not take it for a wrong element.
"For each of the first 3 items" = write those steps out 3 times.
Every verify step also carries "proves": "all" when the check, as written, proves the whole expected result it comes
from, or "part" when it proves only some of it; the runner then checks the rest of that expected result too.
Answer with JSON only.

Test case:
"""
REPLAN = PLAN.rsplit("Test case:", 1)[0].replace(
    "Convert the manual test case into JSON steps for a test runner.",
    "A test runner is running a manual test case and one step failed. Work out why, then write the steps that are still "
    "to run, starting with a repaired version of the failed step, as JSON steps for the runner.", 1) + """Test case:
@CASE@

What the runner did so far: each step, the code it recorded, and what happened:
@TRACE@

The step that failed: @STEP@
Error: @WHY@
@KIND@Earlier repair attempts in this run (what failed, what was concluded, what was written):
@TRIED@
If an attempt above failed again the same way, its approach does not work here: take a different one (another element or
role, the frame the text is in, scroll or wait first, a step the case leaves out), not a reworded copy of it.
Elements on the page that match the failed step's words (numbered):
@CANDS@
@EXTRA@The page now:
@PAGE@

First work out WHY it failed, yourself, from the evidence above: the trace, the error, the page, what the earlier
attempts concluded, and whatever experience from earlier runs fits this page. Then decide. Reply with JSON only:
{"diagnosis": "one sentence", "action": "one sentence: what you will do and why that fixes it", "decision": "retarget" or "steps" or "skip" or "fail", "candidate": number, "wrong_step": number, "case_issue": "optional, see below", "steps": [ ... ]}
- "retarget": use this whenever the right element is in the numbered list. The failed step was right but the runner took the wrong element (or none): give the number of the listed
  element it should act on ("steps" can then be left out; the step is run again on that element).
- "skip": only for an action (never a check) whose result the page already shows, such as a click on a filter that is
  already selected: the step is treated as done and the run goes on.
- "steps": the failed step needs rewriting, or steps the case leaves out must come first.
- "fail": the page really does not do what the case says.
"wrong_step" (optional, with "steps"): when an earlier step of the numbered list above is marked OK but the code it
recorded acted on an element that is not what that step names (a footer button for "Add to cart", a link for "Go to the
cart"), give its number: the runner will not choose that element again for that kind of step. Then write that step
again in "steps", with the page's own words for the element.
For "steps": the steps still to run, starting with a repaired version of the failed step. The browser is on the page
shown above with the earlier steps done, and your steps run EXACTLY as you write them, from there: the runner does not
reword, reorder or drop any of them. If an earlier step must happen again (it did the wrong thing, or must be answered
differently), write it again and it is done again; if the run must start over, begin with "open" and the site's URL.
A step that acts on an element of the numbered list above may carry "element": its number; the runner then acts on
exactly that element instead of searching the page by the step's words.
Never change a value the test case states and never drop or weaken a check to make the run pass: when the page really does
not do what the case says, the decision is "fail" and "steps" is [].
Steps marked OK in the trace did happen. If the page now asks for something they already did (a message to complete
steps that passed, a blank or "undefined" value where the case gave one), redoing them once is reasonable; if the trace
or the earlier attempts show they were already redone, the page contradicts them: do not redo them again.
"case_issue" (optional): when the evidence shows the test case cannot work as written on this site, because its
starting point or setup is wrong (it opens a page that needs an earlier step, a value it depends on was never set),
say so in one sentence that quotes the page's exact words in quotes. It is reported to the person who wrote the case;
the case is never changed for it. A step the case leaves out may still be written first in "steps" if it is clear.
Write at most @MAX@ steps: only what is needed to finish the case. Do not explore.
"""
def failure_class(why):
    """The kind of failure, from its error text (for reports; the repair prompt gets the facts, not a recipe)."""
    w = (why or "").lower()
    if re.search(r"plan has no|not saved by an earlier|not a usable variable|no address to open|no url", w):
        return "missing_value"
    if re.search(r"still loading|page is blank|timeout|timed out|net::", w):
        return "loading"
    if re.search(r"cannot count|found \d+, expected|^found 0|expected none|item \d+ of its list", w):
        return "count"
    if re.search(r"is shown, not|text still shown|does not show|mismatch|not shown|expected .* but", w):
        return "text"
    if re.search(r"no effect|intercept|covered|not visible|changed nothing|not enabled|disabled|blocked", w):
        return "blocked"
    if re.search(r"no matching|not found|no option|no checkbox|no open tab|has no option", w):
        return "missing"
    return "other"


CHOOSE = """Test step: {step}
Candidate elements on the page:
{cands}
{note}Reply with only the number of the element this step acts on, or 0 if none fits."""

BACK = """Test step that found no element: {step}
The page now: {page}
The run got here through these clicks, each of which changed the page:
{clicks}
One of them was probably the wrong element: it took the run to a page that does not have what the step needs, or it
showed no effect and the right element was another one.
Reply with only the number of the click to redo with another element, or 0 if the page is right and the element is just
not there.
"""

FORM = """A test fills in a form. Test case:
@CASE@
Step: @STEP@
Details the step gives: @GIVEN@
Empty fields on the page (label | type | options):
@FIELDS@
Give realistic test values for the fields (use any value the test case or the step gives for a field). Names, street,
city, a valid-looking postcode and a phone number as needed; options must be one of those listed.
Answer with JSON only: {"<label exactly as listed>": "<value>"}"""

FILL = ("A test case was turned into steps, but these steps have no value. For each numbered step give the exact value the "
        "test case states for it (the text to type, the option to select, the text or value to expect), copied exactly "
        "from the test case; NONE when the test case does not state one. A field that must be empty is \"\". "
        "Reply with JSON only, like {{\"1\": \"value\", \"2\": \"NONE\"}}.\n\nTest case:\n{case}\n\nSteps "
        "(op | target | sentence):\n{rows}")
REACH = """Test step: {step}
The element this step needs is not on the page yet: it is probably inside a dialog or menu that must be opened first,
or on another page (e.g. a product page). The element may carry another name than the step uses (a language such as
German is listed as Deutsch, a cart may be a bag icon). Elements on the page now:
{cands}
Elements marked [opens: ...] open a menu or panel that holds the words shown.
Answer in exactly two lines. Line 1: only the number of the ONE element to click first to get there, or 0 if none of
them leads there. Line 2: the name the element this step needs will probably have once it is visible (as the page
writes it: Deutsch for German, a bag icon's label for the cart), or - when it is the step's own wording."""

# names that must be on a candidate: capitalised words, and model numbers such as XJ-200 (a letter and a digit; not "2nd")
NAMES = r"\b(?:[A-Z][\w-]*|(?!\d+(?:st|nd|rd|th)\b)(?=[\w-]*[A-Za-z])(?=[\w-]*\d)[\w-]+)"
ANY = re.compile(r"\b(?:any|some|a random|whichever)\b(?! of the following)", re.I)
# where the element is, not what it is called: "Address field of the Signing up is easy! form", "Delete in the row of Bob"
SCOPE = re.compile(r"\s+(?:of|in|within|inside|under|on|from|for)\s+(?:the\s+|a\s+)?(?:row|card|item|entry)\s+(?:of|for)\b.*$|"
                   r"\s+(?:of|in|within|inside|under|on|from)\s+(?:the\s+|a\s+)?.{2,80}?\b(?:form|section|panel|dialog|modal|"
                   r"popup|table|row|card|box|area|page|block|list|menu|sidebar|header|footer|column|tab|frame|window)\b.*$", re.I)


def _scope_split(target):
    """("Address field", "of the Signing up is easy! form"): the element's own name and the place it is in. Only the
    name is matched against an element's name; the place is a hint for choosing between look-alikes."""
    t = str(target or "")
    m = SCOPE.search(t)
    if not m or m.start() == 0:
        return t, ""
    return t[:m.start()], m[0].strip()

# words that say what kind of control it is, not what it is called ("the All filter" = the link "All")
KIND_WORDS = {"button", "link", "the", "a", "an", "filter", "tab", "option", "menu", "item", "icon", "checkbox", "radio",
              "toggle", "switch", "label", "field", "control", "dropdown", "nav", "navigation"}
# verbs a test case uses for pressing a button whose label may differ ("send the form" = the Submit button)
ACTION_VERBS = {"send", "submit", "book", "reserve", "buy", "order", "pay", "confirm", "save", "continue", "apply",
                "proceed", "finish", "complete", "search", "register", "create", "join", "login", "log", "sign"}
NOT_CLICKABLE = {"label", "checkbox", "radio", "switch", "textbox", "searchbox", "combobox", "spinbutton", "slider"}
FIT = {"type": {"textbox", "searchbox", "spinbutton", "combobox"}, "select": {"combobox", "listbox"},
       "check": {"checkbox", "radio", "switch"}, "uncheck": {"checkbox", "switch"}}
FIT["type_keys"] = FIT["type"]
ACTION = {"click": "click", "type": "fill", "select": "select", "check": "check", "uncheck": "uncheck",
          "hover": "hover", "type_keys": "keys"}
CODE = {"click": ".click()", "fill": ".fill({v})", "select": ".selectOption({{ label: {v} }})", "check": ".check()",
        "uncheck": ".uncheck()", "hover": ".hover()", "keys": ".pressSequentially({v}, {{ delay: 40 }})"}
# what verify_count counts when the target is a kind of element rather than a text
COUNT_ROLES = {"row": "row", "link": "link", "button": "button", "heading": "heading", "image": "img",
               "img": "img", "checkbox": "checkbox", "radio": "radio", "option": "option", "tab": "tab",
               "listitem": "listitem", "list item": "listitem", "textbox": "textbox", "cell": "cell"}
# short visible texts of test-id elements: what an action changed (a badge 1 -> 2), to wait on in the script
MARKS_JS = """() => { const out = {}, seen = new Set(), ATTRS = ['data-test', 'data-testid', 'data-qa', 'id'];
  const generated = (v) => /\\d{3,}|^:r|^[0-9a-f]{8}-|^(?:ember|react-|radix-|mui-|ng-)/i.test(v);   // made-up ids
  for (const e of document.querySelectorAll('[data-test],[data-testid],[data-qa],[id]')) {
    const k = ATTRS.find(a => e.getAttribute(a) !== null && (a !== 'id' || !generated(e.id)));
    if (!k || (k === 'id' && !/^[A-Za-z][\\w-]*$/.test(e.id))) continue;
    const key = k + '=' + e.getAttribute(k);
    if (seen.has(key)) { delete out[key]; continue; } seen.add(key);
    const t = (e.innerText || '').trim();
    if (t.length && t.length <= 40 && !e.children.length && e.offsetParent !== null) out[key] = t;
    if (seen.size > 400) break; }
  return out }"""
TITLE_JS = """e => { const x = e.querySelector('h1,h2,h3,h4,h5,h6');
  const lab = (e.labels && e.labels[0]) ? e.labels[0].innerText : '';
  return (x ? x.innerText : (lab || e.getAttribute('aria-label') || e.innerText || '')).trim() }"""


def _own(doc):
    """The element's own description, without the words of its surroundings ("near: Sign in"): a cart badge that sits
    next to the Sign in link is not the Sign in link."""
    own = re.split(r" \| (?:near|section|in|card): ", doc)[0].lower()
    card = re.search(r" \| card: ([^|]*)", doc)
    if card and not re.sub(r"^\[\w+\]\s*", "", own).split(" | ")[0].strip():
        own += " " + card[1].lower()      # an unnamed checkbox / icon button is known by the item it belongs to
    near = re.search(r" \| near: ([^|]*)", doc)
    if near and re.match(r"\[(?:textbox|searchbox|combobox|spinbutton|checkbox|radio)", own):
        if not re.sub(r"^\[\w+\]\s*", "", own).split(" | ")[0].strip():
            own += " " + near[1].lower()      # an unlabelled field is known by the text next to it
    return own


def _words(t):
    """Text as one run of lower-case words, punctuation gone: "T-Shirt" and "t shirt" (an id built from it) compare equal."""
    return " " + re.sub(r"[\W_]+", " ", t.lower()).strip() + " "


def _squash(t):
    """Text with case, spaces and punctuation gone: "Sign-In", "sign in" and "signin" make the same claim."""
    return re.sub(r"[\W_]+", "", str(t).lower())


SIGN_UP = re.compile(r"\b(?:sign(?:s|ing|ed)?[ -]?up|register(?:s|ing|ed)?|registration|creates? (?:an? |a new |new )?account|"
                     r"new (?:user|account))\b", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _one_time(case):
    """The values a site takes only once: the email and the username a sign-up step registers. Run the case again (a
    restart, a replay, the exported script) with the same ones and the site answers "already exists"."""
    vals = []
    for line in str(case).splitlines():
        if not SIGN_UP.search(line):
            continue
        vals += [m.rstrip(".,") for m in EMAIL.findall(line)]
        vals += re.findall(r"\b(?:user ?name|user ?id|login (?:name|id)|handle)\s+(?:as\s+|of\s+|is\s+|=\s*|:\s*)?['\"]?([\w.@+-]*\w)", line, re.I)
    out = []
    for v in vals:
        if len(v) >= 3 and v not in out:
            out.append(v)
    return out


class _Said(list):
    """The run's events, each one also told as it happens (live reasoning): what failed, what the model concluded, what
    it decided to do and why."""

    def __init__(self, say, items=()):
        super().__init__(items)
        self._say = say

    def append(self, x):
        super().append(x)
        self._say(x)

    def __iadd__(self, xs):
        xs = list(xs)
        for x in xs:
            self._say(x)
        return super().__iadd__(xs)


def _mem_key(key):
    """A step kind for memory: the action and its target's words ("click|the Add to Cart button" ->
    "click|add cart"), so the same element is found for the same kind of step in other cases."""
    op, _, t = str(key).partition("|")
    w = [x.rstrip("s") for x in _words(t).split() if x not in TestRunner._SKIP_WORDS and len(x) > 1]
    return op + "|" + (" ".join(w) or _words(t).strip())


def _first_error(out):
    """The part of a Playwright Test report that says why the script stopped: the error and the line it stopped at."""
    out = re.sub(r"\x1b\[[0-9;]*m", "", str(out or ""))
    k = out.find("Error:")
    if k < 0:
        return out.strip()[-1200:]
    body = out[k:]
    cut = re.search(r"\n\s*(?:attachment #|Error Context:|\d+ (?:failed|passed))", body)
    return (body[:cut.start()] if cut else body).strip()[:1500]


def _keep(local, n):
    """How much of a value stays when its last n characters are made new: a site's length limit on a username or an
    email holds for the new value too (one character at least stays, so the value still reads as the case's)."""
    return local[:len(local) - n] if len(local) > n else local[:1] if len(local) > 1 else local


def _fresh_value(v, tag):
    """The same value made new, of the same length: "asha.1@example.com" -> "as3k9f@example.com", "writer1" ->
    "wri3k9f". A value shorter than the tag gets the tag added (it can not stay as short and be new)."""
    if EMAIL.fullmatch(v):
        local, dom = v.split("@", 1)
        return _keep(local, len(tag)) + tag + "@" + dom
    return _keep(v, len(tag)) + tag


def _swap(text, mapping):
    """Every one-time value in a text replaced by its fresh one, in one pass (an email holding the username is replaced
    whole, not twice)."""
    if not mapping or not isinstance(text, str):
        return text
    pat = re.compile("|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True)))
    return pat.sub(lambda m: mapping[m[0]], text)


def _with_particle(target, name):
    """"Log" in "Log in button" is half a name: the phrase "Log in" (a short lowercase word after it) is the other form."""
    m = re.search(re.escape(name) + r"\s+([a-z]{1,3})\b", target or "")
    return f"{name} {m[1]}" if m else name


def _has_name(doc, name):
    """Is `name` what this element is: its own name, or, for an element with only a generic name ("Add to cart"), the
    item it belongs to (its card's heading)?  Compared as words, so spelling differences in punctuation do not matter."""
    card = re.search(r" \| card: ([^|]*)", doc)
    have = _own(doc) + " " + (card[1] if card else "")
    if _words(name) in _words(have):
        return True
    # "Log in" / "Login", "e-mail" / "email", "check out" / "checkout": one word or two, the same name
    squash = lambda t: re.sub(r"[^a-z0-9]+", "", t.lower())      # noqa: E731
    return len(squash(name)) >= 4 and squash(name) in squash(have)


def _name(doc):
    """An element's own name from its description: "[link] Add to cart | id=x | near: ..." -> "add to cart"."""
    return re.sub(r"^\[\w+\]\s*", "", _own(doc)).split(" | ")[0].strip()


def _q(s):
    return json.dumps(s, ensure_ascii=False)


ON = {"checked", "ticked", "on", "true", "selected", "yes"}
OFF = {"unchecked", "unticked", "not checked", "not ticked", "off", "false", "not selected", "no"}
EMPTY_WORDS = re.compile(r"\b(?:empty|blank|cleared|no (?:text|value)|nothing)\b|\bis not filled\b", re.I)
NOT_EMPTY = re.compile(r"\b(?:not|isn'?t|is no longer|never)\s+(?:be\s+|been\s+)?(?:empty|blank)\b|\bnon[- ]?(?:empty|blank)\b|"
                       r"\b(?:has|have|shows?|holds?|contains?)\s+(?:a |some )?(?:value|text)\b|\b(?:is|are|gets?) filled(?: in)?\b", re.I)
CHECKED_WORDS = re.compile(r"\b(?:is|are|be|being|should be|remains?)\s+(?:checked|ticked)\b", re.I)
UNCHECKED_WORDS = re.compile(r"\bunchecked\b|\bnot (?:checked|ticked|selected)\b|\bunticked\b|\bdeselected\b", re.I)


def _missing(v, op):
    """A check whose value the model left out. An explicit "" (an empty field) or False (unchecked) is a value, not a gap;
    only None is missing, and for text checks "" says nothing."""
    return v is None or (v == "" and op != "verify_value")


def _respan(v, text):
    """The test case's own spelling of a value the model copied with changed spacing ("$28. 30" -> "$28.30"); the
    value unchanged when it is not in the text at all."""
    want = re.sub(r"\s+", "", v).lower()
    chars = [(i, c) for i, c in enumerate(text) if not c.isspace()]
    flat = "".join(c for _, c in chars).lower()
    k = flat.find(want)
    if want and k >= 0:
        return text[chars[k][0]:chars[k + len(want) - 1][0] + 1]
    # garbled copy ("Slip Joint P's"): the closest run of words in the step, if it is close enough
    words = text.split()
    best, score = v, 0.0
    for i in range(len(words)):
        for j in range(i + 1, min(len(words), i + 12) + 1):
            cand = " ".join(words[i:j]).strip(".,;:")
            r = difflib.SequenceMatcher(None, cand.lower(), v.lower()).ratio()
            if set(re.findall(r"\d+", v)) - set(re.findall(r"\d+", cand)) or len(cand) < 0.85 * len(v):
                continue        # a shorter piece that loses a number ("radio 2" -> "Radio") is a different value, not a repair
            if r > score:
                best, score = cand, r
    return best if score >= 0.75 else v


@dataclass
class Result:
    """Outcome of one test case: per-step log, the recorded script lines and the LLM usage."""
    steps: list
    log: list
    lines: list
    usage: dict = field(default_factory=dict)
    popups: list = field(default_factory=list)      # browser dialog messages seen during the run
    events: list = field(default_factory=list)      # how the run recovered: backtracks, replans (what, and why)
    not_run: list = field(default_factory=list)     # planned steps that never ran (a failure, or no time left)
    plan_issues: list = field(default_factory=list)  # plan rows that were incomplete or repaired: index, op, why (no values)
    elapsed: float = 0.0
    once: list = field(default_factory=list)        # sign-up data this run typed: made fresh each time the script runs
    script: str = ""        # the exported script run on its own: "passed", "failed: ...", "not checked: ..." ("" = not run)
    case_issues: list = field(default_factory=list)  # the case may be wrong as written (each quotes the page): for its author

    @property
    def usd(self):
        """What the case cost in USD (all its calls, replays and restarts included); None when a call's model has no
        price (see TestRunner(prices=...))."""
        rows = self.usage.values()
        if any(u.get("unpriced_calls") for u in rows):
            return None
        return round(sum(u.get("usd", 0.0) for u in rows), 6)

    @property
    def cached_share(self):
        """The share of all input tokens that was read from the prompt cache (0..1)."""
        tin = sum(u.get("input_tokens", 0) for u in self.usage.values())
        return round(sum(u.get("cached_input_tokens", 0) for u in self.usage.values()) / tin, 4) if tin else 0.0

    @property
    def healed(self):
        """The steps that failed and were repaired by a replan: the script follows the repaired path, so read it once."""
        return [x["step"] for x in self.log if x.get("healed")]

    @property
    def passed(self):
        return bool(self.log) and all(x["ok"] or x.get("healed") for x in self.log)

    def spec(self, title="test"):
        """The Playwright test (JavaScript) for this run. A failed run gives a test marked fixme, with the failing
        step as a comment, so an incomplete script never passes by accident."""
        lines = list(self.lines)
        if self.healed and self.passed:
            lines = _guard_repeats(lines)
            lines.insert(0, f"// healed: replanned after failing at {self.healed[0]!r}; "
                            "review that the repaired path is what the case means")
        if self.popups or any("dialogs" in x or "dialogAnswer" in x for x in lines):     # popups: accept them, keep their text
            lines = ["const dialogs = [];", "let dialogAnswer = null;",
                     "page.on('dialog', d => { dialogs.push(d.message()); const a = dialogAnswer; dialogAnswer = null; "
                     "(a && a.dismiss ? d.dismiss() : a && a.text != null ? d.accept(a.text) : d.accept()).catch(() => {}); });"] + lines
        once = [v for v in self.once if any(v in x for x in lines)]
        if once:    # a site takes a sign-up once: each run of the script registers new data, used the same way everywhere
            pat = re.compile("|".join(re.escape(v) for v in sorted(once, key=len, reverse=True)))
            names = {v: f"once{i + 1}" for i, v in enumerate(once)}

            def lit(m):
                s = json.loads(m[0])
                if not pat.search(s):
                    return m[0]
                parts, k = [], 0
                for h in pat.finditer(s):
                    parts += [_q(s[k:h.start()]), names[h[0]]]
                    k = h.end()
                parts.append(_q(s[k:]))
                return "(" + " + ".join(x for x in parts if x != '""') + ")"
            lines = [re.sub(r'"(?:[^"\\]|\\.)*"', lit, x) for x in lines]
            head = ["const RUN = Date.now().toString(36).slice(-4);     // fresh sign-up data on every run, same length"]
            for v in once:
                a, b = (v.split("@", 1)[0], "@" + v.split("@", 1)[1]) if EMAIL.fullmatch(v) else (v, "")
                head.append(f"const {names[v]} = {_q(_keep(a, 4))} + RUN" + (f" + {_q(b)}" if b else "") + ";")
            lines = head + lines
        body = "\n".join("  " + x for x in lines)
        fn = "test"
        if not self.passed:
            bad = next((x for x in self.log if not x["ok"] and not x.get("healed")), None)
            fn = "test.fixme"
            if bad:
                info = bad["info"][:160].replace("\n", " ")
                body += f"\n  // NOT RECORDED: step failed: {bad['step']}: {info}"
            for k in self.not_run:      # what the script is missing is listed, not silently shorter
                body += f"\n  // NOT RUN: {k}"
        helper = VISUAL_HELPER if "toMatchVisualExpectation(" in body else ""
        return (f"import {{ test, expect }} from '@playwright/test';\n{helper}\n"
                f"{fn}({_q(title)}, async ({{ page }}) => {{\n{body}\n}});\n")


_REPEATABLE = re.compile(r"^await (.+?)\.(?:fill|click|check|uncheck|selectOption|dblclick|hover|pressSequentially)\(")


_DLG_WORD = r"(?:alert|confirm(?:ation)?|prompt|dialog|pop-?up|box|window|message)"


def _dialog_answer(step):
    """How the step answers the browser dialog its click opens, when the sentence says so: "click Launch confirm and
    dismiss it" -> ("dismiss", None); "click Launch prompt and type Zed then accept" -> ("accept", "Zed"). None: the
    default, accept (what a user pressing OK does)."""
    t = step or ""
    m = re.search(r"\b(?:and|then|,)\s+(?:type|enter)\s+['\"]?(.+?)['\"]?,?\s+(?:and\s+|then\s+)+(?:accept|confirm|ok)\b", t, re.I)
    if m:
        # the value only: "type Asha in the pop-up, then accept it" -> Asha (not "Asha in the pop-up,")
        v = re.sub(r"\s+(?:in|into|in\s+to)\s+(?:the|this|that)\s+(?:[\w-]+\s+){0,2}" + _DLG_WORD + r"\s*,?$", "",
                   m[1].strip(), flags=re.I)
        return "accept", v.strip(" ,'\"")
    if re.search(r"\b(?:and|then|,)\s+(?:dismiss|cancel|decline|reject)\b(?:\s+(?:it|this|that|the\s+(?:[\w-]+\s+){0,2}?"
                 r"(?:[\w-]+)))?\s*$", t.strip(" ."), re.I):
        return "dismiss", None
    return None


_DLG = r"\b(?:alert|confirm(?:ation)?|prompt|dialog|pop-?up)\b"


def _fold_dialog_steps(steps):
    """A browser dialog is not part of the page: no step can click its OK or Cancel. The planner writes "Accept the
    confirm dialog" / "Type Zed in the prompt dialog" as steps of their own; they belong to the click that opened the
    dialog, which answers it ("... and dismiss it", "... and type Zed then accept").
    The folded step stays in the plan, marked _answers_dialog: a popup drawn inside the page (an offer, a cookie box)
    is not a browser dialog, and there the step is a normal click on the page. It is skipped only when the click before
    it really opened a browser dialog (decided at run time, see _exec)."""
    out = []
    for s in steps:
        prev = out[-1] if out else None
        text = f"{s.get('step') or ''} {s.get('target') or ''}"
        key = str(s.get("value") or s.get("target") or "").strip().lower()
        if prev and prev.get("op") == "click" and not prev.get("_key") and s.get("op") == "press" \
                and key in ("escape", "esc", "enter") \
                and re.search(_DLG, f"{prev.get('step') or ''} {prev.get('target') or ''} {text}", re.I):
            # "press Escape" after the click that opens a dialog answers it (Escape = Cancel, Enter = OK); if no browser
            # dialog comes (an in-page popup), the runner presses the key after the click as written
            base = re.sub(r"\s+(?:and|then)\s+(?:dismiss|cancel|accept|type|enter)\b.*$", "", prev.get("step") or "")
            prev["step"] = f"{base} and dismiss it" if key.startswith("esc") else base
            prev["_key"] = "Escape" if key.startswith("esc") else "Enter"
            continue
        k = len(out) - 1      # the click that opened the dialog: the last step before the ones already answering it
        while k >= 0 and out[k].get("_answers_dialog"):
            k -= 1
        opener = out[k] if k >= 0 and out[k].get("op") == "click" else None
        if opener and re.match(r"\s*(?:dismiss|decline|reject)\b", opener.get("step") or "", re.I):
            opener = None       # a click that answers a popup ("Dismiss it") opened nothing: no "Dismiss it and dismiss it"
        if opener and re.search(_DLG, text, re.I) and not re.search(r"\b(?:launch|open|show)\b", text, re.I):
            base = re.sub(r"\s+(?:and|then)\s+(?:dismiss|cancel|accept|type|enter)\b.*$", "", opener.get("step") or "")
            if s.get("op") == "type" and s.get("value"):
                opener["step"] = f"{base} and type {s['value']} then accept"
                opener["_typed"] = True
                s["_answers_dialog"] = True
            elif s.get("op") == "click" and re.search(r"\b(?:dismiss|cancel|decline|reject|close)\b", text, re.I):
                opener["step"] = f"{base} and dismiss it"
                s["_answers_dialog"] = True
            elif s.get("op") == "click" and re.search(r"\b(?:accept|confirm|ok|okay|yes)\b", text, re.I):
                if not opener.get("_typed"):
                    opener["step"] = base
                s["_answers_dialog"] = True
        out.append(s)
    for s in out:
        s.pop("_typed", None)
    return out


def _guard_repeats(lines):
    """A healed run can do the same thing twice (a form typed and submitted, found not to have taken, then done again).
    The second time the page has usually moved on and a plain script would wait for ever for the field. A line that
    repeats an earlier line exactly is therefore written to run only when its element is still on the page."""
    seen, out = set(), []
    for x in lines:
        m = _REPEATABLE.match(x) if x.endswith(";") and "\n" not in x else None
        if m and x in seen:
            out.append(f"if (await {m[1]}.count() > 0) {{ {x} }}      // repeated by a repair: only if still there")
        else:
            out.append(x)
        if m:
            seen.add(x)
    return out


EXTRA_OPS = {"scroll", "upload", "drag", "wait", "verify_count", "switch_tab", "close_tab", "save", "fill_form",
             "verify_condition"}
VAR = re.compile(r"\{([A-Za-z_]\w*)\}")


def _takes_system(fn):
    """A prompt function that takes a system prompt of its own: fn(prompt, system=...)."""
    import inspect
    try:
        return "system" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


USAGE_FIELDS = ("calls", "input_tokens", "output_tokens", "cached_input_tokens", "cache_write_tokens", "unpriced_calls")


def _usage_row():
    """One kind of call's usage: input_tokens is the whole prompt (cached_input_tokens is the part read from the cache,
    cache_write_tokens the part written to it); usd sums the calls whose model has a price (unpriced_calls: those
    without one, so a usd of 0 with unpriced calls means 'unknown', not 'free')."""
    return dict.fromkeys(USAGE_FIELDS, 0) | {"usd": 0.0}


def _add_usage(dst, src):
    """Add one usage dict ({kind: row}) into another, in place."""
    for k, u in src.items():
        v = dst.setdefault(k, _usage_row())
        for f in USAGE_FIELDS:
            v[f] = v.get(f, 0) + u.get(f, 0)
        v["usd"] = round(v.get("usd", 0.0) + u.get("usd", 0.0), 6)
    return dst


def _model_name(m, llm):
    meta = getattr(m, "response_metadata", None) or {}
    return (meta.get("model_name") or meta.get("model") or getattr(m, "model", None) or getattr(llm, "model", None)
            or getattr(llm, "model_name", None) or getattr(llm, "model_id", None))


def _usage_of(m, llm):
    """(input, output, cache read, cache write, model) a reply reports, input being the whole prompt; input None when
    it reports nothing. Reads LangChain's usage_metadata (input_tokens includes the cached part, with
    input_token_details) and an Anthropic SDK style `usage` (input_tokens is only the uncached remainder)."""
    model = _model_name(m, llm)
    meta = getattr(m, "usage_metadata", None)
    if isinstance(meta, dict) and "input_tokens" in meta:
        det = meta.get("input_token_details") or {}
        return (int(meta["input_tokens"]), int(meta.get("output_tokens", 0)), int(det.get("cache_read") or 0),
                int(det.get("cache_creation") or 0), model)
    u = getattr(m, "usage", None)
    if u is not None and getattr(u, "input_tokens", None) is not None:
        cread = int(getattr(u, "cache_read_input_tokens", 0) or 0)
        cwrite = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
        return int(u.input_tokens) + cread + cwrite, int(getattr(u, "output_tokens", 0) or 0), cread, cwrite, model
    return None, 0, 0, 0, model


def _same_step(a, b):
    """Two plan steps that do the same thing: the same sentence, or the same action on the same target / value."""
    norm = lambda x: re.sub(r"\W+", " ", str(x or "").lower()).strip()      # noqa: E731
    if a.get("step") and norm(a.get("step")) == norm(b.get("step")):
        return True
    if a.get("op") != b.get("op"):
        return False
    ta, tb = norm(a.get("target")), norm(b.get("target"))
    va, vb = norm(a.get("value")), norm(b.get("value"))
    return bool((ta or va) and ta == tb and va == vb)


def _left_out(old, new):
    """The steps of the case (planned from it, `_case`) after the last old step the repair still does, which the repair
    does not do at all: a repair that writes the steps still to run may stop early and drop the rest of the case."""
    last = max((j for j, o in enumerate(old) if any(_same_step(o, n) for n in new)), default=-1)
    return [dict(o) for o in old[last + 1:]
            if o.get("_case") and not o.get("_healed") and not any(_same_step(o, n) for n in new)]


def _first_json(text):
    """The first JSON object in a model's answer (code fences and text around it ignored)."""
    text = str(text or "")
    a = text.find("{")
    if a < 0:
        raise ValueError(f"no JSON in {text[:120]!r}")
    return json.JSONDecoder().raw_decode(text[a:])[0]


VISUAL_HELPER = """import fs from 'fs';
import crypto from 'crypto';

// lite-locator: an AI judgement for expected results the page's data cannot show (a colour, a layout, an image).
// Needs ANTHROPIC_API_KEY (npm i @anthropic-ai/sdk), or OPENAI_API_KEY and LITE_LOCATOR_JUDGE_MODEL (npm i openai).
// Verdicts are kept in .lite-locator-judge.json by expected result + screenshot: an unchanged page is not asked again.
// An unsure answer fails.
expect.extend({
  async toMatchVisualExpectation(target, expectation) {
    const png = await target.screenshot();
    const key = crypto.createHash('sha256').update(expectation).update(png).digest('hex');
    const file = '.lite-locator-judge.json';
    const cache = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
    let v = cache[key];
    if (!v) {
      const q = 'Look at this screenshot of a web page. Expected result: "' + expectation + '". Does the screenshot show ' +
        'that it holds? Answer with JSON only: {"verdict": "pass" or "fail" or "unclear", "reason": "one sentence"}';
      const b64 = png.toString('base64');
      let text = '';
      if (process.env.ANTHROPIC_API_KEY) {
        const { default: Anthropic } = await import('@anthropic-ai/sdk');
        const r = await new Anthropic().messages.create({
          model: process.env.LITE_LOCATOR_JUDGE_MODEL || 'claude-haiku-5-5', max_tokens: 300,
          messages: [{ role: 'user', content: [
            { type: 'image', source: { type: 'base64', media_type: 'image/png', data: b64 } }, { type: 'text', text: q }] }] });
        text = r.content.filter(c => c.type === 'text').map(c => c.text).join('');
      } else if (process.env.OPENAI_API_KEY && process.env.LITE_LOCATOR_JUDGE_MODEL) {
        const { default: OpenAI } = await import('openai');
        const r = await new OpenAI().chat.completions.create({ model: process.env.LITE_LOCATOR_JUDGE_MODEL,
          messages: [{ role: 'user', content: [{ type: 'text', text: q },
            { type: 'image_url', image_url: { url: 'data:image/png;base64,' + b64 } }] }] });
        text = r.choices[0].message.content || '';
      } else {
        return { pass: false, message: () => 'toMatchVisualExpectation needs ANTHROPIC_API_KEY, or OPENAI_API_KEY and LITE_LOCATOR_JUDGE_MODEL' };
      }
      try { v = JSON.parse(text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1)); }
      catch { v = { verdict: 'unclear', reason: text.slice(0, 200) }; }
      if (v.verdict === 'pass' || v.verdict === 'fail') { cache[key] = v; fs.writeFileSync(file, JSON.stringify(cache, null, 1)); }
    }
    return { pass: v.verdict === 'pass', message: () => 'expected: ' + expectation + '\\nverdict: ' + v.verdict + ': ' + v.reason };
  },
});
"""


def _pinned(s):
    """A copy of a step that takes the element it chose last time (_pin), instead of asking the model again."""
    s = dict(s)
    if s.get("_chosen") and not s.get("_pin"):
        s["_pin"], s["_pin_hit"] = s["_chosen"], s.get("_chosen_hit")
    return s


def _chosen_by_key(steps, key):
    """For a restart's new plan: the element each kind of step (key) took in the run that failed, when that element
    carried the step's own name and the kind took only one element. A guessed element is not carried over: it may be
    the mistake the restart is for."""
    out, seen = {}, {}
    for x in steps:
        if not x.get("_chosen") or x.get("_healed"):
            continue
        k = key(x)
        seen.setdefault(k, set()).add(x["_chosen"])
        if x.get("_chosen_named"):
            out[k] = {"_chosen": x["_chosen"], "_chosen_hit": x.get("_chosen_hit")}
    return {k: v for k, v in out.items() if len(seen[k]) == 1}


def _tpl(raw, names):
    """A JavaScript template literal for a value that uses saved variables: "Order {oid}" -> `Order ${oid}`."""
    t = raw.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")
    return "`" + VAR.sub(lambda m: "${" + m[1] + "}" if m[1] in names else m[0], t) + "`"


SYSTEM_PROMPT = """You are the reasoning part of an automated web test runner. You plan and repair the steps of a manual
test case on a real web page, which you know only through what you are shown: the page's text and controls, what each
step did and the errors.
Work as a careful tester would:
- Decide from the evidence you are given, not from what a page usually looks like.
- Before you act, think how this page will react: a field can lose what was typed, an open list, calendar or popup can
  cover the next control or swallow the next click, content can still be loading, a message can appear and go.
- A fix is finished only when it holds. After a step whose effect the rest depends on, check that the effect is really
  there before you go on; if it can be undone by the page, make the step that keeps it (leave the field, close the list).
- Keep the test case's expectations exactly; never weaken or drop a check to make a run pass.
- Check only what the case says. Add no checks of your own (a product name, a category, a count the case does not
  mention). A value the site makes up on each run (an order, tracking or confirmation number, a date or time) is checked
  as being shown, never as one fixed value.
- Reply in exactly the format you are asked for, and nothing else."""


class TestRunner:
    __test__ = False    # not a pytest test class
    wait_text = 30.0    # seconds a wait(text) step waits for the text (the script allows twice as long: a slow day is not a failure)

    def __init__(self, llm, locator=None, margin=1.0, strict=False, wait=5.0, planner=None, replan=4, settle=3.0,
                 backtrack=1, base_url=None, action_timeout=10.0, validate=True, budget=None, progress=None, restart=True,
                 segment_heal=False, segment_replans=2, max_calls=None, explore=0, vision=None, system=SYSTEM_PROMPT,
                 script_check="auto", narrate=None, memory=None, prices=None):
        """llm: a LangChain chat model (anything with .invoke returning a message) or a function prompt -> text.
        planner: a different model for the one planning call per test case (e.g. the same model in JSON mode).
        margin: how far (fused z-score units) the top match must lead the second to act without the LLM.
        strict: the LLM chooses every element (for re-running a failed case).
        settle: seconds to wait for a click's effect before reporting "no change" (raise it for slow servers).
        replan: (default 4) how many times per case the planner may rewrite the remaining steps after an action step fails
        segment_heal: the case is cut into segments that each end at a check. A segment must pass (its check too) before
            the next starts: a failed check is repaired there or the run stops, it is not carried forward. A repair
            rewrites only the current segment (the later segments stay as planned) and is shown the segments that already
            passed (steps, code, results). Each segment gets segment_replans repairs; `replan` caps them over the case.
        max_calls: stop repairing and restarting once a case has used this many LLM calls (None = no cap): a case that
            cannot be repaired then fails after a bounded cost instead of spending dozens of calls.
        explore: (default 0 = off) rounds of self-healing by reasoning a stuck step may use after the repairs failed: the
            model states why the step fails here, chooses one action and says why it should work and what it expects to
            see; the runner performs it and shows what happened (see explore.py). vision: a function (png, question) ->
            text for a model that reads pictures; the model may then ask to look at the page.
        restart: when a run still fails after its repairs, start over once in a fresh browser: the planner is shown what
            the failed run did and learned, and writes the whole step list again from the first step.
        validate: when a run needed healing (a replan), replay the repaired plan once in a fresh browser context. The
            first run leaves state behind that the script does not repeat (a field filled in a discarded try), so only a
            replay proves the script. It is the result when it passes; when it fails the replay's failure is reported.
        action_timeout: seconds a click or fill may wait for its element before it fails (Playwright's own default is
            30): a wrong element then fails fast and the healing starts early.
        base_url: the address of the site under test, for test cases that say "go to the shop" without one: the first
            step opens it, and relative addresses are resolved against it.
        backtrack: how many times per case a step that finds no element may send the run back to an earlier click that
            changed the page (one of the last 3), to take another element there. One candidate: no LLM question; several:
            one short question to say which click.
        (one extra LLM call each, with the page's summary); 0 = never.
        budget: seconds for the whole run (planning included). Before each step the runner checks it; when it is used up
            the run stops cleanly and returns what it has (the steps done, a script with the rest listed as NOT RUN, and
            where it stopped) instead of being killed with nothing. Set it below any hard limit of the host.
        progress: a file path (one JSON line per step start and end, flushed at once, so it survives a killed process) or
            a function that receives each event as a dict. Tells where a run was when it stalled.
        system: the system prompt of the reasoning calls (plan, repair, healing); None for none. It goes to the model as a
            system message when the llm takes one (a LangChain model; a function with a `system` argument), else after
            the prompt. The short element-choice calls do not carry it.
        script_check: run the exported Playwright script on its own, in a new browser, before a run counts as passed (the
            script is the deliverable; a run whose script fails has not passed). A folder where @playwright/test is
            installed (Node), "auto" (default: the current folder when Node can load @playwright/test there, else no
            check, said in res.events) or None (no check). When the script fails, the run is planned again once with the
            script's error shown to the model; if that script fails too, the result fails with the error.
        narrate: tell the run's reasoning as it happens: True prints it (stderr), a function gets each line. Each failed
            step, what the model concluded, what it will do and why, the script check. The same lines go to `progress`
            as {"kind": "reason"} events and stay in res.events.
        memory: a folder (True: ~/.lite_locator/memory) where the runner keeps what passed runs learned about each app,
            one JSON file per site: the element each kind of step took, the elements a repair proved wrong, and the
            repairs that held. A later case on the same site starts from it: a remembered element is taken when it is on
            the page (no choice call), a proved-wrong one is not chosen, and the planner and repairs are shown the
            lessons. Only a run that passed (its script too, when checked) is written. None (default): no memory.
        prices: USD per million tokens for models the built-in table (prices.py: Claude first-party list prices) does
            not know, or to override it: {model name: (input, cache read, cache write, output)}, or one such tuple
            for every model. Result.usage then has a usd per kind of call and Result.usd the case's total."""
        self.script_check, self.narrate, self.prices = script_check, narrate, prices
        self.memory = os.path.expanduser("~/.lite_locator/memory") if memory in (True, "auto") else memory
        self._mem = {}
        self.replan, self.settle, self.backtrack, self.base_url = replan, settle, backtrack, base_url
        self.restart = restart
        self.segment_heal, self.segment_replans, self.max_calls = segment_heal, segment_replans, max_calls
        self.explore_rounds, self.vision, self.healed_by_reasoning = explore, vision, False
        self.system = system
        self._memo, self._pending_replay = {}, None
        self.action_timeout, self.validate, self._validating = action_timeout, validate, False
        self.budget, self.progress, self._t0, self.plan_issues = budget, progress, None, []
        self._tried, self._attempts = [], []
        self._banned, self._last_hit, self._last_named, self._last_hit_obj = [], None, False, None
        self._last_nav, self._avoid_for, self._avoid, self.unverified = None, {}, [], []
        self.case_text = ""
        self._case, self.events, self.assumed, self._form_on = "", [], [], False
        self._redos, self._looks, self.case_issues, self._last_fix, self._redone = 0, 0, [], set(), set()
        self.llm, self.loc, self.margin, self.strict, self.wait = llm, locator or Locator(), margin, strict, wait
        self._grp = None
        self.planner, self.usage, self.last_change, self.dialogs = planner or llm, {}, "", []
        self._switch = None     # the tab the run moves to after the current step
        self.vars, self.vars_planned, self._declared = {}, set(), set()     # values saved from the page (save step)

    # ---------- LLM ----------
    def ask(self, prompt, kind):
        if kind == "choose" and prompt in self._memo:
            return self._memo[prompt]       # the same question with the same candidates: the same answer, not another call
        text = self._ask(prompt, kind)
        if kind == "choose":
            self._memo[prompt] = text
        return text

    def _ask(self, prompt, kind):
        llm = self.planner if kind in ("plan", "replan", "reach", "check") else self.llm     # the thinking model, used rarely
        system = self.system if kind in ("plan", "replan", "reach", "check") else None
        if hasattr(llm, "invoke"):
            m = llm.invoke([("system", system), ("human", prompt)] if system else prompt)
        elif system and _takes_system(llm):
            m = llm(prompt, system=system)
        else:
            # after the prompt, not before: a caller that routes on how a prompt starts still sees "Convert ..."
            m = llm((prompt + "\n\nHow to work:\n" + system) if system else prompt)
        text = m if isinstance(m, str) else getattr(m, "content", str(m))
        if not isinstance(text, str):       # content blocks (a list): their text
            text = "".join(b.get("text", "") if isinstance(b, dict) else getattr(b, "text", "") for b in text)
        tin, tout, cread, cwrite, model = _usage_of(m, llm)
        if tin is None:     # the model doesn't report: an estimate, and no cache can be known
            tin, tout = len(prompt) // 4, len(text) // 4
        u = self.usage.setdefault(kind, _usage_row())
        u["calls"] += 1
        u["input_tokens"] += tin        # the whole prompt, its cached part included
        u["output_tokens"] += tout
        u["cached_input_tokens"] += cread
        u["cache_write_tokens"] += cwrite
        cost = _prices.usd(model, tin, tout, cread, cwrite, self.prices)
        if cost is None:
            u["unpriced_calls"] += 1
        else:
            u["usd"] = round(u["usd"] + cost, 6)
        return text

    def _say(self, text):
        """One line of the run's reasoning, as it happens: to the progress sink and, with narrate, to the narrator."""
        self._emit("reason", text=str(text)[:400])
        if self.narrate:
            line = f"[lite-locator] {str(text)[:400]}"
            if callable(self.narrate):
                try:
                    self.narrate(line)
                except Exception:  # noqa: S110 - a narrator that fails must not fail the test run
                    pass
            else:
                import sys
                print(line, file=sys.stderr, flush=True)

    def _emit(self, kind, **kw):
        """One progress event: to the file (flushed to disk now) or the function the caller gave."""
        if not self.progress:
            return
        ev = dict(t=round(time.time() - (self._t0 or time.time()), 2), kind=kind, **kw)
        try:
            if callable(self.progress):
                self.progress(ev)
            else:
                with open(self.progress, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
        except Exception:  # noqa: S110 - a progress sink that fails must not fail the test run
            pass

    def _over(self):
        return bool(self.budget and self._t0 and time.time() - self._t0 > self.budget)

    NEEDS_VALUE = {"type", "select", "verify_text", "verify_value", "verify_absent"}

    def plan(self, case, lessons=""):
        base = f"(The site under test is {self.base_url}.)\n" if self.base_url else ""
        if self._t0 is None:
            self._t0 = time.time()
        head = PLAN.rsplit("Test case:", 1)[0]
        steps = _fold_dialog_steps(self._steps_from(self.ask(head + _pattern_hints(case) + self._mem_lessons() + "Test case:\n"
                                                             + base + case + lessons,
                                                             "plan"), case))
        return self._complete(steps, case)

    def _complete(self, steps, case):
        """Steps that need a value (text to type, an option, the text or value to expect) and have none: ask the planner
        ONCE, for those rows only, to read it off the test case. A value is accepted only if the case says it (or it is
        a state: empty / checked). What stays empty is recorded in self.plan_issues (row, op, reason) and fails when the
        run reaches it: a guess is never typed or asserted."""
        self.plan_issues = []
        gaps = [i for i, s in enumerate(steps) if s.get("op") in self.NEEDS_VALUE and s.get("value") is None]
        if gaps:
            rows = "\n".join(f"{n}. {steps[i].get('op')} | {steps[i].get('target') or ''} | {steps[i].get('step') or ''}"
                             for n, i in enumerate(gaps, 1))
            try:
                got = json.JSONDecoder().raw_decode(self.ask(FILL.format(case=case, rows=rows), "plan").lstrip())[0]
            except Exception:
                got = {}
            for n, i in enumerate(gaps, 1):
                v = got.get(str(n)) if isinstance(got, dict) else None
                s, step = steps[i], steps[i].get("step") or ""
                if isinstance(v, str) and v.strip().upper() != "NONE" and (
                        _words(v) in _words(case) or v.strip().lower() in (ON | OFF)):
                    s["value"] = v
                elif s.get("op") == "verify_value" and NOT_EMPTY.search(step) and not re.search(r"[\"“]", step):
                    s["value"] = "not empty"        # "the field is not empty": it holds some value, whichever
                elif s.get("op") == "verify_value" and EMPTY_WORDS.search(step) and not re.search(r"[\"“]", step):
                    s["value"] = ""
                if s.get("value") is None:
                    self.plan_issues.append(dict(index=i + 1, op=s.get("op"), reason="no value in the test case"))
                else:
                    self.plan_issues.append(dict(index=i + 1, op=s.get("op"), reason="value read from the test case"))
        for i, s in enumerate(steps):
            if s.pop("_echo", None):
                self.plan_issues.append(dict(index=i + 1, op=s.get("op"), reason="value was the control's own label"))
        for s in steps:
            s["_case"] = True       # from the case itself: a repair may reword it, never silently drop it
        self._emit("plan", steps=len(steps), issues=len(self.plan_issues))
        return steps

    @staticmethod
    def _without_value(text, value):
        """The step's words minus the text it expects: rules that read words like first / last / empty must not read them
        inside the message the step checks ("Last name is required")."""
        v = str(value or "").strip().rstrip(".!?:; ")      # the model adds the full stop the step sentence does not have
        if len(v) < 4 or v.lower() in ("checked", "unchecked"):
            return text
        return re.sub(re.escape(v), " ", text, flags=re.I)

    @staticmethod
    def _state_value(s, text, case):
        """The planner copies the control's label ("Checked checkbox", "Username field") into the value of a check that
        means a state: empty, or unchecked. Restore the state the step asks for; leave a quoted or typed value alone."""
        v, step = s["value"], TestRunner._without_value(text or case, s["value"])
        if v.strip().lower() in (ON | OFF) or re.search(r"[\"“].+?[\"”]", step):
            return v
        if NOT_EMPTY.search(step) and v.strip().lower() != "not empty":
            return "not empty"
        if EMPTY_WORDS.search(step) and v.strip() and not NOT_EMPTY.search(step):
            return ""
        if UNCHECKED_WORDS.search(step) and v.strip().lower() not in OFF:
            return "unchecked"
        if CHECKED_WORDS.search(step) and v.strip().lower() not in ON:
            return "checked"      # "the box is ticked" with the value "check" or the control's label
        tg = (s.get("target") or "").strip().lower()
        if tg and v.strip().lower() in (tg, tg + " field", tg + " box", tg + " input"):
            s["_echo"] = True       # the control's own label, not a value: let the planner be asked again
            return None
        return v

    def _steps_from(self, text, case, numbered=True):
        """Parse a planner reply and repair it with the test case's own text (shared by plan and replan).
        numbered=False: a repair, written by a model that has seen the page and the failure. Its steps are taken as written:
        only the form is made usable (a missing value taken from the step's quote, a number made text); no rule changes
        its operation, target or value. The first plan, written before the page was seen, gets the full clean-up."""
        model = not numbered
        start = text.find("{")
        if start < 0:
            raise ValueError(f"the LLM returned no plan: {text[:200]!r}")
        data, _ = json.JSONDecoder().raw_decode(text[start:])      # the first JSON object; ignore any text after it
        steps = [s for s in (data.get("steps", []) if isinstance(data, dict) else data) if isinstance(s, dict)]
        split = []
        for s in steps:     # a check of several quoted texts at once ('"$360" with "*includes tax"'): one per text
            parts = re.findall(r"[\"“](.+?)[\"”]", str(s.get("value") or ""))
            if (s.get("op") or "").startswith("verify_text") and len(parts) > 1:
                split += [dict(s, value=x) for x in parts]
            else:
                split.append(s)
        steps = split
        written = [m[1].strip() for m in re.finditer(r"^\s*\d+[.)]\s+(.+)$", case, re.M)]
        for s in steps:     # a model that wrote the step as a call ("click(target=Cart link)"): make it words
            if re.match(r"^\s*\w+\s*\(.*\)\s*$", str(s.get("step") or "")):
                s["step"] = " ".join(str(x) for x in (s.get("op"), s.get("target"), s.get("value")) if x)
        for i, s in enumerate(steps):   # the step sentence is the test case's own when the counts agree
            if numbered and len(written) == len(steps):
                s["step"] = written[i]
            elif not s.get("step"):
                s["step"] = " ".join(str(x) for x in (s.get("op"), s.get("target"), s.get("value")) if x)
        saved = {str(x.get("value")) for x in steps if x.get("op") == "save"}      # variables the plan creates
        wrote = [(s.get("op"), s.get("target"), s.get("value")) for s in steps]     # what the model wrote, as it wrote it
        for s in steps:     # values must come from the test case: repair copies the model garbled
            if isinstance(s.get("value"), (int, float)) and not isinstance(s.get("value"), bool):
                s["value"] = str(s["value"])        # {"op": "verify_count", "value": 3}
            text = s.get("step", "")
            src = text if text and text in case else case    # the model's own wording: check values against the case
            if s.get("op") == "dblclick":
                s["op"], s["double"] = "click", True
            if s.get("op") == "open" and not re.search(r"https?://", str(s.get("value") or "") + text):
                if self.base_url and s is steps[0]:         # "go to the shop": the site the runner was given
                    s["value"] = self.base_url
                else:
                    s["op"], s["target"] = "click", s.get("target") or s.get("value") or text     # "open the cart"
            st = re.search(r"\b(?:is|are|be|should be|remains?)\s+(not\s+)?(checked|ticked|selected|disabled|enabled|unchecked|"
                           r"unticked|read-?only|editable)\b", text, re.I)
            if not model and s.get("op") == "verify_count" and st and not re.search(r"\d|\b(?:all|every|each|how many|no)\b", text, re.I):
                # "the Disabled input is disabled" / "the box is not checked": one control's state, not a count
                word = st[2].lower()
                neg = {"checked": "unchecked", "ticked": "unticked", "selected": "not selected", "disabled": "enabled",
                       "enabled": "disabled", "read-only": "editable", "readonly": "editable", "editable": "read-only"}
                s["op"], s["value"] = "verify_value", (neg.get(word, word) if st[1] else word)
                if not s.get("target"):
                    s["target"] = text
            if isinstance(s.get("value"), bool) and s.get("op") == "verify_value":
                s["value"] = "checked" if s["value"] else "unchecked"      # a state, not a missing value
            if not model and s.get("op") == "verify_value" and isinstance(s.get("value"), str):
                s["value"] = self._state_value(s, text, case)
            if (s.get("op") or "").startswith("verify") and _missing(s.get("value"), s.get("op")) \
                    and s.get("op") not in ("verify_url", "verify_count") and not s.get("_echo"):
                quoted = re.search(r"[\"“](.+?)[\"”]", text)    # the model left the value out: take it from the step
                if quoted:
                    s["value"] = quoted[1]
                elif s.get("op") != "verify_value" and s.get("target"):     # the text a message shows is what it is called
                    s["value"] = _respan(s["target"], src)
                else:
                    s["value"] = None       # a control's value is not its name: _complete asks for it, or the step fails
            v = s.get("value")
            if not model and s.get("op") == "verify_text" and ORDINAL.search(self._without_value(text, s.get("value"))):
                # "the first product is X": position matters (a word of the expected text itself, "Last name is required", is not)
                s["op"], s["target"] = "verify_value", s.get("target") or text
            url = re.search(r"https?://[^\s\"'|()<>]+", text) or re.search(r"https?://[^\s\"'|()<>]+", case)
            if (s.get("op") in ("verify_value", "verify_text") and isinstance(v, str) and re.search(r"[\d$]", v)
                    and not VAR.search(v) and re.sub(r"\s+", "", v).lower() not in re.sub(r"\s+", "", case).lower()):
                s["invented"] = True        # a number or price the test case never gave: a guess, not an expectation
            if s.get("op") == "open" and model and isinstance(v, str) and re.match(r"https?://\S+$", v.strip()):
                pass        # a repair that opens an address it saw (the list sorted by price): run as the model wrote it
            elif s.get("op") == "open" and url:
                s["value"] = url[0].rstrip(".,")
            elif (not model and isinstance(v, str) and v and s.get("op") not in ("save", "verify_url")
                  and not set(VAR.findall(v)) & saved
                  and not (s.get("op") == "verify_value" and v.strip().lower() in ON | OFF)):     # "checked" is a state
                quoted = re.search(r"[\"“](.+?)[\"”]", text)
                if quoted and v.lower() in quoted[1].lower():      # a cut-off copy of the quoted message
                    s["value"] = quoted[1]
                elif v.lower() not in src.lower():
                    s["value"] = quoted[1] if quoted else _respan(v, src)
            w = s.get("value")
            if (s.get("op") == "verify_text" and isinstance(w, str) and not VAR.search(w) and not s.get("invented")
                    and re.sub(r"\s+", " ", w).strip().lower() not in re.sub(r"\s+", " ", case + " " + text).lower()):
                s["invented"] = "text"      # a text the test case never mentions: the planner's guess, not an expectation
        for s, w in zip(steps, wrote, strict=False):      # what the runner changed in it: the next attempt must know, or it writes it again
            now = (s.get("op"), s.get("target"), s.get("value"))
            if w[0] == "dblclick":
                w = ("click",) + w[1:]      # renamed on purpose (a double flag is set): not a change
            if now != w and not (w[2] is None and now[2] is not None and now[:2] == w[:2]):
                s["_wrote"] = (f"you wrote {w[0]} target={w[1]!r} value={w[2]!r}; the runner ran {now[0]} "
                               f"target={now[1]!r} value={now[2]!r}")
        verbs = {"click": "Click", "type": "Type in", "select": "Select in", "check": "Check", "uncheck": "Uncheck",
                 "verify_value": "Check the value of"}
        shared = {t for t in (s.get("step") for s in steps) if sum(x.get("step") == t for x in steps) > 1}
        for s in steps:     # what to rank the page by: the step, or its own target when one sentence made several steps
            q = s.get("step", "")
            if q in shared and s.get("target"):
                q = f"{verbs.get(s.get('op'), '')} {s['target']}".strip()
            s["query"] = ANY.sub("the first", q)     # "add any phone" = the first one listed
        out = []
        for s in steps:     # the planner's own word: this check proves only part of the expected result it comes from
            out.append(s)
            if (s.get("op") or "").startswith("verify") and s.get("op") != "verify_condition" \
                    and str(s.get("proves") or "").lower() == "part" and s.get("step"):
                out.append(dict(step=s["step"], op="verify_condition", target=s.get("target"), value=s["step"],
                                query=s.get("query"), **({"_case": True} if s.get("_case") else {})))
        return out

    # ---------- choosing an element ----------
    @staticmethod
    def exact_title(page, step, hits, target=None):
        """The candidate whose own title (card heading, label or name) is what the step acts on: the planned target
        minus generic words ("product Claw Hammer" -> "Claw Hammer"), or, without a target, a whole phrase of the
        step; the longest when several match. None when nothing matches, or two different elements share the title.
        "delete button for Claw Hammer" names a button, not Claw Hammer itself, so the product's cell is not taken."""
        core = None
        if target:
            core = re.sub(r"\b(the|a|an|product|item|link|button|card|tile|entry|option|checkbox|filter|field)\b", " ",
                          target, flags=re.I)
            core = re.sub(r"\s+", " ", core).strip().lower()
        found = []
        for h in hits:
            try:
                t = to_locator(page, h).evaluate(TITLE_JS)
            except Exception:  # noqa: S112 - stale or hidden candidate
                continue
            if not t or len(t) > 80:
                continue
            if core is not None and re.sub(r"\s+", " ", t).strip().lower() != core:
                continue
            if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", step, re.I):
                found.append((len(t), -h["rank"], h))
        if not found:
            return None
        found.sort(key=lambda x: (x[0], x[1]), reverse=True)
        best = found[0]
        for other in found[1:]:
            if other[0] != best[0]:
                break
            try:    # same title: fine when it is the same thing (a heading inside its card link)
                a, b = to_locator(page, best[2]).element_handle(), to_locator(page, other[2]).element_handle()
                same = page.evaluate("([a, b]) => a.contains(b) || b.contains(a)", [a, b])
            except Exception:
                same = False
            if not same:
                return None
        return best[2]

    NEAR_JS = """(words) => {
      document.querySelectorAll('[data-er-near]').forEach(e => e.removeAttribute('data-er-near'));
      const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const fields = 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]),textarea';
      for (const l of document.querySelectorAll('label,span,p,legend,div')) {
        const own = [...l.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ').trim().toLowerCase()
          || (l.tagName === 'LABEL' ? l.textContent.trim().toLowerCase() : '');
        if (!own || own.length > 60 || !words.every(w => own.includes(w))) continue;
        let f = l.control || null, box = l;
        for (let i = 0; i < 3 && !f && box; i++, box = box.parentElement) {
          const c = [...box.querySelectorAll(fields)].filter(vis);
          if (c.length === 1) f = c[0];
          else if (c.length > 1) break;
        }
        if (f && vis(f)) { f.setAttribute('data-er-near', '1'); return [f.placeholder || '', f.name || '', f.id || '']; }
      }
      return null;
    }"""

    def _near_field(self, page, s, exclude):
        """A step names a field by its label ("Employee Name filter") but the field has no name of its own (a placeholder
        only): the input inside the label's own group, when there is exactly one."""
        words = [w for w in re.findall(r"[a-z]+", (s.get("target") or "").lower())
                 if w not in KIND_WORDS and w not in ("the", "field", "box", "input", "filter", "text", "textbox", "in")]
        if not words:
            return []
        try:
            got = page.evaluate(self.NEAR_JS, words)
        except Exception:
            return []
        if not got:
            return []
        for q in [x for x in got if x] or [" ".join(words)]:
            for h in self.loc.find(page, q, max=8, roles=FIT["type"]):
                try:
                    if h["locator"] not in exclude and to_locator(page, h).evaluate("e => e.hasAttribute('data-er-near')"):
                        h["_near"] = True
                        return [h]
                except Exception:  # noqa: S112 - a stale candidate
                    continue
        return []

    @staticmethod
    def _key(s):
        """What a step acts on, for remembering a wrongly chosen element: the action plus its target (or its sentence)."""
        return f"{s.get('op')}|{str(s.get('target') or s.get('step') or '').lower().strip()}"

    def pick(self, page, s, op, exclude=(), note="", wide=False):
        """_pick, minus the elements a repair has blamed for this kind of step, remembering what was chosen."""
        mine = {w.rstrip("s") for w in _words(s.get("target") or s.get("query") or s["step"]).split()
                if w not in self._SKIP_WORDS and len(w) > 1}
        banned = [loc for op_, words, loc in self._banned if op_ == s.get("op") and words & mine]
        hit, who = self._pick(page, s, op, list(exclude) + banned, note, wide)
        if hit:
            self._last_hit, self._last_hit_obj = hit["locator"], hit
            self._last_named = self._names_it(s, hit)
        return hit, who

    _SKIP_WORDS = set("the a an of to on in for first second third fourth fifth last next previous any button link icon "
                      "element click press tap hover over and or with from at this that it its".split())

    @classmethod
    def _names_it(cls, s, hit):
        """Does the element's own text (name, id, label, card heading) share a word with what the step acts on? A lone
        [button] answers to "Add to cart button" by its role word alone; its name has nothing to do with the step."""
        said = _words(s.get("target") or s.get("query") or s["step"]).split()
        said = {w.rstrip("s") for w in said if w not in cls._SKIP_WORDS and len(w) > 1}
        if not said:
            return True
        head = re.split(r" \| (?:near|section|row|in):", hit["doc"])[0]
        have = {w.rstrip("s") for w in _words(head).split()}
        return any(w == h or (len(w) > 3 and (w in h or h in w) and len(h) > 3) for w in said for h in have)

    def _pick(self, page, s, op, exclude=(), note="", wide=False):
        """The element for a step: the library's top match when confident, else the LLM's choice from the shortlist.
        When nothing fits (or the LLM says none of them), it looks once more over a wider shortlist: the right
        element is sometimes just outside the first few."""
        if self._avoid:     # backtracking: the first choice led to the wrong page, so choose among the others
            exclude = list(exclude) + self._avoid
            note = note or "The first choice for this step led to the wrong page; choose another element.\n"
        q = s.get("query") or s["step"]
        if s.get("_model") and s.get("target") and not s.get("query"):
            # a step the model wrote in a repair, having seen the page: its target names the element ("the menu toggle
            # (bars icon)", "Show the shopping cart button"). Search by those words, not by the case's sentence.
            q = str(s["target"])
        known = None if s.get("_pin") or self._avoid or not self._mem or getattr(self, "_no_mem", False) else \
            next((e.get("locator") for e in [(self._mem.get("elements") or {}).get(_mem_key(self._key(s))) or {}]
                  if not e.get("ambiguous")), None)
        if known and known not in exclude:     # a passed run on this site took this element for this kind of step
            for h in self.loc.find(page, q if not (s.get("_model") and s.get("target")) else str(s["target"]), max=40):
                if h["locator"] == known and self._names_it(s, h):     # it must still carry the step's own name
                    return h, "memory"
        if s.get("_pin"):       # the model chose this element: take it unless it is gone from the page
            for h in self.loc.find(page, q, max=40):
                if h["locator"] == s["_pin"] and h["locator"] not in exclude:
                    return h, "recovery"
            hit = s.get("_pin_hit")
            if hit and hit["locator"] not in exclude:     # not among this query's matches (an icon-only control the words do not rank): the chosen one
                try:
                    if to_locator(page, hit).count() >= 1:
                        return hit, "recovery"
                except Exception:  # noqa: S110 - gone or changed: choose again below
                    pass
        if op in ("check", "uncheck") and not re.search(r"check ?box|radio|switch|toggle", q, re.I):
            q += " checkbox"       # the step says "mark as done": the control is a checkbox the words don't name
        hits = [h for h in self.loc.find(page, q, max=25 if wide or op in FIT else 8)
                if h["locator"] not in exclude]
        kind = re.search(r"\b(link|button)\b", s.get("target") or "", re.I)
        if op == "click" and kind and not any(h["role"] == kind[1].lower() for h in hits):
            # the sentence ("Send the contact form") ranks fields; the planner's target ("Submit button") finds it
            seen = {h["locator"] for h in hits}
            hits = [h for h in self.loc.find(page, s["target"], max=8)
                    if h["locator"] not in exclude and h["locator"] not in seen and h["role"] == kind[1].lower()] + hits
        if op == "click" and kind:
            keep = [h for h in hits if h["role"] not in NOT_CLICKABLE]     # "product link" is not a filter checkbox
            hits = keep or hits
            if re.search(r"\bbutton\b", s.get("target") or "", re.I):
                # "Languages button" is not the article link "programming languages": a link answers to "button" only
                # when its own name is the target's name
                core = re.sub(r"\b(?:the|button)\b", "", (s.get("target") or "").lower()).split()
                hits = [h for h in hits if h["role"] != "link" or _name(h["doc"]).split() == core
                        or re.search(r"\b(?:btn|button)\b", ((h.get("element") or {}).get("attrs") or {}).get("cls", ""))]
                if not hits:
                    return (None, "none") if wide else self.pick(page, s, op, exclude, note, wide=True)
        if op == "click" and len(hits) > 1 and not re.search(
                r"check|tick|toggle|select|mark|choose|enable|disable|radio|switch|accept|agree|consent|remember|terms|"
                r"subscribe|newsletter|opt\b|policy|notify|keep me|^.{0,3}$", (s.get("query") or s["step"]), re.I):
            keep = [h for h in hits if h["role"] not in ("checkbox", "radio", "switch")]
            hits = keep or hits        # "click the All filter" is not the toggle-all checkbox
        form_btn = False
        if op == "click" and self._form_on and not note and hits and re.search(
                r"submit|sign|log ?in|send|continue|next|save|add|register|create|confirm|order|place|pay|search|go\b|"
                r"apply|update|proceed|checkout|book|finish|done|ok\b", (s.get("query") or s["step"]), re.I):
            # fields were just filled in a form: "Sign in" / "Submit" then means that form's button, not a link elsewhere
            inside = [h for h in hits if self._in_form(page, h)]
            form_btn = any(h["role"] == "button" for h in inside)
            if not self._in_form(page, hits[0]):    # the shortlist may not hold the form's own button: look for it
                seen = {h["locator"] for h in hits}
                inside += [h for h in self.loc.find(page, "submit button login sign in continue next", max=10)
                           if h["locator"] not in seen and h["role"] == "button" and self._in_form(page, h)]
            form_btn = form_btn or any(h["role"] == "button" for h in inside)
            if inside and not self._in_form(page, hits[0]) and any(h["role"] == "button" for h in inside):
                hits = inside + [h for h in hits if h not in inside]
                note = "The fields just filled are in a form; a step like this usually submits that form.\n"
        if op in FIT:   # typing needs a text box, check a checkbox …: only elements that can take the action
            hits = [h for h in hits if h["role"] in FIT[op]]
            if not hits:
                # the step's words rank other things higher ("Sort the products by price" finds products, not the one sort
                # list): look among every element that can take this action, however far down the ranking it is
                hits = [h for h in self.loc.find(page, q, max=8, roles=FIT[op]) if h["locator"] not in exclude]
            if not hits and op in ("type", "type_keys"):
                hits = [h for h in self._near_field(page, s, exclude)]
        if op in ("type", "type_keys") and len(hits) > 1 and not re.search(r"header|navbar|site|top|menu", s["step"], re.I):
            chrome = ("header", "banner", "nav", "navigation")      # the page's own field before the site-wide search box
            def top(h):
                e = h.get("element") or {}
                return e.get("landmark") in chrome or (e.get("box") or [0, 999])[1] < 90      # in the page's header strip
            ordered = [h for h in hits if not top(h)] + [h for h in hits if top(h)]
            if ordered != hits and not note:
                note = ("One candidate is the site-wide field in the page header; unless the step names it, choose the "
                        "field that belongs to the page content.\n")
            hits = ordered
        if not hits:
            return (None, "none") if wide else self.pick(page, s, op, exclude, note, wide=True)
        # a named thing to act on ("Claw Hammer", "XJ-200"); for checks the name is the expected value, not the element
        # the gate "is it on the page at all" uses the element's own name; a scope ("... of the Signing up form") is not a
        # name the element carries. Choosing without asking still needs the whole target to match (the row of Bob).
        own_names = [n for n in re.findall(NAMES, _scope_split(s.get("target"))[0]) if n.lower() not in ACTION_VERBS] \
            if op in ACTION else []
        names = re.findall(NAMES, s.get("target") or "") if op in ACTION else []
        names = [n for n in names if n.lower() not in ACTION_VERBS]     # "Send" / "Book" / "Submit": what the step does
        if ORDINAL.search(s.get("query") or s["step"]):
            names = own_names = []      # "the first book in the Mystery category": a position in a list, not a name to find
            if hits and (hits[0].get("element") or {}).get("_ord") and not note:
                return hits[0], "library"       # the list's nth item, picked by position: no question to ask
        tgt = s.get("target") or ""
        def has(doc, n):
            if _has_name(doc, n) or _has_name(doc, _with_particle(tgt, n)):
                return True
            if op in ("type", "type_keys"):    # a field is named by its label, which the description gives as "near: Label"
                near = re.search(r"near: ([^|]*)", doc)
                return bool(near and _words(n) in _words(near[1]))
            return False
        if hits and hits[0].get("_near") and not note:
            return hits[0], "library"      # the field inside the group of the label the step names: nothing else to ask
        # a checkbox / radio is named by its caption, which the case may word differently ("Checkbox Item 1" for the page's
        # "Checkbox 1"): the shortlist holds only controls of that kind, so the model chooses instead of "not on the page"
        by_caption = op in ("check", "uncheck") and any((h.get("element") or {}).get("near") for h in hits)
        # a step the model wrote in a repair, having seen the page, is not called missing on a name match: it chooses
        if own_names and not note and not by_caption and not s.get("_model") \
                and not any(all(has(h["doc"], n) for n in own_names) for h in hits):
            # it is not on the page (yet): wait / open something first, don't guess
            return (None, "none") if wide else self.pick(page, s, op, exclude, note, wide=True)
        if not self.strict and not note:
            exact = self.exact_title(page, s.get("query") or s["step"], hits[:5], s.get("target"))
            if exact is not None and form_btn and not self._in_form(page, exact):
                exact = None        # a link that shares the button's name ("Login" in the menu) is not the form's submit
            if exact is None and form_btn and hits[0]["role"] == "button" and self._in_form(page, hits[0]) \
                    and (not names or all(has(hits[0]["doc"], n) for n in names)):
                return hits[0], "library"      # fields were just filled: the submit of that form, whatever shares its name
            if exact is not None:
                return exact, "library"
            sc = [h["score"] for h in hits]
            fits = op not in FIT or hits[0]["role"] in FIT[op]
            if re.search(r"\b(?:form|section|page|dialog|panel|modal|popup|area|header|footer|menu|sidebar|block|step)\s*$",
                         _scope_split(tgt)[1], re.I):
                names = own_names       # "of the Billing Address form" says where the field is, not what it is called
            if names and not all(has(hits[0]["doc"], n) for n in names):
                fits = False    # the top match is not the thing the step names ("Hammer" filter for "Claw Hammer")
            if fits and op in ("click", "hover", "dblclick") and not self._names_it(s, hits[0]):
                fits = False    # nothing in its own text says it is what the step names: the LLM chooses
            if fits and hits[0]["matches"] == 1 and (len(sc) == 1 or sc[0] - sc[1] >= self.margin):
                return hits[0], "library"
        cands = "\n".join(f"{i}. {h['doc']}" for i, h in enumerate(hits, 1))
        m = re.search(r"\d+", self.ask(CHOOSE.format(step=s.get("query") or s["step"], cands=cands, note=note),
                                       "choose"))
        k = int(m[0]) if m else 0
        if not 0 < k <= len(hits) and not wide and len(hits) >= 5:      # "none of these": look over a wider list
            return self.pick(page, s, op, exclude, note, wide=True)
        if 0 < k <= len(hits) and op == "click" and not note:      # a note steers the choice on purpose
            k = self._word_match(s, hits, k)
        return (hits[k - 1] if 0 < k <= len(hits) else None), "llm"

    @staticmethod
    def _word_match(s, hits, k):
        """The model chose an element whose name shares no word with the step, while another candidate is named by exactly
        one of the step's words ("Show all tasks again": it took "Completed" and left the filter "All"). A short name the
        step spells out is the stronger evidence; the choice moves to it."""
        said = set(_words(s.get("query") or s["step"]).split()) - {"the", "a", "an", "to", "of", "and", "again", "on"}
        own = lambda h: set(_words(_name(h["doc"])).split())      # noqa: E731
        if not own(hits[k - 1]) or own(hits[k - 1]) & said:
            return k
        exact = [i for i, h in enumerate(hits, 1) if h is not hits[k - 1] and len(own(h)) <= 2 and own(h) and own(h) <= said]
        return exact[0] if len(exact) == 1 else k

    def code_loc(self, page, hit, step):
        """(JavaScript locator for the script, live Locator): stable when the recorded one is volatile or positional."""
        lv = to_locator(page, hit)
        js, _, stable = stable_for(page, lv, hit["locator"], step)
        loc = stable or lv
        try:
            gone = loc.count() == 0
        except Exception:
            gone = False
        e = hit.get("element") or {}
        if not gone and js.startswith("page.getByRole(") and e.get("role") and e.get("name") and not e.get("frame"):
            try:    # a twin that is hidden now (a collapsed "more" menu, a mobile copy, the Continue of a checkout step that
                # is done) can be in the page when the script runs, and "resolved to 2 elements" or the DOM-first one
                # (hidden, disabled) would break it: the visible one is the one used here
                twins = page.get_by_role(e["role"], name=e["name"].strip(), exact="exact: true" in js,
                                         include_hidden=True).count()
                if twins > 1 and loc.count() == 1:
                    # a done step's twin can still be shown, disabled, for a moment: a form control is taken enabled
                    on = '.and(page.locator(":enabled"))' if e.get("tag") in ("button", "input", "select", "textarea") else ""
                    js += on + ".filter({ visible: true }).first()"
            except Exception:  # noqa: S110 - the plain locator stays
                pass
        if gone:      # the exact name Playwright computes differs (icon glyphs, hidden text): loosen, then the css path
            alt = self._loosen(page, hit)
            if alt:
                return alt
        return js, loc

    @staticmethod
    def _loosen(page, hit):
        """(JavaScript locator, live Locator) that still finds the element when the exact role+name does not."""
        e = hit.get("element") or {}
        if e.get("frame"):
            return None
        tries = []
        if e.get("role") and e.get("name"):
            nm = e["name"].strip()
            tries.append((f'page.getByRole({_q(e["role"])}, {{ name: {_q(nm)} }})',
                          page.get_by_role(e["role"], name=nm)))
            # the whole name with only icon glyphs / punctuation around it: "<icon> Cart" is the Cart link, while
            # "View Cart" and an ad's "Product Cart Management" (which a loose match also takes) are not
            body = r"\s+".join(re.sub(r"[.*+?^${}()|[\]\\/]", lambda m: "\\" + m[0], w) for w in nm.split())
            if body:
                rx = rf"^[\W_]*{body}[\W_]*$"
                tries.append((f'page.getByRole({_q(e["role"])}, {{ name: /{rx}/ }})',
                              page.get_by_role(e["role"], name=re.compile(rx))))
        if e.get("css"):
            tries.append((f'page.locator({_q(e["css"])})', page.locator(e["css"])))
        for js, lv in tries:
            try:
                if lv.count() == 1:
                    return js, lv
            except Exception:  # noqa: S112 - unusable locator: try the next
                continue
        return None

    # ---------- running ----------
    def _until(self, cond, limit=None):
        t0, limit = time.time(), limit or self.wait
        while True:
            try:
                if cond():
                    return True
            except Exception:  # noqa: S110 - page still changing: try again
                pass
            if time.time() - t0 > limit:
                return False
            time.sleep(0.3)

    @staticmethod
    def _dom_quiet(page, quiet_ms=800, limit_ms=8000):
        """Wait until the page has stopped changing for quiet_ms (no DOM mutation), at most limit_ms. True when it waited
        because the page was still changing: the caller then looks again."""
        try:
            return bool(page.evaluate("""([q, lim]) => new Promise(res => {
                let t0 = Date.now(), changed = false, timer;
                const done = () => { obs.disconnect(); res(changed); };
                const arm = () => { clearTimeout(timer); timer = setTimeout(done, q); };
                const obs = new MutationObserver(() => { changed = true; arm(); if (Date.now() - t0 > lim) done(); });
                obs.observe(document.documentElement, {subtree: true, childList: true, attributes: true, characterData: true});
                arm(); })""", [quiet_ms, limit_ms]))
        except Exception:
            return False

    @staticmethod
    def _settle(page):
        """Wait for the page's data, without hanging on sites that never stop loading (polling, ads, analytics)."""
        for state, ms in (("load", 15000), ("networkidle", 5000)):
            try:
                page.wait_for_load_state(state, timeout=ms)
            except Exception:  # noqa: S112 - still loading something forever: go on
                continue

    def _marks(self, page):
        try:
            return page.evaluate(MARKS_JS)
        except Exception:
            return {}

    def step(self, page, s, lines):
        """Run one planned step; returns (ok, info, who chose the element). Saved variables ({name}) in its value are
        replaced by what the page showed, and the script keeps them as variables (a template literal)."""
        raw = s.get("value")
        names = set(VAR.findall(raw)) & self.vars_planned if isinstance(raw, str) else set()
        if not names:
            return self._step(page, s, lines)
        miss = sorted(n for n in names if n not in self.vars)
        if miss:
            return False, f"the variable {miss[0]} has not been saved by an earlier step", "-"
        now = VAR.sub(lambda m: self.vars[m[1]] if m[1] in names else m[0], raw)
        n0 = len(lines)
        out = self._step(page, dict(s, value=now), lines)
        lit, tpl = _q(now), _tpl(raw, names)
        for k in range(n0, len(lines)):
            lines[k] = lines[k].replace(lit, tpl)
        return out

    def _step(self, page, s, lines):
        op, v = s.get("op"), s.get("value")
        if op in self.NEEDS_VALUE and v is None:
            what = "no expected value" if op.startswith("verify") else "no value to enter"
            return False, f"{what}: the plan has none for this step and the test case gives none", "-"
        if op == "open":
            if self.base_url:
                v = urljoin(self.base_url, str(v or ""))
            if not re.match(r"https?://", str(v or "")):
                return False, "no address to open: write the site's URL in the test case or pass base_url=...", "-"
            long = max(30000, int(self.action_timeout * 3000))      # a slow server is not a failed test
            try:
                page.goto(v, wait_until="domcontentloaded", timeout=long)
            except Exception as e:
                if "Timeout" not in str(e):
                    raise
                page.goto(v, wait_until="commit", timeout=long)      # once more: the first byte is enough to start
                page.wait_for_load_state("domcontentloaded", timeout=long)
            self._settle(page)
            lines.append(f"await page.goto({_q(v)});")
            lines.append("await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});")
            return True, "opened", "-"
        if op in ("back", "press"):
            # "Control+a" selects all on Windows and Linux but moves the caret on a Mac: the editing shortcuts are written
            # with ControlOrMeta, so the same step (and the exported script) works on every machine
            key = re.sub(r"^(?:Control|Ctrl|Cmd|Command|Meta)\+(?=[acvxzyACVXZY]$)", "ControlOrMeta+", v or "Enter")
            page.go_back(wait_until="domcontentloaded") if op == "back" else page.keyboard.press(key)
            self._settle(page)
            lines.append("await page.goBack();" if op == "back" else f"await page.keyboard.press({_q(key)});")
            if op == "back":
                lines.append(f"await expect(page).toHaveTitle({_q(page.title())});")
            return True, op, "-"
        if s.get("invented") and op in ("verify_text", "verify_value"):
            if self._where(page, str(v)) is not None:
                # the test case gave no value, the planner knew one, and the page shows it right now: assert it, and say so
                lines.append(f"// the test case gives no expected value; {str(v)!r} was read from the page "
                             "when this was generated")
                self.assumed.append(s.get("step"))
            elif s.get("invented") == "text":
                verdict = self._judge(page, s.get("step") or str(v))
                lines.append(f"// judged by the model, not asserted: {s.get('step')}")
                self.unverified.append(s.get("step"))
                if verdict:
                    return True, f"the page text shows it (judged: the plan's wording {v!r} is not on the page)", "-"
                return False, f"the page does not show what the step expects (the plan guessed {v!r}, not on the page)", "-"
            else:
                lines.append(f"// not checked: {s.get('step')} (the test case gives no expected value)")
                self.unverified.append(s.get("step"))
                return True, f"not checked: {v!r} is not in the test case, the plan guessed it", "-"
        if op in ACTION and page.url == "about:blank" and page.locator("body *").count() == 0:
            return False, "the page is blank: the test case has no URL for the site; pass base_url=...", "-"
        if op in ("verify_text", "verify_absent", "verify_url") and not v:
            return False, "the plan has no expected value for this check", "-"
        if op == "verify_text" and s.get("_pin_hit"):
            # the repair named the element that shows the text (it is split up, or inside a widget the text search
            # misses): the check is that element showing the case's text, the text itself unchanged
            try:
                js, lv = self.code_loc(page, s["_pin_hit"], s["step"])
                flat = lambda t: re.sub(r"\s+", " ", t or "").strip().lower()     # noqa: E731
                field_ = lv.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
                shown = (lambda: lv.input_value()) if field_ else (lambda: lv.inner_text())
                if self._until(lambda: lv.is_visible() and flat(v) in flat(shown())):
                    if field_:      # a read-only field shows the text as its value
                        pat = re.escape(v.strip()).replace("\\ ", "\\s+")
                        lines.append(f"await expect({js}).toHaveValue(new RegExp({_q(pat)}, 'i'));")
                    else:
                        lines.append(f"await expect({js}).toContainText({_q(v)});")
                    return True, "the element the repair named shows the text", "recovery"
            except Exception:
                pass
        if op == "verify_text":
            found, exact = [None], [False]

            def cond():     # an element that is exactly this text is the better proof; else one that contains it
                found[0] = self._where(page, v, exact=True)
                exact[0] = found[0] is not None
                if found[0] is None:
                    found[0] = self._where(page, v)
                return found[0] is not None
            ok = self._until(cond)
            where = found[0] or "page"      # "page", or page.frameLocator(...) when the text is inside an iframe
            opt = ", { exact: true }" if exact[0] else ""
            lines.append(f"await expect({where}.getByText({_q(v)}{opt}).filter({{ visible: true }}).first()).toBeVisible();")
            if not ok:      # text split across elements ("$360 <small>*includes tax</small>"): the page's own text
                flat = lambda t: re.sub(r"\s+", " ", t).strip().lower()     # noqa: E731
                try:
                    ok = flat(v) in flat(page.locator("body").inner_text())
                except Exception:
                    ok = False
                if ok:
                    lines[-1] = f"await expect(page.locator('body')).toContainText({_q(v)});"
                    return True, "visible (across elements)", "-"
            if not ok and not re.search(r"[\"“'‘]\s*" + re.escape(v.strip()), self.case_text):
                # the plan wrote "checkout overview", the page says "Checkout: Overview": the same words, other punctuation
                # (a value the case quotes must match exactly; this is only for wording the case does not quote)
                words = re.findall(r"[A-Za-z0-9]+", v)
                try:
                    body = re.sub(r"[^a-z0-9]+", " ", page.locator("body").inner_text().lower())
                except Exception:
                    body = ""
                if len(words) >= 2 and " " + " ".join(w.lower() for w in words) + " " in " " + body + " ":
                    pat = r"[\W_]+".join(re.escape(w) for w in words)
                    lines[-1] = f"await expect(page.locator('body')).toContainText(new RegExp({_q(pat)}, 'i'));"
                    self.assumed.append(s.get("step"))
                    return True, "visible (same words, other punctuation)", "-"
            if not ok and not re.search(r"\d", v):
                m = re.fullmatch(r"(?:a|an|the|some|any)\s+([A-Za-z][\w -]{2,30})", v.strip(), re.I)
                quoted = re.search(r"[\"“'‘]\s*" + re.escape(v.strip()), self.case_text)
                if m and not quoted:        # not quoted in the case: a kind of content
                    word = m[1].strip()
                    try:
                        ok = word.lower() in page.locator("body").inner_text().lower()
                    except Exception:
                        ok = False
                    if ok:
                        lines[-1] = f"await expect(page.locator('body')).toContainText(new RegExp({_q(word)}, 'i'));"
                        self.assumed.append(s.get("step"))
                        return True, f"the page has {word!r} (the step names a kind of content, not exact text)", "-"
            if not ok and any(v.lower() in m.lower() for m in self.dialogs):   # a browser popup said it
                lines[-1] = f"await expect.poll(() => dialogs.join(' | ')).toContain({_q(v)});"
                return True, "shown in a browser popup", "-"
            added = "\n".join(ln for ln in self.last_change.splitlines() if not ln.startswith("- "))
            if not ok and v.lower() in added.lower():   # a toast that already faded: the action showed it (not a removal)
                # the text is not on the page now, so an assertion on it would pass here only by luck and fail on replay
                # (text seen in a frame, or a message that faded): say so in the script instead of asserting it
                lines[-1] = f"// seen after the previous action, not on the page when checked (transient): {v}"
                self.unverified.append(s.get("step"))
                return True, "appeared after the previous action (transient message); not asserted in the script", "-"
            return ok, "visible" if ok else f"text not visible: {v}", "-"
        if op == "verify_absent":
            # absent AND the page is not still loading, and still absent a moment later: a list that has not been
            # filled yet, or a spinner, must not count as "the text is not shown"
            ok = self._until(lambda: self._where(page, v) is None and not self._busy(page))
            if ok:
                page.wait_for_timeout(500)
                ok = self._where(page, v) is None
            for _, where, _ in frame_roots(page):
                lines.append(f"await expect({where}.getByText({_q(v)}).filter({{ visible: true }})).toHaveCount(0);")
            if ok:
                return True, "absent", "-"
            if self._where(page, v) is None:
                return False, f"cannot confirm {v!r} is absent: the page is still loading", "-"
            return False, f"text still shown: {v}", "-"
        if op == "verify_url":
            ok = self._until(lambda: v in page.url)
            lines.append(f"await expect(page).toHaveURL(new RegExp({_q(re.escape(v))}));")
            return ok, "url ok" if ok else f"url is {page.url}", "-"
        if op == "verify_value":
            return self._verify_value(page, s, "" if v is None else str(v), lines)
        if op in EXTRA_OPS:
            return getattr(self, "_op_" + op)(page, s, v, lines)
        action = ACTION.get(op)
        if not action:
            return False, f"unknown step type {op!r}", "-"
        if op == "select" and self._radio_for(page, s):
            # "select College as the education level": the value is the caption of a radio button, no dropdown has it
            op, action, s["target"] = "check", "check", f"{s.get('value')} radio button"
        elif op == "select" and not self._has_fit(page, s, op):    # "select 12 as month" in a plain text field
            op, action = "type", "fill"
        hit, who = self.pick(page, s, op)
        for n in range(3):      # the page may still be rendering (after back / navigation): look again
            if hit:
                break
            if n == 0:      # a list or table filled by a request that is still running (a cart's rows): let it finish
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:  # noqa: S110 - a page that never goes idle: the fixed waits below still apply
                    pass
            page.wait_for_timeout(1500)
            hit, who = self.pick(page, s, op)
        for _ in range(2):      # still nothing: the element is behind a dialog, menu or another page; open it first
            if hit:
                break
            r = self._reach(page, s, lines)
            if not r:
                break
            if r == "acted":
                return True, "done by the element the step names (found by the reach step)", "reach"
            hit, who = self.pick(page, s, op)
            for _ in range(3):      # the opened menu fills in a moment later (a list loaded by script)
                if hit:
                    break
                page.wait_for_timeout(800)
                hit, who = self.pick(page, s, op)
        tried, vanished, quiet = [], 0, None
        while hit:
            js, lv = self.code_loc(page, hit, s["step"])
            if action == "select" and not lv.evaluate("e => e.tagName === 'SELECT'"):
                ok2, info2 = self._custom_select(page, lv, js, v, lines)       # a dropdown built from divs / a listbox
                return ok2, info2, who
            kw = None
            if action == "select":
                try:
                    opts = lv.evaluate(_OPTS_JS)
                except Exception:
                    opts = None
                kw = _match_option(opts, v)
                if opts and v not in [o[0] for o in opts] and kw == {"label": v}:     # fail now, not after 30 s
                    return False, f"no option {v!r} (options: {[o[0] for o in opts][:12]})", who
            if action in ("click", "check", "uncheck", "fill", "keys") and not self._until(
                    lambda lv=lv: self._enabled(lv), self.wait):
                return False, (f"{hit['doc'][:60]} is disabled (a required field may be empty, or an earlier step is "
                               "missing)"), who
            m0 = self._marks(page)
            tabs = list(page.context.pages)
            url0, n0 = page.url, len(lines)
            try:
                scroll0 = page.evaluate("window.scrollY")
            except Exception:
                scroll0 = 0
            fx = self._fx_start(page, lv) if action == "click" else None
            href = None
            if action == "click":
                try:
                    href = lv.evaluate("e => e.tagName === 'A' ? e.getAttribute('href') : null")
                except Exception:
                    href = None
            reqs = []
            on_req = lambda r, reqs=reqs: (   # noqa: E731
                reqs.append(r.url) if r.resource_type in ("xhr", "fetch", "document") else None)
            page.on("request", on_req)
            ans = _dialog_answer(s.get("step")) if action == "click" else None
            try:    # alerts / confirms are accepted, like a user would, unless the step says how to answer
                res = act(page, lv, "dblclick" if s.get("double") and action == "click" else action, v,
                          wait_max=self.settle, dialog=ans[0] if ans else "accept", prompt_text=ans[1] if ans else None)
            except Exception as e:
                if "context was destroyed" in str(e) or "navigation" in str(e).lower():
                    self._settle(page)      # the click went through and the page moved on while act() was looking
                    res = f"Navigated to a new page. Page: {page.title()} {page.url}"
                elif action in ("click", "check", "uncheck") and re.search(r"Timeout", str(e)) and vanished < 2 \
                        and self._gone(lv):
                    # the element was in the page when it was chosen and is gone now: the page was still replacing its
                    # content (new search results over the old ones). Let it finish, then choose again.
                    vanished += 1
                    self._settle(page)
                    page.wait_for_timeout(1000)
                    hit, who = self.pick(page, s, op)
                    continue
                elif action in ("click", "check", "uncheck") and re.search(r"intercepts pointer|Timeout", str(e)):
                    res = self._unblock(page, lv, js, s, action, v, lines, e, hit)
                else:
                    raise
            finally:
                page.remove_listener("request", on_req)
            self.last_change = res
            self._form_on = self._mark_form(lv) if action in ("fill", "keys") else False
            self.dialogs += [m[2] for m in re.finditer(r"A browser dialog appeared: (['\"])(.*?)\1 \(it was", res)]
            self._dialog_seen = "dialog appeared" in res
            if s.get("_key") and "dialog appeared" not in res:     # the folded key was for an in-page popup: press it
                page.keyboard.press(s["_key"])
                self._settle(page)
                res += f"\nPressed {s['_key']} (no browser dialog came)"
                key_line = f"await page.keyboard.press({_q(s['_key'])});"
            else:
                key_line = None
            changed = "No change detected" not in res or "dialog appeared" in res or "new tab opened" in res
            if not changed and action == "click":
                try:    # a link to a place in the same page changes nothing in the tree: the page scrolled, or the address changed
                    moved = abs(page.evaluate("window.scrollY") - scroll0) > 40 or page.url != url0
                except Exception:
                    moved = False
                if moved:
                    res, changed = "The page scrolled to another place (or its address changed).\n" + res, True
            quiet_ok = False
            suspect = False
            if action == "click" and changed:
                why_not = self._suspect(page, s, res, url0, href, hit, who)
                if why_not:     # something changed, but not what this click is for: not proof that it worked
                    res, changed, suspect = f"{why_not}\n{res}", False, True
            if action == "click" and not changed:
                # the page tree did not change, but the click may still have done its job (copy, tracking, a toggle)
                weak = self._fx_end(page, lv, fx, reqs)
                if weak:
                    res, changed, quiet_ok = "Effect without a visible change: " + "; ".join(weak), True, True
                elif not tried and not suspect and self._solid(hit, who, s):
                    # the right element, by name: not a reason to click another one as well
                    res, changed, quiet_ok = "No visible effect (accepted: the element matches the step by name)", True, True
                    self.unverified.append(s.get("step"))
            if action != "click" or changed or tried:
                if action == "click" and page.url != url0 and "new tab opened" not in res:
                    self._last_nav = dict(url=url0, lines=n0, locator=hit["locator"])
                elif quiet_ok:      # accepted without proof: if a later step fails, it may be the one to redo
                    self._last_nav = dict(url=url0, lines=n0, locator=hit["locator"], quiet=True)
                code = f"await {js}{CODE[action].format(v=_q(v))};"
                if s.get("double") and action == "click":
                    code = code.replace(".click()", ".dblclick()")
                if ans and not key_line:     # the script answers the dialog the same way
                    code = f"dialogAnswer = {json.dumps(dict(dismiss=ans[0] == 'dismiss', text=ans[1]))}; " + code
                if action == "select":      # by label, value or position: whichever matched
                    k, val = next(iter(kw.items()))
                    code = f"await {js}.selectOption({{ {k}: {val if k == 'index' else _q(val)} }});"
                elif action == "keys":      # clear the field, then press the keys
                    code = f"await {js}.fill(''); " + code
                if self._direct:        # the script already holds the forced click: a normal one would wait for ever
                    self._direct = False
                    self._sync(page, res, m0, lines, typing=False)
                elif not self._record_with_tab(page, tabs, code, lines):
                    self._sync(page, res, m0, lines, typing=action in ("fill", "keys"))
                if key_line:
                    lines.append(key_line)
                return True, res[:300], who
            if not suspect and quiet is None:     # the first click that ran and changed nothing visible
                quiet = dict(code=f"await {js}{CODE[action].format(v=_q(v))};", who=who, locator=hit["locator"],
                             url=url0, n0=n0)
            tried.append(hit["locator"])     # clicked, nothing changed: let the LLM look at the shortlist again
            hit, who = self.pick(page, s, op, exclude=tried,
                                 note=f"Clicking {hit['doc']} changed nothing on the page.\n")
        if quiet:
            # no other element fits better: a click that changes nothing visible is not a failed click (a text field
            # takes the cursor, a toggle already on). It stands; the next check decides, and if that check fails this
            # click is a suspect to redo
            lines.append(quiet["code"])
            self.unverified.append(s.get("step"))
            self._last_nav = dict(url=quiet["url"], lines=quiet["n0"], locator=quiet["locator"], quiet=True)
            return True, "No visible effect (accepted: no other element fits; the next check decides)", quiet["who"]
        return False, "no matching element", who

    _direct = False

    @staticmethod
    def _gone(lv):
        try:
            return lv.count() == 0
        except Exception:
            return False

    def _unblock(self, page, lv, js, s, action, v, lines, err, hit=None):
        """The element is there but the action timed out: something sits on top of it (a dropdown, a banner, a dialog), or
        it is out of view. A person presses Escape, scrolls to it, and if it still does not go, clicks the element itself.
        Each rung is recorded in the script; the result says which one worked. Raises the original error if none does."""
        short = 3000
        old_timeout = self.action_timeout * 1000
        try:
            page.set_default_timeout(short)
        except Exception:  # noqa: S110 - a page without it: the action's own timeout stays
            pass
        try:
            n = len(lines)
            for label, prep, code in (
                    ("pressed Escape (closed what covered it)", lambda: page.keyboard.press("Escape"),
                     'await page.keyboard.press("Escape");'),
                    ("scrolled it into view", lambda: lv.scroll_into_view_if_needed(),
                     f"await {js}.scrollIntoViewIfNeeded();")):
                try:
                    prep()
                    page.wait_for_timeout(300)
                    res = act(page, lv, "dblclick" if s.get("double") and action == "click" else action, v,
                              wait_max=self.settle, dialog="accept")
                    lines.append(code)
                    self.events.append(f"unblocked {s.get('step')!r}: {label}")
                    return res
                except Exception:  # noqa: S112 - the next rung
                    del lines[n:]
            if action == "click":
                try:      # last rung: the click event on the element itself, past whatever covers it
                    try:
                        lv.dispatch_event("click")
                    except Exception:
                        # a full-page overlay (an ad) hides the page from role lookups: the role+name finds nothing, but the
                        # element is still in the page. Reach it by its css path instead.
                        css = ((hit or {}).get("element") or {}).get("css")
                        if not css or page.locator(css).count() != 1:
                            raise
                        js = f"page.locator({_q(css)})"
                        page.locator(css).dispatch_event("click")
                    page.wait_for_timeout(500)
                    lines.append(f"await {js}.dispatchEvent('click');")
                    self.events.append(f"unblocked {s.get('step')!r}: clicked the element directly (something covered it)")
                    self.assumed.append(s.get('step'))
                    self._direct = True
                    return "Same page. Clicked the element directly; something covered it."
                except Exception:  # noqa: S110 - give up with the original error
                    pass
            if action in ("check", "uncheck"):
                # a styled checkbox or radio: the real input sits under the drawn box, which takes the pointer. A click
                # event on the input itself toggles it, as a click on the box would; kept only if it now holds the state.
                want = action == "check"
                try:
                    if lv.is_checked() != want:
                        lv.dispatch_event("click")
                        page.wait_for_timeout(300)
                    if lv.is_checked() == want:
                        lines.append(f"if ((await {js}.isChecked()) !== {str(want).lower()}) "
                                     f"await {js}.dispatchEvent('click');")
                        self.events.append(f"unblocked {s.get('step')!r}: set the covered "
                                           f"{'radio or checkbox' if want else 'checkbox'} directly")
                        self._direct = True     # the normal check line would wait on the covering box
                        return "Same page. Set the covered input directly; a styled box sits on top of it."
                except Exception:  # noqa: S110 - give up with the original error
                    pass
            raise err
        finally:
            try:
                page.set_default_timeout(old_timeout)
            except Exception:  # noqa: S110
                pass

    # ---------- did a click without a visible change still act? ----------
    FX_JS = """() => { const w = window; if (!w.__fx) { w.__fx = { copy: 0 };
      try { const c = navigator.clipboard, o = c.writeText.bind(c);
            c.writeText = (t) => { w.__fx.copy++; return o(t).catch(() => {}); }; } catch (e) {}
      try { const x = document.execCommand.bind(document);
            document.execCommand = (n, ...a) => {
              if (String(n).toLowerCase() === 'copy') w.__fx.copy++; return x(n, ...a); }; } catch (e) {}
      document.addEventListener('copy', () => { w.__fx.copy++; }, true); }
      return w.__fx.copy; }"""
    STATE_JS = """e => [e.outerHTML.slice(0, 1500), e.checked, e.disabled, e.open, e.value, e.scrollTop].join('|')"""

    CLOSERS = re.compile(r"\b(close|cancel|dismiss|remove|delete|hide|clear|collapse|done|ok|save|apply|confirm|submit|"
                         r"accept|yes|continue|select|choose|pick|reset|empty|uncheck|deselect|sign out|log ?out)\b", re.I)

    def _suspect(self, page, s, res, url0, href, hit=None, who=""):
        """A click 'changed something', but not what that click is for. Two cases: a link to another page that did
        not go there (it only closed a dialog or moved the page about), and a click whose only effect is that things
        disappeared, when the step is not about closing or removing anything."""
        if "dialog appeared" in res or "new tab opened" in res:
            return ""
        if hit and who != "recovery" and not s.get("_pin") and self._content_not_named(s, hit):
            # success is not "the page changed": a picture or a paragraph in the content that the step does not name
            # changed something, but it is not the control the step is about
            return (f"The element clicked ({hit['doc'][:60]}) is content, and its own text does not name what the step "
                    "acts on: the change is not proof that the step was done.")
        moved = res.startswith("Navigated") or "\nNavigated to a new page" in res or page.url != url0
        if moved:
            return ""
        if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
            if urljoin(url0, href).split("#")[0] != url0.split("#")[0]:
                return "The link goes to another page, but the page did not change."
        rows = [x[:1] for x in res.splitlines() if x[:2] in ("+ ", "- ", "~ ")]
        if rows and "+" not in rows and "~" not in rows and not self.CLOSERS.search(s.get("step") or ""):
            return "Things only disappeared; the step is not about closing or removing."
        return ""

    def _calls_used_up(self):
        return bool(self.max_calls) and sum(u["calls"] for u in self.usage.values()) >= self.max_calls

    CONTENT_ROLES = {"img", "text", "generic", "heading", "listitem", "paragraph", "cell", "figure", "image", "row"}

    @classmethod
    def _content_not_named(cls, s, hit):
        """The element is page content (not a button, link, tab or field) whose own words share nothing with the step's
        target. A step that names a position ("the first product") or no words at all is not judged."""
        if hit.get("role") not in cls.CONTENT_ROLES or ORDINAL.search(s.get("query") or s.get("step") or ""):
            return False
        said = {w for w in re.findall(r"\w+", (s.get("target") or "").lower()) if w not in KIND_WORDS and len(w) > 1}
        if not said:
            return False
        head = re.split(r" \| (?:near|section|row|in):", hit["doc"])[0]
        own = set(re.findall(r"\w+", head.lower()))
        if not own - {"img", "text", "generic", "heading", "cell"}:
            return False        # it carries no words of its own: nothing to compare
        return not any(w.rstrip("s") == o.rstrip("s") for w in said for o in own)

    @staticmethod
    def _mark_form(lv):
        """Mark the form around the field just typed into (data-er-form), so a later click can prefer its button."""
        try:
            return bool(lv.evaluate("""e => {
                document.querySelectorAll('[data-er-form]').forEach(x => x.removeAttribute('data-er-form'));
                const f = e.closest('form, [role=form], fieldset'); if (!f) return false;
                f.setAttribute('data-er-form', '1'); return true }"""))
        except Exception:
            return False

    @staticmethod
    def _in_form(page, hit):
        try:
            return bool(to_locator(page, hit).evaluate("e => !!e.closest('[data-er-form]')"))
        except Exception:
            return False

    @staticmethod
    def _enabled(lv):
        """False only when the page says the element is disabled; anything else (not unique, not there yet) is left
        to the action itself, which reports it better."""
        try:
            return lv.is_enabled(timeout=1000)
        except Exception:
            return True

    def _fx_start(self, page, lv):
        try:
            return page.evaluate(self.FX_JS), lv.evaluate(self.STATE_JS)
        except Exception:
            return None

    def _fx_end(self, page, lv, fx, reqs):
        """Quiet signals a click leaves: text copied to the clipboard, a network call, the element itself changing
        (a class, aria-pressed, its label)."""
        if not fx:
            return []
        out = []
        try:
            if page.evaluate("() => window.__fx ? window.__fx.copy : 0") > fx[0]:
                out.append("text copied to the clipboard")
        except Exception:  # noqa: S110 - page navigated meanwhile
            pass
        if reqs:
            out.append(f"{len(reqs)} network request(s) sent")
        try:
            if lv.evaluate(self.STATE_JS) != fx[1]:
                out.append("the element itself changed")
        except Exception:  # noqa: S110 - element gone: the page changed
            pass
        return out

    @staticmethod
    def _solid(hit, who, s):
        """The pick is hardly a wrong guess: an interactive element whose name carries the step's own target words (or
        the library was sure and the step names nothing), or the plan itself says the click has no visible effect."""
        if s.get("no_effect"):
            return True
        if hit["role"] not in ("button", "link", "tab", "menuitem", "checkbox", "radio", "switch", "option"):
            return False        # a paragraph or heading "clicked" with no effect is a wrong pick, not a quiet button
        words = [w for w in re.findall(r"\w+", (s.get("target") or "").lower()) if w not in KIND_WORDS]
        return all(_has_name(hit["doc"], w) for w in words) if words else who == "library"

    BACK_DEPTH = 3      # how many of the latest page-changing clicks backtracking may consider

    def _culprit(self, page, s, navs):
        """Which of the latest page-changing (or effect-less) clicks took the run to a page without the failed step's
        element. One
        candidate: no question needed. Several: one short LLM call (it sees the clicks and where each led)."""
        if not navs:
            return None
        if len(navs) == 1 and not navs[0].get("quiet"):
            return navs[0]
        try:
            title = page.title()
        except Exception:
            title = ""
        where = lambda n: "no visible effect" if n.get("quiet") else f"went from {n['url']} to {n['to']}"  # noqa: E731
        lst = "\n".join(f"{k}. {n['step']} ({where(n)})" for k, n in enumerate(navs, 1))
        txt = self.ask(BACK.format(step=s["step"], page=f"{title} {page.url}", clicks=lst), "choose")
        m = re.search(r"\d+", txt)
        k = int(m[0]) if m else 0
        return navs[k - 1] if 0 < k <= len(navs) else None

    def _undo(self, page, url):
        """Go back until the page is `url` again (a few steps at most)."""
        for _ in range(self.BACK_DEPTH + 2):
            if page.url == url:
                return True
            try:
                page.go_back(wait_until="domcontentloaded")
                self._settle(page)
            except Exception:
                return False
        return page.url == url

    # ---------- operations beyond click / type / verify ----------
    def _op_scroll(self, page, s, v, lines):
        """scroll(value=down|up|top|bottom) moves the page; scroll(target=...) brings that element into view (lists
        that load more as you go, content below the fold)."""
        way = str(v or "").strip().lower()
        js = {"down": "window.scrollBy(0, window.innerHeight)", "up": "window.scrollBy(0, -window.innerHeight)",
              "top": "window.scrollTo(0, 0)", "bottom": "window.scrollTo(0, document.body.scrollHeight)"}.get(way)
        if js:
            page.evaluate(f"() => {js}")
            self._settle_short(page)
            lines.append(f"await page.evaluate(() => {js});")
            lines.append("await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {});")
            return True, f"scrolled {way}", "-"
        hit, who = self.pick(page, s, "scroll")
        if not hit:
            return False, "no matching element to scroll to", who
        jsl, lv = self.code_loc(page, hit, s["step"])
        lv.scroll_into_view_if_needed()
        self._settle_short(page)
        lines.append(f"await {jsl}.scrollIntoViewIfNeeded();")
        return True, "scrolled into view", who

    @staticmethod
    def _busy(page):
        """True while the page shows a loading indicator (aria-busy, a progress bar, "Loading...")."""
        try:
            return (page.locator('[aria-busy="true"], [role="progressbar"]').filter(visible=True).count() > 0
                    or page.get_by_text(re.compile(r"^\s*(loading|please wait)\b", re.I)).filter(visible=True).count() > 0)
        except Exception:
            return False

    @staticmethod
    def _where(page, text, exact=False):
        """The code prefix of where `text` is visible: "page", the frame_locator chain of an iframe, or None.
        exact: an element whose whole text is `text`, not one that merely contains it."""
        for root, prefix, _ in frame_roots(page):
            try:
                if root.get_by_text(text, exact=exact).filter(visible=True).count() > 0:
                    return prefix
            except Exception:  # noqa: S112 - frame went away while looking
                continue
        return None

    @staticmethod
    def _settle_short(page):
        try:
            page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:  # noqa: S110 - pages that never go idle
            pass

    def _op_upload(self, page, s, v, lines):
        """upload(target=the file field, value=path): file fields are often hidden behind a styled button, so they
        are taken from the page's file inputs (by their label when there are several), not from the ranking."""
        if not v:
            return False, "the plan has no file path for this upload", "-"
        inputs = page.locator("input[type=file]")
        n = inputs.count()
        target = (s.get("target") or "").strip()
        el, code = None, None
        if n == 1:
            el, code = inputs, "page.locator('input[type=\"file\"]')"
        elif n > 1:
            lab = re.sub(r"\b(the|a|an|file|field|input|upload|button|chooser)\b", " ", target, flags=re.I).strip()
            for cand, c in ((page.get_by_label(lab, exact=False), f"page.getByLabel({_q(lab)})"),
                             (page.locator(f"input[type=file][name*={_q(lab)} i], input[type=file][id*={_q(lab)} i]"),
                              f"page.locator('input[type=\"file\"][name*={_q(lab)} i]')")) if lab else ():
                if cand.count() == 1:
                    el, code = cand, c
                    break
        if el is None:
            why = f"{n} file fields on the page and none matches {target!r}" if n else "no file field on the page"
            return False, why, "-"
        el.set_input_files(v)
        self._settle_short(page)
        lines.append(f"await {code}.setInputFiles({_q(v)});")
        return True, f"uploaded {v}", "library"

    def _op_drag(self, page, s, v, lines):
        """drag(target=source, value=destination): both are found like any element; the script uses dragTo."""
        if not v:
            return False, "the plan has no drop target for this drag", "-"
        src_step = dict(s, query=f"Drag {s.get('target') or s['step']}")
        dst_step = dict(s, query=f"Drop target {v}", target=str(v))
        src, who = self.pick(page, src_step, "drag")
        dst, who2 = self.pick(page, dst_step, "drag")
        if not src or not dst:
            return False, "source or drop target not found", who if not src else who2
        js1, l1 = self.code_loc(page, src, s["step"])
        js2, l2 = self.code_loc(page, dst, s["step"])
        try:
            before = page.locator("body").inner_text(timeout=2000)
        except Exception:
            before = None
        l1.drag_to(l2)
        self._settle_short(page)
        try:
            if before is not None and page.locator("body").inner_text(timeout=2000) == before:
                return False, f"the drag changed nothing on the page ({src['doc'][:40]} onto {dst['doc'][:40]})", who
        except Exception:  # noqa: S110 - the page moved on: that is a change
            pass
        self.last_change = f"Dragged {src['doc'][:60]} onto {dst['doc'][:60]}"
        lines.append(f"await {js1}.dragTo({js2});")
        return True, self.last_change, who if who == who2 else "llm"

    def _op_wait(self, page, s, v, lines):
        """wait(value=seconds) pauses (at most 30 s); wait(value=text) waits up to 15 s for that text to be shown
        (an export finishing, a spinner ending)."""
        v = str(v or "").strip()
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)?", v, re.I)
        if m:
            secs = min(float(m[1]), 30.0)
            page.wait_for_timeout(int(secs * 1000))
            lines.append(f"await page.waitForTimeout({int(secs * 1000)});")
            return True, f"waited {secs:g} s", "-"
        if not v:
            return False, "the plan has no time or text to wait for", "-"
        ok = self._until(lambda: self._where(page, v) is not None, limit=self.wait_text)
        lines.append(f"await expect({self._where(page, v) or 'page'}.getByText({_q(v)}).filter({{ visible: true }}).first())"
                     ".toBeVisible({ timeout: " + str(int(self.wait_text * 2000)) + " });")
        return ok, "appeared" if ok else f"text did not appear within {self.wait_text:g} s: {v}", "-"

    def _judge(self, page, expectation):
        """One short model call: does the page's text show what the step expects? Used when the test case gives no
        exact text and the plan's guess is not on the page (a confirmation that is worded differently)."""
        try:
            body = re.sub(r"\s+", " ", page.locator("body").inner_text(timeout=3000)).strip()[:3500]
        except Exception:
            return False
        ans = self.ask("Page text:\n" + body + "\n\nExpected by the test: " + expectation +
                       "\nDoes the page text show that this holds right now? Answer YES or NO only.", "choose")
        return ans.strip().lower().startswith("yes")

    @staticmethod
    def _item_group(page, key):
        """CSS of the largest group of look-alike items (cards, list items, rows) in the page's main content, for
        counts of things the page has no role for. Navigation, header, footer and sidebars are left out."""
        try:
            return page.evaluate("""(key) => {
              const skip = 'nav,header,footer,aside,[role=navigation],[role=banner],[role=contentinfo],form';
              const seen = new Map();
              const kinds = 'article,li,tr,[class*=card],[class*=item],[class*=pod],[class*=product]';
              for (const e of document.querySelectorAll(kinds)) {
                if (e.closest(skip) || !e.getBoundingClientRect().height) continue;
                if (!e.querySelector('a,button,h1,h2,h3,h4,img')) continue;
                const cls = [...e.classList].filter(c => /^[A-Za-z_][\\w-]*$/.test(c)).slice(0, 2)
                  .map(c => '.' + c).join('');
                const k = e.tagName.toLowerCase() + cls;
                const o = seen.get(k) || {n: 0, hit: 0};
                o.n++;
                if (key && k.toLowerCase().includes(key.replace(/\\s+/g, '').slice(0, 5))) o.hit++;
                seen.set(k, o);
              }
              let best = null;
              for (const [k, o] of seen) {
                if (o.n < 2) continue;
                const better = !best || (o.hit > 0) > (best[1].hit > 0) ||
                  ((o.hit > 0) === (best[1].hit > 0) && o.n > best[1].n);
                if (better) best = [k, o];
              }
              return best ? best[0] : null;
            }""", key)
        except Exception:
            return None

    def _heal_group(self, page, mem):
        """A group remembered in the plan (its selector and what it looked like). The selector if it still finds something
        visible; else the group on this page that looks most like the remembered one (a renamed class, a moved list), when
        the bundled matcher is clearly sure. None: the caller starts again from the phrase."""
        try:
            if page.locator(mem["css"]).filter(visible=True).count() > 0:
                return dict(css=mem["css"], where="", sample="")
        except Exception:  # noqa: S110 - a selector that no longer parses: heal below
            pass
        if self._grp is None:
            self._match_group(page, "x")
        if not self._grp:
            return None
        groups = self._groups(page)
        if not groups:
            return None
        e = self._grp.embed([self._group_doc(g) for g in groups] + [mem["doc"]])
        sc = e[:-1] @ e[-1]
        o = sc.argsort()[::-1]
        if sc[o[0]] < 0.4 or (len(o) > 1 and sc[o[0]] - sc[o[1]] < 0.1):
            return None
        g = groups[int(o[0])]
        self.events.append(f"healed: the group {mem['css']!r} is gone; the page's {g['css']!r} looks like it")
        return g

    @staticmethod
    def _group_doc(g):
        """What the matcher sees of a group; keep identical to training/group_data.doc_of."""
        css = g["css"].replace(".", " ").replace("#", " ").replace(">", " ")
        return f"{g['where']} list of {css}: {g['sample']}"

    def _match_group(self, page, phrase):
        """The page's repeated group that `phrase` names, chosen by the bundled matcher, or None when it is not sure (its
        margin over the next group is below GroupMatcher.MARGIN) or the bundle has no matcher."""
        if self._grp is None:
            from .lite import GroupMatcher
            home = getattr(getattr(self.loc, "rk", None), "home", None)
            try:
                self._grp = GroupMatcher(home) if GroupMatcher.available(home) else False
            except Exception:
                self._grp = False
        if not self._grp:
            return None
        groups = self._groups(page)
        if not groups:
            return None
        i, margin = self._grp.best(phrase, [self._group_doc(g) for g in groups])
        return groups[i] if i is not None and margin >= self._grp.MARGIN else None

    LIST_JS = """(words) => {
      const skip = 'nav,header,footer,aside,[role=navigation],[role=banner],[role=contentinfo]';
      const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const css = (e) => { if (e.id && /^[A-Za-z][\\w-]*$/.test(e.id)) return e.tagName.toLowerCase() + '#' + e.id;
        const c = [...e.classList].filter(x => /^[A-Za-z_][\\w-]*$/.test(x)).slice(0, 2).map(x => '.' + x).join('');
        return e.tagName.toLowerCase() + c; };
      let best = null;
      for (const c of document.querySelectorAll('ul,ol,tbody,[role=list],[role=grid],[role=listbox],[role=rowgroup]')) {
        if (c.closest(skip) || !seen(c) && ![...c.children].some(seen)) continue;
        const kids = [...c.children];
        if (kids.length < 1) continue;
        const tags = new Set(kids.map(k => k.tagName.toLowerCase()));
        const attrs = (c.id + ' ' + c.className + ' ' + (c.getAttribute('aria-label') || '')).toLowerCase();
        const hit = words.filter(w => attrs.includes(w)).length;
        const key = [hit, kids.length];
        if (!best || key[0] > best.key[0] || (key[0] === best.key[0] && key[1] > best.key[1]))
          best = { key, sel: css(c), item: tags.size === 1 ? [...tags][0] : '*' };
      }
      return best ? { css: best.sel + ' > ' + best.item, named: best.key[0] > 0 } : null;
    }"""

    @classmethod
    def _list_items(cls, page, words):
        """{css, named} for the items of the page's main list or table body (outside navigation, header, footer, sidebars),
        chosen by the words that name it (an id, class or label that holds "todo"), else the longest one; named says a
        word matched. For counts of things a page has no role or exact text for: "todo items in the list", "results"."""
        try:
            return page.evaluate(cls.LIST_JS, [w for w in words if len(w) > 2])
        except Exception:
            return None

    OUTLINE_JS = """(limit) => {
      const skip = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'LINK', 'META', 'PATH', 'DEFS']);
      const seen = (e) => { const r = e.getBoundingClientRect(); const st = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none'; };
      const out = []; let size = 0;
      const walk = (e, d) => {
        if (size > limit || skip.has(e.tagName) || !seen(e)) return;
        const a = [];
        if (e.id) a.push('#' + e.id);
        for (const c of [...e.classList].slice(0, 2)) a.push('.' + c);
        for (const n of e.getAttributeNames()) if (/^(data-test|data-testid|data-qa|role|aria-label|aria-selected|aria-checked|aria-disabled|name|type|href|alt|title|disabled|checked|value)$/.test(n))
          a.push(n + '=' + String(e.getAttribute(n)).slice(0, 40));
        const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ').slice(0, 80);
        const line = '  '.repeat(Math.min(d, 12)) + e.tagName.toLowerCase() + (a.length ? '[' + a.join(' ') + ']' : '') + (own ? ' "' + own + '"' : '');
        if (a.length || own || e.children.length > 1) { out.push(line); size += line.length; }
        for (const c of e.children) walk(c, d + 1);
      };
      walk(document.body, 0);
      return out.join('\\n');
    }"""

    CHECK = """A test runner is checking one expected result of a manual test case on the page it is on. The usual checks
(a text is shown, a value, a count) cannot prove it as written, so you write the check.

Expected result: @WANT@
The part of the page it is about: @WHERE@
Page: @URL@ (@TITLE@)
Repeated groups on the page (selector, how many visible, sample text):
@GROUPS@
The visible page, as an outline (tag[#id .class attributes] "own text"):
@OUTLINE@

Write a JavaScript function with no arguments that runs inside the page (document is available, Playwright is not) and
returns {pass: true or false, checked: how many elements it actually looked at, detail: one short line of what it saw,
such as the values it compared}. It must check exactly what the expected result says, no more and no less, on visible
elements, using selectors that appear in the outline above (ids, classes, data-test attributes, roles), never guessed
ones. A check that looked at nothing does not pass.
If the expected result is that certain elements show certain texts, do not write code: answer
{"kind": "texts", "checks": [{"css": "CSS selector, from the outline, of exactly one visible element", "text": "its
exact text"}]} (it becomes a plain assertion a reader can follow).
If the expected result is about how the page looks and nothing in the page's data says it (a colour, a layout, the
content of an image), do not write code: answer {"kind": "visual", "why": "one sentence"}.
Otherwise answer with JSON only: {"kind": "code", "code": "() => { ... }"}"""

    CHECK_AGAIN = """Your check returned: @GOT@
Either the page really does not meet the expected result, or your check is wrong (a wrong selector, looked at the wrong
elements, compared the wrong thing). Decide from the outline. Answer with JSON only: a corrected check in either form
("texts" or "code"), or {"kind": "fails", "why": "one sentence: what the page shows instead"}."""

    VISUAL_Q = ('Look at this screenshot of a web page. Expected result: "@WANT@". Does the screenshot show that it holds? '
                'Answer with JSON only: {"verdict": "pass" or "fail" or "unclear", "reason": "one sentence"}')

    def _run_check(self, page, code):
        """Evaluate a page check until it passes or the wait runs out; the last result, or an error text."""
        last = {}

        def once():
            nonlocal last
            r = page.evaluate(code)
            if not isinstance(r, dict):
                raise ValueError(f"the check returned {str(r)[:80]!r}, not {{pass, checked, detail}}")
            last = r
            return bool(r.get("pass")) and int(r.get("checked") or 0) > 0
        try:
            once()
        except Exception as e:
            return False, f"the check failed to run: {str(e)[:200]}"
        ok = bool(last.get("pass")) and int(last.get("checked") or 0) > 0 or self._until(once)
        if not ok and last.get("pass") and not int(last.get("checked") or 0):
            return False, "the check looked at no element (checked 0), so it proves nothing"
        return ok, f"pass={bool(last.get('pass'))}, checked={last.get('checked')}, detail={str(last.get('detail'))[:200]}"

    @staticmethod
    def _norm(t):
        return re.sub(r"\s+", " ", str(t or "")).strip()

    def _text_checks(self, page, checks):
        """A "texts" check: each {css, text} must name exactly one visible element showing exactly that text. Polled
        like a code check. (ok, info, plain Playwright locators for the script or None)."""
        if not isinstance(checks, list) or not checks or not all(
                isinstance(c, dict) and str(c.get("css") or "").strip() and "text" in c for c in checks):
            return False, "the answer held no {css, text} checks", None
        last = [""]

        def once():
            codes, seen = [], []
            for c in checks:
                css, want = str(c["css"]).strip(), self._norm(c["text"])
                try:
                    every, vis = page.locator(css), page.locator(css).filter(visible=True)
                    n = vis.count()
                    if n != 1:
                        last[0] = f"{css!r} matches {n} visible elements, not one"
                        return None
                    got = self._norm(vis.text_content())       # what toHaveText compares
                except Exception as e:
                    last[0] = f"{css!r} could not be used: {str(e)[:120]}"
                    return None
                seen.append(f"{css} = {got!r}")
                if got != want:
                    last[0] = f"{css} shows {got!r}, not {want!r}; " + "; ".join(seen[:-1])
                    return None
                codes.append((f"page.locator({_q(css)})" if every.count() == 1
                              else f"page.locator({_q(css)}).filter({{ visible: true }})", want))
            last[0] = "; ".join(seen)
            return codes
        got = [None]

        def ok():
            got[0] = once()
            return got[0] is not None
        if not ok() and not self._until(ok):
            return False, last[0], None
        return True, f"checked {len(checks)}: {last[0][:200]}", got[0]

    def _op_verify_condition(self, page, s, v, lines):
        """verify_condition(target, value): an expected result no fixed check proves as written. The model writes a check
        that runs in the page against what the page shows (no guessed selectors: it is given the page's outline and its
        repeated groups); it runs here, on the real page, and goes into the script as it ran, so the script needs no
        model. Only an expectation the page's data cannot show (a colour, a layout, an image) is judged from a screenshot,
        and only when the runner has a model that reads pictures (vision=); unsure is a failure."""
        want = str(v or s.get("step") or "").strip()
        if not want:
            return False, "the check has no expected result", "-"
        code = s.get("_check_code")        # a replay: the check that held last time, no new question
        if code:
            ok, info = self._run_check(page, code)
            if ok:
                self._write_check(lines, want, code)
                return True, info, "recovery"
        if s.get("_check_texts"):
            ok, info, codes = self._text_checks(page, s["_check_texts"])
            if ok:
                self._write_texts(lines, want, codes)
                return True, info, "recovery"
        try:
            outline = page.evaluate(self.OUTLINE_JS, 9000)[:9000]
        except Exception:
            outline = ""
        groups = "\n".join(f"{g['css']} ({g.get('count', '?')} visible): {str(g.get('sample', ''))[:80]}"
                           for g in (self._groups(page) or [])[:12]) or "(none)"
        prompt = (self.CHECK.replace("@WANT@", want).replace("@WHERE@", str(s.get("target") or "the page"))
                  .replace("@URL@", page.url).replace("@TITLE@", page.title()).replace("@GROUPS@", groups)
                  .replace("@OUTLINE@", outline))
        info = ""
        for _ in range(2):
            try:
                ans = _first_json(self._ask(prompt, "check"))
            except Exception as e:
                return False, f"the check could not be written: {str(e)[:120]}", "-"
            kind = str(ans.get("kind") or "").lower()
            if kind == "fails":
                return False, f"expected {want!r}: {str(ans.get('why') or info)[:200]}", "-"
            if kind == "visual":
                return self._judge_visual(page, want, lines)
            if kind == "texts":
                ok, info, codes = self._text_checks(page, ans.get("checks"))
                if ok:
                    s["_check_texts"] = ans["checks"]
                    self._write_texts(lines, want, codes)
                    return True, info, "check"
                prompt = prompt + "\n\nYou answered: " + json.dumps(ans)[:3000] + "\n" + self.CHECK_AGAIN.replace("@GOT@", info)
                continue
            code = str(ans.get("code") or "").strip()
            if not re.match(r"^(?:\(\s*\)\s*=>|function\s*\()", code):
                info = "the answer held no function"
            else:
                ok, info = self._run_check(page, code)
                if ok:
                    s["_check_code"] = code
                    self._write_check(lines, want, code)
                    return True, info, "check"
            prompt = prompt + "\n\nYou answered: " + json.dumps(ans)[:3000] + "\n" + self.CHECK_AGAIN.replace("@GOT@", info)
        return False, f"expected {want!r}: {info}", "-"

    @staticmethod
    def _checked_already(lines, want):
        """The same expected result was just checked, with only checks since (a repair that asks for the check again
        in other words): the script states it once."""
        for x in reversed(lines):
            if x == f"// check: {want}":
                return True
            if not (x.startswith("// check: ") or x.startswith("await expect")):
                return False
        return False

    @classmethod
    def _write_check(cls, lines, want, code):
        if cls._checked_already(lines, want):
            return
        lines.append(f"// check: {want}")
        lines.append(f"await expect.poll(async () => {{ const r = await page.evaluate({code}); "
                     f"return r && r.pass === true && r.checked > 0; }}, {{ message: {_q(want)} }}).toBe(true);")

    @classmethod
    def _write_texts(cls, lines, want, codes):
        if cls._checked_already(lines, want):
            return
        lines.append(f"// check: {want}")
        for loc, text in codes:
            lines.append(f"await expect({loc}).toHaveText({_q(text)});")

    def _judge_visual(self, page, want, lines):
        if not self.vision:
            return False, (f"{want!r} can only be judged by looking at the page; the runner has no model that reads "
                           "pictures (TestRunner(vision=...))"), "-"
        try:
            txt = self.vision(page.screenshot(full_page=False), self.VISUAL_Q.replace("@WANT@", want))
            ans = _first_json(txt if isinstance(txt, str) else getattr(txt, "content", str(txt)))
        except Exception as e:
            return False, f"the visual judgement failed: {str(e)[:150]}", "-"
        verdict = str(ans.get("verdict") or "unclear").lower()
        if verdict != "pass":
            return False, f"visual judgement {verdict}: {str(ans.get('reason'))[:200]}", "-"
        lines.append(f"await expect(page).toMatchVisualExpectation({_q(want)});")
        return True, f"visual judgement pass: {str(ans.get('reason'))[:200]}", "vision"

    def _op_verify_count(self, page, s, v, lines):
        """A count that failed leaves nothing in the script: its line described a page state that never held, and
        a retry (another group, a repaired target) writes the line that did."""
        n0 = len(lines)
        res = self._op_verify_count_try(page, s, v, lines)
        if not res[0]:
            del lines[n0:]
        return res

    def _op_verify_count_try(self, page, s, v, lines):
        """verify_count(target, value): how many visible elements there are. target is a kind of element (rows, links,
        buttons, headings, images, checkboxes, options, tabs, list items, cells) or a text; value is N, "at least N"
        or "at most N"."""
        n0 = len(lines)
        m = re.search(r"(at least|at most|>=|<=|>|<)?\s*(\d+)", str(v or ""), re.I)
        if not m:
            return False, "the plan has no number for this count", "-"
        rel, n = (m[1] or "=").lower(), int(m[2])
        if s.get("_pin") and n <= 1 and rel in ("=", "at least", ">=", ">"):
            for h in self.loc.find(page, s.get("query") or s["step"], max=40):      # the repair named the element to look for
                if h["locator"] == s["_pin"]:
                    js, lv = self.code_loc(page, h, s["step"])
                    ok = self._until(lambda lv=lv: lv.is_visible())
                    lines.append(f"await expect({js}).toBeVisible();")
                    return ok, "the element is shown" if ok else "the element is not shown", "recovery"
        t = (s.get("target") or "").strip()
        key = re.sub(r"\b(the|all|visible|shown|listed|of|number)\b", " ", t, flags=re.I).strip().lower()
        key = re.sub(r"(?<=\w)(es|s)$", "", key) if key not in COUNT_ROLES else key
        words = key.split()
        by_state = False
        state = {"checked": True, "ticked": True, "selected": True, "unchecked": False, "unticked": False}
        if t.lower().startswith("css:"):       # a group the page showed in an earlier answer: count exactly that
            css = t[4:].strip()
            sel, code, words, by_state = page.locator(css), f"page.locator({_q(css)})", [], True
        elif len(words) > 1 and words[-1] in COUNT_ROLES and words[-1] != "link" \
                and len({state[w] for w in words[:-1] if w in state}) == 1 \
                and all(w in state or w in COUNT_ROLES or len(w) > 2 for w in words[:-1]):
            on = next(state[w] for w in words if w in state)   # "ticked topping checkboxes": the state counts, the noun between only says what kind
            rl = COUNT_ROLES[words[-1]]
            sel = page.get_by_role(rl, checked=on)
            code = f"page.getByRole({_q(rl)}, {{ checked: {'true' if on else 'false'} }})"
            words, by_state = [], True
        elif key in COUNT_ROLES:
            sel, code = page.get_by_role(COUNT_ROLES[key]), f"page.getByRole({_q(COUNT_ROLES[key])})"
        elif len(words) > 1 and words[-1] in COUNT_ROLES:      # "Delete buttons", "product links": role + name
            nm, rl = " ".join(words[:-1]), COUNT_ROLES[words[-1]]
            sel, code = page.get_by_role(rl, name=nm), f"page.getByRole({_q(rl)}, {{ name: {_q(nm)} }})"
        else:
            sel, code = page.get_by_text(t), f"page.getByText({_q(t)})"
        by_role = len(words) > 1 and words[-1] in COUNT_ROLES
        negated = bool(re.search(r"\b(?:non|not|other|except|excluding|without)\b|^no-|\bnon-", t, re.I))
        listy = re.search(r"\b(?:items?|tasks?|todos?|entr(?:y|ies)|results?|records?|lines?|elements?|list|rows?)\b", t, re.I)
        scoped = False
        mem = s.get("_group")
        if mem and not negated and not by_state:
            g = self._heal_group(page, mem)      # a group this step used before: the same one, or the page's look-alike now
            if g:
                sel, code, by_role, scoped = page.locator(g["css"]), f"page.locator({_q(g['css'])})", False, True
                lines.append(f"// group for {t!r}: {g['css']}")
        if not scoped and not negated and not by_state and key not in COUNT_ROLES \
                and sel.filter(visible=True).count() == 0:
            g = self._match_group(page, t)       # a phrase no word list knows: the bundled matcher names the group
            if g:
                sel, code, by_role, scoped = page.locator(g["css"]), f"page.locator({_q(g['css'])})", False, True
                lines.append(f"// group for {t!r}: {g['css']} ({g['where']}, e.g. {g['sample'][:30]!r})")
                s["_group"] = dict(css=g["css"], doc=self._group_doc(g), phrase=t)      # kept in the plan: a later run heals it
        if not scoped and listy and not negated and not by_state and key not in COUNT_ROLES and sel.filter(visible=True).count() == 0:
            found = self._list_items(page, [w for w in re.findall(r"[a-z]+", t.lower())
                                            if w not in ("item", "items", "task", "tasks", "list", "the", "in", "visible")])
            group = None if (found and found["named"]) else self._item_group(page, key)
            css = group or (found or {}).get("css")
            if css:      # "todo items in the list": the page's main list, by the words that name it
                sel, code, by_role, scoped = page.locator(css), f"page.locator({_q(css)})", False, True
        if by_role and sel.filter(visible=True).count() == 0:
            # "non-Tokyo rows": the words before the role are a name no element has (or a condition the runner cannot
            # evaluate). Counting some other repeated group instead would give a number that means nothing.
            total = page.get_by_role(COUNT_ROLES[words[-1]]).filter(visible=True).count()
            return False, (f"cannot count {t!r}: no {words[-1]} is named {' '.join(words[:-1])!r} "
                           f"(the page has {total} {words[-1]} elements in all). Count what the page shows by name, "
                           "or count all of them and check a named one separately"), "-"
        if key not in COUNT_ROLES and not by_role and not by_state and not scoped and (listy or t.lower().endswith("s")) and sel.filter(visible=True).count() == 0:
            css = self._item_group(page, key)      # "book items", "products": the page's main repeated item
            if css:
                sel, code = page.locator(css), f"page.locator({_q(css)})"
        if rel == "=" and n == 0 and not scoped and not by_state and sel.filter(visible=True).count() == 0:
            # "the cart has no badge": nothing to count, so check the page really has no such element (found by name by the
            # ranker), instead of failing on a phrase no group answers to
            w = [x for x in re.findall(r"[a-z0-9]+", t.lower()) if x not in ("the", "no", "a", "an", "any", "number", "of")]
            seen = [h for h in self.loc.find(page, t, max=5) if w and all(x in _words(h["doc"]).split() for x in w)]
            if seen:
                return False, f"expected none, but the page has {seen[0]['doc'][:100]!r}", "-"
            self.assumed.append(s.get("step"))
            lines.append(f"// nothing on the page matches {t!r}; expected none")
            return True, f"no element on the page matches {t!r}", "-"
        ok_of = {"=": lambda c: c == n, "at least": lambda c: c >= n, ">=": lambda c: c >= n,
                 "at most": lambda c: c <= n, "<=": lambda c: c <= n, ">": lambda c: c > n, "<": lambda c: c < n}[rel]
        got = [0]

        def check():
            got[0] = sel.filter(visible=True).count()
            return ok_of(got[0])
        ok = self._until(check)
        visible = f"{code}.filter({{ visible: true }})"
        if rel == "=":
            lines.append(f"await expect({visible}).toHaveCount({n});")
        else:
            matcher = {"at least": "toBeGreaterThanOrEqual", ">=": "toBeGreaterThanOrEqual",
                       "at most": "toBeLessThanOrEqual", "<=": "toBeLessThanOrEqual",
                       ">": "toBeGreaterThan", "<": "toBeLessThan"}[rel]
            lines.append(f"await expect.poll(async () => await {visible}.count()).{matcher}({n});")
        if ok:
            return True, f"{got[0]} found ({rel} {n})", "-"
        extra = ""
        if not by_state and rel in ("=", "at least", ">=") and not s.get("_asked_group") and not t.lower().startswith("css:"):
            s["_asked_group"] = True
            mark = len(lines)
            r = self._count_group(page, s, t, rel, n, ok_of, lines)
            if r is True:
                del lines[n0:mark]      # the words' own count was wrong and the group's replaces it: only that one holds
                return True, f"counted in the group the model chose for {t!r}", "llm"
            extra = r or ""
        return False, f"found {got[0]}, expected {rel} {n}. {self._census(page)}{extra}", "-"

    def _count_group(self, page, s, t, rel, n, ok_of, lines):
        """A count came out wrong: the words may have named the wrong group (page-wide list items for "rows", table
        headers for "products"). The page's repeated groups are numbered and the model picks the one the step counts, by what
        the step names, not by its size. True when that group has the number the case expects; else a note, or None."""
        groups = [g for g in self._groups(page) if g.get("visible")][:8]
        if len(groups) < 2:
            return None
        rows = "\n".join(f"{i}. css: {g['css']} ({g['visible']} visible, {g['where']}, e.g. {g['sample'][:50]!r})"
                         for i, g in enumerate(groups, 1))
        m = re.search(r"\d+", self.ask(
            f"Test step: {s.get('query') or s['step']}\nThe step counts {t!r}. Which repeated group on the page is that? "
            f"Choose by what the step names, never by how many it has.\n{rows}\n"
            "Reply with only the number of the group, or 0 if none of them is what the step counts.", "choose"))
        k = int(m[0]) if m else 0
        if not 0 < k <= len(groups):
            return None
        g = groups[k - 1]
        c = page.locator(g["css"]).filter(visible=True).count()
        if not ok_of(c):
            return f" (the group {g['css']} has {c})"
        visible = f"page.locator({_q(g['css'])}).filter({{ visible: true }})"
        lines.append(f"// group for {t!r}: {g['css']} ({g['where']}, e.g. {g['sample'][:30]!r})")
        lines.append(f"await expect({visible}).toHaveCount({n});" if rel == "=" else
                     f"await expect.poll(async () => await {visible}.count()).toBeGreaterThanOrEqual({n});")
        try:
            s["_group"] = dict(css=g["css"], doc=self._group_doc(g), phrase=t)
        except Exception:  # noqa: S110 - the group is still counted; it is only not remembered
            pass
        return True

    GROUPS_JS = """() => {
      const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const css = (e) => { if (e.id && /^[A-Za-z][\\w-]*$/.test(e.id)) return e.tagName.toLowerCase() + '#' + e.id;
        const c = [...e.classList].filter(x => /^[A-Za-z_][\\w-]*$/.test(x)).slice(0, 2).map(x => '.' + x).join('');
        return e.tagName.toLowerCase() + c; };
      const where = (e) => e.closest('nav,[role=navigation]') ? 'nav' : e.closest('header,[role=banner]') ? 'header'
        : e.closest('footer,[role=contentinfo]') ? 'footer' : e.closest('aside') ? 'sidebar' : 'main';
      const out = [], seenSel = new Set();
      for (const p of document.querySelectorAll('body *')) {
        const kids = [...p.children];
        if (kids.length < 1 || ['SCRIPT', 'STYLE', 'SELECT', 'OPTION', 'HEAD'].includes(p.tagName)) continue;
        const byTag = {};
        for (const k of kids) { const t = k.tagName.toLowerCase() + ([...k.classList][0] ? '.' + [...k.classList][0] : '');
          (byTag[t] = byTag[t] || []).push(k); }
        for (const [t, ks] of Object.entries(byTag)) {
          const vis = ks.filter(seen);
          if (ks.length < 2 && !['UL', 'OL', 'TBODY'].includes(p.tagName)) continue;
          if (!ks[0].textContent.trim() && !ks[0].querySelector('img,input')) continue;
          const sel = css(p) + ' > ' + t;
          if (seenSel.has(sel)) continue;
          seenSel.add(sel);
          out.push({ css: sel, visible: vis.length, total: ks.length, where: where(p),
                     sample: ((vis[0] || ks[0]).textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 40) });
        }
      }
      out.sort((a, b) => (a.where === 'main' ? 0 : 1) - (b.where === 'main' ? 0 : 1) || b.total - a.total);
      return out.slice(0, 8);
    }"""

    @classmethod
    def _groups(cls, page):
        """The page's repeated groups (a list's items, a table's rows, a grid's cards), each with a selector the page
        really has, how many are visible, where it sits and a sample of its text. A count whose words the runner does not
        know is answered by choosing from this, not by guessing the words."""
        try:
            return page.evaluate(cls.GROUPS_JS)
        except Exception:
            return []

    @staticmethod
    def _census(page):
        """What a count could be made of: how many visible elements of each kind the page has. A count that found nothing
        names a thing the page has no word for; this is what the repair has to choose from."""
        out = []
        for name, role in dict.fromkeys((k, v) for k, v in COUNT_ROLES.items() if " " not in k and k != "img"):
            try:
                c = page.get_by_role(role).filter(visible=True).count()
            except Exception:
                c = 0
            if c:
                out.append(f"{c} {name}")
        groups = TestRunner._groups(page)
        g = "; ".join(f"css: {x['css']} ({x['visible']} visible of {x['total']}, {x['where']}, e.g. {x['sample']!r})"
                      for x in groups[:6])
        return ("Visible on the page: " + (", ".join(out) or "nothing countable") + "."
                + (f" Repeated groups (to count one, give its selector as the target): {g}." if g else ""))

    # ---------- tabs ----------
    def _record_with_tab(self, page, tabs_before, line, lines):
        """Write an action's script line. When the action opened a new tab, the script waits for it, and from then on
        `page` is that tab (the same thing the run does). Returns True when a tab was opened."""
        new = [p for p in page.context.pages if p not in tabs_before and not p.is_closed()]
        if not new:
            lines.append(line)
            return False
        tab = new[-1]
        try:
            tab.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:  # noqa: S110 - still loading: the next step waits for what it needs
            pass
        self._settle(tab)
        lines += ["{ const popupPromise = page.waitForEvent('popup');", line,
                  "  page = await popupPromise; await page.waitForLoadState('domcontentloaded'); }"]
        title = tab.title()
        if title and not VOLATILE.search(title):
            lines.append(f"await expect(page).toHaveTitle({_q(title)});")
        self._switch = tab
        return True

    def _op_switch_tab(self, page, s, v, lines):
        """switch_tab(value=first | last | previous | text in the tab's title or URL)."""
        tabs = [p for p in page.context.pages if not p.is_closed()]
        way, k = str(v or "last").strip().lower(), None
        here = tabs.index(page) if page in tabs else len(tabs) - 1
        if way in ("first", "original", "main", "1"):
            k = 0
        elif way in ("last", "new", "newest", "latest"):
            k = len(tabs) - 1
        elif way in ("previous", "back", "other"):
            k = max(here - 1, 0)
        else:
            k = next((i for i, p in enumerate(tabs) if way in (p.title() or "").lower() or way in p.url.lower()), None)
        if k is None:
            return False, f"no open tab matches {v!r} (open: {[p.url for p in tabs]})", "-"
        tab = tabs[k]
        tab.bring_to_front()
        self._settle_short(tab)
        lines.append(f"page = page.context().pages()[{k}]; await page.bringToFront();")
        self._switch = tab
        return True, f"now on tab {k + 1} of {len(tabs)}: {tab.url}", "-"

    def _op_close_tab(self, page, s, v, lines):
        """close_tab: close the current tab and go back to the one before it."""
        tabs = [p for p in page.context.pages if not p.is_closed()]
        if len(tabs) < 2:
            return False, "this is the only tab; it is not closed", "-"
        k = tabs.index(page) if page in tabs else len(tabs) - 1
        back = tabs[k - 1] if k else tabs[1]
        lines.append("{ const tabs = page.context().pages(); const i = tabs.indexOf(page); await page.close(); "
                     "page = tabs[i ? i - 1 : 1]; await page.bringToFront(); }")
        page.close()
        back.bring_to_front()
        self._switch = back
        return True, f"tab closed; now on {back.url}", "-"

    # ---------- saved values ----------
    def _op_save(self, page, s, v, lines):
        """save(target, value=name): remember what an element shows (an order number); later steps write {name}."""
        name = str(v or "").strip()
        if not re.fullmatch(r"[A-Za-z_]\w*", name):
            return False, f"{name!r} is not a usable variable name", "-"
        hit, who = self.pick(page, s, "verify")
        if not hit:
            page.wait_for_timeout(1500)
            hit, who = self.pick(page, s, "verify")
        if not hit:
            return False, "element not found", who
        js, lv = self.code_loc(page, hit, s["step"])
        is_input = lv.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
        text = (lv.input_value() if is_input else lv.inner_text()).strip()
        if not text:
            return False, "the element shows nothing to save", who
        self.vars[name] = text
        kw = "" if name in self._declared else "let "
        self._declared.add(name)
        lines.append(f"{kw}{name} = (await {js}.{'inputValue' if is_input else 'innerText'}()).trim();")
        return True, f"saved {name} = {text[:80]!r}", who

    FIELDS_JS = """() => {
      const vis = e => { const r = e.getBoundingClientRect(), c = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && c.visibility !== 'hidden' && c.display !== 'none' };
      const out = [];
      for (const e of document.querySelectorAll('input, textarea, select')) {
        const ty = (e.type || '').toLowerCase();
        if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file', 'password', 'image', 'reset'].includes(ty)) continue;
        if (!vis(e) || e.disabled || e.readOnly || (e.value || '').trim() !== '' && e.tagName !== 'SELECT') continue;
        let own = '';      // the label's own words: not the options of a <select> it wraps
        if (e.labels && e.labels[0]) { const c = e.labels[0].cloneNode(true);
          c.querySelectorAll('select, option, input, textarea').forEach(x => x.remove()); own = c.textContent; }
        const lab = own || e.getAttribute('aria-label')
          || e.placeholder || e.name || e.id || '';
        const sel = e.tagName === 'SELECT';
        if (sel && e.selectedIndex > 0) continue;
        out.push({ label: lab.replace(/\\s+/g, ' ').replace(/\\*/g, '').trim(),
          type: sel ? 'select' : ty || e.tagName.toLowerCase(),
          required: e.required || e.getAttribute('aria-required') === 'true' || /\\*/.test(lab),
          options: sel ? [...e.options].slice(0, 40).map(o => o.text.trim()).filter(x => x) : [] });
      }
      return out }"""

    def _op_fill_form(self, page, s, v, lines):
        """fill_form: "fill in the address details" without a list of fields. Reads the empty fields on the page, asks the
        LLM once for realistic values (the test case's own where it gives them), then types / selects each one like any
        other step, so the script has a stable locator for each."""
        fields = [f for f in page.evaluate(self.FIELDS_JS) if f["label"]]
        need = [f for f in fields if f["required"]] or fields
        if not need:
            return True, "no empty fields to fill", "-"
        seen, lst = set(), []
        for f in need[:25]:
            if f["label"] not in seen:
                seen.add(f["label"])
                opts = ", ".join(f["options"][:12]) if f["options"] else ""
                lst.append(f"{f['label']} | {f['type']} | {opts}")
        txt = self.ask(FORM.replace("@CASE@", self._case[:1500]).replace("@STEP@", str(s.get("step")))
                       .replace("@GIVEN@", str(v or "none")).replace("@FIELDS@", "\n".join(lst)), "choose")
        try:
            vals = json.JSONDecoder().raw_decode(txt[txt.index("{"):])[0]
        except ValueError:
            return False, "the LLM gave no values for the form", "-"
        done = 0
        for f in need[:25]:
            val = vals.get(f["label"])
            if val in (None, ""):
                continue
            kind = "select" if f["type"] == "select" else "type"
            one = {"step": f"{'Select' if kind == 'select' else 'Type'} {val} in the {f['label']} field", "op": kind,
                   "target": f"{f['label']} field", "value": str(val), "query": f"{f['label']} field"}
            ok, info, who = self._step(page, one, lines)
            if not ok:
                return False, f"could not fill {f['label']!r}: {info}", who
            done += 1
        return True, f"filled {done} field(s)", "llm"

    # ---------- conditions, repeats, replanning ----------
    LATE_STEPS = 3      # how many later actions a skipped "only if X is shown" step keeps watching for X

    def _late_conditions(self, page, s, info, lines, log):
        """A step that runs only when a text is shown ("decline the offer if it appears") is checked once, when its turn
        comes; a popup that some later action brings up (the offer comes with the third item) was then never answered.
        A skipped one keeps watching through the next few actions, until the next check: when its text appears after
        an action, it runs right there (and the script gets it at that place, still under its if). No LLM call."""
        pend = self._late
        if s.get("if_text") and str(info).startswith("skipped:"):
            pend.append([s, self.LATE_STEPS])
            return
        if (s.get("op") or "").startswith("verify"):
            pend.clear()        # the case checked the page here: a popup still due would have come by now
            return
        if s.get("op") not in ACTION or not pend:
            return
        for item in list(pend):
            w = item[0]
            cond = str(w["if_text"])
            if self._until(lambda c=cond: self._where(page, c) is not None, limit=1.0):
                pend.remove(item)
                n0 = len(lines)
                try:
                    ok, got, who = self._exec(page, w, lines)
                except Exception as e:
                    ok, got, who = False, f"error: {str(e)[:300]}", "-"
                self._say(f"{cond!r} appeared after {s.get('step')!r}: ran {w.get('step')!r} there")
                log.append(dict(step=w.get("step"), op=w.get("op"), ok=ok, info=got, chosen_by=who, code=lines[n0:],
                                locator=self._last_hit, key=self._key(w), named=self._last_named))
            else:
                item[1] -= 1
                if item[1] <= 0:
                    pend.remove(item)

    def _exec(self, page, s, lines):
        """step() with the plan's extras: if_text (only when that text is shown) and optional (never fails the run)."""
        answered, self._dialog_seen = getattr(self, "_dialog_seen", False), False
        if s.get("_answers_dialog") and answered:
            # the click before opened a browser dialog and answered it as this step says: nothing left to do here
            self._dialog_seen = answered
            return True, "answered in the browser dialog the click before opened", "-"
        cond = s.get("if_text")
        where = None
        if cond:
            cond = str(cond)
            found = [None]

            def check():
                found[0] = self._where(page, cond)
                return found[0] is not None
            if not self._until(check, limit=1.0):
                return True, f"skipped: {cond!r} is not shown", "-"
            where = found[0]
        optional = bool(s.get("optional"))
        body = lines if not (where or optional) else []
        n = len(body)
        try:
            try:
                ok, info, who = self.step(page, s, body)
            except Exception as e:
                if "context was destroyed" not in str(e):
                    raise
                # the page navigated under the step (a search that reloads itself, a redirect): look again once settled
                self._settle(page)
                page.wait_for_timeout(800)
                del body[n:]
                ok, info, who = self.step(page, s, body)
        except Exception as e:
            if not optional:
                raise
            ok, info, who = False, f"error: {str(e)[:200]}", "-"
        if not ok and who == "memory":
            # a remembered element that fails here is wrong for this case: forget it now and do the step the normal way
            self._mem_forget(s)
            del body[n:]
            self._no_mem = True
            try:
                ok, info, who = self.step(page, s, body)
            finally:
                self._no_mem = False
        if body is lines:
            return ok, info, who
        if not ok:
            return (True, f"skipped (optional): {info}", who) if optional else (ok, info, who)
        if where:
            lines.append(f"if (await {where}.getByText({_q(cond)}).filter({{ visible: true }}).count() > 0) {{")
            lines += ["  " + x for x in body]
            lines.append("}")
        else:
            lines += ["try {"] + ["  " + x for x in body] + ["} catch (e) { /* optional step */ }"]
        return ok, info, who

    @staticmethod
    def _trace(steps, log):
        """The steps performed so far, one line each: outcome, sentence, recorded code, who chose, what the page did."""
        out = []
        old = log[:-4]
        if old:       # only the failure's neighbourhood is shown in full; the earlier steps are one short line
            out.append(f"1-{len(old)}. earlier steps, all done: " + "; ".join(str(x.get("step"))[:50] for x in old)[:500])
        for n, x in enumerate(log, 1):
            if n <= len(old):
                continue
            code = " ".join(x.get("code") or [])[:160]
            out.append(f"{n}. {'OK' if x['ok'] else 'FAILED'} {x.get('step')!r} [{x.get('op')}]"
                       + (f" -> {code}" if code else "")
                       + (" [its element's own text does not name the step]"
                          if x["ok"] and x.get("op") in ("click", "hover") and x.get("locator") and x.get("named") is False
                          else "")
                       + f" (chosen by {x.get('chosen_by')}) {str(x.get('info'))[:140]!r}")
        return "\n".join(out)[-3000:] or "nothing yet"

    FORM_NOW_JS = """() => [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]),textarea')]
      .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).slice(0, 8)
      .map(e => { const l = (e.labels && e.labels[0] && e.labels[0].textContent) || e.getAttribute('aria-label')
          || e.placeholder || e.name || e.id || e.type;
        const t = e.type;
        return [String(l).replace(/\\s+/g, ' ').trim().slice(0, 30), t === 'password' ? (e.value ? '(filled)' : '') :
          t === 'checkbox' || t === 'radio' ? (e.checked ? 'checked' : 'unchecked') : String(e.value).slice(0, 30)]; })"""

    def _fields_now(self, page):
        """What the form fields hold right now: a page that clears its fields after a failed submit leaves the repair
        needing to type them all again, and it can only know that from here."""
        try:
            f = page.evaluate(self.FORM_NOW_JS)
        except Exception:
            return ""
        if not f:
            return ""
        return ("Form fields now (a page may have cleared them after an earlier step; type again what the next step needs): "
                + "; ".join(f"{a} = {b!r}" for a, b in f) + "\n")

    def _try_check(self, page, s):
        """Run a check step again, without writing to the script: (ok, info)."""
        try:
            ok, info, _ = self._exec(page, s, [])
            return ok, info or ""
        except Exception as e:
            return False, f"error: {str(e)[:200]}"

    @staticmethod
    def _remaining(steps, k):
        """Only the failed step and the ones after it go to the planner, not the whole case."""
        out, size, rows = [], 0, [f"- {x.get('step')}" for x in steps[k:] if x.get("step")]
        for i, r in enumerate(rows):     # whole steps only: a step cut mid-sentence reads as a case that is cut off
            if size + len(r) > 4000:
                out.append(f"- ... and {len(rows) - i} more step(s) after these")
                break
            out.append(r)
            size += len(r) + 1
        return "\n".join(out)

    def _replan(self, page, case, steps, k, log, why, check=False):
        """Backup when a step fails: the planner is shown everything the runner knows (the steps performed with their
        recorded code and results, the error, what already failed, the elements that match, the page), reasons about the
        cause and either writes the steps still to run or says the page really does not do what the case says.
        check=True: a CHECK failed; only a repair that keeps the same expected value is accepted."""
        from .diff import summary
        from .locate import observe
        try:
            page_text = "\n".join(summary(observe(page)))[:2500]
        except Exception:
            page_text = f"{page.title()} {page.url}"
        s = steps[k]
        try:
            q = s.get("query") or s.get("step") or ""
            found = self.loc.find(page, q, max=8)
            cands = "\n".join(f"{i}. {h['doc'][:150]}" for i, h in enumerate(found, 1))
        except Exception:
            found, cands = [], ""
        extra = ""
        try:
            from .frames import frame_list_sync
            fr = [c for _, c in frame_list_sync(page)]
            if fr:
                extra += "Frames on the page (text and fields inside them are reached through the frame): " + \
                    "; ".join(" > ".join(c) for c in fr[:5]) + "\n"
        except Exception:  # noqa: S110 - no frame information: the rest still helps
            pass
        extra += self._fields_now(page)
        extra += _pattern_hints(f"{s.get('step')} {why}", ("plan", "repair"), k=3)
        extra += self._mem_lessons()
        extra += getattr(self, "_segment_note", "") if self.segment_heal else ""
        if s.get("_wrote"):
            extra += (f"The runner changed what the planner wrote for the failed step: {s['_wrote']}. Write the step so "
                      "that it is not changed (a state or value the runner rules would rewrite needs the words it expects).\n")
        if self.last_change:
            extra += "What the last action changed on the page:\n" + self.last_change[:600] + "\n"
        if self.dialogs:
            extra += "Browser popups seen: " + " | ".join(self.dialogs[-3:])[:300] + "\n"
        if _squash(str(s.get("step"))) in self._last_fix or \
                any(x.startswith(f"{s.get('step')!r} failed") for x in self._attempts):
            # the step a repair started with failed, or this step fails again after a repair: the repair did not work
            # repairs keep failing: the page summary above lists elements, not plain text (a breadcrumb, a status line),
            # which is where a wrong starting point shows; so give the page's own text, and a look at it when possible
            extra += self._look(page, s, why)
        tried ="\n".join(f"- {a}" for a in self._attempts[-5:]) or "none"
        kind = ("This was a CHECK. The application may really be wrong, so repair it only if the runner clearly looked at "
                "the wrong element or too early, and keep the expected value the case states (a value the case does not "
                "state, copied wrongly into the plan, may be corrected from the case).\n" if check else "")
        prompt = (REPLAN.replace("@CASE@", self._remaining(steps, k)).replace("@TRACE@", self._trace(steps, log))
                  .replace("@STEP@", str(s.get("step"))).replace("@WHY@", why[:600])
                  .replace("@KIND@", kind).replace("@TRIED@", tried)
                  .replace("@CANDS@", cands or "none").replace("@EXTRA@", extra).replace("@PAGE@", page_text)
                  .replace("@MAX@", str(max(1, len(steps) - k) + 3)))
        self._tried.append(f"{s.get('step')!r} failed with {why[:70]!r}")
        text = self.ask(prompt, "replan")
        attempt = f"{s.get('step')!r} failed with {why[:120]!r}"
        self._attempts.append(attempt)
        try:
            got = json.JSONDecoder().raw_decode(text.lstrip())[0]
        except Exception:
            got = {}
        if isinstance(got, dict) and got.get("diagnosis"):
            self.events.append(f"diagnosis: {str(got['diagnosis'])[:200]}")
            self._attempts[-1] += f"; concluded: {str(got['diagnosis'])[:160]}"
        if isinstance(got, dict) and got.get("action"):
            self.events.append(f"doing: {str(got['action'])[:200]}")
        if isinstance(got, dict) and got.get("case_issue"):
            self._case_issue(page, str(got["case_issue"]))
        if isinstance(got, dict) and str(got.get("decision", "")).lower() == "fail":
            self.events.append("decided: the page does not do what the case says")
            return []
        if isinstance(got, dict) and str(got.get("decision", "")).lower() == "skip" and not check \
                and s.get("op") in ACTION:
            self._attempts[-1] += "; wrote: skip, the page already shows the result"
            self.events.append(f"skipped {s.get('step')!r}: the page already shows its result")
            self.assumed.append(s.get("step"))
            return [dict(x) for x in steps[k + 1:]] or [dict(op="wait", value="1", step="Pause (nothing left to do)")]
        if isinstance(got, dict) and str(got.get("decision", "")).lower() == "retarget":
            try:
                c = int(got.get("candidate"))
            except (TypeError, ValueError):
                c = 0
            if 0 < c <= len(found) and (s.get("op") in ACTION or s.get("op") in ("verify_value", "verify_count", "verify_text")):
                self._attempts[-1] += f"; wrote: the same step on element {c}"
                again = dict(s, _pin=found[c - 1]["locator"], _pin_hit=found[c - 1], _repair=True, _model=True)
                again.pop("_healed", None)
                self._last_fix = {_squash(str(s.get("step")))}
                return [again] + [dict(x) for x in steps[k + 1:]]
            return []
        culprit = None
        try:
            w = int(got.get("wrong_step")) if isinstance(got, dict) else 0
            if 0 < w <= len(log) and log[w - 1].get("locator") and log[w - 1].get("ok") \
                    and not log[w - 1].get("named"):
                # only an element whose own text does not name the step can be the wrong one: a repair that blames the
                # "Cart" link for "Open the cart" has misread the failure, and banning it would lose the right element
                culprit = log[w - 1]
                cs = next((x for x in steps if x.get("step") == culprit.get("step")), {})
                words = {x.rstrip("s") for x in _words(cs.get("target") or cs.get("query") or culprit.get("step") or "").split()
                         if x not in self._SKIP_WORDS and len(x) > 1}
                self._banned.append((culprit.get("op"), words, culprit["locator"]))
                self.events.append(f"wrong element: step {culprit.get('step')!r} acted on {culprit['locator']!r}; "
                                   "it will not be chosen again for that step")
        except (TypeError, ValueError):
            pass
        new = _fold_dialog_steps(self._steps_from(text, case, numbered=False))
        new = new[: (len(steps) if new and new[0].get("op") == "open" else max(1, len(steps) - k)) + 3]
        self._attempts[-1] += "; wrote: " + (" | ".join(str(x.get("step") or x.get("op"))[:50] for x in new[:3]) or "nothing")
        for x in new:
            if x.get("_wrote"):     # the repair was changed on the way in: say so, in this attempt's record
                self._attempts[-1] += f"; the runner changed a step ({x['_wrote'][:200]}): write it so that it stays as meant"
                self.events.append(f"runner changed a repair step: {x['_wrote'][:260]}")
        keep = []
        for x in new:       # "the same optional click, again and again" is padding, not a repair
            if keep and x.get("optional") and (x.get("op"), x.get("target"), x.get("value")) == \
                    (keep[-1].get("op"), keep[-1].get("target"), keep[-1].get("value")):
                continue
            keep.append(x)
        new = keep
        again = self._redoes(new, log)
        if again:
            # only the same steps redone a second time are a loop: going back over other steps is a new repair
            self._redos = (self._redos + 1) if again & self._redone else 1
            self._redone |= again
            if self._redos >= 2:
                # the second repair that goes back over steps which passed with a visible effect: the page contradicts
                # what was done, and doing it a third time is a loop, not a repair
                self._attempts[-1] += "; the runner stopped it: a second repair that redoes steps which already passed"
                self.events.append("stopped: a second repair redoes steps that already passed; the case or its setup "
                                   "is likely wrong for this site")
                return []
        for x in new:       # steps the case's numbering can not map: keep their own wording
            x.setdefault("step", " ".join(str(y) for y in (x.get("op"), x.get("target"), x.get("value")) if y))
        for x in new:       # the model's steps: run as written, never reworded or dropped by a runner rule
            x["_model"] = True
            try:
                c = int(x.pop("element", 0) or 0)
            except (TypeError, ValueError):
                c = 0
            if 0 < c <= len(found):     # the model named the element itself: that one, not a search by the step's words
                x["_pin"], x["_pin_hit"] = found[c - 1]["locator"], found[c - 1]
        self._last_fix = {_squash(str(x.get("step"))) for x in new[:2]}
        old = str(s.get("value"))
        # an expected value the case states is locked; a descriptive phrase ("a price and") is a fragment of the sentence
        # the planner mistook for a value, and may be corrected
        stated = _words(old) in _words(case) and not re.match(r"\s*(?:a|an|the|some|any)\b", old, re.I)
        if s.get("op") == "verify_url" and not any(_squash(old) in _squash(u) for u in re.findall(r"(?:https?://|/)[^\s\"'|()<>]+", case)):
            stated = False      # "the sign-in page is shown" claims a page, not an address: only a URL the case writes is stated
        if re.search(rf"\b(?:a|an|any|some|the)\s+{re.escape(old.strip())}\s+(?:message|text|notice|warning|alert|banner|label|"
                     r"note|popup|dialog)s?\b", s.get("step") or "", re.I):
            stated = False      # "an error message is shown": "error" describes the thing, it is not the text to find
        if re.fullmatch(r"\s*\d+\s*", old):
            # a number is the case's own only when the step's sentence says it ("3 Delete buttons"); the "1" of "1. Open ..."
            # (the case's numbering) or a count the planner made up for "check it has a title" is not a claim
            n = old.strip()
            words = "zero one two three four five six seven eight nine ten".split()
            word = words[int(n)] if int(n) < len(words) else "\0"
            stated = bool(re.search(rf"(?<!\d){re.escape(n)}(?!\d)|\b{word}\b", str(s.get("step") or ""), re.I))
        if why.startswith(("cannot count", "found 0")):
            stated = False      # the phrase named nothing countable: the number was the planner's own, not the case's claim
        if check:
            # a repaired check may start with the steps that make it possible (type into the right field, open the
            # panel), but the checks in it must expect what the case states: the same value, or a value the case itself
            # contains. A check that expects something else than the case states is not a repair.
            checks = [x for x in new if (x.get("op") or "").startswith("verify")]
            own = [x for x in checks if _words(str(x.get("step"))) == _words(str(s.get("step")))]
            checks = own or checks      # only the repair of this check is held to its value; later steps are the plan's own
            if not checks and new:
                # the repair is the steps that make the check possible (open the panel, go to the page): they run as the
                # model wrote them, and the case's check runs after them, unchanged, so it is never skipped
                again = {k2: v2 for k2, v2 in s.items() if not k2.startswith("_")}
                at = max(1, len(new) - len(steps[k + 1:]))     # after the repair's own steps, before the plan's remaining ones
                new = new[:at] + [dict(again, _model=True)] + new[at:]
                self._attempts[-1] += "; the case's check runs again after these steps"
                self.events.append(f"the repair has no check: {s.get('step')!r} runs again after its steps")
                return new
            sq = _squash(old)

            def same(x):        # the same claim: "signin" = "sign-in"; or the case's value checked in a narrower place
                none = x.get("op") == "verify_absent" or bool(x.get("op") == "verify_count" and re.fullmatch(
                    r"\s*(?:0|none|zero)\s*", str(x.get("value")), re.I))
                if none != (s.get("op") == "verify_absent"):
                    return False        # "not there" stays "not there", and "there" stays "there"
                if _squash(str(x.get("value"))) == sq:
                    return True
                return len(sq) >= 3 and any(sq in _squash(str(x.get(f) or "")) for f in ("value", "target"))
            grounded = lambda x: _words(str(x.get("value"))) in _words(case)     # noqa: E731
            if not checks or (stated and not any(same(x) for x in checks)) or \
                    (any(x.get("value") not in (None, "") and not (same(x) or grounded(x)) for x in checks) and stated):
                # the one thing a repair may not do: the next attempt is told why, not left to guess
                reason = ("it has no check, so the case's check would be skipped" if not checks else
                          f"its check expects something other than the case states ({old!r})")
                self._attempts[-1] += f"; the runner refused this repair: {reason}"
                self.events.append(f"runner refused a repair of a check: {reason}")
                return []
        return new

    @staticmethod
    def _page_text(page, n=1500):
        try:
            return re.sub(r"\s+", " ", page.inner_text("body", timeout=3000)).strip()[:n]
        except Exception:
            return ""

    LOOK_Q = ('A browser test step keeps failing on this page: "@STEP@" ({WHY}). Quoting the exact words shown, say what '
              'on the page explains it: an error or a message that blocks progress, an empty or odd value such as '
              '"undefined", which page or state this is. At most 4 sentences; say "nothing" if nothing explains it.')

    def _look(self, page, s, why):
        """Evidence for a repair after earlier ones failed: the page's plain text, and (at most twice a run, only with
        vision=) what a screenshot shows."""
        out = ""
        text = self._page_text(page)
        if text:
            out += "All visible text on the page (a message or a blank or odd value here may contradict the steps that passed):\n" \
                + text + "\n"
        if self.vision and self._looks < 2:
            self._looks += 1
            try:
                seen = self.vision(page.screenshot(full_page=False),
                                   self.LOOK_Q.replace("@STEP@", str(s.get("step"))[:150]).replace("{WHY}", why[:150]))
                seen = re.sub(r"\s+", " ", str(seen)).strip()[:600]
                if seen:
                    out += "A look at a screenshot of the page: " + seen + "\n"
                    self.events.append(f"looked at the page: {seen[:200]}")
            except Exception as e:
                self.events.append(f"could not look at the page: {str(e)[:100]}")
        return out

    def _case_issue(self, page, text):
        """Keep a 'the case may be wrong' finding only when a phrase it quotes is really on the page."""
        quotes = [q.strip() for q in re.findall(r"[\"“]([^\"”]{3,100})[\"”]", text)
                  + re.findall(r"(?<![A-Za-z])['‘]([^'’]{3,100})['’](?![A-Za-z])", text)]
        body = _squash(self._page_text(page, 20000))
        if quotes and any(_squash(q) and _squash(q) in body for q in quotes):
            text = text.strip()[:300]
            if text not in self.case_issues:
                self.case_issues.append(text)
                self.events.append(f"case issue: {text}")
        else:
            self.events.append(f"case issue not kept (its quote is not on the page): {text[:160]}")

    @staticmethod
    def _redoes(new, log):
        """The steps of a repair (not a restart) that act again on a step which passed with a visible effect."""
        if not new or new[0].get("op") == "open":
            return set()
        done = {_squash(str(x.get("step"))) for x in log
                if x.get("ok") and x.get("op") in ACTION
                and not re.match(r"\s*(?:No change|No visible effect|skipped)", str(x.get("info") or ""))}
        return {_squash(str(x.get("step"))) for x in new if x.get("op") in ACTION} & done

    def _custom_select(self, page, lv, js, v, lines):
        """A dropdown that is not a <select> (a button or div that opens a list): open it, click the option by name."""
        if not v:
            return False, "the plan has no option to select"
        lv.click()
        page.wait_for_timeout(300)
        for opt, code in ((page.get_by_role("option", name=v, exact=True),
                           f"page.getByRole('option', {{ name: {_q(v)}, exact: true }})"),
                          (page.get_by_role("option", name=v), f"page.getByRole('option', {{ name: {_q(v)} }})"),
                          (page.get_by_text(v, exact=True).filter(visible=True),
                           f"page.getByText({_q(v)}, {{ exact: true }}).filter({{ visible: true }})")):
            if opt.count() >= 1:
                opt.first.click()
                self._settle_short(page)
                lines.append(f"await {js}.click();")
                lines.append(f"await {code}.first().click();")
                return True, f"opened the dropdown and chose {v}"
        return False, f"the dropdown has no option {v!r}"

    def _radio_for(self, page, s):
        """True when a select step's value is the caption of a radio button and no dropdown on the page offers it."""
        v = str(s.get("value") or "").strip()
        if not v:
            return False
        try:
            if page.evaluate("v => [...document.querySelectorAll('select option, [role=option]')]"
                             ".some(o => o.textContent.trim().toLowerCase() === v.toLowerCase())", v):
                return False
            return any(h["role"] == "radio" and v.lower() in (h.get("doc") or "").lower()
                       for h in self.loc.find(page, f"{v} radio button", max=12))     # its caption is in the doc ("near: ...")
        except Exception:
            return False

    def _has_fit(self, page, s, op):
        return any(h["role"] in FIT[op] for h in self.loc.find(page, s.get("query") or s["step"], max=8))

    OPENERS_JS = """() => {
      const vis = e => { const r = e.getBoundingClientRect(), c = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && c.visibility !== 'hidden' };
      const out = [];
      const sel = '[aria-haspopup]:not([aria-haspopup=false]), [aria-expanded=false], summary, [aria-controls]';
      for (const e of document.querySelectorAll(sel)) {
        if (!vis(e) || e.disabled) continue;
        const own = (e.innerText || e.getAttribute('aria-label') || e.getAttribute('title') || '')
          .replace(/\\s+/g, ' ').trim();
        let box = e.getAttribute('aria-controls') && document.getElementById(e.getAttribute('aria-controls'));
        if (!box || vis(box)) box = e.nextElementSibling && !vis(e.nextElementSibling)
          ? e.nextElementSibling : e.parentElement;
        const inner = (box ? box.textContent : '').replace(/\\s+/g, ' ').trim();
        if (!own || inner.length < 4 || inner === own) continue;
        out.push({ text: own.slice(0, 60), opens: inner.replace(own, '').trim().slice(0, 260),
          role: e.getAttribute('role') || (e.tagName === 'BUTTON' || e.tagName === 'SUMMARY' ? 'button' : '') });
        if (out.length >= 14) break; }
      return out }"""

    def _openers(self, page):
        """Buttons and summaries that open a menu or panel: [(text, sample of what is inside, JS locator, live Locator)].
        Found in the page directly (the find() index does not hold every hidden-looking toggle), by role and name."""
        try:
            found = page.evaluate(self.OPENERS_JS)
        except Exception:
            return []
        out = []
        for o in found:
            name = o["text"]
            for role in ([o["role"]] if o.get("role") else []) + ["button", "link"]:
                if re.search(r"\d", name):      # "73 languages": the number changes, the words do not
                    pat = re.sub(r"\\\d+|\d+", r"\\d+", re.escape(name)).replace("\\ ", " ")
                    lv = page.get_by_role(role, name=re.compile("^" + pat + "$"))
                    code = f"page.getByRole({_q(role)}, {{ name: /^{pat}$/ }})"
                else:
                    lv = page.get_by_role(role, name=name, exact=True)
                    code = f"page.getByRole({_q(role)}, {{ name: {_q(name)}, exact: true }})"
                try:
                    if lv.count() == 1:
                        out.append((name, o["opens"], code, lv))
                        break
                except Exception:  # noqa: S112 - page changing
                    continue
            else:
                lv, code = page.get_by_text(name, exact=True).filter(visible=True), \
                    f"page.getByText({_q(name)}, {{ exact: true }}).filter({{ visible: true }})"
                try:
                    if lv.count() == 1:
                        out.append((name, o["opens"], code, lv))
                except Exception:  # noqa: S110 - page changing
                    pass
        return out

    def _reach(self, page, s, lines):
        """Written test cases skip obvious steps ("Login with user X" never says "open the login dialog"). Ask the LLM
        which one element to click to get to the step's element, click it and record it. True if something opened."""
        hits = self.loc.find(page, s.get("query") or s["step"], max=10)
        # what the step needs may sit behind a collapsed menu whose button shares no word with the step
        # ("German language link" -> the "12 languages" button): offer the page's openers as well
        items = [(h["doc"][:140], "", None) for h in hits]
        done = s.setdefault("_reached", [])         # an opener already clicked for this step would only close again
        for name, opens, code, lv in self._openers(page):
            if code not in done:
                items.append((f"[opener] {name} [opens: {opens}]", "", (code, lv)))
        if not items:
            return False
        cands = "\n".join(f"{i}. {d}" for i, (d, _, _) in enumerate(items, 1))
        txt = self.ask(REACH.format(step=s["step"], cands=cands), "reach")
        rows = [x.strip() for x in txt.strip().splitlines() if x.strip()]
        if txt.lstrip()[:1] in "[{":      # the planner model answers in JSON mode: [15, "Deutsch"] or {"number": 15, ...}
            try:
                got = json.JSONDecoder().raw_decode(txt.lstrip())[0]
                rows = [str(x) for x in (got.values() if isinstance(got, dict) else got)]
            except ValueError:
                pass
        alias = re.sub(r"^(?:name|alias)\s*[:=-]\s*", "", rows[1], flags=re.I).strip("\"'` .*") if len(rows) > 1 else ""
        if not re.fullmatch(r"[^\W\d_][\w .'’-]{0,39}", alias):      # a name, not a number or a stray list
            alias = ""
        m = re.search(r"\d+", rows[0] if rows else "")
        k = int(m[0]) if m else 0
        if not 0 < k <= len(items):
            return False
        pre = items[k - 1][2]
        js, lv = pre if pre else self.code_loc(page, hits[k - 1], s["step"])
        done.append(js)
        m0 = self._marks(page)
        tabs = list(page.context.pages)
        res = act(page, lv, "click", wait_max=self.settle, dialog="accept")
        if "No change detected" in res and "dialog appeared" not in res:
            return False
        if alias and alias != "-" and len(alias) <= 40 and alias.lower() not in s["step"].lower():
            # the element is named differently from the step (German -> Deutsch): look for that name from now on
            s["target"] = s["query"] = alias
            self.events.append(f"reach: {s['step']!r} is probably listed as {alias!r}")
        self.last_change = res
        self.dialogs += [m[2] for m in re.finditer(r"A browser dialog appeared: (['\"])(.*?)\1 \(it was", res)]
        if not self._record_with_tab(page, tabs, f"await {js}.click();", lines):
            self._sync(page, res, m0, lines)
        if pre is None and s.get("op") in ("click", "check", "uncheck") and self._solid(hits[k - 1], "reach", s):
            # the element the model chose IS what the step names: that click was the step's action, not a way to it.
            # Looking for the target again would act twice (a second add-to-cart, a second toggle).
            self.events.append(f"reach: {s.get('step')!r} was done by its own element, not an opener")
            return "acted"
        return True

    def _sync(self, page, res, m0, lines, typing=False):
        """Make the script wait for what the action changed, so it never races ahead of the app. The wait is, in order
        of preference: the new page (title, else URL), an element with a test id or a stable id whose text changed
        (a badge 1 -> 2), or a message the page showed (alert, status) that is still on the page."""
        if "dialog appeared" in res:    # e.g. "Product added" after the server answered: wait for that popup
            lines.append(f"await expect.poll(() => dialogs.length).toBeGreaterThanOrEqual({len(self.dialogs)});")
        if res.startswith("Navigated") or "\nNavigated to a new page" in res:
            t = page.title()
            if t and not VOLATILE.search(t):
                lines.append(f"await expect(page).toHaveTitle({_q(t)});")
            else:       # no usable title: the address (without query or fragment)
                path = re.sub(r"[?#].*$", "", page.url)
                if path and not VOLATILE.search(path):
                    lines.append(f"await expect(page).toHaveURL(new RegExp({_q(re.escape(path))}));")
        elif typing:        # typing shows suggestions and counters that change by themselves: nothing stable to wait on
            return
        elif "No change detected" not in res:
            m1 = self._marks(page)
            clock = re.compile(r"\d{1,2}:\d{2}|\b(?:ago|seconds?|minutes?)\b", re.I)    # ids of timers change by themselves
            changed = sorted(((k, t) for k, t in m1.items() if m0.get(k) != t and not VOLATILE.search(k) and "\n" not in t
                              and not (k.startswith("id=") and (clock.search(t) or len(t) > 25))),
                             key=lambda x: len(x[1]))     # the innermost / shortest: the badge, not the whole link
            def _unique(k):     # a test id shared by every list row would break the wait (strict mode) in the script
                try:
                    a, v = k.split("=", 1)
                    loc = page.locator(f"[{a}={_q(v)}]")
                    # one now, but a row of a list or table is one of several other times (a filter hid its siblings)
                    return loc.count() == 1 and not loc.evaluate(
                        "e => !!e.closest('li, tr, [role=listitem], [role=row], [role=option], article')")
                except Exception:  # noqa: BLE001 - page changing: do not trust it
                    return False
            changed = [c for c in changed if _unique(c[0])]
            for k, t in changed[:1]:
                attr, val = k.split("=", 1)
                lines.append(f"await expect(page.locator({_q(f'[{attr}={_q(val)}]')})).toHaveText({_q(t)});")
            if not changed:     # no test id or id to wait on: wait for the message the action showed
                for m in re.finditer(r'^\+ (?:alert|status|alertdialog|dialog)\b[^"\n]*"([^"\n]{3,80})"', res, re.M):
                    try:
                        if page.get_by_text(m[1], exact=True).filter(visible=True).count() == 1:
                            lines.append(f"await expect(page.getByText({_q(m[1])}, {{ exact: true }})"
                                         ".filter({ visible: true })).toBeVisible();")
                            break
                    except Exception:  # noqa: S112 - page changing: no wait recorded
                        continue

    ON = {"checked", "ticked", "on", "true", "selected", "yes"}
    OFF = {"unchecked", "unticked", "not checked", "not ticked", "off", "false", "not selected", "no"}

    WEAK = {"yes", "no", "on", "off", "true", "false", "selected", "not selected"}

    @staticmethod
    def _an_option(page, v):
        """True when some dropdown on the page offers v as an option (a native select or an ARIA option)."""
        try:
            return page.evaluate("""v => [...document.querySelectorAll('select option, [role=option]')]
                .some(o => (o.textContent || '').trim().toLowerCase() === v)""", v.strip().lower())
        except Exception:
            return False

    def _verify_state(self, page, s, v, lines):
        """A checkbox / radio / switch that is checked or not ("the first checkbox is checked") or the option a dropdown
        shows ("Option 2 is selected"): read from the control's state, not its text. None when the step is neither."""
        st, text = v.strip().lower(), (s.get("step") or "") + " " + (s.get("target") or "")
        if st in self.ON | self.OFF and st in self.WEAK and not re.search(r"checkbox|radio|switch|toggle|\btick|\bcheck", text, re.I) \
                and (re.search(r"drop-?down|select|combo|list|menu|field|option|answer|value|shows?", text, re.I)
                     or self._an_option(page, v)):
            # "Yes" / "On" / "Selected" is a checked state only of a checkbox, radio or switch; for a dropdown ("Sports
            # dropdown shows Yes") or a field it is the value it shows
            pass
        elif st in self.ON | self.OFF:
            roles = [r for r in ("checkbox", "radio", "switch") if re.search(r + r"|\btick|\bcheck", text, re.I)] or \
                ["checkbox", "radio", "switch"]
            from .steps import ordinal_of
            pos = ordinal_of(text)
            lv = js = None
            if pos is not None:     # "the second checkbox": the nth of its kind on the page, in page order
                loc = page.get_by_role(roles[0])
                if loc.count() and -loc.count() <= pos < loc.count():
                    lv, js = loc.nth(pos), f"page.getByRole({_q(roles[0])}).nth({pos})"
            if lv is None:
                hit, who = self.pick(page, s, "check")
                if not hit:
                    return False, "no checkbox found", who
                js, lv = self.code_loc(page, hit, s["step"])
            want = st in self.ON
            got = self._until(lambda: lv.is_checked() == want)
            lines.append(f"await expect({js}){'' if want else '.not'}.toBeChecked();")
            return got, ("is checked" if want else "is not checked") if got else \
                f"expected {'checked' if want else 'unchecked'}", "-"
        if st == "not empty":      # the field holds some value, whichever
            hit, who = self.pick(page, s, "verify")
            if not hit:
                return False, "element not found", who
            js, lv = self.code_loc(page, hit, s["step"])
            is_input = lv.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
            read = (lambda: lv.input_value()) if is_input else (lambda: lv.inner_text())
            ok = self._until(lambda: bool(read().strip()))
            lines.append(f"await expect({js}).not.toHaveValue('');" if is_input else f"await expect({js}).not.toBeEmpty();")
            return ok, "holds a value" if ok else "is empty", who
        w = re.sub(r"[\s_-]+", "", st)
        if w in ("disabled", "enabled", "readonly", "editable") and re.search(w[:4] + r"\w*", re.sub(r"[-_]", "", text), re.I):
            # a control's state ("the Disabled input is disabled"), not text it shows
            hit, who = self.pick(page, s, "verify")
            if not hit:
                return False, "element not found", who
            js, lv = self.code_loc(page, hit, s["step"])
            neg = bool(re.search(r"\b(?:not|isn't|is no longer|never)\b", text, re.I))
            check = {"disabled": ("toBeDisabled", lambda: lv.is_disabled()),
                     "enabled": ("toBeEnabled", lambda: lv.is_enabled()),
                     "editable": ("toBeEditable", lambda: lv.is_editable()),
                     "readonly": ("toHaveJSProperty('readOnly', true)", lambda: bool(lv.evaluate("e => e.readOnly")))}[w]
            ok = self._until(lambda: check[1]() != neg)
            lines.append(f"await expect({js}){'.not' if neg else ''}.{check[0] if '(' in check[0] else check[0] + '()'};")
            return ok, f"is {'not ' if neg else ''}{w}" if ok else f"expected {'not ' if neg else ''}{w}", who
        if re.search(r"\bselected\b|\bchosen\b|\bshows?\b", text, re.I):
            sels = page.locator("select")
            try:
                n = sels.count()
            except Exception:
                n = 0
            for k in range(n):
                labels = sels.nth(k).evaluate("e => [...e.options].map(o => o.textContent.trim())")
                if v.strip() in labels:
                    now = sels.nth(k).evaluate("e => e.selectedOptions[0] ? e.selectedOptions[0].textContent.trim() : ''")
                    pick = "page.locator('select')" + (f".nth({k})" if n > 1 else "")
                    lines.append(f"await expect({pick}.locator('option:checked')).toHaveText({_q(v.strip())});")
                    return now == v.strip(), f"shows {now!r}", "-"
        return None

    ORD_WORDS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4,
                 "5th": 4, "last": -1, "final": -1}

    def _ordinal_check(self, page, query, v, lines):
        """"the first product is X": the n-th item of the list that holds X. The element the step named had no text of its
        own (a card, an image), so look at the page's repeated groups: the group where some item shows X, and whether its
        n-th item is that one. (True, info) when it is; (False, info) when X is in the list at another place; None when the step names no position or no group shows X."""
        m = re.search(r"\b(first|second|third|fourth|fifth|last|final|1st|2nd|3rd|4th|5th)\b(?!\s+(?:page|tab|step|window|time|attempt|try|level|line|paragraph|column|section|chapter)\b)", query, re.I)
        if not m or not v.strip() or len(v) > 80:
            return None
        k = self.ORD_WORDS[m[1].lower()]
        for g in self._groups(page):
            loc = page.locator(g["css"]).filter(visible=True)
            try:
                n = loc.count()
                if n < 2:
                    continue
                texts = [loc.nth(i).inner_text() for i in range(min(n, 60))]
            except Exception:  # noqa: S112 - the group changed while reading
                continue
            if not any(v.lower() in t.lower() for t in texts):
                continue
            idx = k if k >= 0 else n - 1
            if idx < len(texts) and v.lower() in texts[idx].lower():
                nth = f".nth({idx})" if k >= 0 else ".last()"
                lines.append(f"await expect(page.locator({_q(g['css'])}).filter({{ visible: true }}){nth}).toContainText({_q(v)});")
                return True, f"{v!r} is the {m[1].lower()} item of its list"
            at = next(i + 1 for i, t in enumerate(texts) if v.lower() in t.lower())
            return False, f"{v!r} is item {at} of its list, not the {m[1].lower()}: that one shows {texts[idx][:60]!r}"
        return None

    def _choice_check(self, page, v, lines):
        """The value of a choice (a radio button, a checkbox) is its label ("the Large size"), not the attribute behind
        it: when exactly one such control is named so, it must be the chosen one. None when no control is named so."""
        name = (v or "").strip()
        if not name:
            return None
        for kind in ("radio", "checkbox"):
            one = page.get_by_role(kind, name=name)
            if one.count() == 1:
                got = self._until(lambda one=one: one.is_checked())
                lines.append(f"await expect(page.getByRole({_q(kind)}, {{ name: {_q(name)} }})).toBeChecked();")
                return got, f"{name!r} is chosen" if got else f"{name!r} is not chosen"
        return None

    def _verify_value(self, page, s, v, lines):
        r = self._verify_state(page, s, v, lines)
        if r is not None:
            return r
        hit, who = self.pick(page, s, "verify")
        if not hit:     # values that load late (a cart total filled in by a request): look once more
            page.wait_for_timeout(2000)
            hit, who = self.pick(page, s, "verify")
        for attempt in range(2):
            if not hit:
                r = self._choice_check(page, v, lines)       # "the Large size is chosen": no element of its own to point at
                return (r[0], r[1], who) if r else (False, "element not found", who)
            js, lv = self.code_loc(page, hit, s["step"])
            is_input = lv.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
            if not is_input and attempt == 0 and re.search(r"field|filter|input|textbox|text box|box\b",
                                                           f"{s.get('target')} {s['step']}", re.I):
                near = self._near_field(page, s, [])      # "the Employee Name filter is empty": the input, not its label
                if near:
                    hit = near[0]
                    js, lv = self.code_loc(page, hit, s["step"])
                    is_input = lv.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
            kind = lv.evaluate("e => e.type") if is_input else ""
            if kind in ("radio", "checkbox"):
                r = self._choice_check(page, v, lines)
                if r:
                    return r[0], r[1], who
            got = lv.input_value() if is_input else lv.inner_text()
            by_position = None if is_input else self._ordinal_check(page, s.get("query") or s["step"], v, lines)
            if by_position:      # "the first product is X": its place in the list decides, not that X exists somewhere
                return by_position[0], by_position[1], who
            ok = got.strip() == v.strip() if (is_input or not v.strip()) else v.lower() in got.lower()
            label_only = not re.search(r"\d", got) and re.search(r"\d", v)
            if not ok and not is_input and label_only:     # a label ("Total") whose value sits next to it
                for depth in (1, 2):
                    up = "/".join([".."] * depth)
                    anc = lv.locator(f"xpath={up}")
                    try:
                        text = anc.inner_text()
                        if len(text) <= 200 and v.lower() in text.lower():
                            lines.append(f"await expect({js}.locator('xpath={up}')).toContainText({_q(v)});")
                            return True, f"shows {v!r} next to {got.strip()!r}", who
                    except Exception:  # noqa: S112 - no such ancestor
                        continue
            if ok or attempt or not v.strip():     # an empty expectation that fails is a failure: no other field to try
                lines.append(f"await expect({js}).{'toHaveValue' if is_input else 'toContainText'}({_q(v)});")
                return ok, f"shows {got!r}", who
            # mismatch: let the LLM check it read the right element before the step fails
            hit, who = self.pick(page, s, "verify", exclude=[hit["locator"]],
                                 note=f"The element {hit['doc']} shows {got!r}, not {v!r}; pick the element the step "
                                      "means.\n")
            words = [w for w in re.findall(r"\w+", (s.get("target") or "").lower()) if w not in KIND_WORDS]
            if hit and words and not all(_has_name(hit["doc"], w) for w in words):
                return False, f"{got!r} is shown, not {v!r}; the other candidates are not the named element", who
        return False, "mismatch", who

    def run(self, page, case, steps=None):
        """Run a manual test case (plain text) on a sync Playwright page. steps: an existing plan to reuse. A run that
        had to heal itself is replayed once in a fresh browser context (validate=True) before it counts as passed, and
        a passed run's exported script is run on its own (script_check) before it counts."""
        self._script_error, self._pending_replay, self._memo = "", None, {}
        if self.memory:
            self._mem_load(case)
        res = self._run_case(page, case, steps)
        res = self._checked(page, case, res)
        if self.memory:
            self._mem_save(case, res)
        return res

    def _checked(self, page, case, res):
        """The run's result once its exported script has been run on its own (script_check)."""
        folder = self._script_folder()
        if not res.passed or self._validating:
            return res
        if folder is None:
            if self.script_check:       # said in res.script (and live), not added to the run's recovery events
                res.script = "not checked: Node with @playwright/test was not found (script_check)"
                self._say("script " + res.script)
            return res
        err = self._run_script(res, folder)
        if not err:
            res.events.append("script check: the exported script passed on its own in a new browser")
            res.script = "passed"
            self._say(res.events[-1])
            return res
        res.events.append(f"script check: the exported script failed on its own: {_first_error(err)[:240]}")
        self._say(res.events[-1])
        browser = getattr(page.context, "browser", None)
        pending, self._pending_replay = self._pending_replay, None
        if pending is not None and browser and not self._over():
            # the fallback: replay the repaired plan in a fresh browser (it records a script without the dead ends)
            again = self._replay(browser, pending, res)
            if again.passed:
                err2 = self._run_script(again, folder)
                if not err2:
                    again.events.append("script check: the replayed plan's script passed on its own")
                    again.script = "passed"
                    self._say(again.events[-1])
                    return again
                again.events.append(f"script check: the replayed plan's script failed too: {_first_error(err2)[:240]}")
                self._say(again.events[-1])
                err = err2
            res = again
        if browser and self.restart and not self._over() and not self._calls_used_up() \
                and (res.steps or [{}])[0].get("op") == "open":
            self._script_error = err
            case2, _ = self._fresh(case, [])        # a new browser is a new visitor: sign-up data is new again
            again = self._restart(browser, case2, res)
            self._script_error = ""
            if again is not res and again.passed:
                again.once = _one_time(case2)
                err = self._run_script(again, folder)
                if not err:
                    again.events.append("script check: the script of the new plan passed on its own")
                    again.script = "passed"
                    self._say(again.events[-1])
                    return again
                again.events.append(f"script check: the new plan's script failed too: {_first_error(err)[:240]}")
                self._say(again.events[-1])
            res = again if again is not res else res
        res.script = "failed: " + _first_error(err)[:400]
        res.log.append(dict(step="the exported script, run on its own", op="script", ok=False, info=_first_error(err)[:400],
                            chosen_by="-", code=[], locator=None, key="script"))
        return res

    def _mem_file(self, case):
        """The memory file of the site a case tests: one per host, in the memory folder."""
        if not self.memory:
            return None
        from urllib.parse import urlparse
        m = re.search(r"https?://[^\s|)\"']+", str(case))
        host = urlparse(m[0] if m else (self.base_url or "")).hostname
        return os.path.join(self.memory, re.sub(r"[^\w.-]", "_", host) + ".json") if host else None

    def _mem_load(self, case):
        f = self._mem_file(case)
        try:
            with open(f, encoding="utf-8") as fh:
                m = json.load(fh)
        except Exception:
            m = {}
        self._mem = m if isinstance(m, dict) else {}
        return self._mem

    def _mem_save(self, case, res):
        """A passed run's knowledge, added to its site's memory: elements by step kind, proved-wrong elements, lessons."""
        f = self._mem_file(case)
        if not f or not res.passed:
            return
        m = self._mem_load(case)
        els, avoid, lessons = m.setdefault("elements", {}), m.setdefault("avoid", []), m.setdefault("lessons", [])
        for x in res.log:
            if x.get("ok") and x.get("locator") and x.get("key") and "|" in str(x["key"]):
                e = els.setdefault(_mem_key(x["key"]), {"locator": x["locator"], "passes": 0})
                if e["locator"] != x["locator"] or re.search(r"\.nth\(|\.first\(|\.last\(", x["locator"]):
                    e["ambiguous"] = True       # the same kind of step took different elements: no single answer
                e["passes"] = e.get("passes", 0) + 1
        for op_, words, loc in getattr(self, "_banned", []):
            row = [op_, sorted(words), loc]
            if row not in avoid and loc not in [e["locator"] for e in els.values()]:
                avoid.append(row)
        ev = list(res.events)
        for i, e in enumerate(ev):         # a repair that held: what was wrong and what fixed it
            if e.startswith("diagnosis:") and i + 1 < len(ev) and ev[i + 1].startswith("doing:"):
                note = f"{e[10:].strip()[:200]} -> {ev[i + 1][6:].strip()[:200]}"
                if note not in lessons:
                    lessons.append(note)
        m["elements"] = dict(list(els.items())[-300:])
        m["avoid"], m["lessons"] = avoid[-100:], lessons[-30:]
        try:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            tmp = f + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(m, fh, indent=1)
            os.replace(tmp, f)
        except Exception as e:  # noqa: BLE001 - memory is a help; a full disk must not fail the run
            res.events.append(f"memory not saved: {str(e)[:120]}")

    def _mem_forget(self, s):
        """Drop a remembered element that failed: from this run's memory and from the file, at once."""
        key = _mem_key(self._key(s))
        if not (self._mem.get("elements") or {}).pop(key, None):
            return
        self.events.append(f"memory: the remembered element for {s.get('step')!r} failed here; forgotten")
        f = self._mem_file(self._case)
        try:
            with open(f, encoding="utf-8") as fh:
                m = json.load(fh)
            if (m.get("elements") or {}).pop(key, None) is not None:
                tmp = f + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(m, fh, indent=1)
                os.replace(tmp, f)
        except Exception:  # noqa: S110 - memory is a help; a file that can not be read or written changes nothing
            pass

    def _mem_lessons(self):
        """What earlier passed runs on this site learned, for the planner and the repairs."""
        les = (self._mem or {}).get("lessons") or []
        if not les:
            return ""
        return ("What earlier runs of other test cases on this same site learned (repairs that held), use it when it fits:\n"
                + "\n".join(f"- {x}" for x in les[-8:]) + "\n")

    def _script_folder(self):
        """Where the exported script can run: a folder whose Node can load @playwright/test (None: no check)."""
        if not self.script_check:
            return None
        if getattr(self, "_folder", 0) != 0:
            return self._folder
        import shutil
        import subprocess   # noqa: S404 - runs Node on the script this runner wrote
        folder = os.getcwd() if self.script_check == "auto" else str(self.script_check)
        ok = False
        if shutil.which("node") and shutil.which("npx"):
            try:
                ok = subprocess.run(["node", "-e", "require.resolve('@playwright/test')"], cwd=folder,  # noqa: S603,S607
                                    capture_output=True, timeout=30).returncode == 0
            except Exception:
                ok = False
        self._folder = folder if ok else None
        return self._folder

    def _run_script(self, res, folder):
        """Run the result's script with Playwright Test, alone, in a new browser. Returns "" when it passed, else its
        output (the error, the line it stopped at)."""
        import shutil
        import subprocess   # noqa: S404
        import tempfile
        d = tempfile.mkdtemp(prefix=".lite_locator_check_", dir=folder)
        try:
            with open(os.path.join(d, "case.spec.js"), "w") as f:
                f.write(res.spec("script check"))
            with open(os.path.join(d, "check.config.js"), "w") as f:
                f.write("module.exports = { testDir: '.', timeout: 180000, retries: 0, workers: 1, "
                        "use: { headless: true } };\n")
            try:
                r = subprocess.run(["npx", "playwright", "test", "--config", os.path.join(d, "check.config.js"),  # noqa: S603,S607
                                    "--reporter=line"], cwd=folder, capture_output=True, text=True, timeout=400)
            except subprocess.TimeoutExpired:
                return "the script did not finish within 400 s"
            return "" if r.returncode == 0 else (r.stdout + r.stderr)[-3000:]
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def _run_case(self, page, case, steps=None):
        self._t0 = time.time()
        self._fresh_map, self._fresh_note = {}, ""
        res = self._run_once(page, case, steps)
        res.once = _one_time(case)
        browser = getattr(page.context, "browser", None)
        if not res.passed and self.restart and not self._validating and browser and not self._over() \
                and not self._calls_used_up() \
                and (res.steps or [{}])[0].get("op") == "open" \
                and not (any(e.startswith("decided: the page does not do") for e in res.events[-3:])
                         and sum(e.startswith(("replan:", "backtrack:", "unblocked")) for e in res.events) < 2):
            # (a case that starts on a page it was given cannot be started again in an empty browser)
            # (a run that ended because the planner judged the page itself wrong would only fail again)
            case, steps = self._fresh(case, [])
            res = self._restart(browser, case, res)
            res.once = _one_time(case)
            if self._fresh_note:
                res.events.insert(0, self._fresh_note)
        if not (self.validate and not self._validating and res.passed and res.healed and browser):
            return res
        if self._script_folder() is not None:
            # the script check (run() -> _checked) runs the exported script on its own in a new browser: that proves
            # the script, at no LLM cost. The replay is kept as the fallback for when that script fails.
            self._pending_replay = case
            return res
        return self._replay(browser, case, res)

    def _replay(self, browser, case, res):
        """Replay a repaired plan (its healed dead ends left out) in a fresh browser context; once more if it had to
        heal again. The result of the last replay, with the usage and events of all runs."""
        usage, events = _add_usage({}, res.usage), list(res.events)
        again, note = res, ""
        for _ in range(2):
            # replay the repaired plan in a fresh browser; a run that has to heal again (the wrong element is chosen again)
            # holds dead ends in its script, so it is replayed once more with what the last run learned (banned elements)
            case, final = self._fresh(case, [_pinned(x) for x in again.steps if not x.get("_healed")])
            ctx = browser.new_context()
            self._validating = True
            try:
                again = self._run_once(ctx.new_page(), case, final)
            finally:
                self._validating = False
                ctx.close()
            _add_usage(usage, again.usage)
            events += ([self._fresh_note] if self._fresh_note else []) + again.events
            if not again.passed:
                note = "replay in a fresh browser context failed: the first run left state behind"
                break
            if not again.healed:
                note = "validated: the repaired plan ran clean in a fresh browser context"
                break
            events.append("the replay in a fresh browser context had to heal again: its script still holds the dead ends")
            note = events[-1]
        again.usage, again.events = usage, events + [note]
        self._say(note)
        again.once = _one_time(case)
        self.usage = usage
        return again

    def _fresh(self, case, steps):
        """A fresh browser is a new visitor: the sign-up data the last run registered is taken now, so the case and its
        steps get new values for it, the same new value everywhere (the check that the user is signed in included)."""
        old = _one_time(case)
        if not old:
            return case, steps
        tag = format(int(time.time() * 1000) % 36 ** 4, "x")[-4:]
        mapping = {v: _fresh_value(v, tag) for v in old}
        self._fresh_map = mapping
        self._fresh_note = "fresh sign-up data for the new browser: " + ", ".join(f"{k} -> {v}" for k, v in mapping.items())
        for s in steps:
            for f in ("value", "target", "query", "step"):
                if isinstance(s.get(f), str):
                    s[f] = _swap(s[f], mapping)
        return _swap(case, mapping), steps

    def _lessons(self, res):
        """What a failed run learned, for the planner that starts over: each step with its result, then the diagnoses."""
        if getattr(self, "_script_error", ""):
            return self._script_lessons(res)
        rows = []
        for n, x in enumerate(res.log, 1):
            code = " ".join(x.get("code") or [])[:110]
            rows.append(f"{n}. {'OK' if x['ok'] or x.get('healed') else 'FAILED'} {x.get('step')!r}"
                        + (f" -> {code}" if code else "") + ("" if x["ok"] else f" ({str(x.get('info'))[:110]})"))
        notes = [e for e in res.events if e.startswith(("diagnosis:", "wrong element:", "skipped", "runner changed", "runner dropped",
                                                         "case issue:", "stopped:"))]
        return ("\n\nA first attempt at this test case, in a browser, failed. What it did, and what it learned:\n"
                + "\n".join(rows)[-2200:] + "\n" + "\n".join(f"- {e[:230]}" for e in notes[-6:])
                + "\nThe browser is now new and empty again (nothing added, nobody logged in). Write the COMPLETE list of "
                "steps again, from the very first one, so that the mistakes above do not happen: in the order a person "
                "would do them, one action per step, with the page's own words for each element (not the words the "
                "attempt guessed wrong).\n")

    def _script_lessons(self, res):
        """The run passed in the browser but its recorded script failed on its own: the steps, the script, the error."""
        rows = [f"{n}. {x.get('step')!r}" for n, x in enumerate(res.log, 1)]
        return ("\n\nA first attempt at this test case passed in the browser, step by step. The Playwright script recorded "
                "from it was then run on its own, in a new browser, and failed. The steps:\n" + "\n".join(rows)[-1200:]
                + "\nThe script:\n" + "\n".join(res.lines)[-2400:] + "\nThe script's error (where it stopped and why):\n"
                + _first_error(self._script_error)[:1200]
                + "\nThe browser is now new and empty again. Write the COMPLETE list of steps again, from the very first "
                "one, so that the recorded script holds when it runs on its own.\n")

    def _restart(self, browser, case, res):
        """The repairs did not save the run: start over in a fresh browser with the planner told what went wrong."""
        usage, events = _add_usage({}, res.usage), list(res.events)
        ctx = browser.new_context()
        # the memo of CHOOSE answers is kept for replays (they repeat a run that passed: its answers held) but not here:
        # this run failed, and one of its answers may be the mistake (a backtrack undoes a wrong pick, not its answer)
        self._memo = {}
        self._validating = True     # keeps the elements the first attempt was blamed for, and no second restart
        try:
            steps = self.plan(case, _swap(self._lessons(res), getattr(self, "_fresh_map", {})))
            # pins save the CHOOSE questions the first attempt already answered; not after a failed script, whose
            # error may be one of those elements' locators (the restart must be free to take another)
            known = {} if getattr(self, "_script_error", "") else _chosen_by_key(res.steps, self._key)
            steps = [_pinned(dict(x, **known[self._key(x)])) if self._key(x) in known else x for x in steps]
            again = self._run_once(ctx.new_page(), case, steps)
        except Exception as e:
            self._validating = False
            ctx.close()
            res.events = events + [f"restart: could not plan again ({str(e)[:100]})"]
            return res
        finally:
            self._validating = False
            ctx.close()
        _add_usage(usage, again.usage)
        again.usage, self.usage = usage, usage
        self._say("restart: planned again from the first step in a fresh browser" + (" and passed" if again.passed else " and failed too"))
        again.events = events + ["restart: the run failed after its repairs; it was planned again from the first step in a "
                                 "fresh browser" + (" and passed" if again.passed else " and failed too")] + again.events
        again.case_issues = [x for x in res.case_issues if x not in again.case_issues] + again.case_issues
        return again

    def _run_once(self, page, case, steps=None):
        self.usage, self.last_change, self.dialogs = {}, "", []
        self.vars, self._declared, self._case = {}, set(), case
        self._tried, self._attempts, self._dialog_seen, self._late = [], [], False, []
        self._redos, self._looks, self.case_issues, self._last_fix, self._redone = 0, 0, [], set(), set()
        self._banned = self._banned if self._validating else \
            [(a[0], set(a[1]), a[2]) for a in (self._mem or {}).get("avoid", []) if len(a) == 3]   # proved wrong before
        self.events, self.assumed, self.case_text = _Said(self._say), [], case
        steps = list(steps or self.plan(case))
        try:
            page.set_default_timeout(int(self.action_timeout * 1000))
        except Exception:  # noqa: S110 - a page object without it: Playwright's default stays
            pass
        self.vars_planned = {str(x.get("value")) for x in steps if x.get("op") == "save"}
        lines, log = [], []
        self._switch = None
        replans, bt, i = self.replan, self.backtrack, 0
        seg_left, seg_done = self.segment_replans, 0     # segment_heal: repairs left in this segment, segments passed
        self._last_nav, self._avoid_for, self.unverified, navs = None, {}, [], []
        while i < len(steps):
            s = steps[i]
            if self._over():
                self.events.append(f"time budget of {self.budget:g} s used up before step {i + 1}")
                log.append(dict(step=s.get("step"), op=s.get("op"), ok=False, chosen_by="-",
                                info=f"time budget ({self.budget:g} s) used up before this step: the run stopped here"))
                self._emit("budget", i=i + 1, step=(s.get("step") or "")[:120])
                i += 1
                break
            self._avoid = self._avoid_for.get(i, [])
            self._last_nav, log0, self._last_hit, self._last_named = None, len(log), None, False
            i += 1
            self._emit("start", i=i, op=s.get("op"), step=(s.get("step") or "")[:120],
                       llm_calls=sum(u["calls"] for u in self.usage.values()))
            try:
                reps = max(1, min(int(s.get("times") or 1), 20))
            except (TypeError, ValueError):
                reps = 1
            for _ in range(reps):
                n0 = len(lines)
                try:
                    ok, info, who = self._exec(page, s, lines)
                except Exception as e:
                    ok, info, who = False, f"error: {str(e)[:500]}", "-"
                if not ok and info.startswith("no matching element") and s.get("op") in ACTION and self._dom_quiet(page):
                    # the page was still changing (a single-page app filling in): look again before anything is blamed
                    n1 = len(lines)
                    try:
                        ok, info, who = self._exec(page, s, lines)
                    except Exception as e:
                        ok, info, who = False, f"error: {str(e)[:500]}", "-"
                    if not ok:
                        del lines[n1:]
                    else:
                        self.events.append(f"waited for the page to stop changing: {s.get('step')!r} then found its element")
                if self._switch is not None:        # an action opened a tab (or the plan switched / closed one)
                    page, self._switch = self._switch, None
                # (a repaired click with no visible change is not failed here either: the next check decides)
                log.append(dict(step=s.get("step"), op=s.get("op"), ok=ok, info=info, chosen_by=who, code=lines[n0:],
                                locator=self._last_hit, key=self._key(s), named=self._last_named))
                if ok and self._last_hit and s.get("op") in ACTION:
                    # the element this action took: a replay or restart pins it instead of asking again (CHOOSE).
                    # (checks are not pinned: a pinned verify_text checks inside that one element, a different check)
                    s["_chosen"], s["_chosen_hit"], s["_chosen_named"] = self._last_hit, self._last_hit_obj, self._last_named
                self._emit("end", i=i, ok=ok, info=(info or "")[:160], by=who)
                if not ok:
                    self._say(f"step {i} failed: {s.get('step')!r}: {(info or '')[:200]}")
                    break
            if ok:
                self._late_conditions(page, s, info, lines, log)
            if s.get("op") in ("open", "back", "press", "switch_tab", "close_tab") or self._switch is not None:
                navs.clear()        # a fresh start: earlier clicks can not be undone with back
            if self._last_nav and ok:
                navs.append(dict(self._last_nav, idx=i - 1, log=log0, step=s.get("step"), to=page.url))
            miss = info.startswith("no matching element") and s.get("op") in ACTION
            # a check that fails right after a click that showed nothing: that click may have been the wrong element
            doubt = (s.get("op") or "").startswith("verify") and any(n.get("quiet") for n in navs[-self.BACK_DEPTH:])
            if not ok and bt > 0 and navs and (miss or doubt):
                # this step's element is not on the page, and an earlier click changed the page: one of the last few
                # clicks was probably the wrong element. Find it, go back to before it and take another element.
                # (a back / open / key press clears the list: clicks before it can not be undone with back)
                c = self._culprit(page, s, [n for n in navs[-self.BACK_DEPTH:] if miss or n.get("quiet")])
                if c is not None:
                    bt -= 1
                if c is not None and not self._undo(page, c["url"]):
                    self.events.append(f"backtrack: could not go back to {c['url']} (page is {page.url})")
                    c = None
                if c is not None:
                    self.events.append(f"backtrack: {s.get('step')!r} found nothing; redoing {c['step']!r} "
                                       "with another element")
                    del lines[c["lines"]:]
                    del log[c["log"]:]
                    del navs[navs.index(c):]
                    self._avoid_for[c["idx"]] = [c["locator"]]
                    i = c["idx"]
                    continue
            is_check = (s.get("op") or "").startswith("verify")
            if not ok and not self._over():
                sig = f"{s.get('step')!r} failed with {info[:70]!r}"
                if replans > 0 and self._tried.count(sig) < 2 and (not self.segment_heal or seg_left > 0) \
                        and not self._calls_used_up():
                    # the same failure a third time: it cannot be repaired
                    replans -= 1
                    seg_left -= 1
                    if navs:
                        info += (f" (the click {navs[-1]['step']!r} went from {navs[-1]['url']} to {page.url}: "
                                 "if that was the wrong page, the first step is back)")
                    end = len(steps)
                    if self.segment_heal:       # only this segment is rewritten; the later segments stay as planned
                        end = next((j + 1 for j in range(i - 1, len(steps))
                                    if (steps[j].get("op") or "").startswith("verify")), len(steps))
                        self._segment_note = (f"The case is run in segments, each ending at a check. {seg_done} earlier "
                                              "segment(s) passed (the steps above, with their results): the page is where "
                                              "they left it, so continue from it. Rewrite only the steps up to and "
                                              f"including the check {steps[end - 1].get('step')!r}; later steps are kept.\n")
                    try:
                        new = self._replan(page, case, steps[:end], i - 1, log, info, check=is_check)
                    except Exception:
                        new = None
                    self.events.append(f"replan: {s.get('step')!r} failed ({info[:80]}); {len(new or [])} new step(s)")
                    if new:
                        kept = _left_out(steps[i:end], new)
                        if kept:
                            # the repair rewrote the steps still to run but left later steps of the case out: they stay
                            # (a repair fixes the way, it does not shorten the case)
                            new = new + kept
                            self.events.append(f"replan kept {len(kept)} later step(s) of the case the repair left out: "
                                               + "; ".join(repr(x.get("step")) for x in kept[:4]))
                        s["_healed"] = True        # the repaired steps that follow take its place in a replay
                        new[0]["_repair"] = True
                        steps[i:end] = new
                        self.vars_planned |= {str(x.get("value")) for x in new if x.get("op") == "save"}
                        log[-1]["info"] += f" (replanned: {len(new)} steps)"
                        log[-1]["healed"] = True        # the repaired path follows; this failure is not in the script
                        continue
                if self.explore_rounds and not self._over() and not self._calls_used_up() and not s.get("_explored"):
                    s["_explored"] = True
                    from .explore import explore as _explore
                    n1 = len(lines)
                    check = (lambda s=s, page=page: self._try_check(page, s)) if is_check else None
                    try:
                        done, notes = _explore(self, page, case, s, info, lines, self.explore_rounds, check, self.vision)
                    except Exception as e:
                        done, notes = False, [f"exploring failed: {str(e)[:120]}"]
                    self.events += [f"explore: {x}" for x in notes]
                    if done:
                        log[-1]["healed"] = True
                        log.append(dict(step=s.get("step"), op=s.get("op"), ok=True, chosen_by="explore",
                                        info="healed by reasoning: " + (notes[-1] if notes else "")[:200], code=lines[n1:],
                                        locator=None, key=self._key(s), named=False))
                        self.healed_by_reasoning = True
                        continue
                    del lines[n1:]      # the actions of a healing that did not work are not part of the script
                if not is_check or self.segment_heal:
                    break   # an action failed: later steps would run on the wrong page (segments: a failed check too)
            if ok and is_check and self.segment_heal:
                seg_done, seg_left = seg_done + 1, self.segment_replans       # the segment passed: a fresh budget
        stopped = any(not x["ok"] and not x.get("healed") for x in log)
        left = [x.get("step") or x.get("op") for x in steps[i:]] if stopped else []
        return Result(steps, log, lines, self.usage, list(self.dialogs), list(self.events), left,
                      list(self.plan_issues), round(time.time() - (self._t0 or time.time()), 2),
                      case_issues=list(self.case_issues))
