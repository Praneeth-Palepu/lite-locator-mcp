"""The element is found by what the plan says it is, not by the words around it:

1. typing: "Enter city Bengaluru" names the City field; the value "Bengaluru" names nothing and only blurs the search,
   so the field is found by the plan's target (or the sentence without the value), with no question to the model;
2. a shop's "Add to cart" is often a link drawn as a button: a target that says "button" finds it in its card."""
from elem_rank.runner import TestRunner


def _runner(asked):
    def llm(p):
        asked.append(p)
        if p.startswith("Test step"):      # the model answers with the line that is the Patient Ninja card's button
            return next((ln.split(".")[0] for ln in p.splitlines() if "card: Patient Ninja" in ln and ln[:1].isdigit()), "0")
        return "0"
    return TestRunner(llm, wait=1, settle=0.5, validate=False, restart=False, backtrack=0, replan=0, script_check=None)


def test_a_field_is_found_by_its_name_not_by_the_value_typed_into_it(page, site):
    asked = []
    r = _runner(asked)
    page.goto(f"{site}/billing.html")
    steps = [{"step": f"Enter {f} {v}", "op": "type", "target": f"{f} field of the Billing Address form", "value": v}
             for f, v in [("city", "Bengaluru"), ("state", "Karnataka"), ("pin code", "560001"), ("e-mail", "asha.rao@example.com"),  # noqa: E501
                          ("mobile", "9876543210")]]
    res = r.run(page, "c", steps=steps)
    assert res.passed, res.log
    assert page.input_value("#ci") == "Bengaluru" and page.input_value("#st") == "Karnataka"
    assert page.input_value("#pc") == "560001" and page.input_value("#em") == "asha.rao@example.com"
    assert not [p for p in asked if p.startswith("Test step")], [p.splitlines()[0] for p in asked]


def test_a_field_without_a_target_is_found_by_the_sentence_without_its_value(page, site):
    asked = []
    r = _runner(asked)
    page.goto(f"{site}/billing.html")
    res = r.run(page, "c", steps=[{"step": "Enter city Bengaluru", "op": "type", "value": "Bengaluru"}])
    assert res.passed and page.input_value("#ci") == "Bengaluru", res.log


def test_a_link_drawn_as_a_button_answers_to_a_button_target_in_its_card(page, site):
    asked = []
    r = _runner(asked)
    page.goto(f"{site}/shopcards.html")
    res = r.run(page, "c", steps=[
        {"step": "Add the Patient Ninja to the cart from the list", "op": "click", "target": "Add to cart button of Patient Ninja"},  # noqa: E501
        {"step": "Added", "op": "verify_text", "value": "Patient Ninja added"}])
    assert res.passed, res.log
    shown = [p for p in asked if p.startswith("Test step")]
    assert not shown or "card: Patient Ninja" in shown[0]    # if asked, the card's own button was among the choices


def test_a_repair_that_opens_an_address_it_saw_is_run_as_written():
    import json
    r = TestRunner(lambda p: "{}", validate=False, script_check=None)
    case = "1. Open https://shop.test/\n2. Sort by price | Cheapest first"
    plan = json.dumps({"steps": [{"step": "Open the list sorted by price", "op": "open", "value": "https://shop.test/?orderby=price"}]})
    assert r._steps_from(plan, case, numbered=False)[0]["value"] == "https://shop.test/?orderby=price"
    # the planner's own plan still opens the case's address
    plan = json.dumps({"steps": [{"step": "1. Open https://shop.test/", "op": "open", "value": "shop"}]})
    assert r._steps_from(plan, case, numbered=True)[0]["value"] == "https://shop.test/"


def _absent_repair(page, site, new_check):
    import json

    def llm(prompt):
        return json.dumps({"diagnosis": "the removal notice still names it", "decision": "steps", "steps": [new_check]})
    r = TestRunner(llm, wait=1, settle=0.5, validate=False, backtrack=0, script_check=None)
    page.goto(f"{site}/dialogs.html")
    steps = [{"step": "Open", "op": "open", "value": "x"},
             {"step": "The cart does not list Flying Ninja", "op": "verify_absent", "value": "Flying Ninja"}]
    log = [dict(step="Open", op="open", ok=True, info="", chosen_by="-", code=[], locator=None, key="open|x"),
           dict(step=steps[1]["step"], op="verify_absent", ok=False, info="", chosen_by="-", code=[], locator=None, key="x")]
    case = "1. Open https://shop.test\n2. Remove the Flying Ninja | The cart does not list Flying Ninja"
    return r._replan(page, case, steps, 1, log, "text still shown: Flying Ninja", check=True)


def test_an_absence_checked_in_a_narrower_place_is_the_same_claim(page, site):
    got = _absent_repair(page, site, {"step": "The cart does not list Flying Ninja", "op": "verify_count",
                                      "target": "cart table rows with Flying Ninja", "value": "0"})
    assert [x["op"] for x in got] == ["verify_count"]


def test_an_absence_turned_into_a_presence_is_still_refused(page, site):
    assert _absent_repair(page, site, {"step": "The cart does not list Flying Ninja", "op": "verify_text",
                                       "value": "Flying Ninja"}) == []
