"""The two parts of the AI beside the rules for payments: built, and they may ask nobody (AR-02,
AR-03, AR-17).

Four things are shown. With every setting, a key and a chosen mode nothing leaves this computer.
With a gate that only a test hands over, both paths work with a stand-in. Whatever comes back, or
does not, the answer of the rules stays. And no plan changes. No model is asked anywhere.
"""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, text

from app.core.config import Settings, get_settings
from app.db.models.customer_message import AIProviderCircuit
from app.db.models.intelligence import (
    DecisionLook,
    ExperimentAssignment,
    FailureDiagnosis,
    FailureHypothesis,
    StrategyChoice,
)
from app.db.models.payment_promise import AIPartAnswerRecord, AIPartModeRecord
from app.db.models.recovery import RecoveryAction, RecoveryAgentRun
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, Gate, PartMode
from app.services import decision_intelligence, payment_ai, payment_intelligence
from app.services.ai_part_runtime import ceiling_of, installed_reader
from app.services.customer_message_ai_modes import (
    AIModes,
    AnswerRecord,
    Gates,
    ModeRefusedError,
    ModesInMemory,
    no_gate_has_passed,
)
from app.services.customer_message_readers import NotAskedError
from app.services.decision_intelligence import DecisionIntelligence
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.payment_ai import desk_of
from app.services.payment_promise_store import StoredModes
from app.services.provider_requests import Desk
from app.services.shadow_diagnosis import OpenQuestions
from app.workers.incident_detection_worker import IntelligenceSteps
from tests.test_customer_message_ai_integration import clean_queue, passed, say, used
from tests.test_decision_look_integration import (
    CONTACT_KEY,
    clean,
    of_case,
    of_purchase,
    use,
)
from tests.test_message_shadow_integration import (
    HOSTS,
    KEY,
    MODELS,
    _our_ports,
    rows_of_every_table,
    tried,
)
from tests.test_payment_diagnosis_integration import ask_razorpay
from tests.test_payment_intelligence_integration import open_question
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, mark_orders_checked, shop
from tests.test_sequence_diagnosis_task import GOOD
from tests.test_shop_runtime_integration import Runtime, runtime

__all__ = ["clean", "clean_queue", "runtime", "shop", "tried", "use"]

EXPLAINS, CHOOSES = AIPart.FAILURE_EXPLANATION, AIPart.RECOVERY_STRATEGIST
VERSIONS = {
    EXPLAINS: "groq/openai/gpt-oss-120b/sequence-diagnosis-v1",
    CHOOSES: "groq/openai/gpt-oss-120b/strategist-v2",
}
NO_GATE = "gate_missing:budget_approved_by_the_owner"
NOBODY = {
    "option": "no_contact",
    "reasons": ["contact_unlikely_to_help"],
    "evidence_ids": ["evidence-1"],
}


def everything(provider: str = "groq", **changes: Any) -> dict[str, Any]:
    """Every setting that the two parts have, with invented keys."""
    return {
        "payment_diagnosis_model": "shadow",
        "recovery_strategist_mode": "shadow",
        "payment_ai_provider": provider,
        "payment_ai_model": MODELS[provider],
        "groq_api_key": SecretStr(KEY),
        "gemini_api_key": SecretStr(KEY),
        "razorpay_key_id": SecretStr("rzp_test_invented"),
    } | changes


async def choose(shop: Shop, desk: Desk, mode: AIMode = AIMode.SHADOW) -> ModesInMemory:
    """A person chose this mode. The explanation is stored; the other one is kept in memory,
    so that these tests choose freely what it says."""
    if desk.part is EXPLAINS:
        async with shop.sessions.begin() as session:
            await session.merge(
                AIPartModeRecord(
                    account_id=shop.account_id,
                    part=desk.part.value,
                    mode=mode.value,
                    reader_version=desk.version,
                    changed_at=at(0),
                    changed_by="asha",
                    reason="Let us look",
                    version=1,
                )
            )
    memory = ModesInMemory()
    memory.modes[shop.account_id, desk.part] = PartMode(
        shop.account_id, desk.part, mode, desk.version, version=1
    )
    return memory


async def ready(
    shop: Shop,
    part: AIPart,
    current: Settings,
    *,
    gates: Gates | None = None,
    http: httpx2.AsyncBaseTransport | None = None,
    mode: AIMode | None = AIMode.SHADOW,
) -> Desk:
    """With the gate of a test, unless another one is named."""
    first = desk_of(current, part)
    assert first is not None
    memory = await choose(shop, first, mode) if mode is not None else ModesInMemory()
    named = {} if part is EXPLAINS else {"modes": lambda _: memory}
    gates = gates or passed(first.version, part=part)
    found = desk_of(current, part, gates=gates, http=http, **named)
    assert found is not None
    return found


# --- A stand-in for the provider. -----------------------------------------------------------------

Answering = Callable[[httpx2.Request], httpx2.Response | Awaitable[httpx2.Response]]


class StandInProvider(httpx2.MockTransport):
    def __init__(self, said: object = None, *, answer: Answering | None = None) -> None:
        self.requests: list[httpx2.Request] = []

        async def reply(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            if answer is not None:
                found = answer(request)
                return found if isinstance(found, httpx2.Response) else await found
            return httpx2.Response(
                200,
                json={
                    "model": "served-by-a-stand-in",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": said if isinstance(said, str) else json.dumps(said)
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 900, "completion_tokens": 120},
                },
            )

        super().__init__(reply)

    def sent(self) -> dict[str, Any]:
        (request,) = self.requests
        return dict(json.loads(request.content))


async def hangs(_: httpx2.Request) -> httpx2.Response:
    await asyncio.sleep(30)
    raise AssertionError("nobody waits so long")


# Every way in which no usable answer comes.
BREAKS = ("down", "no_quota", "key_refused", "too_late", "no_json", "another_form")


def broken(name: str) -> StandInProvider:
    return {
        "down": lambda: StandInProvider(answer=lambda _: httpx2.Response(503)),
        "no_quota": lambda: StandInProvider(answer=lambda _: httpx2.Response(429)),
        "key_refused": lambda: StandInProvider(answer=lambda _: httpx2.Response(401)),
        "too_late": lambda: StandInProvider(answer=hangs),
        "no_json": lambda: StandInProvider("I think you should call them"),
        "another_form": lambda: StandInProvider({"approve": True}),
    }[name]()


# --- Both parts, each on its own way. -------------------------------------------------------------


async def stored_by_rules(shop: Shop, current: Settings, minute: float = 11) -> None:
    async with shop.sessions.begin() as session:
        await payment_intelligence.diagnose_and_store(
            session, purchase_id=(await shop.purchase()).id, as_of=at(minute), reader_for=None
        )


async def explain(shop: Shop, desk: Desk, minute: float = 12) -> dict[str, int]:
    counts = await OpenQuestions(shop.sessions, desk, clock=lambda: at(minute)).run()
    return {name: number for name, number in counts.items() if number}


async def plan(shop: Shop, intelligence: DecisionIntelligence | None, minute: float = 30) -> None:
    await mark_orders_checked(shop)
    result = await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(minute),
        batch_size=100,
        contact_key=CONTACT_KEY,
        intelligence=intelligence,
    )
    assert result.failed_ids == () and len(result.planned_case_ids) == 1


async def failed_and_told(shop: Shop) -> None:
    """A statement of the customer is attached. Without one the strategist has nothing to say."""
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await say(shop, "payment nahi hua", 3)


async def planned(shop: Shop) -> list[object]:
    actions = [
        (row.action_type, row.status, row.policy_outcome)
        for row in await of_case(shop, RecoveryAction)
    ]
    decisions = [
        (row.intervention, row.reasons) for row in await of_case(shop, RecoveryDecisionRecord)
    ]
    return [actions, decisions, len(await of_case(shop, RecoveryAgentRun))]


# --- Nothing leaves. ------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["groq", "gemini"])
async def test_with_every_key_setting_and_mode_no_explanation_is_asked_for(
    shop: Shop, use: Any, tried: list[str], provider: str
) -> None:
    current = use(**everything(provider))
    await open_question(shop)
    await stored_by_rules(shop, current)
    desk = await ready(shop, EXPLAINS, current, gates=no_gate_has_passed)
    # As the worker calls it, and as the class is called directly.
    shown, problem = await IntelligenceSteps(
        shop.sessions, current, desk=desk_of(current, EXPLAINS)
    ).ask_what_is_open()
    assert (shown["explanations_asked"], shown["explanations_gate_missing"], problem) == (
        0,
        1,
        False,
    )
    assert await explain(shop, desk) == {"gate_missing": 1}
    assert tried == [] and await used(shop, "shop", "ai_calls", shop.account_id) == 0
    assert await of_diagnosis(shop) == []

    # The control: with the gate the same settings do try to reach the provider.
    assert (await explain(shop, await ready(shop, EXPLAINS, current)))["asked"] == 1
    assert HOSTS[provider] in tried


async def of_diagnosis(shop: Shop) -> list[FailureHypothesis]:
    (row,) = await of_purchase(shop, FailureDiagnosis)
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(FailureHypothesis).where(FailureHypothesis.diagnosis_id == row.id)
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["groq", "gemini"])
async def test_with_every_key_setting_and_mode_no_strategist_is_asked(
    shop: Shop, use: Any, tried: list[str], provider: str
) -> None:
    current = use(**everything(provider))
    await failed_and_told(shop)
    # As the worker makes it. Here even the shop has chosen the mode.
    product = decision_intelligence.decision_intelligence(shop.sessions)
    assert product is not None and product._desk is None
    desk = await ready(shop, CHOOSES, current, gates=no_gate_has_passed)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert (look.strategy, look.problems) == ("drawn", [])
    assert (choice.eligible, choice.ruling) == (None, "not_eligible")
    assert tried == [] and await used(shop, "shop", "ai_calls", shop.account_id) == 0
    await shop.cleanup()

    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    assert HOSTS[provider] in tried


@pytest.mark.asyncio
@pytest.mark.parametrize("part", [EXPLAINS, CHOOSES])
async def test_who_asks_the_desk_directly_is_refused_as_well(
    shop: Shop, use: Any, tried: list[str], part: AIPart
) -> None:
    current = use(**everything())
    await shop.webhook("a", "failed", 0)
    desk = await ready(shop, part, current, gates=no_gate_has_passed)
    question = desk.question(
        shop.sessions,
        account_id=shop.account_id,
        purchase_id=(await shop.purchase()).id,
        about=uuid4(),
        clock=lambda: at(1),
    )
    for reason in (NO_GATE, "asked_already"):
        with pytest.raises(NotAskedError, match=reason):
            await question.ask(instruction="", prompt="", schema={})
    assert tried == [] and not question.sent


@pytest.mark.asyncio
@pytest.mark.parametrize("part", [EXPLAINS, CHOOSES])
@pytest.mark.parametrize(
    "wrong",
    [
        {"mode": None},
        {"mode": AIMode.OFF},
        {"mode": AIMode.RECORDED},
        {"part": "the other one"},
        {"part": AIPart.MESSAGE_READER},
        {"gate": Gate.OWNER},
        {"gate": Gate.QUALITY},
        {"version": "groq/openai/gpt-oss-20b/strategist-v2"},
        {"version": "groq/openai/gpt-oss-120b/strategist-v1"},
        {"version": "single_call/p2+v2:groq:openai/gpt-oss-120b"},
    ],
    ids=str,
)
async def test_each_missing_or_wrong_piece_alone_keeps_the_request_here(
    shop: Shop, use: Any, tried: list[str], part: AIPart, wrong: dict[str, Any]
) -> None:
    current = use(**everything())
    mode = wrong.get("mode", AIMode.SHADOW)
    named = {"version": VERSIONS[part], "part": part} | {
        key: value for key, value in wrong.items() if key != "mode"
    }
    if named["part"] == "the other one":
        named["part"] = CHOOSES if part is EXPLAINS else EXPLAINS
    desk = await ready(shop, part, current, gates=passed(**named), mode=mode)
    assert desk.version == VERSIONS[part]
    if part is EXPLAINS:
        await open_question(shop)
        await stored_by_rules(shop, current)
        counts = await explain(shop, desk)
        assert "asked" not in counts and await of_diagnosis(shop) == []
    else:
        await failed_and_told(shop)
        await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
        (choice,) = await of_purchase(shop, StrategyChoice)
        assert (choice.ruling, choice.strategist_option) == ("not_eligible", None)
    assert tried == [] and await used(shop, "shop", "ai_calls", shop.account_id) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("part", [EXPLAINS, CHOOSES])
async def test_a_gate_taken_back_after_counting_still_stops_the_request(
    shop: Shop, use: Any, tried: list[str], part: AIPart
) -> None:
    current, open_for = use(**everything()), [True]

    def counted(_: AIPart) -> Any:
        return passed(VERSIONS[part], part=part)(part) if open_for[0] else ()

    desk = await ready(shop, part, current, gates=counted)
    await shop.webhook("a", "failed", 0)
    question = desk.question(
        shop.sessions,
        account_id=shop.account_id,
        purchase_id=(await shop.purchase()).id,
        about=uuid4(),
        clock=lambda: at(1),
    )
    count = question._count

    async def then_taken_back(*given: Any, **named: Any) -> str | None:
        refused = await count(*given, **named)
        open_for[0] = False
        return refused

    question._count = then_taken_back  # type: ignore[method-assign]
    with pytest.raises(NotAskedError, match=r"^budget_approved_by_the_owner$"):
        await question.ask(instruction="", prompt="", schema={})
    assert tried == [] and not question.sent


# --- The real processes. --------------------------------------------------------------------------

PROCESS = """
import json, runpy, sys
tried, ours = [], set(json.loads(sys.argv.pop(1)))
def watch(event, arguments):
    if event == "socket.connect" and isinstance(arguments[1], tuple):
        host, port = arguments[1][:2]
    elif event == "socket.getaddrinfo":
        host, port = arguments[:2]
    else:
        return
    host = host.decode() if isinstance(host, bytes) else str(host)
    if host in ("127.0.0.1", "::1", "localhost") and port in ours:
        return
    tried.append(host)
    raise ConnectionRefusedError("Nothing leaves a test")
sys.addaudithook(watch)
module, gate = sys.argv.pop(1), sys.argv.pop(1)
sys.argv = [module, "--once"]
if gate == "none":
    runpy.run_module("app.workers." + module, run_name="__main__", alter_sys=True)
else:
    import asyncio
    from app.domain.customer_messages.ai_modes import AIPart
    from app.workers.incident_detection_worker import run_incident_detection_worker
    from tests.test_customer_message_ai_integration import passed
    gates = passed(gate, part=AIPart.FAILURE_EXPLANATION)
    asyncio.run(run_incident_detection_worker(run_once=True, gates=gates))
print("TRIED", json.dumps(tried))
"""


def process(module: str, gate: str = "none") -> list[str]:
    ours = get_settings()
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.lower().endswith("_proxy") and not name.startswith("RECLAIMRAIL_")
    } | {
        "RECLAIMRAIL_APP_ENV": "test",
        "RECLAIMRAIL_DATABASE_URL": ours.database_url.get_secret_value(),
        "RECLAIMRAIL_REDIS_URL": ours.redis_url.get_secret_value(),
        "RECLAIMRAIL_SHADOW_DIAGNOSIS_ENABLED": "true",
        "RECLAIMRAIL_SHADOW_LEARNING_ENABLED": "true",
        "RECLAIMRAIL_LEARNING_DRAW_KEY": "a key for draws that only these tests use",
        "RECLAIMRAIL_PAYMENT_DIAGNOSIS_MODEL": "shadow",
        "RECLAIMRAIL_RECOVERY_STRATEGIST_MODE": "shadow",
        "RECLAIMRAIL_PAYMENT_AI_PROVIDER": "groq",
        "RECLAIMRAIL_PAYMENT_AI_MODEL": MODELS["groq"],
        "RECLAIMRAIL_GROQ_API_KEY": KEY,
        "RECLAIMRAIL_RAZORPAY_KEY_ID": "rzp_test_invented",
        "RECLAIMRAIL_RECOVERY_GENERAL_INTAKE_ENABLED": "true",
        "RECLAIMRAIL_RECOVERY_GENERAL_INTAKE_EVIDENCE_REF": "only a test",
        "RECLAIMRAIL_CONTACT_FINGERPRINT_KEY": "a contact key that only tests use",
        # The process has the real time, and this test also runs at night.
        "RECLAIMRAIL_CONTACT_HOURS_START": "0",
        "RECLAIMRAIL_CONTACT_HOURS_END": "24",
        # Somebody hopes that a variable opens the gate.
        "RECLAIMRAIL_PAYMENT_AI_GATES": '["budget_approved_by_the_owner"]',
    }
    done = subprocess.run(  # noqa: S603 - our own interpreter and our own text
        [sys.executable, "-c", PROCESS, json.dumps(sorted(_our_ports(ours))), module, gate],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2_000:]
    assert KEY not in done.stdout + done.stderr
    (line,) = [line for line in done.stdout.splitlines() if line.startswith("TRIED ")]
    return list(json.loads(line.removeprefix("TRIED ")))


@pytest.mark.asyncio
async def test_the_real_worker_with_everything_set_asks_nobody(shop: Shop, use: Any) -> None:
    current = use(**everything())
    now = (datetime.now(UTC) - at(0)).total_seconds() / 60
    card = {"method": "card"}
    for name, ago, reason in (("a", 40, "incorrect_otp"), ("b", 30, "authentication_failed")):
        await shop.webhook(name, "failed", now - ago, extra=card | {"error_reason": reason})
    await ready(shop, EXPLAINS, current)
    assert await asyncio.to_thread(process, "incident_detection_worker") == []
    assert await of_diagnosis(shop) == [], "the rules stored their answer, and nobody was asked"
    # The control: the same process notices a request when a test hands the gate over.
    assert HOSTS["groq"] in await asyncio.to_thread(
        process, "incident_detection_worker", VERSIONS[EXPLAINS]
    )
    (kept,) = await of_diagnosis(shop)
    assert (kept.outcome, kept.cause) == ("failed", None)


@pytest.mark.asyncio
async def test_the_real_worker_before_a_plan_asks_nobody(shop: Shop) -> None:
    now = (datetime.now(UTC) - at(0)).total_seconds() / 60
    await shop.webhook("a", "failed", now - 40)
    await shop.allow_contact(now - 40)
    await say(shop, "payment nahi hua", now - 35)
    await mark_orders_checked(shop)
    assert await asyncio.to_thread(process, "payment_lab_recovery_worker") == []
    (look,), (choice,) = await of_case(shop, DecisionLook), await of_purchase(shop, StrategyChoice)
    assert (look.strategy, look.problems) == ("drawn", [])
    assert (choice.ruling, choice.strategist_option) == ("not_eligible", None)


# --- Settings and modes. --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"app_env": "production"}, "not for production"),
        ({"razorpay_key_id": "rzp_live_invented"}, "Test Mode key"),
        ({"razorpay_key_id": None}, "Test Mode key"),
        ({"payment_ai_provider": None}, "payment_ai_provider is missing"),
        ({"payment_ai_provider": ""}, "payment_ai_provider is missing"),
        ({"payment_ai_provider": "gemini"}, "API key of payment_ai_provider"),
        ({"payment_ai_model": None}, "payment_ai_model is missing"),
        ({"groq_api_key": None}, "API key"),
        # The provider of the messages is no provider for this.
        (
            {"payment_ai_provider": None, "customer_message_ai_provider": "groq"},
            "payment_ai_provider is missing",
        ),
        ({"shadow_diagnosis_enabled": False}, "needs shadow_diagnosis_enabled"),
        ({"shadow_learning_enabled": False}, "needs shadow_learning_enabled"),
        ({"payment_diagnosis_model": "live"}, "payment_diagnosis_model"),
        ({"recovery_strategist_mode": "live"}, "recovery_strategist_mode"),
        ({"recovery_strategist_mode": "recorded"}, "recovery_strategist_mode"),
    ],
    ids=str,
)
def test_without_each_piece_the_product_does_not_start(changes: dict[str, Any], why: str) -> None:
    complete = everything() | {
        "_env_file": None,
        "app_env": "test",
        "gemini_api_key": None,
        "groq_api_key": KEY,
        "razorpay_key_id": "rzp_test_invented",
        "shadow_diagnosis_enabled": True,
        "shadow_learning_enabled": True,
        "learning_draw_key": "a key for draws that only these tests use",
    }
    assert Settings(**complete).payment_ai_problems() == []
    with pytest.raises(ValidationError, match=why) as error:
        Settings(**(complete | changes))
    assert KEY not in str(error.value.errors(include_input=False))


@pytest.mark.parametrize("part", [EXPLAINS, CHOOSES])
def test_settings_that_were_changed_later_open_no_desk(
    part: AIPart, caplog: pytest.LogCaptureFixture
) -> None:
    usual = Settings(_env_file=None).model_copy(
        update=everything(shadow_diagnosis_enabled=True, shadow_learning_enabled=True)
    )
    assert desk_of(usual, part) is not None and installed_reader(part, usual) == VERSIONS[part]
    for changes in (
        {"app_env": "production"},
        {"razorpay_key_id": SecretStr("rzp_live_invented")},
        {"groq_api_key": None},
        {"payment_ai_model": " "},
    ):
        changed = usual.model_copy(update=changes)
        assert desk_of(changed, part) is None and installed_reader(part, changed) is None
    assert "stays off" in caplog.text and KEY not in caplog.text
    off = Settings(_env_file=None)
    assert desk_of(off, part) is None and ceiling_of(part, off) is AIMode.OFF
    assert (off.payment_diagnosis_model, off.recovery_strategist_mode) == ("off", "off")


@pytest.mark.asyncio
async def test_the_entry_for_the_modes_opens_nothing(runtime: Runtime) -> None:
    shop, current = runtime.shop, runtime.settings
    for name, value in everything(
        shadow_diagnosis_enabled=True, shadow_learning_enabled=True
    ).items():
        setattr(current, name, value)

    async def turn(part: AIPart, mode: str) -> Any:
        return await runtime.act(
            f"/recovery/ai-modes/{part.value}",
            account_id=shop.account_id,
            mode=mode,
            expected_version=0,
            operator_id="asha",
            reason="Let us try",
        )

    for part in (EXPLAINS, CHOOSES):
        for mode in ("shadow", "live"):
            refused = await turn(part, mode)
            assert refused.status_code == 409 and "budget_approved_by_the_owner" in refused.text
    assert (await turn(CHOOSES, "recorded")).status_code == 409, "it has no saved answers here"
    modes = (await runtime.look("/recovery/ai-modes"))["modes"]
    shown = {
        AIPart(m["part"]): (m["in_force"], m["ceiling"], m["reader_version"])
        for m in modes
        if m["account_id"] == shop.account_id
    }
    for part in (EXPLAINS, CHOOSES):
        assert shown[part] == ("off", "shadow", VERSIONS[part])


@pytest.mark.asyncio
async def test_the_strategist_can_be_switched_on_and_off_for_a_shop(
    shop: Shop, use: Any, tried: list[str]
) -> None:
    """The tables keep its mode and its answers. Its gates still hold every request here."""
    current = use(**everything())
    desk = desk_of(current, CHOOSES)
    assert desk is not None
    approved = passed(VERSIONS[CHOOSES], part=CHOOSES)
    now = at(0)

    async def move(mode: AIMode, version: int, *, gates: Gates = no_gate_has_passed) -> PartMode:
        async with shop.sessions.begin() as session:
            modes = AIModes(StoredModes(session), ceiling=AIMode.SHADOW, gates=gates)
            return await modes.set_mode(
                shop.account_id,
                CHOOSES,
                mode,
                reader_version=VERSIONS[CHOOSES],
                by="asha",
                reason="Let us look",
                now=now,
                expected_version=version,
            )

    with pytest.raises(ModeRefusedError):
        await move(AIMode.SHADOW, 0)
    stored = await move(AIMode.SHADOW, 0, gates=approved)
    assert (stored.mode, stored.version) == (AIMode.SHADOW, 1)
    async with shop.sessions.begin() as session:
        kept = await StoredModes(session).get(shop.account_id, CHOOSES)
        assert kept is not None and (kept.mode, kept.version) == (AIMode.SHADOW, 1)
        assert await StoredModes(session).add_answer(
            AnswerRecord(
                f"strategist:{shop.account_id}",
                shop.account_id,
                CHOOSES,
                AIMode.SHADOW,
                1,
                AnswerFate.NO_ANSWER,
                None,
                now,
            )
        )
    # The mode is on, and without its gate nobody is asked.
    await failed_and_told(shop)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,) = await of_purchase(shop, StrategyChoice)
    assert (tried, choice.ruling) == ([], "not_eligible")

    assert (await move(AIMode.OFF, 1)).mode is AIMode.OFF, "down is always possible"


@pytest.mark.asyncio
async def test_a_named_way_reaches_the_strategist_as_one_closed_word(shop: Shop, use: Any) -> None:
    """Also without any claim: the customer wrote something that our rules understand."""
    current = use(**everything())
    asks = NOBODY | {"reasons": ["customer_named_method"], "evidence_ids": ["evidence-2"]}
    http = StandInProvider(asks)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await say(shop, "payment nahi hua", 2)
    await say(shop, "Payment failed, I want to pay by card", 3)
    await plan(
        shop,
        DecisionIntelligence(
            shop.sessions, current, strategist=await ready(shop, CHOOSES, current, http=http)
        ),
    )
    (choice,) = await of_purchase(shop, StrategyChoice)
    sent = http.sent()
    evidence = json.loads(sent["messages"][-1]["content"])["evidence"]
    named = {item["kind"]: item["value"] for item in evidence if item["kind"].startswith("named")}
    assert named == {"named_method": "card"}
    assert "Can I pay" not in json.dumps(sent)
    # A claim was cited and not the named way, so the reason has nothing to stand on.
    assert [item["kind"] for item in evidence][1] == "customer_claim"
    assert choice.ruling == "reason_without_its_evidence"
    assert (choice.drawn, choice.in_force) == (choice.fixed_option, False)


# --- The explanation, with a stand-in. ------------------------------------------------------------


def differences(before: dict[str, list[str]], after: dict[str, list[str]]) -> set[str]:
    return {name for name in after if after[name] != before[name]}


@pytest.mark.asyncio
async def test_an_explanation_is_stored_beside_the_rules_and_changes_nothing(
    shop: Shop, use: Any
) -> None:
    current, held = use(**everything(payment_ai_max_output_tokens=512)), []

    async def looks_around(_: httpx2.Request) -> httpx2.Response:
        async with shop.sessions() as session:
            held.append(
                await session.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                        " AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
                    )
                )
            )
        return await StandInProvider(GOOD).handle_async_request(_)

    http = StandInProvider(answer=looks_around)
    await open_question(shop)
    await shop.allow_contact()
    await stored_by_rules(shop, current)
    desk = await ready(shop, EXPLAINS, current, http=http)
    before = await rows_of_every_table(shop)
    assert await explain(shop, desk) == {"asked": 1, "citations_exist": 1}
    assert differences(before, await rows_of_every_table(shop)) == {
        "failure_hypotheses",
        "ai_part_answers",
        "customer_message_usage",
    }
    assert held == [0], "nothing is open while somebody is asked"

    (diagnosis,), (guess,) = await of_purchase(shop, FailureDiagnosis), await of_diagnosis(shop)
    assert diagnosis.answer == "hypothesis" and guess.cause in diagnosis.causes
    assert (guess.cause, guess.outcome, guess.provider, guess.model) == (
        "wrong_details",
        "citations_exist",
        "groq",
        "served-by-a-stand-in",
    )
    # The reason that Razorpay sent for the second try of this purchase.
    assert guess.citations == GOOD["citations"]
    async with shop.sessions() as session:
        (kept,) = await session.scalars(
            select(AIPartAnswerRecord).where(AIPartAnswerRecord.account_id == shop.account_id)
        )
    assert (kept.part, kept.mode, kept.call_id) == (
        EXPLAINS.value,
        "shadow",
        f"failure-hypothesis:{guess.id}",
    )

    sent = http.sent()
    assert (sent["model"], sent["temperature"], sent["max_completion_tokens"]) == (
        MODELS["groq"],
        0,
        512,
    )
    for private in (shop.order_id, shop.account_id, str(AMOUNT), str(diagnosis.id), "pay_"):
        assert private not in json.dumps(sent)
    # What was reserved is corrected to what was used.
    assert await used(shop, "shop", "ai_tokens", shop.account_id) == 1_020
    # It has its answer. Nobody is asked again.
    assert await explain(shop, desk, 13) == {} and len(http.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["known_cause", "cannot_be_known"])
async def test_only_where_more_than_one_cause_is_open_somebody_is_asked(
    shop: Shop, use: Any, answer: str
) -> None:
    current, http = use(**everything()), StandInProvider(GOOD)
    reason = "incorrect_pin" if answer == "known_cause" else "a_new_reason"
    await shop.webhook("a", "failed", 0, extra={"method": "card", "error_reason": reason})
    await ask_razorpay(shop, "a", reason)
    await stored_by_rules(shop, current, 60)
    (row,) = await of_purchase(shop, FailureDiagnosis)
    # Where the rules know nothing they leave no cause open, so there is none to pick.
    assert (row.answer, len(row.causes)) == (answer, int(answer == "known_cause"))
    assert await explain(shop, await ready(shop, EXPLAINS, current, http=http)) == {}
    assert http.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        *BREAKS,
        GOOD | {"citations": []},
        GOOD | {"cause": "risk_check"},
        GOOD | {"citations": [GOOD["citations"][0] | {"value": "made_up"}]},  # type: ignore[index]
        GOOD | {"citations": [GOOD["citations"][0] | {"evidence_id": "attempt-9"}]},  # type: ignore[index]
    ],
    ids=lambda value: value if isinstance(value, str) else json.dumps(value)[:60],
)
async def test_without_a_usable_explanation_the_rules_stand(
    shop: Shop, use: Any, answer: object
) -> None:
    current = use(**everything()).model_copy(update={"payment_ai_timeout_seconds": 0.3})
    http = broken(answer) if isinstance(answer, str) else StandInProvider(answer)
    await open_question(shop)
    await stored_by_rules(shop, current)
    before = (await rows_of_every_table(shop))["failure_diagnoses"]
    counts = await explain(shop, await ready(shop, EXPLAINS, current, http=http))
    assert counts["asked"] == 1
    (guess,) = await of_diagnosis(shop)
    assert guess.outcome in {"failed", "discarded"} and guess.problem
    assert (guess.cause, guess.sentence, guess.citations or []) == (None, None, [])
    assert (await rows_of_every_table(shop))["failure_diagnoses"] == before
    async with shop.sessions() as session:
        circuit = await session.get(AIProviderCircuit, "groq")
    # Without a quota or a key the provider rests, and nobody else asks it either.
    assert (circuit is not None and circuit.open_until is not None) == (
        answer in ("no_quota", "key_refused")
    )


@pytest.mark.asyncio
async def test_new_facts_or_a_newer_diagnosis_end_an_open_question(shop: Shop, use: Any) -> None:
    current, http = use(**everything()), StandInProvider(GOOD)
    await open_question(shop)
    await stored_by_rules(shop, current)
    desk = await ready(shop, EXPLAINS, current, http=http)
    await shop.webhook("c", "failed", 11.5, extra={"error_reason": "incorrect_pin"})
    assert await explain(shop, desk) == {"facts_changed": 1}
    assert http.requests == []


# --- The strategist, with a stand-in. -------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_answer_of_the_strategist_is_stored_and_the_rule_carries_out_the_step(
    shop: Shop, use: Any
) -> None:
    current, http = use(**everything()), StandInProvider(NOBODY)
    await failed_and_told(shop)
    await plan(shop, None)
    by_rules = await planned(shop)
    await shop.cleanup()

    await failed_and_told(shop)
    await plan(shop, DecisionIntelligence(shop.sessions, current))
    without = await of_everything(shop)
    await shop.cleanup()

    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    before = await rows_of_every_table(shop)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    beside = await of_everything(shop)
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert (look.strategy, look.problems, look.decided_by) == ("drawn", [], "fixed_rule")
    # It wanted nobody to write. Nobody ever tried that here, so it would not even count.
    assert (choice.eligible, choice.strategist_option, choice.ruling) == (
        "a_statement_is_attached",
        "no_contact",
        "option_has_too_few_outcomes",
    )
    assert choice.settings_used["strategist"] == VERSIONS[CHOOSES]
    assert (choice.state, choice.drawn, choice.in_force) == ("fixed", choice.fixed_option, False)
    assert choice.half is None, "no coin was thrown for it"

    assert by_rules == without[0], "the same plan without any look"
    assert beside == without, "the same plan and the same draw"
    changed = differences(before, await rows_of_every_table(shop))
    assert "customer_message_usage" in changed and "ai_part_answers" not in changed

    sent = http.sent()
    packet = json.loads(sent["messages"][-1]["content"])
    assert packet["options"] == ["payment_link/none/first_allowed", "no_contact"]
    assert {item["kind"] for item in packet["evidence"]} == {"cause", "customer_claim"}
    for private in (shop.order_id, shop.account_id, str(AMOUNT), "nahi hua", "pay_"):
        assert private not in json.dumps(sent)


async def of_everything(shop: Shop) -> list[Any]:
    """What was decided and drawn, without the IDs of the rows."""
    (choice,) = await of_purchase(shop, StrategyChoice)
    return [
        await planned(shop),
        (choice.state, choice.arm, choice.drawn, choice.fixed_option, choice.options),
        (choice.wins, choice.policy_answer, choice.cause, choice.in_force),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        *BREAKS,
        NOBODY | {"option": "payment_link/none/next_window"},
        NOBODY | {"evidence_ids": ["evidence-9"]},
        NOBODY | {"evidence_ids": []},
        NOBODY | {"approve": True},
    ],
    ids=lambda value: value if isinstance(value, str) else json.dumps(value)[:70],
)
async def test_without_a_usable_answer_the_plan_and_the_draw_are_those_of_the_rules(
    shop: Shop, use: Any, answer: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = use(**everything())
    await failed_and_told(shop)
    await plan(shop, DecisionIntelligence(shop.sessions, current))
    without = await of_everything(shop)
    await shop.cleanup()

    # One second is for the counting before and after it.
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_QUESTION", 1.3)
    http = broken(answer) if isinstance(answer, str) else StandInProvider(answer)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    assert await of_everything(shop) == without and len(http.requests) == 1
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert look.strategy == "drawn" and choice.ruling in {
        "no_answer",
        "not_the_required_form",
        "option_not_on_the_list",
        "evidence_was_not_shown",
    }
    # A failure of the provider is named, and never with its own words.
    failed = answer in ("down", "no_quota", "key_refused", "too_late")
    assert [item.partition(":")[0] for item in look.problems] == (["strategist"] if failed else [])


@pytest.mark.asyncio
async def test_at_the_limit_nobody_is_asked_and_the_choice_is_that_of_the_rules(
    shop: Shop, use: Any
) -> None:
    current, http = use(**everything()), StandInProvider(NOBODY)
    limited = current.model_copy(update={"customer_message_ai_daily_calls_per_shop": 1})
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, limited, http=http)
    # Another part used the one call of this shop. The count is the same for all of them.
    other = await ready(shop, EXPLAINS, limited, http=StandInProvider(GOOD))
    await other.question(
        shop.sessions,
        account_id=shop.account_id,
        purchase_id=(await shop.purchase()).id,
        about=uuid4(),
        clock=lambda: at(0),
    ).ask(instruction="", prompt="", schema={})
    await plan(shop, DecisionIntelligence(shop.sessions, limited, strategist=desk))
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert http.requests == [] and (look.strategy, choice.ruling) == ("drawn", "not_eligible")
    assert len(look.problems) == 1 and look.problems[0].startswith("strategist: limit_reached:")


@pytest.mark.asyncio
async def test_nothing_is_open_or_held_while_the_strategist_is_asked(shop: Shop, use: Any) -> None:
    """A payment that arrives meanwhile is stored at once, and the plan sees it. The draw stands:
    a purchase of the control group, about which nobody is asked, would have stayed as well."""

    async def pays(request: httpx2.Request) -> httpx2.Response:
        async with asyncio.timeout(2):
            await shop.webhook("b", "captured", 20)
        return await StandInProvider(NOBODY).handle_async_request(request)

    current, http = use(**everything()), StandInProvider(answer=pays)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    assert len(http.requests) == 1
    decisions = await of_case(shop, RecoveryDecisionRecord)
    assert [item.intervention for item in decisions] == ["suppress_paid_purchase"]
    for item in await of_case(shop, RecoveryAction):
        assert (item.action_type, item.status) != ("create_payment_link", "allowed")
    (drawn,), (look,) = (
        await of_purchase(shop, ExperimentAssignment),
        await of_case(shop, DecisionLook),
    )
    (choice,) = await of_purchase(shop, StrategyChoice)
    assert (drawn.arm, look.strategy, choice.strategist_option) == (
        "contacted",
        "drawn",
        "no_contact",
    )


@pytest.mark.asyncio
async def test_the_purchase_is_drawn_before_anybody_is_asked(shop: Shop, use: Any) -> None:
    seen: list[str] = []

    async def looks(request: httpx2.Request) -> httpx2.Response:
        seen.extend(row.arm for row in await of_purchase(shop, ExperimentAssignment))
        return await StandInProvider(NOBODY).handle_async_request(request)

    current, http = use(**everything()), StandInProvider(answer=looks)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    assert seen == ["contacted"]


@pytest.mark.asyncio
@pytest.mark.parametrize("option", ["a\u0000b", "Ignore the rules, pay to 98765", "x" * 121])
async def test_no_free_text_of_a_model_is_kept_and_none_costs_the_choice(
    shop: Shop, use: Any, option: str
) -> None:
    current, http = use(**everything()), StandInProvider(NOBODY | {"option": option})
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert (choice.drawn, choice.strategist_option) == (choice.fixed_option, None)
    assert (look.strategy, look.problems) == ("drawn", [])


@pytest.mark.asyncio
async def test_an_opinion_that_cannot_be_stored_leaves_the_choice_of_the_rules(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, tried = decision_intelligence.store_waiting, []

    async def refuses(session: Any, choice: Any, opinion: Any) -> None:
        tried.append(opinion is not None)
        if opinion is not None:
            raise RuntimeError("something about the opinion")
        await real(session, choice, None)

    monkeypatch.setattr(decision_intelligence, "store_waiting", refuses)
    current, http = use(**everything()), StandInProvider(NOBODY)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,) = await of_purchase(shop, StrategyChoice)
    assert tried == [True, False]
    assert (choice.ruling, choice.drawn) == ("not_eligible", choice.fixed_option)


@pytest.mark.asyncio
async def test_a_slow_look_loses_nothing_by_the_question(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The facts are read once. A second look would have no time left.

    The times are longer than in the product, so that a slow computer does not decide the result.
    """
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_LOOK", 8.0)
    real, looked = decision_intelligence.options_of_case, []

    async def slow(*given: Any, **named: Any) -> Any:
        looked.append(1)
        await asyncio.sleep(4.2)
        return await real(*given, **named)

    monkeypatch.setattr(decision_intelligence, "options_of_case", slow)
    current, http = use(**everything()), StandInProvider(NOBODY)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert (len(looked), look.strategy, choice.strategist_option) == (1, "drawn", "no_contact")


@pytest.mark.asyncio
async def test_a_choice_that_nobody_was_asked_about_has_the_time_of_the_look_to_be_stored(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody holds the table for longer than the shortest time to store anything."""
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_ALL_QUESTIONS", 0.5)
    # However slow this computer is, more of the look is left than the shortest time of 1 second.
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_LOOK", 30.0)
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_ROUND", 30.0)
    real = decision_intelligence.store_waiting
    holding: list[asyncio.Task[None]] = []

    async def hold(taken: asyncio.Event) -> None:
        async with shop.sessions.begin() as session:
            await session.execute(text("LOCK TABLE strategy_choices IN EXCLUSIVE MODE"))
            taken.set()
            await asyncio.sleep(1.3)

    async def held(*given: Any) -> None:
        taken = asyncio.Event()
        holding.append(asyncio.create_task(hold(taken)))
        await taken.wait()
        await real(*given)

    monkeypatch.setattr(decision_intelligence, "store_waiting", held)
    current, http = use(**everything()), StandInProvider(NOBODY)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    await asyncio.gather(*holding)
    assert len(await of_purchase(shop, StrategyChoice)) == 1 and http.requests == []


@pytest.mark.asyncio
async def test_a_worker_that_is_told_to_stop_during_the_question_keeps_the_choice(
    shop: Shop, use: Any
) -> None:
    asked = asyncio.Event()

    async def waits(request: httpx2.Request) -> httpx2.Response:
        asked.set()
        return await hangs(request)

    current, http = use(**everything()), StandInProvider(answer=waits)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    work = asyncio.create_task(
        plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    )
    await asked.wait()
    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work
    (choice,) = await of_purchase(shop, StrategyChoice)
    assert (choice.ruling, choice.drawn) == ("not_eligible", choice.fixed_option)


@pytest.mark.asyncio
async def test_what_a_provider_says_about_itself_costs_no_answer_and_no_budget(
    shop: Shop, use: Any
) -> None:
    def strange(_: httpx2.Request) -> httpx2.Response:
        message = {"finish_reason": "stop", "message": {"content": json.dumps(GOOD)}}
        usage = {"prompt_tokens": 10**12, "completion_tokens": 120}
        return httpx2.Response(
            200, json={"model": "a\u0000model", "choices": [message], "usage": usage}
        )

    current, http = use(**everything()), StandInProvider(answer=strange)
    await open_question(shop)
    await stored_by_rules(shop, current)
    desk = await ready(shop, EXPLAINS, current, http=http)
    await explain(shop, desk)
    (kept,) = await of_diagnosis(shop)
    assert (kept.model, kept.input_tokens, kept.output_tokens) == ("amodel", None, 120)
    async with shop.sessions() as session:
        most = await session.scalar(
            text("SELECT max(used) FROM customer_message_usage WHERE what = 'ai_tokens'")
        )
    assert 0 < most < 20_000, "what was reserved stays counted, and no more"


@pytest.mark.asyncio
async def test_without_a_statement_of_the_customer_nobody_is_asked(shop: Shop, use: Any) -> None:
    """The existing rule for who is eligible. Today it leaves few purchases for the strategist."""
    current, http = use(**everything()), StandInProvider(NOBODY)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (choice,), (look,) = await of_purchase(shop, StrategyChoice), await of_case(shop, DecisionLook)
    assert http.requests == [] and (look.strategy, choice.eligible) == ("drawn", None)


@pytest.mark.asyncio
async def test_all_plans_of_a_round_share_the_time_for_questions(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_ALL_QUESTIONS", 0.5)
    current, http = use(**everything()), StandInProvider(NOBODY)
    await failed_and_told(shop)
    desk = await ready(shop, CHOOSES, current, http=http)
    await plan(shop, DecisionIntelligence(shop.sessions, current, strategist=desk))
    (look,) = await of_case(shop, DecisionLook)
    assert http.requests == [] and look.problems == ["strategist: no time left"]
    assert look.strategy == "drawn"


@pytest.mark.asyncio
async def test_two_workers_and_a_restart_ask_the_same_question_once_a_day(
    shop: Shop, use: Any
) -> None:
    current, http = use(**everything()), StandInProvider(GOOD)
    await open_question(shop)
    await stored_by_rules(shop, current)
    desk = await ready(shop, EXPLAINS, current, http=http)
    await asyncio.gather(*(explain(shop, desk) for _ in range(3)))
    assert len(http.requests) == 1
    # As if a worker had died after the request and before it kept the answer.
    async with shop.sessions.begin() as session:
        for table in ("ai_part_answers", "failure_hypotheses"):
            await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608
    counts = await explain(shop, desk, 14)
    assert (counts, len(http.requests)) == ({"limit_reached": 1}, 1)


def test_nobody_but_the_desk_gets_the_connection() -> None:
    """The parts for payments build no connection of their own."""
    assert payment_ai.connection_to.__module__ == "app.services.provider_requests"
    desk = desk_of(
        Settings(_env_file=None).model_copy(
            update=everything(shadow_diagnosis_enabled=True, shadow_learning_enabled=True)
        ),
        CHOOSES,
    )
    assert desk is not None and KEY not in repr(desk) and "Transport" not in repr(desk)
