# lite-locator-mcp

Runs manual test cases on any website and writes Playwright scripts, at a fraction of the LLM cost of an agent. Small
local models (CPU, inside the package) find the page elements for each test step, so the LLM gets a short list instead
of whole pages, and every passing run's script is run on its own before it counts.

## Status (0.3.7, December 2026)

**What a pass means:** the case ran in a real browser *and* the exported Playwright script then passed on its own in a
new browser. A case that fails is exported as `test.fixme` with the failing step, never as a passing script.

**Latest A/B benchmark** (0.3.3 against 0.3.2, the same LLM, 3 clean runs per version per site, a new process and
browser each run):

| Site | Version | Passed | Average time | LLM calls per case | Input tokens per case |
|---|---|---|---|---|---|
| bstackdemo.com (new to both: filter, cart, sign-in dropdowns, checkout) | 0.3.2 | 2 / 3 | 744 s | 34 | 61k |
| | **0.3.3** | **3 / 3** | **676 s** | **32** | **61k** |
| coffee-cart.app (cart, promotion pop-up, quantity, checkout) | 0.3.2 | 3 / 3 | 235 s | 21 | 31k |
| | **0.3.3** | **3 / 3** | **213 s** | **15** | **25k** |

Three runs per site is a small sample: the LLM's own run-to-run spread is larger than the speed gain, so read it as
"no worse, likely a little faster". 0.3.4 to 0.3.7 change what a run checks, how it repairs and how the script reads,
not how it finds elements; they have not been through a new A/B benchmark yet.

**What 0.3.4 to 0.3.7 fixed** (found by checking each generated script against its test case):

| Release | Before | Now |
|---|---|---|
| 0.3.4 | A repair that rewrote the remaining steps could stop early, and the run passed without the rest of the case (a pop-ups case passed without its last 8 steps) | The case's later steps are kept and run |
| 0.3.4 | "type Asha in the pop-up, then accept it" typed `Asha in the pop-up,`; "cancel the pop-up" accepted it | `Asha`; dismissed |
| 0.3.5 | An expected result no fixed check fits was squeezed into a weaker one ("every product shown is a hammer" became "at least 1 product is shown") | The model writes a check for the real page, exported as plain Playwright code |
| 0.3.6 | A pop-up drawn inside the page ("decline the offer") was taken for a browser dialog, so its button was never clicked | Decided by what the click did: a browser dialog is answered, an in-page pop-up is clicked |
| 0.3.6 | "The first row is Bach, Frank" was exported as a block of page code a reviewer could not read | `await expect(page.locator(...)).toHaveText('Bach')` lines; code only for conditions that need it |
| 0.3.6 | A hover target was located through its hidden caption, the very text the test expects to appear (`filter({ hasText: "name: user1" })`) | Only visible text names an element's card, so nothing is found through the expected result |
| 0.3.6 | "Decline the offer if it is shown" was checked once, before the action that brings the offer, and then never again | The step keeps watching through the next few actions and runs when the offer appears |
| 0.3.7 | A case that opened an app page directly (the app showed "undefined Insurance") failed after 20 LLM calls: the repair guessed a skipped step and redid passed steps in a loop | A second redo of the same passed steps stops the run; a failed repair gets the page's text and a screenshot read; a "check the case" finding is kept when its quote is on the page |
| 0.3.7 | Styled radio buttons and checkboxes (a drawn box over the input) each cost a repair call | Set directly, with no LLM call, and written to the script the same way |

**0.3.5 to 0.3.7 on live sites** (one run each, small hosted model):

| Case | Result | What was checked |
|---|---|---|
| 0.3.7, sampleapp.tricentis.com: a car insurance quote over 4 pages (vehicle, insurant, product data, price table) | passed, USD 0.019, 24 LLM calls | the price table's plans; 3 styled radio buttons and checkboxes set without an LLM call; the script passed on its own |
| 0.3.7 regression: 6 cases that passed on 0.3.6 (coffee-cart, saucedemo, todomvc, practicesoftwaretesting, books.toscrape, the-internet) | 6 of 6 passed | every exported script passed on its own |
| 0.3.6, the-internet.herokuapp.com: sort a table twice, hover the first picture, press Tab (11 steps) | passed, USD 0.0155 | first row "Bach, Frank" then "Smith, John" as plain `toHaveText` lines; the hover locates the first picture by position, not by its hidden caption |
| practicesoftwaretesting.com: filter by Hammer, sort by price, add the cheapest to the cart (9 steps) | passed, 87 s, 6 LLM calls | "every product shown is a hammer" on all 7 visible products; price and Add to cart on the product page; cart line with quantity 1 |
| books.toscrape.com (new site): open Travel, 3 expected results | passed, 141 s, 4 LLM calls | "every book listed shows a price in pounds and a star rating" and "has an Add to basket button" on all 11 books |

**Release checks for every version:** about 415 tests on local test pages, in three environments, plus lint, security
and dependency scans and a ranking quality gate (see [Development and release checks](#development-and-release-checks)).

**Known limits today:** long flows on sites it has never seen still fail often; custom dropdowns (react-select style)
cost several repairs; English pages only; Chromium only. More under [Limits](#limits).

## What it does

- **Runs manual test cases and writes the Playwright tests.** Give it test cases as your team writes them ("Steps |
  Expected Result" rows with preconditions, Gherkin, one-line prose, jargon such as PLP / PDP / ATC). One LLM call
  plans each case; the library finds and acts on the elements itself and asks the LLM a short question only when it
  is unsure. Preconditions become setup steps, a sentence with several actions becomes single steps, dialogs and menus
  the case doesn't mention are opened first, browser popups are checked, and "any item" means the first one listed.
- **Checks any expected result.** Text shown or gone, a URL, a field's value, a count, and, since 0.3.5, anything else
  the page's data can answer ("every result is a hammer", "sorted by price", "the total is the sum of the lines"): the
  model writes that check for the real page and it goes into the script as plain code. What only the rendering shows
  (a colour, a layout) uses `toMatchVisualExpectation`.
- **Few LLM tokens per test case:** 25k–60k input tokens for a 7–10 step shop flow with a hosted model (0.3.3), against
  0.5M–1.3M for Playwright's own Test Agents on similar flows (0.3.2 comparison below). The cost of each case is
  reported in USD (`result.usd`).
- **Generated tests that keep passing.** No database IDs or positional CSS in the scripts: elements are located by
  label, card heading, table row or text, only when that matches exactly one element. Scripts wait for what the app
  changed (new page title, a badge going from 1 to 2, a popup) and pass with parallel workers.
- **Works with small local models** (a 4B model on a laptop; measured on earlier versions, see the CHANGELOG).
- **Writes test cases from an exploration with fewer tokens and every negative path.** While an agent explores, the
  library records pages, fields, actions and the exact messages they caused (no LLM calls), then tries each required
  field left empty by itself. The writer reads that record (~1,600 tokens) instead of the whole conversation, and the
  cases for each observed message are written by the library. See [section 5](#5-writing-test-cases-from-an-exploration-lite_locatorevidence).
- **Finds elements for LLM agents too.** For an existing LangGraph / Playwright MCP agent: a short list of candidate
  elements (40–150 tokens) instead of the whole page (2,000–12,000), what changed after an action instead of a new
  snapshot, and stable locators in the code Playwright MCP records. Icon-only buttons (✕, 🗑, +) are found by icon
  and table row.

Runs on CPU, no GPU and no PyTorch; the int8 ONNX models are inside the package and nothing is downloaded at runtime.

## Install

| You use | Install | Notes |
|---|---|---|
| `TestRunner` or your own Python code with a Playwright page | `pip install lite-locator-mcp playwright` | then `python -m playwright install chromium` |
| LangChain / LangGraph with `langchain-mcp-adapters` | `pip install lite-locator-mcp` | Works with any `mcp` 1.x (tested with 1.3). **Don't add `[mcp]`**: `langchain-mcp-adapters` needs mcp 1.x. |
| An MCP client (Claude Code, Cursor, Copilot) | `pip install "lite-locator-mcp[mcp]"` | The proxy needs mcp ≥ 2.3; put it in its own venv if something else needs mcp 1.x. |

Python 3.10+. Node 18+ for Playwright MCP and for running the generated `.spec.js` files. On Windows, `onnxruntime`
needs the Microsoft Visual C++ 2015–2022 runtime (usually already installed).

## 1. Run manual test cases and get Playwright scripts (`TestRunner`)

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

print(result.passed)          # True
for s in result.log:          # one entry per step: what was done, and who chose the element
    print(s["ok"], s["chosen_by"], s["step"])
print(result.usage)           # LLM calls and tokens: {'plan': {'calls': 1, ...}, 'choose': {...}}
print(result.usd)             # the case's model cost in USD (None if the model has no price)
open("search.spec.js", "w").write(result.spec("Search shows matching products"))
```

A whole suite from the command line ([`examples/run_test_cases.py`](examples/run_test_cases.py)): runs every case,
re-runs failures with the LLM choosing every element (the healer), writes one `.spec.js` per case, runs them with
Playwright Test and prints the token usage.

```bash
python examples/run_test_cases.py --cases cases.txt --out specs/ --check-scripts
# TC01 PASS  Search by name shows matching products
# ...
# LLM usage
#   run     53 calls    18,410 input    4,732 output tokens
#   heal    15 calls     4,003 input      351 output tokens
#   N/N test cases passed; scripts in specs/
```

A generated script (cart, two products, delete one; note the waits and the row-scoped icon button):

```js
await page.goto("https://practicesoftwaretesting.com");
await page.waitForLoadState('networkidle');
await page.getByRole("heading", { name: "Combination Pliers", exact: true }).click();
await expect(page).toHaveTitle("Combination Pliers - Practice Software Testing - Toolshop - v5.0");
await page.locator('[data-test="add-to-cart"]').click();
await expect(page.locator("[data-test=\"nav-cart\"]")).toHaveText("1");
// ... second product, open the cart ...
await page.getByRole('row').filter({ hasText: "Claw Hammer" }).locator("a.btn.btn-danger").click();
await expect(page.getByText("Claw Hammer").filter({ visible: true })).toHaveCount(0);
```

The test case can be in any format your team uses (step / expected rows, Gherkin, prose). What it can't do: invent
data the case doesn't give ("log in with valid credentials"), so put the data in the test case.

Quality guards: the library acts alone only when its top match is clearly ahead, fits the action (type → a text box)
and is unique, or when the element's own title is exactly what the step names ("Claw Hammer", not "Claw Hammer with
Shock Reduction Grip"); a click that changes nothing goes back to the LLM; verify steps are checked in the browser by
code, and a value mismatch is shown to the LLM before the step fails; values come from the test case text, not from
the model's copy of it. Step types: open, click, type, type_keys, select, check, uncheck, press, back, hover, scroll,
upload, drag, wait, switch_tab, close_tab, save, fill_form, and the checks verify text / absent / URL / value / count /
condition (any other expected result, see 0.3.5 below).

Useful options: `base_url=` (the site when a case says "go to the shop"), `replan=` (repairs per case, default 4),
`restart=` (start over once in a fresh browser after failed repairs), `script_check=` (run the exported script on its
own; default when Node is present), `narrate=True` (print the model's reasoning), `memory=True` (remember elements per
site), `vision=` (a model that reads screenshots, for visual expectations), `prices=` (USD prices for models the built-in
table does not know). A step may carry `times: N`, `optional: true` or `if_text: "..."`, and `save` keeps a value the
page shows (an order number) for later steps as `{name}`.

### New in 0.3.6: in-page pop-ups, readable checks, no locating by the expected result

- **In-page pop-ups:** a step that answers a pop-up ("decline the offer") stays in the plan. If the click before it
  opened a browser dialog, that dialog is answered and the step has nothing left to do; if the pop-up is part of the
  page, the step clicks its button. What happened on the page decides, not words in the step.
- **Readable checks:** when an expected result is "these elements show these texts", the model answers with selector +
  text pairs, checked on the page and exported as plain `toHaveText` lines. Fewer output tokens than a written check.
- **No locating by the expected result:** only text a user can see names the card that scopes a repeated element, so a
  caption that appears on hover is never used to find the element hovered.
- **Pop-ups that come later:** a step that runs only if a text is shown keeps watching through the next few actions
  (up to the next check), so an offer that appears with the third item is still declined.
- A check a repair asks for twice in a row is written once.

### New in 0.3.5: any expected result can be checked

- **Expected results the fixed checks cannot express** ("every product shown is a hammer", "sorted by price", "the total
  is the sum of the lines") are no longer squeezed into a weaker check. The planner says what each check proves; for the
  rest the model writes a check that runs on the real page and goes into the script as plain Playwright code, so the
  script still needs no model. A check that looked at nothing fails.
- **`toMatchVisualExpectation(sentence)`** for what only the rendering shows (a colour, a layout, an image): judged from a
  screenshot by a model that reads pictures, cached per screenshot, unsure = fail. Only scripts with such a step need a
  model key.

### New in 0.3.4: no silent shortening, cleaner pop-up answers

- **A repair can no longer drop the rest of the case.** If a repair rewrites the remaining steps and stops early, the
  case's later steps are kept and still run, so a run cannot pass without doing the whole case.
- **Pop-up answers:** "type Asha in the pop-up, then accept it" answers `Asha`; "cancel the pop-up" dismisses it.

### New in 0.3.3: fewer LLM calls, the script is the check, cost in USD

- **The exported script replaces the replay.** When Node is present (`script_check`), a passing run's script is run on its
  own straight away instead of first replaying the plan in the browser; the replay runs only as the fallback when that
  script fails, and its script is checked again. One run per case fewer when things go right.
- **Replays and restarts reuse what was chosen.** Each action step keeps the element it was done on; a replay pins those
  elements and keeps the LLM's earlier answers, so it asks the LLM nothing new about elements. A restart after a failure
  pins only elements the step named and that matched one element (never after a failed script, never a healed step).
- **Cost per case in USD.** `result.usage` now counts cached input and cache-write tokens next to input and output, and
  USD per call kind; `result.usd` sums it and `result.cached_share` is the share of input read from the prompt cache.
  Prices for Claude models are built in (`elem_rank/prices.py`, first-party list prices); for any other model pass
  `TestRunner(llm, prices={"model-name": (input, cached_input, cache_write, output)})` in USD per million tokens. A model
  with no price gives `None`, never a guess.
- **Faster ranking (opt-in):** `Locator(per_element=True)` embeds each element on its own and caches it by its text across
  pages, so an element seen before costs nothing and its vector no longer depends on the other elements of the page.
  On 1,500 held-out steps from 388 unseen pages: top-1 0.877 vs 0.881 (difference not significant, p = 0.31), top-5
  0.956 vs 0.954, embedding 7.8x faster. It changes the top pick on about 9% of steps, so it stays off by default.
  Ranking is under 1% of a run's time either way; the speed-up above comes from the fewer LLM calls.
  `TestRunner(llm, locator=Locator(per_element=True))` turns it on (the bench above ran with it on).
- A query's embedding is cached too (it never depends on anything else, so results are unchanged).

### Earlier results

Older releases and what each changed are in the [CHANGELOG](CHANGELOG.md). The one comparison with another tool so
far, kept here because it has not been repeated on a newer version:

**0.3.2 against Playwright's own Test Agents** (December 2026): five cases on three sites none of the tools had seen,
every tool on the same LLM, Playwright's official generator and healer agents (`npx playwright init-agents`), a pass
only when the final script passes on its own.

| | lite-locator 0.3.2 | Playwright Test Agents |
|---|---|---|
| Cases passed | 4 / 5 | 5 / 5 |
| Model cost per case (USD-equivalent at the LLM's API prices) | 0.05–0.28 (mostly ~0.05) | 0.16–0.43 |
| Input tokens per case | 10k–55k | 0.5M–1.3M (about 95% cache reads) |
| Time per case | 101–435 s | 69–143 s |

Playwright's agents passed one case more and were faster per case; lite-locator cost about a fifth to a seventh as
much. These were moderate e-commerce flows; iframes, date pickers, big tables and 15+ step flows were not in the set.

## 2. LangGraph agent with Playwright MCP (three lines change)

```python
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.prebuilt import create_react_agent
from lite_locator.langchain import with_lite_locator, LOCATOR_HINT, snapshot_hook

tools = with_lite_locator(await load_mcp_tools(session), lean=True)   # ★1 find tool, change reports, stable code
agent = create_react_agent(llm, tools,
                           prompt=LOCATOR_HINT + your_prompt,          # ★2 find first; full snapshot only when needed
                           pre_model_hook=snapshot_hook)               # ★3 old full snapshots are not re-read
```

What the LLM then sees (real output, practicesoftwaretesting.com, Playwright MCP 0.0.83):

```
browser_find_element(step="Check the Hammer category filter")
  - checkbox "Hammer" [ref=e213]  (section: By category:)
  - img "Hammer" [ref=e384]  (section: Hammer)
  - heading "Hammer" [ref=e390]  (section: Combination Pliers)
  (3 of 126 elements, ~40 tokens instead of ~3324 for the full page.)

browser_click(target="e213")  ->
  ### Ran Playwright code
  await page.getByLabel("Hammer", { exact: true }).click();      <- Playwright MCP recorded [data-test="category-01M672…"]
  ### Result
  Same page. Changes:
  ~ checkbox "Hammer"  ->  checkbox "Hammer" [checked] [ref=e213]
  - link "Combination Pliers … $14.15"
  ...
```

Options: `diffs=False` keeps the action tools unchanged; `keep={"browser_navigate", "browser_click", ...}` shows the
LLM only those tools (tool definitions are re-sent on every call) while the library still uses the others it needs;
`stable_code=False` keeps Playwright MCP's recorded locators as they are; `lean=True` drops tool options a test agent
doesn't need (`doubleClick`, `modifiers`, `slowly`): fewer tokens per call, and typing replaces a field's value instead
of appending to it. Your Playwright MCP server, its version and flags stay as they are. Full examples:
[`examples/quickstart_langgraph.py`](examples/quickstart_langgraph.py), [`examples/agent_testgen.py`](examples/agent_testgen.py).

## 3. Your own Python code with a Playwright page

```python
from lite_locator import Locator, act

loc = Locator()                                          # loads the models once (~2 s)
hits = loc.find(page, "Click the product Combination Pliers")
hits.prompt        # the shortlist as text for your LLM prompt (it picks one)
hits[0]["py"]      # 'page.locator("a").filter(has=page.get_by_role("heading", name="Combination Pliers", exact=True))'
hits.tokens, hits.full_tokens                            # ~165 vs ~3382

print(act(page, hits[0], "click"))
# Navigated to a new page. Page: Combination Pliers - Practice Software Testing - Toolshop - v5.0  .../product/...
print(act(page, loc.find(page, "Click the Add to cart button")[0], "click"))
# Same page. Changes: + text: 1  + alert "Product added to shopping cart."
```

`act(page, hit, action, value)` actions: `click`, `dblclick`, `hover`, `fill`, `type`, `select`, `check`, `uncheck`,
`press`. Async pages: `await loc.afind(...)`, `await aact(...)`. `to_locator(page, hit)` gives a live Playwright
Locator. Full example: [`examples/quickstart_page.py`](examples/quickstart_page.py).

## 4. MCP client (proxy in front of Playwright MCP)

```json
{"mcpServers": {"playwright": {"command": "lite-locator-mcp", "args": ["--", "--headless", "--isolated"]}}}
```

All Playwright MCP tools stay available; `browser_find_element(step)` is added and actions return what changed.
Arguments after `--` go to Playwright MCP. Options: `--lam 0.005|0.01|0.02` (more / default / fewer candidates),
`--full-snapshots` (actions return Playwright's own full snapshot), `--lean` (start Playwright MCP with
`--snapshot-mode none`). `PLAYWRIGHT_MCP` overrides the child command (default `npx -y @playwright/mcp@0.0.83`).

## 5. Writing test cases from an exploration (`lite_locator.evidence`)

```python
from lite_locator.evidence import Recorder, probe, writer_prompt, parse_cases, merge_cases, check, render

rec = Recorder()
tools = with_lite_locator(await load_mcp_tools(session), lean=True, recorder=rec)   # records as the agent explores
await agent.ainvoke(...)                          # your exploration prompt, as before
await probe(tools, rec)                           # no LLM: each required field left empty, exact message recorded
observed = rec.observed_cases()                   # cases the library writes from what it saw (exact messages)
reply = llm.invoke(writer_prompt(criteria, rec, observed))   # criteria + a compact record, not the conversation
cases = merge_cases(observed, parse_cases(reply.content))
print(check(cases, criteria, rec))                # criteria no case covers; expected texts never seen on the site
print(render(cases, "markdown"))                  # or "csv", "json"
```

- `Recorder` keeps, with no LLM calls: per page its fields, buttons, amounts and messages; every action with what it
  caused (went to a page, showed a message, the browser blocked the submit, nothing changed) and which fields were
  empty when a form was submitted. `rec.pack()` is that record as text.
- `probe` re-opens each form the explorer submitted successfully and submits it once per field with that field empty
  (the other fields get the values that went through), so every "is required" message is in the record even when the
  agent never tried it. Buttons that only leave a form (Cancel, Back, ...) are never treated as its submit button.
  When the form is not there after opening its URL (the session ended, or it is reached by clicking through), the
  recorded path to it is replayed first; `rec.gaps()` lists the untried paths as instructions you can send back to
  the agent instead.
- `observed_cases()` gives one case per observed message (path to it, fields left empty, the exact text), written by
  the library. The writer tags them with criteria and writes only the rest; texts it did not see are marked
  "(not observed)" rather than guessed.

Measured on SauceDemo checkout (7 acceptance criteria, 6 runs, Gemini 3.1 Flash-Lite exploring, Gemini 3 Flash
writing), against a writer that continues the explorer's conversation:

| Per run (average) | Writer re-reads the conversation | `lite_locator.evidence` |
|---|---|---|
| Writer input tokens | 6,300 | 1,600 |
| Writer cost | ₹0.80 | ₹0.64 |
| Negative test cases | 3.3 (the three missing-field checks in one case) | 6.3 (one per field, exact message) |
| Criteria covered | 7 / 7 | 7 / 7 |

With Qwen3 4B the conversation-reading writer also wrote messages the site never showed (1–8 per run, e.g. a wrong
locked-out text); with the record it wrote none. The exploration itself costs the same either way (it is most of the
total here); the saving grows with the size of the conversation the writer would otherwise re-read. Full example:
[`examples/write_test_cases.py`](examples/write_test_cases.py).

### The same agent explores, then writes (test cases or scripts)

If your agent explores and then, in the same conversation, gets "now write the test cases" (or the test scripts),
every writing call would re-read the whole exploration. One hook stops that, and nothing else in your agent changes:

```python
from lite_locator.evidence import Recorder, followup_hook

rec = Recorder()
tools = with_lite_locator(await load_mcp_tools(session), lean=True, recorder=rec)
agent = create_react_agent(llm, tools, pre_model_hook=followup_hook(rec))   # instead of snapshot_hook
# 1st message: explore ...  2nd message: "now write the test cases" / "now write pytest-playwright scripts"
```

- **While exploring**, the hook behaves exactly like `snapshot_hook`.
- **From the first instruction after the agent has acted**, each LLM call gets three things instead of the whole
  exploration:
  - the first task;
  - the compact record (pages, actions and what they caused, exact messages, and the Playwright code each action
    ran, i.e. its locators);
  - the messages since that instruction.
- **Your agent still writes the cases or scripts.** The library only decides what goes into the calls.
- **Prompt caching:** the record is frozen when the follow-up begins, so every writing call starts with the same text
  and provider prompt caches hit. Pass `trim=False` to keep the exploration history append-only too.

Measured with Qwen3 4B on the same explorations (one writing call each):

| Writer input per call | Re-reads the exploration | `followup_hook` |
|---|---|---|
| SauceDemo, test cases / test scripts | 6.4k / 6.4k | 2.5k / 2.5k |
| Toolshop, test cases / test scripts | 7.8k / 7.8k | 2.5k / 2.5k |

An agent that makes many writing calls pays this on every one of them.

## How "what changed" behaves

| After the action | The LLM gets |
|---|---|
| A new page | `Navigated to a new page.` + title, URL, main headings, what can be done there, and every message on it (`Message: Invalid username or password`) |
| Part of the page changed | `Same page. Changes:` + `+` added, `-` removed, `~` changed elements, with the card (product) for repeated buttons |
| Nothing changed, even after waiting up to 3 s for slow responses | `No change detected within 3 s. If this action submits, pays or deletes something, do not repeat it: check the page with browser_snapshot first.` |
| A new tab or a browser dialog | `A new tab opened: …` / `A browser dialog appeared: '…' (it was dismissed)`; `act(..., dialog="accept")` to accept |
| A submit blocked by the browser's built-in validation | `No change detected …` + the browser's own message per field (`"Email": Please fill out this field.`), read with `browser_evaluate`; without it (Playwright MCP 0.0.29) a hint that validation may have blocked it |
| A message that appeared and went away while the page settled (toast) | `Shown briefly (gone now): Draft saved` |

Changes that happen by themselves (tickers, carousels, timers) are filtered out: the page is compared with itself just
before the action.

Messages (alerts, status lines, error / validation / confirmation texts) are never dropped, so negative test cases
can be written from them: they are kept whole, they are exempt from the change-line cap and the ticker filter, page
summaries list them, and `trim_snapshots` keeps the messages of the snapshots it removes.

## Limits

- Expected results only the rendering shows (a colour, a layout, an image) need a model that reads screenshots
  (`vision=` during the run, an API key for `toMatchVisualExpectation` when the script runs); without one such a step
  fails and says why.
- Long flows on sites the tool has never seen still fail often; custom dropdowns (react-select style) cost several
  repairs.
- The right element is outside the shortlist for roughly 10–18% of hard steps; TestRunner then fails the step (the
  healer retries with the LLM choosing), an agent takes the full snapshot.
- English pages only (the models are English). Closed shadow roots and iframes that Playwright cannot reach are not
  searched. Loops are written out step by step (`times`), not as a loop in the script.
- Visual-only changes (colours, canvas charts) are invisible in accessibility snapshots.
- Test cases still need a human review: a wrong expectation in a test case is reported as a failure, as it should be.

## Development and release checks

Every change is recorded in [CHANGELOG.md](CHANGELOG.md) (what, why, how it was checked). `ci/check.sh` runs lint
(ruff), a security scan (bandit), a secrets scan, a dependency vulnerability audit (pip-audit), the package build and
metadata checks, the test suite on local test pages in three environments (proxy with mcp 2.x, LangChain with the
latest adapters, and next to mcp 1.3), and a ranking quality gate against a recorded baseline. The report goes to
`ci/reports/<version>.md`; `ci/publish.sh` uploads only an all-green report of the current commit.

The training code (data collection, model training and evaluation) is not part of this repository; the package
ships the trained models.

## Credits and licences

- Code: MIT (see LICENSE).
- Retriever fine-tuned from [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) (MIT).
- Reranker fine-tuned from [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) (Apache-2.0).
- Training data includes [Mind2Web](https://osu-nlp-group.github.io/Mind2Web/) (Deng et al., 2023, CC BY 4.0) and
  pages from public websites.
