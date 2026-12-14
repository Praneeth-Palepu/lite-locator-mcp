# lite-locator-mcp

Runs manual test cases on any website and writes Playwright scripts, at a fraction of the LLM cost of an agent. Small
local models (CPU, inside the package) find the page elements for each test step, so the LLM gets a short list instead
of whole pages, and every passing run's script is run on its own before it counts.

## Latest results (0.3.3, December 2026)

0.3.3 against 0.3.2 on the same LLM, 3 clean runs per version per site (a new process and browser each run, nothing
carried over), a pass only when the final script passes on its own in plain Playwright
([details](#new-in-033-fewer-llm-calls-the-script-is-the-check-cost-in-usd)):

| Site | Version | Passed | Average time | LLM calls per case | Input tokens per case |
|---|---|---|---|---|---|
| bstackdemo.com (new to both: filter, cart, sign-in dropdowns, checkout) | 0.3.2 | 2 / 3 | 744 s | 34 | 61k |
| | **0.3.3** | **3 / 3** | **676 s** | **32** | **61k** |
| coffee-cart.app (seen before: cart, promotion pop-up, quantity, checkout) | 0.3.2 | 3 / 3 | 235 s | 21 | 31k |
| | **0.3.3** | **3 / 3** | **213 s** | **15** | **25k** |

0.3.3 passed every run (6 / 6 against 5 / 6) and was about 9% faster on both sites, with a third fewer element
questions to the LLM on the familiar site. Three runs per site is small: the LLM's own run-to-run spread (94 s to 273 s
for the same version and case) is larger than the speed gain, so treat it as "no worse, likely a little faster".
Earlier comparison with Playwright's own Test Agents (0.3.2): [below](#new-in-032-the-script-is-the-result-the-model-is-followed-runs-can-remember).

## What it does

- **Runs manual test cases and writes the Playwright tests.** Give it test cases as your team writes them ("Steps |
  Expected Result" rows with preconditions, Gherkin, one-line prose, jargon such as PLP / PDP / ATC). One LLM call
  plans each case; the library finds and acts on the elements itself and asks the LLM a short question only when it
  is unsure. Preconditions become setup steps, a sentence with several actions becomes single steps, dialogs and menus
  the case doesn't mention are opened first, browser popups are checked, and "any item" means the first one listed.
- **Few LLM tokens per test case:** 10k–15k input tokens for a 7–10 step shop flow in 0.3.2 (against 0.5M–1.3M
  for Playwright's Test Agents); on short cases with a small model, about 1,000 (earlier measurement, 0.2.x).
- **Generated tests that keep passing.** No database IDs or positional CSS in the scripts: elements are located by
  label, card heading, table row or text, only when that matches exactly one element. Scripts wait for what the app
  changed (new page title, a badge going from 1 to 2, a popup) and pass with parallel workers. A test case that fails
  never produces a passing script: it is written as `test.fixme` with the failing step.
- **Works with small local models.** Measured with a 4B model on a laptop CPU/GPU (0.2.x):

| Test suite | Passed | Generated scripts passing `npx playwright test` |
|---|---|---|
| 34 written test cases for one user story (practicesoftwaretesting.com: search, filters, sorting, product page, quantity, cart) | 33–34 / 34 across runs | all passing cases |
| 16 messy test cases on another site (demoblaze.com: step/expected rows, prose, Gherkin, jargon; one has no test data on purpose) | 13 / 16 (13 of the 15 that can pass) | all passing cases but one |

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
#   34/34 test cases passed; scripts in specs/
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
the model's copy of it. Step types: open, click, type, type_keys, select, check, uncheck, press, back, hover, scroll, upload, drag, wait,
switch_tab, close_tab, save, and the checks verify text / absent / URL / value / count.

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

### New in 0.3.2: the script is the result, the model is followed, runs can remember

- **A run passes only when its script passes.** After a run passes in the browser, the exported Playwright script is
  run on its own in a new browser (`script_check`, default `"auto"`: when Node can load `@playwright/test` in the current
  folder, or give the folder). If it fails, the model gets the script and its exact error and plans once more; if that
  script fails too, the run fails with the error. Without Node the result says the script was not checked.
- **The runner follows the model's repairs as written:** no rewording, no dropped steps, its page addresses kept, a
  numbered element (`"element": N`) used as named. The one thing still refused is a check that would expect something
  other than the case states ("not there" never becomes "there").
- **A field's place is not its name.** "City field of the Billing Address form" finds the City field: the form it is
  in no longer has to be part of the field's own name, so the model is not asked about every field of a form.
- **No waiting for a network that never goes idle after a click.** An action waits for a new document (when it
  navigates) and then for the page's own change, not for "network idle", which shops with analytics and ads never reach.
- **Live reasoning:** `TestRunner(..., narrate=True)` prints each failed step, what the model concluded and what it will
  do and why (or pass a function); the same lines go to `progress` as `{"kind": "reason"}` events.
- **Memory per site (opt-in):** `TestRunner(..., memory=True)` keeps, in `~/.lite_locator/memory/<host>.json`, what passed
  runs learned: the element each kind of step took, elements proved wrong, repairs that held. The next case on that site
  takes a remembered element without asking the model, but only when it is among the matches for the step's own words;
  a kind of step that took different elements is never answered from memory, and a
  remembered element that fails is forgotten at once and the step done the normal way. Failed runs are never saved.
- **Fresh sign-up data** on every restart, replay and script run, the same length as the case's (site length limits
  hold); **check only what the case says** (no invented checks; per-run numbers are checked as shown, not as a value).

**Measured against Playwright's own Test Agents** (0.3.2, December 2026). Five cases on three sites none of the tools had
seen (register → order → order history; filter → cart → checkout with billing form; same-name products, quantity,
guest checkout; sort, add, remove). Every tool on the same LLM. Playwright: its official generator and healer agents
(`npx playwright init-agents`) with its test MCP server, each agent with only its own instructions, a 15 s
action timeout. Pass = the final script passes on its own in plain Playwright, for every tool.

| | lite-locator 0.3.2 | Playwright Test Agents | lite-locator 0.3.1 |
|---|---|---|---|
| Cases passed | 4 / 5 | 5 / 5 | 2 / 5 |
| Model cost per case (USD-equivalent at the LLM's API prices) | 0.05–0.28 (mostly ~0.05) | 0.16–0.43 | 0.03–0.34 |
| Input tokens per case | 10k–55k | 0.5M–1.3M (about 95% cache reads) | 4k–61k |
| Time per case | 101–435 s | 69–143 s | 88–763 s |

Honestly: Playwright's agents passed one case more (5 vs 4) and are faster per case; lite-locator costs about a fifth
to a seventh as much per case. In the one lite-locator failure (a shop cart) the card's "Add to cart" was not among the
candidates and the runner overruled two correct repairs; the address and absence-check changes above remove those two
vetoes (the missing candidate is still open). They were written after this run and are not measured yet, nor is the
waiting change. These are moderate
e-commerce flows; iframes, date pickers, big tables and 15+ step flows are not in this set yet.

Repairs that learn (0.3.0): when a step fails, the planner gets the evidence (steps done with their code, the error, the numbered matching elements, frames, what the last action changed, popups, and what earlier rounds concluded) and picks one of three moves: `retarget` (right step, wrong element: it names the numbered one), `steps` (rewrite the step or add what the case leaves out) or `fail` (the page does not do what the case says). A repaired click that changes nothing counts as failed, wrong elements stay banned, `replan` defaults to 4 per case, and if the run still fails it restarts once from step 1 in a fresh browser with the full diagnosis (`restart=True`). A healed run is replayed to check its script. Checks that cannot be answered honestly ("non-Tokyo rows") fail with the reason instead of counting something else. Measured with a Haiku planner on unseen sites: short and medium flows 4/6, 3/4, 3/3 and 6/6 against 0.2.5 at 1/6, 2/4, 0/3 and 3/6; long complex flows on new sites pass about 1 in 5, so treat them as assisted.

More general on real sites (0.2.4): checked on 8 real sites, with short cases and one strong model (0.2.5 adds the checks for longer cases and small planner models, see CHANGELOG) by replaying every exported script in plain Playwright.
Bookshop, to-do app, practice site and Python docs passed 12 of 12 runs (0.2.3: 1 of 7); on four unseen sites a data
table and frames / alerts / windows passed 6 of 6, Spanish docs 2 of 3, and a vague hotel-booking flow 0 of 3 (it fails
honestly: a planner-guessed expectation the page does not show now fails instead of being skipped). New: `dblclick`,
checkbox and dropdown state checks, styled / unnamed checkboxes, rich-text editors, framesets, loosened locators when
icon glyphs change a name. Known limits: English-only word lists, Chromium only, vague multi-page and long complex flows (about 1 in 5 pass on new sites).

Healing and vague cases (0.2.3): the runner heals itself with a budget, not an agent loop. A wrong click that changed the
page is undone (`backtrack=1`, the last 3 clicks are checkpoints), an element behind a collapsed menu is reached with
one reasoning call (the planner model), and `replan=2` rewrites the rest of the case from the current page. Pass
`base_url="https://shop.example"` when the case says "go to the shop" without an address; `fill_form` fills "the
address details" with realistic values; values the test case never gave are not asserted. `res.events` lists every
recovery, `runner.unverified` the clicks accepted without proof. Clicks fail after `action_timeout` (10 s).

More complex cases (0.2.2):

- **Beyond clicks and typing:** `hover` (menus that open on hover), `scroll` (to an element, or down / up / top /
  bottom), `upload` (file inputs, also hidden ones), `drag` (an element onto another), `wait` (seconds, or until a text
  is shown), `type_keys` (real key presses, for autocomplete and masked fields), `select` by option text, value or
  position ("2nd option"), also in dropdowns built from divs, and `verify_count` ("5 rows", "at least 3 buttons").
- **Tabs, frames, shadow DOM:** a click that opens a tab is followed and the script continues on it (`switch_tab`,
  `close_tab` go between tabs); elements inside iframes (nested too) and open shadow DOM are found, acted on and
  checked, and the script uses `frameLocator`.
- **Values and flow:** `save` keeps what the page shows (an order number) and later steps use it as `{name}`, kept as a
  variable in the script. A step can carry `times: N`, `optional: true` (never fails the run) or `if_text: "..."`
  (only when that text is shown). `TestRunner(llm, replan=2)` (the default) lets the planner rewrite the remaining steps (up to twice) after a
  failed action (one more LLM call, with a summary of the page).
- **Stricter checks:** a text check prefers an element that is exactly that text; "is not listed" waits until the page
  has stopped loading and is still absent half a second later; the right element is looked for over a wider list
  before a step fails; `TestRunner(llm, settle=6)` waits longer before reporting "no change" on slow servers.
- **Sturdier scripts without test ids:** waits on elements with a plain id, on the message an action showed, and on
  the address when a page has no usable title.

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

- Checks over a whole page or list ("all items", sorted order): TestRunner checks texts, URLs, single values and
  counts; an agent should use `browser_snapshot` for the rest (the hint says so).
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
