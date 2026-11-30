# lite-locator-mcp 0.2.1 explained, with TestRunner in full

Written for a programmer with about 3 years of experience. Everything here comes from the 0.2.1 source (`elem_rank/runner.py`, `locate.py`, `stable.py`, `diff.py`, `lite.py`, `steps.py`, `lite_locator/*.py`), its README and its CHANGELOG. The measured numbers are the author's own, copied from the README. I did not re-run them for this note.

---

## 0. The one-paragraph version

Testing a website with an LLM agent is expensive because the agent re-reads the whole page (thousands of tokens) and the whole conversation before every single step. lite-locator-mcp puts two small models that run on the CPU, inside the pip package, in front of the LLM. For a step like "Click the Add to cart button", the small models pick the few page elements that could be meant (the shortlist). The library clicks the element itself when it is sure. It asks the LLM only when it is unsure, and then the LLM sees about 300 tokens, not a whole page. `TestRunner` is the part that does this for a whole manual test case: one LLM call to plan, then the library runs every step, then it hands you a Playwright test script.

The README's measured result: about 1,000 LLM tokens per test case, against about 75,000 for an agent loop on the same cases.

---

## 1. Words you need first

| Term | Plain meaning |
|---|---|
| **Playwright** | A library that drives a real browser from code: open a URL, click, type, read text. |
| **Page** | Playwright's object for one browser tab. |
| **Locator** | Playwright's way to point at an element, such as `page.getByRole("button", {name: "Add to cart"})`. A locator that matches 2 elements is ambiguous. |
| **Accessibility tree** | The page as a screen reader sees it: a tree of roles (button, link, textbox, heading) and names (the visible label). Shorter than raw HTML. A "snapshot" is this tree as text. |
| **Playwright MCP** | A server that lets an LLM agent control Playwright through tools such as `browser_click`. |
| **MCP** | Model Context Protocol: a standard for giving an LLM tools. |
| **Token** | The unit an LLM bills in, about 4 characters. Fewer tokens means cheaper and faster. |
| **Shortlist** | The top few elements for a step, out of hundreds on the page. |
| **ONNX / int8** | A portable model file format, and the shrunk 8-bit version of the weights. It runs on CPU with `onnxruntime`, so no PyTorch and no GPU. |
| **Embedding** | A list of numbers that stands for the meaning of a text. Similar texts get similar numbers. |
| **Bi-encoder (retriever)** | A model that embeds the step and each element separately, then compares them with a dot product. Fast, rough. |
| **Cross-encoder (reranker)** | A model that reads the step and one element together and scores the pair. Slower, more accurate. |
| **z-score** | A score rescaled to "how many standard deviations above average", so two different scorers can be added fairly. |
| **Healer** | A second run of a failed case with the LLM choosing every element (`strict=True`). |

---

## 2. What is in the package

Install name: `lite-locator-mcp`. Python import names: `lite_locator` (the public face) and `elem_rank` (the engine behind it). Requires Python 3.10+. Dependencies are only `numpy`, `onnxruntime` and `tokenizers`. The `mcp` package is optional, for the proxy only.

Four ways to use it:

| # | You are... | You use |
|---|---|---|
| 1 | Running manual test cases and wanting Playwright scripts | `TestRunner` (the main subject below) |
| 2 | Running a LangGraph agent with Playwright MCP | `with_lite_locator(...)`, `snapshot_hook`, `followup_hook` |
| 3 | Writing your own Python with a Playwright page | `Locator().find(...)` and `act(...)` |
| 4 | Using Claude Code, Cursor or Copilot | The `lite-locator-mcp` proxy in front of Playwright MCP |

Extra: `lite_locator.evidence` (section 11) writes test cases from an exploration with fewer tokens, and `lite_locator.stable` holds the stable-locator logic.

Public API exported by `lite_locator/__init__.py` (version `0.2.1`): `Locator`, `Hits`, `locator`, `act`, `aact`, `observe`, `aobserve`, `outcome`, `Snap`. `lite_locator.runner` exports `TestRunner` and `Result`.

The models inside the package:
- Retriever: BAAI/bge-small-en-v1.5, fine-tuned (MIT). File `bi.onnx`.
- Reranker: cross-encoder/ms-marco-MiniLM-L6-v2, fine-tuned (Apache-2.0). File `ce.onnx`.
- A tiny "cut policy" network (2 layers, trained with reinforcement learning) that decides how many candidates to show. Files `cut_0.005.npz`, `cut_0.01.npz`, `cut_0.02.npz`.
- Training data included Mind2Web (CC BY 4.0) and pages from public websites. The training code is not in the repo.

---

## 3. The big picture of `TestRunner`

```
manual test case (plain text)
        |
        v
 [1] PLAN      ONE LLM call  -> JSON list of steps (open / click / type / verify_...)
        |       + library repairs the plan (values from the real text, steps split, etc.)
        v
 for each step:
 [2] FIND      library ranks page elements for the step -> shortlist (no LLM)
 [3] CHOOSE    library is sure?  -> act.      not sure? -> LLM picks a number (~300 tokens)
 [4] ACT       click / fill / select ... in the browser, then read "what changed" (no LLM)
 [5] RECORD    write the matching Playwright JavaScript line, with a stable locator and a wait
        |
        v
 Result: passed?, per-step log, token usage, and result.spec() = a Playwright test file
```

LLM calls happen in only three situations: the one plan call per case, a choose call when the library is not sure, and a reach call when the needed element is hidden behind something that must be opened first. Everything else is code.

---

## 4. Using it

```python
from langchain_ollama import ChatOllama          # or AzureChatOpenAI, or any function: prompt -> text
from playwright.sync_api import sync_playwright
from lite_locator.runner import TestRunner

case = """Title: Search shows matching products
1. Open https://practicesoftwaretesting.com
2. Type pliers in the search box
3. Click the search button
4. Verify the text "Searched for: pliers" is shown
5. Verify the product Thor Hammer is not listed"""

llm = ChatOllama(model="qwen3:4b-instruct", temperature=0)
runner = TestRunner(llm, planner=ChatOllama(model="qwen3:4b-instruct", temperature=0, format="json"))
with sync_playwright() as p:
    result = runner.run(p.chromium.launch().new_page(), case)

print(result.passed)                       # True / False
for s in result.log:                       # one entry per step
    print(s["ok"], s["chosen_by"], s["step"])
print(result.usage)                        # LLM calls and tokens, per kind: plan / choose
open("search.spec.js", "w").write(result.spec("Search shows matching products"))
```

Install: `pip install lite-locator-mcp playwright`, then `python -m playwright install chromium`. Node 18+ is only needed to run the generated `.spec.js` files with `npx playwright test`.

The `llm` can be a LangChain chat model (anything with `.invoke` that returns a message) or a plain function `prompt -> text`. This is the only thing the library needs from your LLM.

For a whole suite from the command line there is `examples/run_test_cases.py`. It runs every case, re-runs failures with `strict=True` (the healer), writes one `.spec.js` per case, optionally runs them (`--check-scripts`) and prints token usage. The cases file separates cases with a line `---` and each case has a `Title:` line and numbered steps.

---

## 5. The constructor

```python
TestRunner(llm, locator=None, margin=1.0, strict=False, wait=5.0, planner=None)
```

| Argument | Meaning |
|---|---|
| `llm` | Model used to choose elements. Chat model or `prompt -> text` function. |
| `locator` | A `Locator`. If none is given it creates one, which loads the models (about 2 seconds). Pass one in to share it across runners. |
| `margin` | How far, in z-score units, the top match must lead the second match before the library acts without asking the LLM. Bigger is more cautious and uses more LLM calls. |
| `strict` | `True` means the LLM chooses every element. Used to re-run a failed case. |
| `wait` | Seconds that verify steps keep polling before giving up (default 5). |
| `planner` | A different model for the planning call, for example the same model in JSON mode. If omitted, `llm` plans too. |

State it keeps: `usage` (token accounting), `last_change` (text of the last action's result), `dialogs` (browser popup messages seen). `run()` resets all three. `__test__ = False` is there so pytest does not mistake the class for a test class.

### Token accounting (`ask`)
Every LLM call goes through `ask(prompt, kind)`. `kind` is `"plan"` (uses `planner`) or `"choose"` (uses `llm`). It calls `llm.invoke(prompt)` if it has that method, otherwise calls it as a function. Calls, input tokens and output tokens are added up per kind in `self.usage`. If the model does not report usage, it estimates with `len(text) // 4`.

---

## 6. Phase 1: planning (`plan`)

### 6.1 The planning prompt
One LLM call with the `PLAN` prompt plus your test case. It asks for JSON steps using these operations:

| op | Meaning |
|---|---|
| `open` | Go to a full URL |
| `click(target)` | Click an element |
| `type(target, value)` | Type a value into a field |
| `select(target, value)` | Choose an option by its label |
| `check` / `uncheck` | Tick or untick a checkbox |
| `press(value)` | Press a key such as Enter or Tab |
| `back` | Browser back |
| `verify_text(value)` | This text must be visible |
| `verify_absent(value)` | This text must not be shown |
| `verify_url(value)` | The URL must contain this |
| `verify_value(target, value)` | One element must show this value |

The prompt also teaches the model rules:
- Test cases come in any format (Steps | Expected Result rows, Gherkin, prose, abbreviations).
- Every step is ONE action on ONE element, so a sentence that does several things becomes several steps. Examples: "Add X to the cart" is click the product, then click Add to cart. "Login as U / P" is click the login link, type U, type P, click Log in. "Go to checkout" is click the cart link, then click checkout.
- Preconditions ("Pre-req: X is in the cart") become the steps that create that state.
- "Any" or "some" item means the first one listed.
- `open` is only for full URLs. Going to a page by its link ("open the cart") is a click.
- A verify value is only the text expected on the page, copied word for word, one verify step per expected text.

### 6.2 Repairs after the model answers
Small models make small mistakes. `plan()` fixes what code can fix, and it does not trust the model's copy of values:

1. **Parse.** Finds the first `{`, reads one JSON object with `raw_decode`, ignores text after it. No `{` raises `ValueError("the LLM returned no plan ...")`.
2. **Split multi-text checks.** A `verify_text` whose value has several quoted texts (`"$360" with "*includes tax"`) becomes one step per text.
3. **Step sentence.** If the model wrote the step like a call (`click(target=Cart link)`), it is turned into words. If the case has numbered lines (`1.` or `1)`) and their count equals the plan's step count, each step gets the test case's own sentence. Otherwise a missing sentence is rebuilt from op, target and value.
4. **Values come from the case.**
   - `open` with no URL in the value or the step becomes a `click` ("open the cart").
   - A verify step with no value takes the quoted text of the step, or the target text matched back to the case.
   - A `verify_text` whose step has an ordinal ("the first product is X") becomes `verify_value`, because position matters.
   - For `open`, the URL is taken from the step, else from anywhere in the case.
   - For other values: if the value is only a cut-off copy of the quoted message, the full quote is used. If the value is not in the step or case at all, it is replaced by the quote or by `_respan`.
5. **`_respan(v, text)`.** Finds the test case's own spelling of a value the model changed. First it ignores whitespace and case ("$28. 30" becomes "$28.30"). If that fails, it searches runs of up to 12 words in the step for the closest match using `difflib` and accepts it only if the similarity ratio is at least 0.75; otherwise it leaves the value alone.
6. **The ranking query.** Each step gets a `query`, which is what the ranker is asked about. By default it is the step sentence. If several steps share one sentence (one sentence became several steps), the query is "Verb + target", for example "Type in username field". The word "any/some/a random/whichever" becomes "the first".

---

## 7. Phase 2: running (`run` and `step`)

`run(page, case, steps=None)` resets state, plans (or uses a plan you pass, so you can reuse one), then loops over steps. Each step is wrapped in `try/except`. An exception becomes a failed step with `error: ...` (first 200 characters). Every step writes a log entry `{step, op, ok, info, chosen_by}`.

**Stop rule:** if an action step fails, the run stops, because later steps would run on the wrong page. If a verify step fails, the run continues, so you see all failed checks. `Result.passed` is true only if there is at least one log entry and all are `ok`.

`chosen_by` says who picked the element: `"library"` (sure by itself), `"llm"` (asked), or `"-"` (no element needed).

### 7.1 Simple operations
- **`open`**: `page.goto(url, wait_until="domcontentloaded")`, then `_settle`. Script lines: `goto` plus a `networkidle` wait that ignores timeout.
- **`back`**: `page.go_back`, settle, and the script asserts the page title.
- **`press`**: `page.keyboard.press(key)`, default Enter.
- **`_settle`**: waits for the `load` state (up to 15 s), then `networkidle` (up to 5 s). Timeouts are swallowed so pages that never stop loading (ads, polling) do not hang the run.

### 7.2 Verify operations (all done by code, not by the LLM)
- A verify with no value fails at once: "the plan has no expected value for this check".
- **`verify_text`**: polls up to `wait` seconds (every 0.3 s) for `page.get_by_text(v)` filtered to visible, count above 0. If that fails it tries three rescues in order:
  1. Text split across elements ("$360 <small>*includes tax</small>"): compares the page's whole body text with whitespace and case flattened. The script uses `toContainText` on `body`.
  2. A browser popup (alert) said it: the text is found in `self.dialogs`. The script then checks the collected popup messages.
  3. A toast that already faded: the text appears in `self.last_change` (the result of the previous action), so the step passes as "appeared after the previous action (transient message)".
- **`verify_absent`**: polls until the visible count of that text is 0.
- **`verify_url`**: polls until the value is a substring of `page.url`; the script uses a regex on the escaped value.
- **`verify_value`**: finds one element and compares what it shows (see 7.6).

### 7.3 Action operations: the main loop
For click, type (becomes `fill`), select, check and uncheck:

1. **Select fallback.** If the op is `select` but the page has no combobox or listbox that fits (`_has_fit`), it is turned into a `type`/`fill`. This is for "select 12 as month" in a plain text field.
2. **Pick the element** with `pick()` (7.4).
3. **Look again, up to 3 times.** If nothing is found, wait 1.5 s and pick again (the page may still be rendering after a back or a navigation).
4. **Reach, up to 2 times.** If still nothing, the element is probably behind a dialog, menu or another page. `_reach` (7.5) clicks the one thing that opens it, then picks again.
5. **Act loop.** While there is a hit:
   - build the script locator and the live locator (`code_loc`, 7.7);
   - snapshot the "marks" before (7.8);
   - run `act(page, locator, action, value, dialog="accept")`, which performs the action and returns a text of what changed (section 9). Browser alerts and confirms are accepted, as a user would;
   - store the result in `last_change`, and remember any popup messages (parsed from the result text);
   - decide whether it worked: `changed` is true if the result is not "No change detected", or a dialog appeared, or a new tab opened;
   - if it is not a click, or it changed something, or this is already a retry, record the script line, add the waits (7.8) and return success with the first 300 characters of the result;
   - otherwise (a click changed nothing): remember that locator in `tried`, then call `pick` again, excluding it and telling the LLM "Clicking X changed nothing on the page". Note the second attempt is accepted even if it also changes nothing.
6. If the loop ends with no hit: the step fails with `"no matching element"`.

### 7.4 Choosing the element (`pick`) is where the saving happens
```
hits = locator.find(page, query, max=8)           # the shortlist, minus anything already tried
if the op needs a certain kind of element:        # FIT table
    keep only elements with a fitting role
if no hits: return None
```
`FIT` table: `type` needs textbox, searchbox, spinbutton or combobox. `select` needs combobox or listbox. `check` needs checkbox, radio or switch. `uncheck` needs checkbox or switch. Typing into a link is impossible, so those are removed.

**Name guard.** From the planned target it takes capitalised words (for example "Claw Hammer"). If none of the shortlisted elements contains all of those words, it returns "none" instead of guessing. The thing named is not on the page yet, so waiting or opening something first is the right move.

**Is the library sure?** (skipped when `strict=True`, or when a retry note exists) Two ways to be sure:
1. **Exact title.** `exact_title` reads each of the top 5 candidates' own title (the card heading, else the label, else the aria-label, else its text; at most 80 characters). The title must equal the target after removing generic words (the, a, product, item, link, button, card, tile, entry, option, checkbox, filter, field), and must appear as a whole phrase in the step. If several match, the longest wins. If two different elements share the title, it is ambiguous, unless one contains the other (a heading inside its card link). This is why "Claw Hammer" is chosen over "Claw Hammer with Shock Reduction Grip". "delete button for Claw Hammer" names a button, so the product cell itself is not taken.
2. **Clear winner.** The top hit's role fits the action, it contains all the named words, it resolves to exactly one element on the live page (`matches == 1`), and its score leads the second by at least `margin` (or it is alone).

**Otherwise it asks the LLM** with the `CHOOSE` prompt: the step, a numbered list of candidate descriptions (one line each, 360 characters at most), plus any note, and "Reply with only the number ... or 0 if none fits." The reply's first number is used. 0 or an out-of-range number means "none". This is the typical 300-token prompt.

### 7.5 Reaching hidden things (`_reach`)
Written test cases skip obvious steps. "Login with user X" never says "open the login dialog". When nothing fits, `_reach` finds up to 10 candidates and asks the LLM with the `REACH` prompt: "which ONE element should be clicked first to get there, or 0?" It clicks that element, records the click in the script, and returns true if something changed (a click that changes nothing returns false, so it does not loop). The step is then picked again. It is tried up to twice.

### 7.6 `verify_value` in detail
1. Pick an element (waits 2 s and tries once more if nothing is found, for values that load late, such as a cart total).
2. Read its value: `input_value()` for input, textarea and select; otherwise `inner_text()`.
3. Compare: for inputs, exact match after trimming; for other elements, the expected text must be contained in the shown text, case-insensitive.
4. **Label next to value.** If the element only shows a label ("Total") and the expected text has digits, it looks one and then two parents up for a short text (at most 200 characters) that contains the expected value. That counts as a pass.
5. **Mismatch recovery.** On the first mismatch it asks the LLM to pick again (excluding the element), with the note "The element X shows 'Y', not 'Z'; pick the element the step means." That covers the case where the library simply read the wrong element. Only after the second attempt does the step fail with `mismatch`.

### 7.7 Stable locators in the script (`code_loc`, `stable.py`)
The element the library found might have a locator that breaks the next time the data or layout changes, such as `[data-test="product-01M66W2RA4..."]` (a database ID) or `div > ul > li:nth-of-type(3)` (a position). `needs_stable` flags such locators with two regexes:
- `VOLATILE`: long upper-case IDs (ULIDs), UUIDs, and numbers of 6 or more digits.
- `BRITTLE`: `nth-of-type`, `nth-child`, ` > `, `.nth(`. The exception: positional locators are kept when the step itself asks for a position ("the first product").

For a flagged element, `STABLE_JS` runs inside the page and proposes descriptions, best first:
1. its label (`getByLabel`), only if exactly one label has that text;
2. the heading inside it (product cards): `locator(tag).filter({has: heading})`;
3. its table row plus its tag and classes (icon buttons such as delete): `getByRole('row').filter({hasText: ...}).locator('a.btn.btn-danger')`;
4. role plus accessible name (`aria-label` or short own text);
5. its own text.

Each description is turned into real Playwright code and kept only if the live page says it matches exactly one element. If none is unique, the original locator is kept. The rule is: never write a locator that could hit two things.

### 7.8 Waits that make the script solid (`_sync`, marks)
A script that clicks and immediately checks can race the app. After each successful action the runner adds a wait on what that action changed:
- A browser popup appeared: `expect.poll(() => dialogs.length).toBeGreaterThanOrEqual(n)`.
- The action navigated: `expect(page).toHaveTitle("...")`, unless the title looks volatile.
- The action changed part of the page: it compares "marks" before and after. Marks are the short visible texts (40 characters at most) of elements that have `data-test`, `data-testid` or `data-qa`, collected by `MARKS_JS`. Duplicated keys are dropped. Of the changed marks, the shortest is used (the badge, not the whole link), giving for example `expect(page.locator('[data-test="nav-cart"]')).toHaveText("2")`. This is how "cart badge went from 1 to 2" becomes a wait. Volatile keys are skipped.

---

## 8. Phase 3: the result and the script

`Result` holds `steps` (the plan), `log`, `lines` (script lines), `usage` and `popups`.

`result.spec(title)` returns a JavaScript Playwright test file:
- If any popup was seen, it starts with `const dialogs = []; page.on('dialog', d => { dialogs.push(d.message()); d.accept(); });`.
- Lines are indented inside `test("title", async ({ page }) => { ... })`.
- **A failed case never produces a passing script.** The test is written as `test.fixme(...)`, and the failing step is added as a comment `// NOT RECORDED: step failed: ...`. So an incomplete script cannot pass by accident.

Example of what a script looks like (from the README, cart with two products, deleting one):
```js
await page.goto("https://practicesoftwaretesting.com");
await page.waitForLoadState('networkidle');
await page.getByRole("heading", { name: "Combination Pliers", exact: true }).click();
await expect(page).toHaveTitle("Combination Pliers - Practice Software Testing - Toolshop - v5.0");
await page.locator('[data-test="add-to-cart"]').click();
await expect(page.locator("[data-test=\"nav-cart\"]")).toHaveText("1");
await page.getByRole('row').filter({ hasText: "Claw Hammer" }).locator("a.btn.btn-danger").click();
await expect(page.getByText("Claw Hammer").filter({ visible: true })).toHaveCount(0);
```

---

## 9. The engine: how the shortlist is built (`Locator.find`)

`Locator(lam=0.01, model_dir=None)` loads the models once (about 2 s). `lam` is the price the cut policy pays per candidate: 0.005 shows more candidates (higher recall), 0.02 fewer.

`find(page, step, max=None, verify=True, max_elements=1500)` does this:

1. **Extract elements from the live page.** `extract.js` runs in the page and returns up to 1,500 elements: interactive ones (links, buttons, inputs, selects, summary, contenteditable, things with an ARIA role, `onclick` or tabindex, icon-only anchors) plus labelled text (headings, labels, legends, table headers, images with alt). For each it records role, name, text, attributes, the card it sits in (for repeated labels like six "Buy Now" buttons), its table row, nearby text, section heading, landmark, and icon.
2. **Find JS-only controls.** Using the Chrome DevTools Protocol (Chromium only, skipped elsewhere), it reads click listeners and marks plain text elements that have a click handler on themselves or up to 3 parents as `clickable`. Listeners on body, html or document are ignored, because React and Angular put one handler there and everything would look clickable.
3. **Describe each element as one line** (`doc`): role, name, text, key attributes (type, placeholder, id, testid, aria-label, href, ...), icon meaning (an "xmark" icon means "remove / delete / close"), class names when nothing else describes it, row, card, near, section, landmark. At most 360 characters.
4. **Rank.** `rank_step` does this:
   - `target_of(step)` (in `steps.py`) turns data-entry steps into their target. "Type pliers in the search box" becomes "search box", "Search for pliers" becomes "search box", "Set the quantity to 2" becomes "quantity". Reason: the value ("pliers") often also appears on the page as a category or hint and would beat the real field.
   - For such steps it scores both the target and the full step, z-scores each, and adds them. Other steps are ranked as written.
   - **Retriever:** embeds the query (with a prefix from the model config) and every element line; scores are cosine similarity. Page embeddings are cached by the page's content, so several steps on the same page do not re-embed.
   - **Reranker:** takes the retriever's top `k` and scores each (step, element) pair.
   - **Fusion:** `z(reranker) + z(retriever)` over the top-k. Elements outside the top-k sink far below.
5. **Cut policy.** A tiny network looks at the sorted reranker scores and decides how many candidates to show, balancing recall against token cost. `max` can cap it.
6. **Ordinals.** "Open the first product" puts the nth item of the page's main repeated list first (the largest group of at least 3 links with distinct names).
7. **Verify every locator on the live page** (`resolve`). Plain locator first (test id, then role plus name, then placeholder, then exact text, then CSS). If it matches 1 element: `"plain"`. Else if the element has a card, try scoping inside the card container filtered by the card's title: `"card-scoped"`. Else, if it matches several, use `.nth(i)`: `"positional (brittle)"`. Otherwise `"unresolved"`.
8. **Make unstable locators stable** (7.7).
9. **Return `Hits`:** a list (best first) where each hit has `rank, score, locator` (JavaScript), `py` (Python), `element`, `matches, strategy, role, name, card, clickable, doc`; plus `hits.prompt` (text for an LLM prompt), `hits.tokens` versus `hits.full_tokens` (shortlist size versus the full page), and `hits.fallback_full_tree` (true means "do not trust this shortlist alone for this step").

Realistic numbers from the README: about 165 tokens versus about 3,382 for the full page, and 40 tokens versus about 3,324 in the agent example.

The same engine works on a Playwright MCP snapshot text (`find(snapshot_text, step)`), and there are async versions (`afind`, `aact`, `aobserve`).

---

## 10. "What changed": `act` and `outcome`

After an action the old way is to send the LLM a new full snapshot. `act(page, hit, action, value, wait_max=3.0, dialog="dismiss")` returns a few lines instead.

Steps inside `act`:
1. Take the page's accessibility snapshot twice, 300 ms apart, before acting. The differences between the two are "noise" (clocks, carousels, tickers). Those positions are ignored later, but messages are never ignored.
2. Start listening for new tabs and browser dialogs.
3. Do the action. Supported: click, dblclick, hover, fill, type, select, check, uncheck, press.
4. Wait for `networkidle` (up to 3 s), then keep polling the page every 0.5 s until the result is settled or 3 s have passed. This is how "No change" is not reported just because the server was slow.
5. Compare before and after with `outcome`, add lines for new tabs and dialogs, and report text that appeared and disappeared again as "Shown briefly (gone now): ...".
6. If nothing changed after a click or key press, it also reads the browser's own form-validation messages ("Please fill out this field.") from invalid fields, because those tooltips are not in the page tree.

The result text is one of:

| After the action | You get |
|---|---|
| A new page (URL differs, ignoring `#`) | `Navigated to a new page.` plus title, URL, main headings, what can be done, and every message on the page |
| Part of the page changed | `Same page. Changes:` and lines starting with `+` added, `-` removed, `~` changed (for example `~ checkbox "Hammer" -> checkbox "Hammer" [checked]`), with the card name for repeated buttons. At most 25 lines, but message lines are never dropped |
| More than 60% of a page with at least 20 elements changed | `Same URL, but most of the page changed (new view).` plus a summary (an SPA route change) |
| Nothing changed | `No change detected within 3 s. If this action submits, pays or deletes something, do not repeat it: check the page ...` |
| A tab or a dialog | `A new tab opened: ...` / `A browser dialog appeared: '...' (it was accepted)` |

**Messages are special.** Alerts, status lines, error, validation and confirmation text (found by a generic regex: error, invalid, required, must, failed, incorrect, locked, expired, success, thank you, "has been saved" and similar, plus alert and status roles) are kept whole (up to 300 characters), never cut by the line cap, never filtered as noise, and always listed in page summaries. Negative test cases depend on the exact text.

This is also the "did my click do anything" signal that `TestRunner` uses in 7.3.

---

## 11. Other parts of 0.2.1

### 11.1 LangGraph agents (`lite_locator.langchain`)
```python
tools = with_lite_locator(await load_mcp_tools(session), lean=True)
agent = create_react_agent(llm, tools, prompt=LOCATOR_HINT + your_prompt, pre_model_hook=snapshot_hook)
```
- Adds a `browser_find_element(step)` tool that returns the shortlist.
- Action tools return the "what changed" text instead of a full snapshot, and the code Playwright MCP records gets stable locators.
- `snapshot_hook` and `trim_snapshots` drop old full snapshots from the conversation so they are not re-read.
- Options: `diffs=False`; `keep={...}` shows the LLM only some tools; `stable_code=False`; `lean=True` drops options a test agent does not need (doubleClick, modifiers, slowly) and makes typing replace the value instead of appending.
- Small safety repairs: a whole candidate line pasted as a `ref` becomes the bare ref (`e225`); a snapshot filename is removed; a made-up selector in a snapshot call is dropped; refs with a frame prefix (`f19e213`) work.
- After 2 failed sign-ins on a page, the action result tells the agent not to try again, because repeated wrong passwords can lock accounts. This was added after a shared demo account was locked.

### 11.2 Your own code
```python
from lite_locator import Locator, act
loc = Locator()
hits = loc.find(page, "Click the product Combination Pliers")
print(act(page, hits[0], "click"))
```

### 11.3 MCP proxy
`lite-locator-mcp` is a command that sits in front of Playwright MCP (default `npx -y @playwright/mcp@0.0.83`; override with `PLAYWRIGHT_MCP`). All Playwright tools remain, `browser_find_element` is added, and actions return changes. Options: `--lam 0.005|0.01|0.02`, `--full-snapshots`, `--lean`. Everything after `--` goes to Playwright MCP. Needs `mcp` 2.3 or newer, so put it in its own venv if something else needs mcp 1.x.

### 11.4 Writing test cases from an exploration (`lite_locator.evidence`)
While an agent explores a site, `Recorder` records, with no LLM calls:
- per page: fields, buttons, amounts, messages;
- every action and what it caused (went to a page, showed a message, the browser blocked the submit, nothing changed);
- which fields were empty when a form was submitted;
- (0.2.1) the Playwright code each action ran, so script writers get real locators.

`probe(tools, recorder)` then re-opens each form the explorer submitted and submits it once per field with that field empty (other fields get the values that worked), so every "is required" message is recorded. Cancel and Back buttons never count as a form's submit. If the form is not there, it replays the recorded path to it first (new in 0.2.1). Clicking a link or card with a search box filled no longer creates junk negatives (0.2.1). `gaps()` lists untried paths.

`observed_cases()` writes one test case per observed message, with its exact text, with no LLM. The LLM writer only adds the rest, and texts it did not see are marked "(not observed)".

README measurement (SauceDemo checkout, 7 acceptance criteria, 6 runs): writer input 6,300 tokens versus 1,600; negative test cases 3.3 versus 6.3. With Qwen3 4B, the conversation-reading writer invented 1 to 8 messages per run that the site never showed; with the record it invented none.

### 11.5 What is new in 0.2.1 specifically
- **`followup_hook(recorder, code=True, max_steps=120, trim=True)`.** For an agent that explores and then, in the same conversation, gets "now write the test cases" or "now write scripts". While exploring it behaves like `snapshot_hook`. From the first instruction after the agent has acted, every LLM call receives only: the first task, the library's compact record (frozen when the follow-up begins), and the messages since that instruction. Because the record is frozen, every writing call starts with the same text, so provider prompt caches (OpenAI, Azure, Gemini, Claude) hit. `trim=False` keeps the history append-only for caching providers. Measured with Qwen3 4B, writer input per call: SauceDemo 6.4k to 2.5k; Toolshop 7.8k to 2.5k. At work (GPT-5.4), exploration tokens were cut 34%, but writing stayed 200 to 260k tokens before this hook, because every writing call re-read the exploration.
- **Angular / React fixes** found on practicesoftwaretesting.com: frame-prefixed refs; results that appear on the same page (search results, counts, totals, a cart badge going 1 to 2, a ticked filter) were wrongly recorded as "no change"; error messages in a plain `div` with no alert role ("Invalid email or password") were dropped; once a popup opened a second tab, every response started with the whole tab list, and now it is one line.
- **Negative-test fixes** as listed above, plus the 2-failed-sign-ins guard.
- Checked with unit tests for each fix and the hook, plus Qwen3 4B runs. The changelog says the live-site check for the writing results was not yet done at release.

---

## 12. A traced example

Case: `Type pliers in the search box`, then `Click the search button`, then `Verify the text "Searched for: pliers" is shown`. This is an illustration of the logic above, not a captured run.

1. **Plan.** One call returns three steps (`type` with target "search box", `click` with target "search button", `verify_text` with value "Searched for: pliers"). The runner replaces the model's copied value with the case's own text and sets queries.
2. **Step 1, type.** `find` ranks with `target_of` = "search box". The `FIT` filter keeps only textbox, searchbox, spinbutton and combobox elements. The top hit leads by more than `margin` and matches exactly one element, so `chosen_by = "library"`. It fills "pliers". The result might be `Same page. Changes: ~ searchbox ...`. Script line: `await page.getByPlaceholder("Search", {exact: true}).fill("pliers");` (or whichever locator is stable).
3. **Step 2, click.** The shortlist might hold a button "Search" and a heading "Searched for". The named-word guard and the score lead decide. If both are close, the LLM gets a short numbered list and replies "1". The click navigates or changes the list. The runner adds a title or badge wait.
4. **Step 3, verify.** Code polls for the visible text. It passes, or fails with `text not visible: ...`. No LLM call.
5. **Total LLM use:** 1 plan call, plus 0 to a few choose calls. This is how a case costs about 1,000 tokens.

---

## 13. Limits (from the README, plus what the code shows)

- Checks over a whole page or list (counts, "all items", sorted order): `TestRunner` checks texts, URLs and single values. An agent should use `browser_snapshot` for these.
- The right element is outside the shortlist for roughly 10 to 18% of hard steps. `TestRunner` then fails the step, and the healer (`strict=True`) retries with the LLM choosing.
- English pages only (the models are English).
- Visual-only changes (colours, canvas charts) are invisible in accessibility snapshots.
- The click-listener signal for JS-only controls needs Chromium (CDP).
- `TestRunner` cannot invent data the case does not give ("log in with valid credentials"). Put the data in the test case.
- Test cases still need a human review: a wrong expectation in a case is reported as a failure, as it should be.
- Generated scripts are JavaScript (Playwright Test), even though the runner is Python. The `py` field on hits gives Python locators for your own code.
- Shortlist locators for Python pages use the sync API in `TestRunner`; the async versions exist for `Locator` and `act` only.

---

## 14. Measured results (author's, from the README)

| Suite | Passed | Scripts passing `npx playwright test` |
|---|---|---|
| 34 written test cases for one user story (practicesoftwaretesting.com) | 33 to 34 of 34 across runs | all passing cases |
| 16 messy test cases (demoblaze.com; one has no test data on purpose) | 13 of 16 (13 of the 15 that can pass) | all passing cases but one |

About 1,000 LLM tokens per test case (about $0.004 at GPT-5.4 prices; about $0.15 for a 34-case story), against about 75,000 for an agent loop.

Release checks (`ci/check.sh`): ruff lint, bandit security scan, secrets scan, pip-audit, package build and metadata checks, tests on local pages in three environments (proxy with mcp 2.x, LangChain with the latest adapters, and next to mcp 1.3), and a ranking quality gate against a recorded baseline. `ci/publish.sh` uploads only an all-green report for the current commit.

---

## 15. Cheat sheet

- **Plan once** with the LLM. **Find and act** with small local models. **Ask the LLM** only when unsure.
- The library acts alone when: the element's own title equals the target and appears in the step, or the top match fits the action, contains the named words, is unique on the page, and leads the second by `margin`.
- A click that changes nothing goes back to the LLM once. A verify mismatch goes back to the LLM once.
- Action fails: the run stops. Verify fails: the run goes on.
- Locators in the script are re-described by label, card heading, table row or text, and kept only if they match exactly one element. Positional ones stay only when the step asks for a position.
- Scripts wait on what the action changed (title, badge, popup).
- A failed case becomes `test.fixme`, never a passing script.
- Use `strict=True` to re-run a failed case.
