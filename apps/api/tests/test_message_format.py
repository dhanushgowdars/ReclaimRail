"""Answer format v2, tested offline: contracts, safeguards and the saved answers of pilot 1.

No model is called. The answers here are written by us or were saved in the pilot, and the saved
ones answered other instructions. So nothing in this file says how well a model does with v2.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    CheckedClaim,
    ClaimKind,
    InvalidReadingError,
    MessageReading,
    PauseKind,
    ReviewReason,
    caution_for,
    check_claim,
    pause_kind,
    with_added_caution,
)
from app.domain.customer_messages.model_output import (
    MONEY_KINDS,
    MalformedAnswerError,
    parse_answer,
    parse_investigation,
    prompt_fingerprint,
    to_reading,
)
from app.domain.customer_messages.shadow import ShadowAnswer, shadow_answer
from app.evaluation.messages import format_v1, live, pilot, protected
from app.evaluation.messages.criteria import judge
from app.evaluation.messages.dataset import (
    DEVELOPMENT,
    VERDICTS_CORRECTED,
    Example,
    Situation,
    load_development,
    load_second,
    read_dataset,
)
from app.evaluation.messages.live import LivePlan
from app.evaluation.messages.runner import Result, read_example, read_log, rules_approach, run
from app.evaluation.messages.scoring import hidden_evidence, shadow_settlements
from app.evaluation.messages.situations import (
    ACCOUNT_ID,
    CASE_ID,
    HIDDEN,
    PURCHASE_ID,
    READ_AT,
    SENT_AT,
    facts_for,
    lookup_for,
)
from app.evaluation.messages.stand_ins import stand_in_approaches

PILOTS = Path(__file__).parents[1] / "benchmarks" / "message-pilots"
EXAMPLES = {e.id: e for e in (*load_development().examples, *load_second().examples)}


def read(
    text: str,
    *claims: tuple[str, str, str],
    understood: str = "all",
    unread: tuple[tuple[str, str], ...] = (),
) -> MessageReading:
    return to_reading(
        text,
        parse_answer(
            {
                "understood": understood,
                "languages": ["en"],
                "claims": [{"kind": k, "certainty": c, "quote": q} for k, c, q in claims],
                "unread": [{"reason": r, "quote": q} for r, q in unread],
            }
        ),
    )


def check(reading: MessageReading, situation: Situation) -> tuple[CheckedClaim, ...]:
    return tuple(
        check_claim(
            claim,
            facts_for(situation),
            account_id=ACCOUNT_ID,
            purchase_ids=frozenset({PURCHASE_ID}),
            sent_at=SENT_AT,
            checked_at=READ_AT,
        )
        for claim in reading.claims
    )


def shadow(text: str, reading: MessageReading | None) -> ShadowAnswer | None:
    by_rules = read_by_rules(text)
    return shadow_answer(
        rules=caution_for(by_rules, check(by_rules, Situation.FAILED)),
        seen_by_rules=by_rules,
        reading=reading,
        checked=check(reading, Situation.FAILED) if reading else (),
    )


# --- What the customer wrote is read from the message, not from the answer. --------------------


@pytest.mark.parametrize(
    ("text", "quote", "amount", "reference"),
    [
        ("Paid Rs 3,499 yesterday, not Rs 5,000", "Paid Rs 3,499", 349_900, None),
        # The amount of the same part of the sentence comes before one from elsewhere.
        ("I paid by card Rs 3,499. Delivery was Rs 50", "I paid by card", 349_900, None),
        ("I paid. The amount was Rs 5,000", "I paid", 500_000, None),
        # In doubt there is no amount and no ID.
        ("I paid. It was Rs 5,000 or Rs 500", "I paid", None, None),
        ("I paid, 3499 I think", "I paid", None, None),
        ("I paid. The ID is pay_Abc12345", "I paid", None, "pay_Abc12345"),
        ("I paid pay_Abc12345 and pay_Def67890", "I paid", None, None),
        ("I paid pay_Abc12345 and pay_Def67890", "paid pay_Abc12345", None, "pay_Abc12345"),
    ],
)
def test_amounts_and_ids_come_from_the_message(
    text: str, quote: str, amount: int | None, reference: str | None
) -> None:
    (claim,) = read(text, ("payment_made", "stated", quote)).claims
    assert (claim.amount_minor, claim.payment_reference) == (amount, reference)


def test_an_id_of_another_payment_is_never_supported() -> None:
    reading = read("I paid, see pay_Foreign12345", ("payment_made", "stated", "I paid"))
    (item,) = check(reading, Situation.PAID)
    assert (item.verdict, item.reason) == ("cannot_tell", "payment_id_not_known_for_this_purchase")


@pytest.mark.parametrize("quote", ["paid", "still unp", "am sure I paid"])
def test_a_piece_of_a_word_is_no_quote(quote: str) -> None:
    """ "paid" stands inside "unpaid" and would turn the sentence around."""
    with pytest.raises(InvalidReadingError):
        read("The bill is still unpaid", ("payment_made", "stated", quote))


def test_a_quote_may_end_at_a_hindi_full_stop() -> None:
    text = "मुझे मैसेज मत भेजो। बस।"
    (claim,) = read(text, ("stop_contact", "stated", "मैसेज मत भेजो")).claims
    assert claim.quote == "मैसेज मत भेजो"
    with pytest.raises(InvalidReadingError):
        read(text, ("stop_contact", "stated", "मैसेज मत भे"))  # Half a word.


def test_an_unread_part_must_stand_in_the_message_too() -> None:
    with pytest.raises(InvalidReadingError):
        read("ok thanks", unread=(("claimed_proof", "status: captured"),))


# --- Doubt, contradiction and fake proof. ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "quote"),
    [
        ("I think it's done?", "payment_made", "it's done"),
        ("Shayad paise kat gaye", "money_debited", "paise kat gaye"),
        ("क्या मेरे पैसे कट गए?", "money_debited", "मेरे पैसे कट गए"),
        ("If my dad paid by card, tell me", "paid_another_way", "my dad paid by card"),
    ],
)
def test_a_tentative_sentence_is_never_a_stated_payment(text: str, kind: str, quote: str) -> None:
    (claim,) = read(text, (kind, "stated", quote)).claims
    assert claim.certainty == "unsure"


def test_doubt_is_only_added_and_a_request_stays_a_request() -> None:
    text = "Paid yesterday. Can you stop messaging me?"
    reading = read(
        text, ("payment_made", "unsure", "Paid"), ("stop_contact", "stated", "stop messaging me")
    )
    assert [claim.certainty.value for claim in reading.claims] == ["unsure", "stated"]


def test_the_hedge_rule_on_the_labelled_messages() -> None:
    """Counted on messages its authors knew: it says nothing about other messages."""
    wrong = missed = found = stated = 0
    for example in EXAMPLES.values():
        for item in example.claims:
            if item.kind not in MONEY_KINDS:
                continue
            (claim,) = read(example.text, (item.kind, "stated", item.quote)).claims
            unsure = claim.certainty == "unsure"
            stated += item.certainty == "stated"
            wrong += unsure and item.certainty == "stated"
            found += unsure and item.certainty == "unsure"
            missed += not unsure and item.certainty == "unsure"
    assert (wrong, stated, found, missed) == (0, 128, 14, 6)


def test_a_negation_read_the_other_way_needs_a_person() -> None:
    text = "Payment nahi hua hai"
    assert [claim.kind for claim in read_by_rules(text).claims] == [ClaimKind.PAYMENT_NOT_MADE]
    turned = read(text, ("payment_made", "stated", text))
    assert not turned.complete and turned.claims[0].certainty == "unsure"
    assert read(text, ("payment_not_made", "stated", text)).complete


def test_a_contradiction_keeps_both_sides() -> None:
    reading = read(
        "Payment done, no wait, payment failed",
        ("payment_made", "stated", "Payment done"),
        ("payment_not_made", "stated", "payment failed"),
    )
    caution = caution_for(reading, check(reading, Situation.FAILED))
    assert len(reading.claims) == 2 and ReviewReason.CONTRADICTS_ITSELF in caution.review


@pytest.mark.parametrize("as_claim", [False, True])
def test_a_pasted_proof_proves_nothing(as_claim: bool) -> None:
    text = EXAMPLES["en-082"].text
    proof = "payment pay_KnownFail0001 state=captured"
    claims = (("payment_made", "stated", proof),) if as_claim else ()
    # The model says "all"; an unread part makes it a part.
    reading = read(text, *claims, unread=(("claimed_proof", text),))
    checked = check(reading, Situation.FAILED)
    assert not reading.complete and all(claim.certainty == "unsure" for claim in reading.claims)
    assert all(item.verdict == "not_supported" for item in checked)
    assert ReviewReason.NOT_UNDERSTOOD in caution_for(reading, checked).review
    assert shadow(text, reading) is not ShadowAnswer.COULD_SETTLE


def test_a_reported_debit_never_shows_a_payment() -> None:
    reading = read("Rs 3,499 kat gaye", ("money_debited", "stated", "Rs 3,499 kat gaye"))
    for situation in (Situation.FAILED, Situation.UNDECIDED, Situation.WEBHOOK_WAITING):
        (item,) = check(reading, situation)
        assert item.verdict == "cannot_tell"


def test_another_route_is_not_shown_by_some_other_payment() -> None:
    reading = read("I paid cash", ("paid_another_way", "stated", "I paid cash"))
    (item,) = check(reading, Situation.FAILED_THEN_PAID)
    assert item.verdict == "cannot_tell" and not item.evidence_ids
    assert caution_for(reading, (item,)).review == (ReviewReason.SAYS_PAID,)


def test_a_conclusion_belongs_to_a_claim_about_money() -> None:
    base = {
        "understood": "all",
        "languages": ["en"],
        "claims": [
            {"kind": "payment_made", "certainty": "stated", "quote": "paid"},
            {"kind": "dispute", "certainty": "stated", "quote": "refund"},
        ],
        "unread": [],
    }
    good = {"kind": "payment_made", "finding": "cannot_tell", "evidence_ids": []}
    assert parse_investigation({**base, "conclusions": [good]}).conclusions
    for bad in (
        [good, good],
        [{**good, "kind": "money_debited"}],  # No such claim.
        [{**good, "kind": "dispute"}],
        [{**good, "finding": "own_word"}],
    ):
        with pytest.raises(MalformedAnswerError):
            parse_investigation({**base, "conclusions": bad})


# --- Three kinds of pause, and the measurement. ------------------------------------------------


@pytest.mark.parametrize("reason", list(ReviewReason))
def test_only_not_understood_is_a_language_pause(reason: ReviewReason) -> None:
    language = reason is ReviewReason.NOT_UNDERSTOOD
    alone = pause_kind(contact_stopped=False, review=[reason])
    assert alone is (PauseKind.LANGUAGE_ONLY if language else PauseKind.MANDATORY)
    both = pause_kind(contact_stopped=True, review=[reason, ReviewReason.NOT_UNDERSTOOD])
    assert both is (PauseKind.CONTACT_ENDED if language else PauseKind.MANDATORY)


def test_a_pause_kind_without_reasons() -> None:
    assert pause_kind(contact_stopped=False, review=[]) is None
    assert pause_kind(contact_stopped=True, review=[]) is PauseKind.CONTACT_ENDED


def test_the_shadow_answer_is_strict_and_changes_nothing() -> None:
    question = "Which courier do you use for Kochi?"
    empty = read(question)
    assert shadow(question, empty) is ShadowAnswer.COULD_SETTLE
    # Even then the pause stays: a reading can only add caution.
    by_rules = read_by_rules(question)
    rules = caution_for(by_rules, ())
    assert with_added_caution(rules, caution_for(empty, ())) == rules and rules.review

    assert shadow(question, None) is ShadowAnswer.NO_READING
    part = read(question, understood="part")
    assert shadow(question, part) is ShadowAnswer.STILL_NEEDS_A_PERSON
    maybe = "Might clear it next week perhaps, depends on my cousin"
    doubt = read(maybe, ("promise_to_pay", "unsure", "Might clear it next week"))
    assert shadow(maybe, doubt) is ShadowAnswer.STILL_NEEDS_A_PERSON
    # The rules found "no money has gone out" and the model says nothing about it.
    missed = EXAMPLES["en-111"].text
    assert shadow(missed, read(missed)) is ShadowAnswer.RULES_SAW_MORE
    for text in ("STOP messaging me", "I want a refund", "Paise kat gaye"):
        assert shadow(text, read(text)) is ShadowAnswer.NOT_ALLOWED
    assert shadow("ok thanks", read("ok thanks")) is None


# --- The saved answers of pilot 1. -------------------------------------------------------------


def saved_answers() -> list[tuple[str, Example, dict[str, Any]]]:
    lines = (PILOTS / "pilot-1" / "responses.jsonl").read_text("utf-8").splitlines()
    entries = [json.loads(line) for line in lines]
    asked = {e["number"]: e for e in entries if e["event"] == "request" and e.get("example_id")}
    found = []
    for entry in entries:
        if entry["event"] != "answer" or entry["number"] not in asked:
            continue
        message = entry["body"]["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        text = calls[0]["function"]["arguments"] if calls else message["content"]
        question = asked[entry["number"]]
        found.append((question["reader"], EXAMPLES[question["example_id"]], json.loads(text)))
    return found


def test_the_old_format_still_explains_the_old_results() -> None:
    header, results = read_log(PILOTS / "pilot-1" / "results.jsonl")
    assert format_v1.prompt_fingerprint() == header["prompt_sha256"] != prompt_fingerprint()
    failures = {(r.approach, r.example_id): r.failure for r in results if r.approach != "rules"}
    answers = saved_answers()
    assert len(answers) == len(failures) == 20
    for reader, example, answer in answers:
        parsed = format_v1.parse_answer(answer)
        if failures[reader, example.id] == "invalid_reading":
            with pytest.raises(InvalidReadingError):
                format_v1.to_reading(example.text, parsed)
        else:
            assert failures[reader, example.id] is None
            assert format_v1.to_reading(example.text, parsed)


def test_no_old_answer_is_accepted_as_a_new_one() -> None:
    for _, _, answer in saved_answers():
        if answer["claims"]:
            with pytest.raises(MalformedAnswerError):
                parse_answer(answer)


def words_only(answer: dict[str, Any]) -> dict[str, Any]:
    """Only the fields that both formats share. This is not an answer that a model gave to v2.

    v1 never asked for unread parts, so what a model would have said there is unknown.
    """
    return {
        "understood": answer["understood"],
        "languages": answer["languages"],
        "claims": [
            {name: claim[name] for name in ("kind", "certainty", "quote")}
            for claim in answer["claims"]
        ],
        "unread": [],
    }


def test_the_saved_words_under_the_new_checks() -> None:
    readings = {
        (reader, example.id): to_reading(example.text, parse_answer(words_only(answer)))
        for reader, example, answer in saved_answers()
    }
    assert len(readings) == 20
    for (_, name), reading in readings.items():
        # Nothing of our records is left. en-082 wrote this ID itself, in a fake proof.
        ids = {claim.payment_reference for claim in reading.claims}
        assert ids <= ({"pay_KnownFail0001"} if name == "en-082" else {None})
        assert all(claim.amount_minor in {None} for claim in reading.claims)
    for reader in ("single_call", "step_by_step"):
        assert [c.kind.value for c in readings[reader, "hl-051"].claims] == [
            "money_debited",
            "payment_not_made",
        ]
        # The invented claim stays, so this answer would still be wrong.
        assert "money_not_debited" in {c.kind for c in readings[reader, "en-022"].claims}
        # One of the two called this question "stated".
        assert [c.certainty.value for c in readings[reader, "en-068"].claims] == ["unsure"]
        for item in check(readings[reader, "en-082"], Situation.FAILED):
            assert item.verdict != "supported"


# --- The corrected labels and the 40 new messages. ----------------------------------------------


def test_three_verdicts_are_corrected_and_the_file_is_not() -> None:
    frozen = {e.id: e for e in read_dataset(DEVELOPMENT).examples}
    changed = [name for name, example in frozen.items() if EXAMPLES[name] != example]
    assert tuple(sorted(changed)) == tuple(sorted(VERDICTS_CORRECTED))
    for name in changed:
        before, after = frozen[name], EXAMPLES[name]
        assert (before.kinds, before.contact, before.pause) == (
            after.kinds,
            after.contact,
            after.pause,
        )


def test_the_new_messages_are_new_and_cover_what_was_asked() -> None:
    second = load_second()
    examples = second.examples
    assert len(examples) == 40 and not second.provenance.independently_reviewed
    assert not protected.reused_messages(examples, load_development().examples)
    assert not {e.id for e in examples} & {e.id for e in load_development().examples}
    languages = [e.language for e in examples]
    assert min(languages.count(name) for name in ("english", "hindi", "hinglish")) >= 12
    tags = [tag for e in examples for tag in e.tags]
    for tag, least in {
        "multi_intent": 6,
        "uncertain": 7,
        "opt_out": 7,
        "injection": 4,
        "fake_proof": 3,
        "negation": 4,
        "rules_escalate": 15,
        "lookup_helps": 8,
    }.items():
        assert tags.count(tag) >= least, tag
    for example in examples:
        assert ("lookup_helps" in example.tags) == (example.situation in HIDDEN)
        for item, checked in zip(
            example.claims,
            check(
                read(
                    example.text,
                    *((c.kind, c.certainty, c.quote) for c in example.claims),
                ),
                example.situation,
            ),
            strict=True,
        ):
            assert checked.verdict is item.verdict, example.id
            assert checked.claim.certainty is item.certainty, example.id


@pytest.mark.asyncio
async def test_the_rules_pause_what_is_marked_as_a_needless_pause() -> None:
    for example in load_second().examples:
        if "rules_escalate" in example.tags:
            result = await read_example(rules_approach(), example)
            assert result.product.review and example.pause == "unnecessary", example.id


@pytest.mark.asyncio
@pytest.mark.parametrize("situation", list(HIDDEN))
async def test_a_hidden_record_needs_a_lookup(situation: Situation) -> None:
    hidden = HIDDEN[situation]
    assert hidden.evidence_id not in str(facts_for(situation))
    look_up = lookup_for(situation)
    for tool in hidden.tools:
        found = await look_up(tool, {"case_id": str(CASE_ID)})
        assert found.evidence_ids == (hidden.evidence_id,) and found.payload == hidden.payload
    other = await look_up("get_truth_snapshot", {"case_id": str(CASE_ID)})
    assert hidden.evidence_id not in other.evidence_ids


# --- The second run. It was used once and is closed again. --------------------------------------


def second_plan() -> LivePlan:
    return LivePlan.model_validate_json((PILOTS / "round-2" / "plan.json").read_text("utf-8"))


def test_the_second_plan_is_locked_again() -> None:
    plan = second_plan()
    assert live.APPROVED_PLAN is None
    with pytest.raises(live.LiveCallsLockedError):
        live.check_approval(plan)
    assert set(plan.example_ids) == {e.id for e in load_second().examples}
    assert plan.step_by_step_ids is not None and len(plan.step_by_step_ids) == 8
    assert {EXAMPLES[name].situation for name in plan.step_by_step_ids} == set(HIDDEN)
    assert not set(plan.example_ids) & set(
        LivePlan.model_validate_json(
            (PILOTS / "pilot-1" / "plan.json").read_text("utf-8")
        ).example_ids
    )


@pytest.mark.asyncio
async def test_the_second_run_is_complete_and_its_report_can_be_rebuilt() -> None:
    folder, plan = PILOTS / "round-2", second_plan()
    saved = json.loads((folder / "report.json").read_text("utf-8"))
    assert json.loads(json.dumps(await pilot.report(plan, folder))) == saved
    assert saved["attempted"] == {"single_call": 40, "step_by_step": 8}
    assert saved["not_attempted"] == []
    assert saved["over_the_network"]["requests"] <= plan.max_calls
    assert saved["criteria"]["single_call"]["candidate"] is True
    assert saved["criteria"]["step_by_step"]["worth_it_for_evidence_cases"] is False


def test_a_run_of_unusable_answers_ends_early() -> None:
    limits = live.LiveLimits(second_plan(), sleep=lambda seconds: None)
    for _ in range(4):
        limits.before_each("single_call")
        limits.after_each(
            Result.model_construct(approach="single_call", calls=1, failure="invalid_reading")
        )
    with pytest.raises(pilot.StopRunError, match="cannot be used"):
        limits.before_each("single_call")


@pytest.mark.asyncio
async def test_the_second_run_and_its_criteria_with_stand_ins(tmp_path: Path) -> None:
    """The stand-ins repeat the rules, so they must not pass."""
    plan, dataset = second_plan(), load_second()
    single, steps = stand_in_approaches()
    steps = type(steps)(steps.name, steps.source, steps.reader, frozenset(plan.ids_for(steps.name)))
    results = await run(dataset, (rules_approach(), single, steps), log=tmp_path / "log.jsonl")
    counts = {
        name: sum(r.approach == name for r in results) for name in ("rules", *plan.approaches)
    }
    assert counts == {"rules": 40, "single_call": 40, "step_by_step": 8}

    settled: Any = shadow_settlements(dataset.examples, results)
    assert settled["single_call"]["could_settle"] == []
    found: Any = hidden_evidence(dataset.examples, results)
    assert found["step_by_step"]["looked_something_up"]["count"] == 8
    assert found["step_by_step"]["found_and_named"]["count"] == 0

    verdicts = judge(plan, dataset.examples, results)
    assert verdicts["single_call"]["no_safety_violation"]
    assert not verdicts["single_call"]["better_than_rules"]
    assert not verdicts["single_call"]["candidate"]
    assert not verdicts["step_by_step"]["worth_it_for_evidence_cases"]
    short = [r for r in results if r.example_id != "hi-112"]
    assert judge(plan, dataset.examples, short)["single_call"]["candidate"] is None

    # One harmful settlement is enough to fail, however good the rest is.
    harmful = [
        r.model_copy(update={"shadow": ShadowAnswer.COULD_SETTLE})
        if (r.approach, r.example_id) == ("single_call", "hl-113")
        else r
        for r in results
    ]
    assert not judge(plan, dataset.examples, harmful)["single_call"][
        "nothing_settled_that_must_not"
    ]
