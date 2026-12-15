# Changelog: lite-locator-mcp

Every release: what changed, why, and how it was checked. Reports with the full check output are in `ci/reports/`.

## 0.3.7 (2026-12-15)
**Why:** a live run on an insurance quote form failed after 20 LLM calls without naming the cause. The case opened the
app page directly, so the app never learned which product was being quoted (the breadcrumb read "undefined
Insurance") and the price table never appeared. The repair model saw only the page's elements, not its plain text, and
trusted the case, so it guessed a skipped step, went back to redo steps that had passed, and looped. Styled radio
buttons and checkboxes had also used up most of the repair budget before the run got that far. No site and no word
list is involved in any fix.
- **A look at the page when a repair fails.** When a step a repair wrote fails, or a step fails again after a repair,
  the repair prompt also gets the page's visible text, and (with `vision=`) what a screenshot shows, at most twice a
  run. Text that is not an element (a breadcrumb, a status line) is where a wrong starting point shows.
- **A repair loop stops.** When a second repair redoes the same steps that already passed with a visible effect, the
  run stops with "stopped: a second repair redoes steps that already passed; the case or its setup is likely wrong".
  A step that passed with no visible effect does not count, and a restart from the first step is not a redo.
- **"Check the case" findings.** The repair model may answer `case_issue`: the case cannot work as written on this
  site (its starting point or setup is wrong). It is kept in `Result.case_issues` only when a phrase it quotes is on
  the page; otherwise it is dropped with an event. The case is never changed for it, and the run still fails.
- **Styled checkboxes and radios without an LLM call.** When a drawn box covers the real input, the runner sets the
  input with a click event and keeps it only if the input then holds the wanted state. The script writes it the same
  way, under an `isChecked()` guard.
- **The repair prompt no longer cuts the case mid-sentence.** The remaining steps are given whole, up to about 4,000
  characters, then "... and N more step(s)". At 1,500 characters a long case was cut inside a step, and the model
  reported the case as cut off.

**Checked:** the full suite (about 425 tests) and lint; 6 cases that passed before on a small hosted model (Haiku),
run again in Locator Studio: all passed and every exported script passed on its own; the insurance case with the
corrected start passed (USD 0.019).

## 0.3.6 (2026-12-14)
**Why:** reviewing generated scripts against their cases found three generic gaps. An offer pop-up drawn in the page was
handled as a browser dialog and never clicked, so a coffee-cart run did not decline the offer. A sort check was exported
as a page.evaluate one-liner a reviewer could not read. And a hover target was located through its hidden caption
(`div.figure` filtered by `hasText: "name: user1"`), which is the very text the case expects to appear after the hover.
No word list and no site is involved in any fix; the token cost of a run does not grow.
- **In-page pop-ups vs browser dialogs, decided by what happened.** The planner's "accept / dismiss / decline the
  pop-up" steps are still folded into the click that opens a dialog (the click answers it), but they now stay in the
  plan, marked. If that click really opened a browser dialog, the step is done ("answered in the browser dialog ...").
  If not, the pop-up is part of the page and the step runs as a normal click on its button. No extra LLM call.
- **Readable checks.** The check prompt (`verify_condition`) offers a second answer form: `{"kind": "texts", "checks":
  [{css, text}]}` for "these elements show these texts". Each selector must match exactly one visible element showing
  exactly that text (polled; otherwise the model is told what it matched, as for code checks). It is exported as plain
  `await expect(page.locator(css)).toHaveText(text)` lines and reused on replay without asking. Conditions over many
  elements still use a written check. About 70 more input tokens on check calls only; the texts answer is shorter than
  a code answer, so a check call's output tokens go down.
- **Only visible text names a card.** The card title that scopes a repeated element ("User Avatar" x3) is taken from
  visible headings and text only, so a hover-only caption (or any hidden text) can no longer become part of a locator.
  Without a visible title the locator falls back to position (`.nth(0)` for the first picture), as the case says.
- **A conditional step whose pop-up comes later is not lost.** A step that runs only when a text is shown ("decline the
  offer if it is shown") was checked once at its turn; when a later action brought the pop-up (the offer comes with
  the third item), nothing answered it. A skipped one now keeps watching through the next three actions, up to the
  next check, and runs right after the action that brought its text (in the script too, still under its `if`).
  No LLM call.
- **A check asked for twice in a row is written once.** A repair that asks for the same expected result again (in
  other words, after a first check already held) no longer repeats it in the script.
- **"Dismiss it" never opens a dialog itself:** a click that answers a pop-up is not taken as the click that opened
  the next one (no more "Dismiss it and dismiss it" steps).

**How it was checked:** 15 new tests (`tests/test_fix_036.py`) on local pages: an offer pop-up declined by clicking it,
a real confirm still answered by the opening click (typed prompt answers too), texts checks exported as `toHaveText`
(and run in plain Playwright: passes, and fails when the text is changed), a wrong text and an ambiguous selector told
to the model, a replay that asks nothing, the hover locator with no hidden caption, an offer that appears two steps after its decline step (declined right
after it appears; not watched past the next check), and a repeated check written once. Proof audit: with the 0.3.5
extractor the hover test fails with exactly the reviewed script's line. Live (small hosted model, through Locator
Studio): the sort / hover / key-press case on the-internet passed for USD 0.0155 with `toHaveText` checks and
`.nth(0)` for the first picture; a coffee-cart run before the late-pop-up fix kept the decline step but ran it before
the offer appeared (reported incomplete by the review), which is what led to that fix. Full suite and release checks:
`ci/reports/0.3.6.md`.

## 0.3.5 (2026-12-14)
**Why:** an expected result that none of the fixed checks (text shown, text absent, URL, one value, a count) can prove
as written was squeezed into the nearest one, and the run passed on the weaker check: "every product shown is a hammer"
became "at least one product is shown". The same happens to "sorted by price", "the total is the sum of the lines",
"none of the items is out of stock", "the selected day is highlighted". No word in the step decides anything here: the
planner, which reads the sentence, says what its check proves, and the library gives it a check that can prove the rest.
- **`verify_condition(target, value=the expected result in the case's words)`**, a new step type. The model is shown the
  page (an outline of the visible elements with their ids, classes, test attributes and text, and its repeated groups)
  and writes a small check that runs in the page and returns `{pass, checked, detail}`. It runs on the real page during
  the run (waiting for late content), and goes into the script as it ran (`expect.poll(... page.evaluate(...))`), so the
  script needs no model. A check that looked at no element fails; a failing check goes back to the model once with what
  it returned, and the model either corrects its check or says the page does not meet the expectation. A replay reuses
  the check that held, with no new question.
- **The planner says what each check proves:** every verify step carries `"proves": "all"` or `"part"`. A check marked
  `part` is followed by a `verify_condition` on the whole expected result. Nothing else triggers it.
- **`toMatchVisualExpectation(sentence)`** for what the page's data cannot show (a colour, a layout, an image): the model
  says so instead of writing a check; the runner then judges a screenshot with the model it is given for pictures
  (`TestRunner(vision=...)`), and without one the step fails and says so. The script defines the matcher itself
  (`expect.extend`), judges with the Anthropic or OpenAI SDK (`ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` with
  `LITE_LOCATOR_JUDGE_MODEL`), caches verdicts by expected result + screenshot in `.lite-locator-judge.json`, and fails on
  an unsure answer. Only scripts with such a step need a key.

**How it was checked:** 12 new tests on a local page (`tests/test_conditions_035.py`): every item matches, a total equal
to the sum of its lines, an alphabetical list, a check that looked at nothing (fails), a wrong check corrected once, the
model saying the page does not meet it, a visual expectation without and with a picture model, an unsure verdict
(fails), a replay that asks nothing, a plan whose "All Runs" step and "all runs are shown" check trigger nothing while a
count marked `part` gets a full check, and the exported check run in plain Playwright (passes on the page, fails when the
condition is broken). Proof audit: undoing the "checked nothing" guard, the `proves` handling or the second attempt each
fails its test.

## 0.3.4 (2026-12-14)
**Why:** runs in Locator Studio (a web front end over the library) with a final review of each script against its case
found a false pass and two wrong pop-up answers. Nothing here knows any site.
- **A repair never silently shortens the case.** A repair rewrites the steps still to run; when it stopped early, the
  rest of the case was dropped and the run could pass without doing it (a pop-ups case passed without its last eight
  steps: a new tab and two checkboxes). Steps planned from the case (`_case`) that come after the last step the repair
  still does, and that the repair does not do in any words, are now kept after the repair's own steps, with an event
  (`replan kept N later step(s) ...`). Steps the repair rewrote in the middle, and steps an earlier repair added, are
  still the model's to change.
- **A pop-up's typed value is the value only:** "type Asha in the pop-up, then accept it" answers `Asha`, not
  `Asha in the pop-up,` (also "into the prompt", "in the dialog", quotes, a comma before "then").
- **"Cancel the pop-up" dismisses it**, as do "cancel the confirm dialog" and similar wordings; before, a hyphenated or
  two-word object after "cancel" was not recognised and the dialog was accepted.

**How it was checked:** 12 new tests (`tests/test_fix_034.py`), among them the false pass itself on a local page (a
repair that writes one step of three: the later checks now run and hold). Proof audit: with the guard undone the
test passes after 2 of 5 steps (the false pass), with the old dialog parsing 6 tests fail. The full suite and all
release checks are in `ci/reports/0.3.4.md`. Not benchmarked on new sites: these are correctness fixes, and 0.3.3's
bench numbers stand.

## 0.3.3 (2026-12-14)
**Why:** a code review of 0.3.2 found work done twice and cost that could not be read: a passing run was replayed in
the browser and then its script was run as well, replays asked the LLM again about elements it had already chosen, and
`result.usage` counted only input and output tokens. Nothing here changes how a first run picks elements.
- **The script check replaces the validate replay** when Node is present: the exported script runs on its own at once;
  the replay is kept only as the fallback when that script fails (the replayed plan's script is then checked again).
- **Replays and restarts pin the chosen elements.** Each action step records the element it was done on; a replay pins
  them and the LLM answers of the run are kept (`_run_once` no longer clears them), so a replay makes no new element
  questions. A restart pins only named, unambiguous choices, never after a failed script check, and starts with a
  clear answer cache (a backtrack undoes a wrong pick, not its answer).
- **Usage in USD.** `result.usage` adds cached input and cache-write tokens and USD per call kind (LangChain
  `usage_metadata` and Anthropic-style usage are both read); `result.usd` (None when any model has no price) and
  `result.cached_share`. Built-in prices for Claude models (`elem_rank/prices.py`, exact model ids only, no guessing);
  `TestRunner(prices=...)` for any other model.
- **Opt-in per-element embedding cache:** `Locator(per_element=True)`. Held-out ranking: top-1 0.877 vs 0.881
  (McNemar p = 0.31, not significant), top-5 0.956 vs 0.954, embedding 7.8x faster, top pick differs on 9% of steps.
  Off by default for that reason. Query embeddings are cached in both modes (results unchanged).

**How it was checked:**
- 16 new tests (`tests/test_perf_033.py`), among them: a replay with pins and a cleared answer cache asks no element
  question, the script check runs instead of the replay, the replay fallback when the first script fails, USD
  arithmetic for both usage formats, per-element vectors independent of their neighbours, a bounded cache.
  `test_backtrack_happens_once_only` now runs one attempt (`restart=False`): the restart pins the corrected click, so
  the second attempt's log no longer repeats the backtrack (the case fails either way).
- Bench, same LLM, 3 clean runs per version per site, pass = the script passes on its own (cache on for 0.3.3):
  bstackdemo.com (new to both) 0.3.2 2/3 in 744 s average vs 0.3.3 3/3 in 676 s, 34 vs 32 LLM calls; coffee-cart.app
  3/3 each, 235 s vs 213 s, 21 vs 15 LLM calls, 31k vs 25k input tokens. One 0.3.3 bstackdemo run passed through the
  new fallback (its first script failed, the replayed plan's script passed). Small sample: the LLM's run-to-run spread
  is larger than the 9% speed gain.
- Not done: a shared byte-identical cached prefix for the planning and repair prompts. The part they could share is
  about 1.4k tokens, below the prompt-cache minimum of some models, and it would change both prompts.

## 0.3.2 (2026-12-06)
**Why:** blind runs on new sites showed the runner overruling the model: it rewrote, dropped or re-searched the steps a
repair wrote, failed clicks for "no visible change" and kept dead locators. This release makes one general rule: on a
failure the runner does what the model's repair says, as written. Nothing here knows any site.
- **Repairs run as written.** No runner rule rewords, retypes or drops a repair step; a step written again is done again;
  a repair may start over from `open`. A step may carry `"element": N` (a numbered candidate) and that element is used.
  The one refusal left (a check that would expect something other than the case states) is explained to the model.
- **Facts, not recipes.** The repair prompt carries the evidence and "experience from earlier runs on other sites" from a
  catalogue of 30 page patterns (`patterns.json`), and no fixed recipe. An optional library system prompt
  (`TestRunner(system=...)`) goes with the planning and repair calls only.
- **A click with no visible change is not a failure.** The model may re-pick once; if nothing fits better the click
  stands and the next check decides.
- **Honesty guard compares the claim.** "The sign-in page is shown" claims a page, not an address, so a repair may
  correct a URL part; "signin" / "sign-in" are the same claim; an address the case writes is still held.
- **Fresh sign-up data.** A restart, the replay and the exported script register a new email / username each time (the
  script defines `RUN` and uses it everywhere the value appears, checks included).
- **Sturdier scripts.** Icon-font names (`<icon> Cart`) match by the whole name, not a loose match an ad also fits;
  a button with hidden twins (a step checkout's Continue) is exported as the enabled, visible one.
- Also: segment healing, dialogs answered by a key (Escape / Enter after a dialog click), Yes/No values in dropdowns,
  targets scoped to a form ("Email field of the Sign up form"), a model-written target is searched by its own words.
- **A run passes only when its script passes** (`script_check`): the exported script is run on its own with Playwright
  Test; a failure goes back to the model once with the script and its error, and fails the run if it fails again.
- **A field's place is not its name:** "City field of the Billing Address form" no longer needs "Billing Address" in the
  field's own name, so the model is not asked about every field of a form. A repair's page address is no longer
  rewritten; an absence
  check repaired in a narrower place (cart rows, not a removal notice) is the same claim, "not there" never becomes
  "there"; a check repair with no check runs, followed by the case's check; a retarget on a text check is used.
- **No wait for "network idle" after an action** (shops with analytics never reach it): a new document, then the
  page's own change.
- **Live reasoning** (`narrate=True`) and **memory per site** (`memory=True`, opt-in) with guards: used only when the
  remembered element is among the step's matches; ambiguous step kinds never; a failing one is forgotten at once.
- `res.script`: "passed", "failed: …" or "not checked: …" for the exported script. Fresh sign-up data keeps the original length; the model checks only what the case says.
**Honest results:** three-way test on 5 cases on 3 sites none of the tools had seen, all on the same LLM, pass = the
final script passes on its own: Playwright's own Test Agents (generator + healer) 5/5 at USD 0.16–0.43 and 69–143 s
per case; lite-locator 0.3.2 4/5 at USD 0.05–0.28 (mostly ~0.05) and 101–435 s; 0.3.1 2/5. Playwright's agents are
more accurate on this set and faster; lite-locator is about 4–7x cheaper. The address, absence-check, field-scope and waiting
changes above were written after that run and are not yet measured. Two of our own cases were dropped for all tools
because the site could not do what they asked (a filter that does not filter, form fields the site lacks).
Checked: each change proved by a test that fails with the change undone (36 audited; three search changes that
no test could prove were taken out again) (tests/test_follow_model_028.py,
tests/test_generic_029.py, test_generic_030.py, test_script_check_030.py, test_memory_031.py, test_target_032.py,
test_speed_032.py); full suite; see ci/reports/0.3.2.md.

## 0.3.1 (2026-12-04)
**Why:** the 0.3.0 package description on PyPI said nothing about 0.3.0. Documentation only, no code change: README now
describes the repair moves, the restart fallback and the honest 0.3.0 results (long complex flows on new sites about
1 in 5, so "assisted"), and the known-limits line says so.

## 0.3.0 (2026-12-02)
**Why:** 0.2.5's backup made one repair per failed step and could not tell a good repair from one that did nothing or
acted on the wrong element. A backup that is an agent has to look, reason, act, check the effect and try something else.
This release makes that loop general (it knows nothing about any site) instead of fixing single failures:
- **Evidence for every failure, whatever the site.** The model gets the steps done with their code and results, the error,
  the numbered elements that match, the frames on the page, what the last action changed, browser popups, the page, and
  what every earlier round of this run concluded and wrote.
- **Three repair moves.** `retarget` (the step was right, the runner took the wrong element: the model names the numbered
  element and the step is run again on it, recorded as chosen by `recovery`), `steps` (rewrite the step or add what the
  case leaves out), `fail` (the page really does not do what the case says, with the reason).
- **A repair must have an effect.** A repaired click that changes nothing on the page counts as failed, and the next round
  is told so; before, it passed silently and a later check blamed the wrong thing.
- **Rounds remember.** `replan` defaults to 4 per case; the same failure may be sent twice (the second time with the
  first round's conclusion), never a third time.
- **Honest failures instead of numbers that mean nothing.** `verify_count` on a group it cannot name ("non-Tokyo rows")
  fails with the reason and how many such elements the page has; it no longer counts some other repeated group. A text
  check that is only satisfied by a message that already faded is written as a comment in the script, not as an assertion
  that fails on replay.
- **Wrong-element protection.** The runner will not auto-pick an element whose own text does not name the step; the
  model chooses. A repair can blame an earlier step that passed on the wrong element, and that element is banned.
- **Restart fallback.** When a run still fails, it restarts from step 1 in a fresh browser with the full diagnosis
  (steps, wrong elements, what the runner changed or dropped), once. A healed run is replayed to check its script.
- **"You wrote X, the runner ran Y"** is shown to the model. Rules no longer rewrite checks from the expected text.
- **Smaller general fixes:** label-to-input, count groups chosen by meaning, same-page anchors count as an effect,
  vanished elements are chosen again, hidden twins get `.first()` in the exported script.
**Honest results (Haiku planner, not the gold set only):** fresh short and medium flows 0.3.0 passes 4/6, 3/4, 3/3 and
6/6 blind against 0.2.5 at 1/6, 2/4, 0/3 and 3/6. Long complex flows on new sites are about 1 in 5: treat them as
assisted. The SauceDemo and Selenium flows were the tuning set.
Checked: offline tests (tests/test_framework_026.py, tests/test_wrongelement_026.py) and the existing suite; see ci/reports/0.3.0.md.

## 0.2.5 (2026-12-02)
**Why:** longer cases (30 steps with exact-value checks) and a small planner model exposed failures that the 0.2.4
benchmark (short cases, one strong model, "passed" = the runner says so and the script replays) could not show: it never
asked for an empty or unchecked expectation, never ran past a time limit, and had no independent check of the plan. The
causes are classes of failure, fixed as such:
- **Plans keep their meaning.** An explicit `""` or `false` is a value, not a missing one (before, it was replaced by the
  control's label: "Username is empty" became "Username field"; present since 0.2.2). A state the sentence states
  (empty, unchecked) beats a label the planner copied in. A step that needs a value and has none is completed by ONE
  planner call for those rows only, accepted only if the test case states the value; otherwise it fails when reached
  ("no expected value") instead of typing or asserting a guess. `res.plan_issues` lists row, op and why (no values).
- **Names are compared as words, through the item.** "Add to cart for Sauce Labs Bolt T-Shirt" found nothing because
  "T-Shirt" did not match the id "t shirt" and the card heading was ignored; the run then clicked the wrong button.
- **Recovery never acts twice or switches field.** If the reach step's chosen element is the step's own target, that
  click is the action and the step is done. A value mismatch never moves to another field (before, Username expected "x"
  could pass by reading Password).
- **A backup that reasons.** When a step fails (an action, or a check), the planner is shown the steps performed so far
  with the code recorded for each and what happened, the error, the elements that match the failed step, what was
  already tried and the page. It states a diagnosis (`res.events`) and either writes the steps still to run or answers
  "fail" when the page really does not do what the case says. A repaired check must keep its expected value; the same
  failure is never sent twice.
- **A time limit no longer loses the run.** `budget=` (seconds) stops the run cleanly with the steps done and a script
  whose missing steps are listed as `// NOT RUN`; `progress=` (file or function) records every step start/end, flushed
  at once, so a killed worker still shows its last step. `res.not_run` lists what never ran; `res.elapsed`.
- **State words stay states.** A state the planner wrote that the case words differently ("checked" for "ticked") was
  "repaired" into "check"; a descriptive value ("a price and") may now be corrected by the recovery call.
**Checked:** 24 new offline tests on pages shaped like real shops and login pages (most fail on 0.2.4). The same 6 cases on
6 public sites (bookshop, to-do app, practice site, Python docs, data table, frames / alerts), 2 rounds each, Claude
Haiku as planner, 0.2.4 against 0.2.5: **0.2.4 passed 4 of 12 runs, 0.2.5 passed 8 of 12**. Every passing script was
replayed in plain Playwright: 0.2.5 7 of 8 green, 0.2.4 3 of 4 green. Known gap: one 0.2.5 script (typing in a rich-text
frame) passed live and failed on replay. With a 4B local model (Qwen3), the same cases: 0.2.4 0 of 6, 0.2.5 1 of 6. The
runs are few and the planner varies from run to run: read the trend, not the exact rates.

## 0.2.4 (2026-12-01)
**What:** `TestRunner` is more general: found by running 8 real sites (bookshop, to-do app, a practice site, Python docs
in English and Spanish, a data table, frames / alerts / new windows, a hotel booking site) with Gemini 3.5 Flash and
replaying every exported script in plain Playwright. No API change.
- Script quality: a locator whose exact name differs from the one Playwright computes (icon glyphs) is loosened, then the
  CSS path; no waits on multi-line containers (they never matched in Playwright); `dblclick` op; checkbox / radio state
  (`verify_value` "checked") and a dropdown's selected option are read from the control; counts of look-alike items
  ("book items") and of "Delete buttons".
- Finding elements: invisible styled checkboxes / radios are found, and unnamed ones are told apart by their list item;
  rich-text editors (contenteditable, also inside iframes) can be typed into; framesets (`<frame>`) work; "the first X"
  skips sidebar / menu links and trusts the list's position; "the All filter" matches the link "All"; a link styled as a
  button is accepted for "button"; unlabelled fields are named by the text next to them; the page's own field is
  preferred over the header search box; the planner's own target ("Submit button") is used when the sentence ranks only
  fields.
- Honesty: text that only appears in a removed line is not proof it is shown; a planner-guessed expectation the page
  does not show is judged by one short model call over the page text and fails if the page lacks it; a drag that changes
  nothing fails; a click that only toggled something is not accepted for an unrelated step.
- Robustness: a step is retried once when the page navigates under it ("execution context destroyed").
**Checked:** 6 new tests (`tests/test_runner_real.py`); full suite 189+ passed; real-site bench (Gemini 3.5 Flash,
3 runs each): bookshop 3/3, to-do 3/3, practice site 3/3, Python docs 3/3 (published 0.2.3: 1 of 7 on the same
cases); unseen sites: data table 3/3, frames 3/3, Spanish docs 2/3, hotel booking 0/3.
**Known limits:** vague multi-page flows (hotel booking) still fail, now honestly; word lists (kind words, action
verbs, submit words) are English only; only Chromium tested; closed shadow roots, unreachable cross-origin frames and
loops in the script are not covered; the planner varies from run to run.

## 0.2.3 (2026-11-30)
**What:** `TestRunner` recovers from wrong clicks and vague cases, so more cases end as a working script. Found by
running a vague 10-step shopping case and a 7-step Wikipedia case with a local 4B model and with Gemini 3.5 Flash.
Existing behaviour is unchanged for plans that never fail (the full existing suite passes).
- False negatives: a click with no visible change is checked for quiet effects (text copied to the clipboard, a network
  request, the element itself changing); an exact-name button is accepted once instead of trying a second element
  (listed in `runner.unverified`); a plan step may say `"no_effect": true`.
- False positives: a click that "changed something" is not a success when the change is not what the click is for (a
  link to another page that only closed a dialog; a click where things only disappeared and the step is not about
  closing or removing).
- Backtracking (`backtrack=1`): the last 3 page-changing or effect-less clicks are checkpoints. When a later step
  finds no element (or a check fails after a quiet click), the runner goes back, drops the wrong click from the script
  and re-picks another element. One candidate: no LLM; several: one short question.
- Fallbacks with reasoning only when needed: `replan` now defaults to 2, is capped at remaining steps + 3, continues
  from the current page and drops steps already done. When an element is not on the page, menu buttons are scanned
  (with a sample of what each opens) and the planner model says which to open and what the element will be called
  ("German" -> "Deutsch"). `res.events` records every backtrack, replan and reach.
- Vague cases: `base_url=` for cases that say "go to the shop" with no address (and a clear error without one);
  `fill_form` for "fill in the address details"; expected values the test case never gave are not asserted (they are
  asserted only when the page shows them now); "link" / "button" in a target no longer picks a checkbox or label;
  the element's own name is matched, not its neighbours ("near: Sign in").
- Script quality: typing no longer records flaky waits on suggestion counters; a count such as "2" is never a
  locator name; a disabled button fails at once with the reason; clicks fail after `action_timeout` (10 s, was 30 s).
- Reading and healing: an open dialog is read first (on a page with thousands of links its elements fell beyond the
  extraction cap); after fields were typed, a "Sign in" / "Submit" click prefers that form's button over a link
  elsewhere; a run that healed (a replan) is replayed once in a fresh browser context (`validate=True`) and only then
  counts as passed; `res.healed` and a `// healed:` comment in the script show it when `validate=False`.
- 40 new tests (`tests/test_runner_wrong.py`), pages in `tests/pages/`.
- Real-site check (Gemini 3.5 Flash as planner, thinking on for plan / replan / menu reach, off for element choice):
  a 7-step Wikipedia case (search, facts, follow a link, back, switch language) passes and its script runs in Playwright
  Test; before this release 0 of 3 runs completed the last step. A vague 10-step shop case (cart, remove, login,
  address, cash on delivery) now completes inside the library, but its exported script still timed out once in plain
  Playwright Test on a disabled "Proceed" button (an address the site had prefilled in the session). Run
  `--check-scripts` on scripts of long cases. About 14-25k tokens per case including thinking.
- Known limits: results vary between runs (the LLM is not deterministic); closed shadow roots, unreachable
  cross-origin frames and loops in the script are not covered.


## 0.2.2 (2026-11-30)
**What:** `TestRunner` handles cases it could not before. Existing behaviour is unchanged unless a plan uses the new
steps (checked by the full existing test suite).
- New steps: `hover`, `scroll` (to an element, or down / up / top / bottom), `upload` (file inputs, also hidden ones),
  `drag` (source onto target), `wait` (seconds, or until a text shows), `verify_count` (exact / at least / at most;
  of rows, links, buttons, headings, images, checkboxes, options, tabs, list items, cells, or of a text).
- Tabs: a click that opens a tab is followed (the script waits for the popup and continues on it); `switch_tab`
  (first / last / previous / by title or URL text) and `close_tab`.
- Iframes (nested too) and open shadow DOM: elements are found, acted on and located through `frameLocator` chains;
  what changed inside a frame is reported; `verify_text` / `verify_absent` / `wait` look in frames.
- Values and flow: `save(target, value=name)` + `{name}` in later values (the script keeps a real variable);
  `times: N` repeats a step; `optional: true` never fails the run; `if_text: "..."` runs a step only when that text
  is shown (the script wraps it in an `if`); `replan=N` lets the planner rewrite the remaining steps after a failed
  action (one extra LLM call with a page summary; off by default).
- Typing and choosing: `type_keys` (real key presses, for autocomplete); `select` by label, value or position
  ("2nd option"), and in dropdowns built from divs / listboxes; a missing option now fails at once (it took 60 s).
- Script waits without test ids: elements with a plain id (not framework-generated, not timers), messages shown by the
  action, and the URL when the new page has no usable title.
- Fix: a label that wraps a `<select>` put the option texts into the select's name, so it was never found.
- Stricter checks (the weak spots found by reading the code):
  - `verify_absent` waits until the page is not loading (aria-busy, a progress bar, "Loading...") and still finds the
    text absent 0.5 s later; if the page keeps loading it fails with "cannot confirm ... is absent" instead of passing.
  - `verify_text` prefers an element that is exactly that text (the script then uses `exact: true`); a longer text that
    contains it still passes.
  - A named target also matches model numbers such as `XJ-200` (a letter and a digit; "2nd" does not count).
  - When no candidate fits, or the LLM answers "none of these", the step looks once more over 25 candidates instead
    of 8 before it fails.
  - `TestRunner(settle=...)`: how long a click is given to show an effect before "no change" (default 3 s).
  - A list item with its own text is now part of "what changed" (a click that only fills a list used to read as
    "no change" and sent the step back to the LLM).
**Not done / limits:** loops are unrolled at run time (no loop in the script); replan is off by default; closed shadow
roots and cross-origin frames that Playwright cannot reach are not covered; HTML5 drag and drop only was tested.
**Checked:** 31 new tests on local pages (tests/test_runner_ext.py) plus the existing suite: 145 passed. Known and
unrelated: 2 evidence tests need `langchain_core` (not installed here) and 3 proxy tests fail on unmodified main in
this environment. Generated scripts for tabs, frames, variables, select, hover / scroll / drag pass `node --check`.

## 0.2.1 (2026-11-07)
**What:** cheaper writing when the same agent explores and then writes, plus fixes for Angular / React sites and
negative tests.
- `lite_locator.evidence.followup_hook(recorder)`: a LangGraph `pre_model_hook` for an agent that explores and then,
  in the same conversation, is asked to write test cases or test scripts (or anything else). Exploration works as
  with `snapshot_hook`. From the first instruction after the agent has acted, every LLM call gets the first task, the
  recorder's compact record and the messages since that instruction, instead of the whole exploration. Your agent
  still writes everything; the library only shapes its input. The record is frozen when the follow-up begins, so
  every writing call starts with the same text and provider prompt caches hit. `trim=False` keeps the exploration
  history append-only (for caching providers).
- The record keeps the Playwright code each action ran (`page.locator('[data-test="email"]').fill(...)`):
  `pack(code=True)`, used by `followup_hook` by default, so script writers get the real locators.
- Angular / React fixes found on practicesoftwaretesting.com:
  - Refs written as `ref:f19e213` (frame-prefixed refs) were passed through and Playwright rejected them. A
    `browser_snapshot` scoped to a made-up selector is now taken of the whole page.
  - Results that appear on the same page (search results, counts, totals, a cart badge `1 -> 2`, a ticked filter)
    were recorded as "no change". They are now the step's outcome.
  - Error messages in a plain `div` with no alert role ("Invalid email or password") were dropped from the change
    report and the record. An unnamed container whose own text is feedback is now kept.
  - Once a popup opened a second tab, every response led with the full tab list. It is now one line.
- Negative tests:
  - `probe()` replays the recorded path to a form when the form is not there (the session ended, or the page needs
    earlier steps), instead of skipping it.
  - Only real submits count as a form's submit: a button, Enter, or a selector. A click on a link, card or menu item
    with a search box filled no longer makes junk "Search empty" negatives.
  - After 2 failed sign-ins on a page, the action result tells the agent not to try again, because accounts lock.
    Repeated wrong passwords locked a shared demo account.

**Why:**
- At work (GPT-5.4 agent, same agent explores then writes), the library cut exploration tokens by 34%, but writing
  stayed at about 200–260k tokens and became the larger cost: the writing calls re-read the whole exploration.
- A harder SPA (Toolshop) showed the evidence gaps above, which 0.2.0 users hit on any Angular / React site.

**Checked:**
- Unit tests for each fix and for the hook (input unchanged while exploring; the record instead of the exploration
  afterwards; a stable prefix across writing calls). A probe test that signs in again.
- Qwen3 4B, SauceDemo and Toolshop, the same exploration written both ways: writer input per call 6.4k → 2.5k and
  7.8k → 2.5k, for test cases and test scripts.
  - Test cases: criteria covered the same or better. On Toolshop the writer without the hook invented "Invalid
    password"; with it, it used the real "Invalid email or password".
  - Test scripts: every locator came from the record on SauceDemo. On Toolshop: 8 tests, one per criterion, instead
    of 1.
  - Not yet run against the live sites.
- Full release checks in `ci/reports/0.2.1.md`.

## 0.2.0 (2026-11-03)
**What:** `lite_locator.evidence`: writing test cases from an exploration, with fewer tokens and every negative path.
- `Recorder` (pass `recorder=` to `with_lite_locator`): pages, fields, actions and the exact messages they caused,
  kept as the agent explores, with no LLM calls. `pack()` writes it out in a few hundred tokens.
- `probe(tools, recorder)`: for each form the explorer submitted, submits it once per field with that field empty
  and records the message, with no LLM calls. Cancel / Back style buttons never count as a form's submit; CSS-selector
  clicks (newer Playwright MCP) and Enter-key submits are handled. `gaps()` lists what is still untried.
- `observed_cases()`: test cases written by the library from what was observed, exact messages included.
- `writer_prompt`, `parse_cases` (keeps the complete cases of a cut-off reply, takes content blocks), `merge_cases`
  (the writer tags observed cases with criteria), `check` (uncovered criteria, quoted texts never seen; visited URLs
  and typed values count as seen), `render` (markdown / CSV / JSON).
Opt-in: nothing changes unless `recorder=` is passed.
**Why:** owner: the library optimised exploration tokens but not the test-case writing, and some negative tests were
missing. A writer that continues the exploration conversation re-reads all of it, bundled the three missing-field
checks into one case, and (with a 4B model) wrote error messages the site never showed.
**Checked:** unit tests for the recorder, pack, observed cases, gaps, check, parsing and merging; a real-browser test
of `probe` on a local form (Playwright MCP 0.0.83 and 0.0.29); SauceDemo, 7 criteria: 3 runs with Qwen3 4B and 6 runs
with Gemini (3.1 Flash-Lite exploring, 3 Flash writing, ₹38.8 total): writer input 6.3k → 1.6k tokens, negative cases
3.3 → 6.3, 7/7 criteria covered, no invented texts; full release checks in `ci/reports/0.2.0.md`.

## 0.1.9 (2026-11-03)
**What:** the page's feedback (error, validation and confirmation messages) always reaches the LLM, so negative test
cases can be written from it. Six places where it could be lost are fixed:
- A navigation (e.g. a failed login that loads another URL) or a re-rendered view gave only title, headings and
  element counts: page summaries now list the messages on the page (`Message: …`).
- The 25-line cap on change reports could cut messages: message lines are always kept; only other lines are capped.
- The ticker / carousel filter could hide a message that appeared where text had been changing by itself: messages
  are exempt.
- Change lines cut texts at 100 characters: messages are kept whole (up to 300).
- A toast that appeared and went away while the page settled was not reported: `Shown briefly (gone now): …`.
- A submit blocked by the browser's built-in validation looked like "no change" (its tooltip is not in the
  accessibility tree): the browser's own message per field is reported, read with one `browser_evaluate` call after
  a click / key press with no change (Page API, proxy, LangChain wrapper). Playwright MCP 0.0.29 has no
  `browser_evaluate`; there a hint says validation may have blocked the submit.
- `trim_snapshots` / `snapshot_hook` replaced old snapshots with a stub: the stub now keeps their messages.
Also: a candidate line pasted as a ref with a frame-style ref (`[ref=f1e11]`, used by Playwright MCP after some
navigations) is now reduced to the ref, as `e12` refs already were.
**Why:** owner: some negative tests were missing when exploring with the library. A check of every place where page
content is reduced (change reports, summaries, caps, filters, history trimming) found the six gaps above.
**Checked:** new tests for each gap (7 of them fail on 0.1.8), on a local page and with the real Playwright MCP
(0.0.83 through the proxy and the wrapper, 0.0.29 through the wrapper); live SauceDemo through the proxy: the locked-out
user's error and all three checkout "is required" errors are reported; regression runs on practicesoftwaretesting.com
and demoblaze.com; full release checks in `ci/reports/0.1.9.md`.

## 0.1.8 (2026-10-31)
**What:** documentation only. The README opens with what the library does and what it was measured to do (test cases
in any format, ≈ 1,000 tokens per test case, stable generated tests, results on two test suites), without
comparisons between versions; the version history stays in this file.
**Why:** owner: the package page should show the current capabilities, not version-to-version comparisons.
**Checked:** see `ci/reports/0.1.8.md` (full release checks; no code changes).

## 0.1.7.post1 (2026-10-31)
**What:** documentation only. The README's "Wins" section shows the 0.1.7 results (test cases as teams really write
them) next to the 0.1.6 cost results, with the ranges measured across all full runs instead of the best run.
**Why:** owner: the PyPI page still showed only the 0.1.6 wins after 0.1.7.
**Checked:** see `ci/reports/0.1.7.post1.md` (full release checks; no code changes).

## 0.1.7 (2026-10-31)
**Wins (measured):** test cases written the way teams really write them: 16 cases on demoblaze.com in four styles
("Steps | Expected Result" rows with preconditions, one-line prose, Gherkin, jargon such as PLP/PDP/ATC), one of them
with missing test data on purpose. 0.1.6 as published: 0/16. 0.1.7 with a local 4B model: 13/16 (13 of the 15 that can pass); with a stronger
model for the one planning call per case: 12/16 (12 of the 15 that can pass). Regression on the 0.1.6 suite
(practicesoftwaretesting.com, 34 cases): 33/34 plus all scripts passing; the one failure is a real change on the site (Bolt Cutters now shows under the Hammer + Pliers filters, which that test case says it must not).

**What** (all generic; each has a test on a local page):
- Opening a page waits for load with a time cap and goes on when a site never stops loading (polling, ads); the
  script does the same.
- Browser popups (alert / confirm) are accepted; their text is checked, and the script records and asserts it
  (`page.on('dialog')`, `expect.poll`). A click whose only effect is a popup or a new tab counts as a change.
- Implicit steps: when a step's element is not on the page (inside a dialog or menu, or on another page), the LLM picks
  one element to click first (at most twice per step); the extra click is recorded in the script.
- One sentence that becomes several steps ("send the message M with email E and name N") ranks each step by its own
  target, so each value goes to its own field. "Any" / "some" item without a name = the first one listed.
- Plans: test cases in any format (step/expected rows, Gherkin, prose); preconditions become setup steps; one action
  per step; values (URLs, expected texts) are checked against the whole test case, not only the step; a check of
  several quoted texts becomes one check per text; "open" without a full URL is a click; a step written as a function
  call is turned back into words; the example in the planner prompt uses made-up values (a small model copied real
  product names from it).
- Checks: text split across elements ("$360 <small>*includes tax</small>") is found; values that load late are looked
  for again; "select 12 as month" in a plain text field types it; "type" only considers text boxes.
- Scripts: role / placeholder / text locators are exact, as the Python locators already were ("Cart" no longer also
  matches "Add to cart"). A failed case gives a script marked `test.fixme` with the failing step as a comment, so an
  incomplete script never passes; the example reports it as "incomplete" and writes a per-step log
  (`<id>.log.json`).
- Examples cap the local model's reply length (`num_predict`): one runaway reply held a shared model for 40 minutes.
**Why:** owner asked whether real, messier test cases work, measured on a different site, with generic fixes only.
**Checked:** see `ci/reports/0.1.7.md`.

## 0.1.6 (2026-10-31)
**Wins (measured):** one user story on practicesoftwaretesting.com, 34 manual test cases, local Qwen3 4B.
LangGraph agent + Playwright MCP + lite-locator 0.1.5: 658 LLM calls, 2,528,293 input + 24,081 output tokens, 30/34
passing after healing, and the healed scripts broke again after the site's next data reset. `TestRunner` (0.1.6):
68 LLM calls, 22,413 input + 5,083 output tokens, 34/34 passing, all 34 generated scripts passing
`npx playwright test` (1 and 4 parallel workers, twice). At GPT-5.4 prices: ≈ $6.68 → ≈ $0.13 per user story.
A second full run: 33/34 (a value missing from one plan; now taken from the test case), 84 calls, 27,055 + 5,724
tokens.

**What:**
- `lite_locator.runner.TestRunner` (`elem_rank/runner.py`): plan once, the library executes. One LLM call turns a
  manual test case into steps; the library finds and acts on each element and asks the LLM (step + short list, ~300
  tokens) only when its top match is not clearly ahead, does not fit the action, or is not unique; an element whose
  own title is exactly what the step names is taken directly ("Claw Hammer", not "Claw Hammer with Shock Reduction
  Grip"; "delete button for Claw Hammer" names a button, not the product). A click that changes nothing goes back to
  the LLM. Verify steps (text / absent / URL / value) are checked in the browser by code; a value mismatch is shown to
  the LLM before the step fails; a label's value next to it ("Total  $22.96") is found without false passes; a toast
  that faded before the check counts when the previous action reported it. Values come from the test case text
  (garbled copies such as "$28. 30" or "Slip Joint P's" are repaired from it). `strict=True` = the LLM chooses
  every element (the healer). `Result.spec(title)` = the Playwright test.
- Stable locators (`elem_rank/stable.py`): locators with database IDs or positional CSS paths are replaced by label,
  card heading, table row or text, only when that matches exactly one element; in `Locator.find()` hits
  (`locator`, `py`, `to_locator`), in TestRunner scripts, and in the code Playwright MCP reports through
  `with_lite_locator(..., stable_code=True)` (default; one `browser_evaluate` per action). Positions the step asks
  for ("the first product") are kept.
- Generated scripts wait for what an action changed: the new page title after a navigation, the test-id element whose
  text changed (cart badge 1 → 2), and network idle after opening a page.
- Icon-only controls are extracted and described by their icon and table row (`icon=xmark (remove / delete / close)
  | class=btn btn-danger | row: Claw Hammer`); classes describe elements that have nothing else.
- `with_lite_locator(..., lean=True)`: drops `doubleClick`, `button`, `modifiers` (click) and `slowly` (type) from the
  tool definitions and calls. Fewer tokens per call, and typing replaces a field's value (with `slowly` a model typed
  "0" after the existing "1" and reported a false defect).
- Example `examples/run_test_cases.py` (suite runner with healer, script check and token report); examples and docs
  use practicesoftwaretesting.com.
**Why:** owner asked to cut the cost of generating and executing test cases without losing quality; a 34-case run
with the agent cost ≈ 2.55M tokens, mostly the conversation re-sent on every call and healing of scripts that used
database IDs.
**Checked:** see `ci/reports/0.1.6.md`; new tests on a local shop page (`tests/pages/shop.html`: re-seeded product IDs,
look-alike product names, a late cart update with a lingering toast, icon-only delete buttons in a table) for the
runner, stable locators, label/value checks, plan repairs, the wrapper's stable code and lean schemas.

## 0.1.5 (2026-10-30)
**What** (all found by a complex flow on practicesoftwaretesting.com: search → sort → first product → quantity → add to
cart → cart; each fix is generic and has a test on a local page):
- Data-entry steps are scored by their target element and as written, equally weighted (`elem_rank/steps.py`,
  `locate.rank_step`): "Search for pliers" picked the "Pliers" category checkbox instead of the search box. The first
  version ranked by the target alone; the quality gate showed 2 held-out steps losing first place (the value names a
  dropdown option, or tells look-alike fields apart), so both scores are combined.
- Ordinal steps ("open the first product", "click the last result") pick by position in the page's main repeated list
  of links; "first name" and similar field names are not positions.
- Parser: YAML-quoted snapshot lines (text containing ": ", e.g. "CO₂: A B C") were dropped, which hid every product
  card on the site.
- Dropdowns include their option labels, so "sort by price, low to high" finds the sort box on MCP snapshots.
- Unnamed buttons / links (icon buttons, "Add to cart" whose text is hidden from the accessibility tree) are described
  from their DOM attributes with one `browser_evaluate` call per page state; matched to the snapshot in page order,
  only when the counts agree exactly.
- After an action, the result waits until the page settles (a sort changes the dropdown at once and re-orders the
  list later); "new view" summaries only on pages with 20+ elements.
- Wrapper / proxy repair LLM arguments: a whole candidate line passed as a ref becomes the ref; `browser_snapshot`
  ignores `filename` so the tree stays inline.
- `with_lite_locator(tools, keep={...})`: the LLM sees only the named tools (fewer tokens per call) while the library
  still uses browser_snapshot / browser_evaluate. Filtering the list before wrapping hid those from the library.
- Hints: pass only the ref; describing the element to act on works best.
- Change reports show the ref of every added / changed element on MCP snapshots (`+ option "Maths" [ref=e301]`), so
  the LLM can pick an autocomplete suggestion or a dropdown option that just appeared. Found on demoqa.com: the
  suggestion was reported without a ref and the model guessed. Refs are not part of the comparison, so re-rendered
  elements with new refs don't show up as changes.
**Why:** owner asked for a complex use case on a different website, with the generated test script.
**Result on the site** (LangGraph agent, local Qwen3 4B): 0.1.4 stopped at step 2; 0.1.5 completed every step and
generated the script (search, sort, product, quantity, add to cart, open cart). The remaining errors were the small
model's (it clicked "increase quantity" twice although the result showed 1 → 2, then 2 → 3), and the change reports
made that visible.
**Second complex site** (owner request): demoqa.com practice form, 12 steps (text fields, radio, autocomplete,
checkbox, React state/city dropdowns, submit, confirmation dialog): PASS with the generated script after the ref fix.
**Trade-off (measured):** quality gate top-10 unchanged (81.67%); top-1 66.67% vs 67.50%: one held-out step ("Enter
"New York" in the Origin field") ranks 2nd behind the similar Destination field, still in the shortlist.
**Checked:** see `ci/reports/0.1.5.md`.

## 0.1.4 (2026-10-30)
**What:**
- Actions: when nothing changes, keep checking for up to 3 s (slow server responses) before reporting; the "no
  change" message now says not to repeat a submit / payment / delete and to check with browser_snapshot. New tabs and
  browser dialogs are reported (`act(..., dialog="dismiss"|"accept")`).
- Change lines name the card for repeated buttons ("+ button Remove (card: <product name>)").
- Changes that happen by themselves (tickers, carousels) are filtered: the page is compared with itself just before
  the action.
- Hint and tool descriptions: whole-page / whole-list checks use browser_snapshot; don't repeat irreversible actions.
- Security: removed `eval()` from the runtime (new `to_locator(page, hit)` builds Playwright Locators directly; find()
  hits carry the element); training code loads models with `torch.load(weights_only=True)` and pins Hugging Face
  revisions.
- Fixed: on MCP snapshots, short text inside an unnamed container ("English" in a generic) was dropped by two filters
  at once (0.1.2's JS-only control support did not cover that shape).
- Docs: README rewritten (setup table, three usage paths, behaviour table, limits). LangChain users must not install
  `[mcp]`: the latest langchain-mcp-adapters breaks with mcp 2.x (found by the new LangChain CI environment).
- Process: git history, test suite, `ci/check.sh` (17 checks) and `ci/publish.sh` (uploads only an all-green report
  of the current commit).
- Packaging: the training / research code (crawler, query generation, model training, evaluation, ONNX export) is no
  longer inside the package or the public repository; the wheel contains only the runtime. The `[train]` extra and
  the proxy's PyTorch fallback are gone (the shipped ONNX models are always used). Source repository linked on PyPI:
  https://github.com/Praneeth-Palepu/lite-locator-mcp
**Why:** the worst cases of "shortlist + what changed" (owner review, 2026-10-30): a late response reported as "no
change" could make the agent repeat a payment; a wrong look-alike pick was not visible in the diff; partial views
could pass a whole-page check; busy pages flooded the diff.
**Checked:** see `ci/reports/0.1.4.md`.

## 0.1.3 (2026-10-30)
**What:** actions return what changed on the page instead of a full snapshot (`elem_rank/diff.py`): a navigation
summary, the added (+) / removed (-) / changed (~) elements, or "No visible change". Page API `act()` / `aact()` /
`observe()`; LangChain `with_lite_locator(diffs=True)` wraps the Playwright action tools; `snapshot_hook`
(LangGraph pre_model_hook) hides superseded full snapshots; MCP proxy `--full-snapshots` to opt out.
**Why:** snapshots after every action pile up in the agent's history and every LLM call re-reads them.
**Checked:** a 13-step demo-shop checkout, tokens re-read across LLM calls: plain Playwright MCP 220,771 → 29,119
(−87%); LangGraph agent (local Qwen 4B) completed login → add to cart → verify cart on its own. Manual checks only
(no automated suite yet).

## 0.1.2 (2026-10-30)
**What:** JavaScript-only controls are found: on a Playwright page, text with a click listener on itself or a near
parent is marked clickable (Chromium DevTools protocol); on MCP snapshots, short text without its own ref is a
candidate through its container ref, with a score handicap (`ORPHAN_PENALTY`). Hits carry a Python locator (`py`).
Author changed to Praneeth Kumar Palepu (owner request), LICENSE updated to match.
**Why:** Shanghai Disney's language switcher is a plain `<div>English</div>` with a click handler; it was never a
candidate.
**Checked:** held-out crawl test (2,000 steps) after vs stored before: hit@1 78.95% → 78.85%, hard 52.91% → 52.80%
(without the handicap; the handicap only reduces this); Disney "click on language options" → "English" #1 and the
menu opened. The quick test caught a regression ("standard_user" hint text above the Username box) → handicap added.

## 0.1.1 (2026-10-29)
**What:** library API `Locator.find/afind` (Playwright page or snapshot text), LangChain tools `with_lite_locator`,
`page_tool`; MCP became an optional extra (`[mcp]`); `--snapshot-mode none` made opt-in (`--lean`).
**Why:** the owner's agents are Python LangGraph/LangChain on mcp 1.3; requiring mcp>=2.3 would break them.
**Checked:** fresh install next to mcp 1.3.0 (unchanged, `pip check` clean); sync and async page; LangChain with
Playwright MCP 0.0.29.

## 0.1.0 (2026-10-28)
**What:** first release: MCP proxy in front of Playwright MCP adding `browser_find_element`; fusion ranker
(fine-tuned bge-small + MiniLM) and RL cut policy, int8 ONNX, no PyTorch.
**Checked:** hard held-out test (38 sites): fusion hit@1 0.72, hit@10 0.87; int8 = PyTorch on 150 hard steps.
