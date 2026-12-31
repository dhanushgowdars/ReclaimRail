"""The parts of the demo that stand outside the product. The whole demo runs in its own CI job."""

import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from demo import door, local, play  # noqa: E402
from demo.razorpay import PersistentRazorpay  # noqa: E402

SECRET = "demo-not-a-secret-webhook"  # noqa: S105


class Product(BaseHTTPRequestHandler):
    """Takes the notices of the stand-in, and answers as a page behind the door."""

    heard: list[tuple[str, bytes]] = []
    answer = 202

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.heard.append((self.headers.get("X-Razorpay-Signature", ""), body))
        self.send_response(self.answer)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Set-Cookie", "one=1")
        self.send_header("Set-Cookie", "two=2")
        self.send_header("X-Host", self.headers["Host"])
        self.send_header("Content-Type", "text/html" if self.path == "/page" else "text/plain")
        self.send_header("Content-Length", "4")
        self.end_headers()
        self.wfile.write(b"page")


@pytest.fixture
def product(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(Product, "heard", [])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Product)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def stand_in(folder: Path, product: str = "127.0.0.1:9") -> PersistentRazorpay:
    return PersistentRazorpay(
        folder / "razorpay.json", webhook=f"http://{product}/", account_id="acc_demo", secret=SECRET
    )


LINK = {"amount": 349900, "currency": "INR", "reference_id": "case-1", "expire_by": 9}


def test_the_simulated_razorpay_remembers_everything_after_a_restart(
    tmp_path: Path, product: str
) -> None:
    before = stand_in(tmp_path, product)
    order = before.answer(
        "POST", "/v1/orders", {"amount": 49900, "currency": "INR", "receipt": "A-1"}
    )[1]
    how = {"order_id": order["id"], "status": "failed", "age": 600, "tell": 2}
    paid = before.answer("POST", "/simulate/payments", how | {"reason": {"error_reason": "x"}})[1]
    link = before.answer("POST", "/v1/payment_links", LINK)[1]

    after = stand_in(tmp_path)
    assert after.orders == before.orders and after.payments == before.payments
    assert after.answer("GET", f"/v1/payment_links/{link['id']}", {}) == (200, link)
    assert after.asked == ["POST /v1/orders", "POST /v1/payment_links"]
    # The same notice twice, signed, and the order is not younger than its payment.
    assert len(Product.heard) == 2 and Product.heard[0] == Product.heard[1]
    told = json.loads(Product.heard[0][1])["payload"]["payment"]["entity"]
    assert (told["id"], told["error_reason"]) == (paid["id"], "x")
    assert after.orders[order["id"]]["created_at"] < paid["created_at"]


def test_a_payment_link_can_be_found_and_ends_only_once(tmp_path: Path) -> None:
    razorpay = stand_in(tmp_path)
    link = razorpay.answer("POST", "/v1/payment_links", LINK)[1]
    path = f"/v1/payment_links/{link['id']}"
    assert razorpay.answer("POST", "/v1/payment_links", LINK)[0] == 400
    found = razorpay.answer("GET", "/v1/payment_links", {"reference_id": "case-1"})[1]
    assert found == {"payment_links": [link]}
    assert razorpay.answer("GET", "/v1/payment_links", {"reference_id": "other"})[1] == {
        "payment_links": []
    }
    assert razorpay.answer("POST", f"{path}/notify_by/sms", {}) == (200, {"success": True})
    assert razorpay.answer("POST", f"{path}/cancel", {})[1]["status"] == "cancelled"
    assert razorpay.answer("POST", f"{path}/cancel", {})[0] == 400
    assert razorpay.answer("GET", "/v1/payment_links/unknown", {})[0] == 404


def test_the_door_passes_on_to_one_place_and_labels_every_page(product: str) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), door.door(product))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    try:
        found = httpx2.get(f"{address}/cases?x=1", trust_env=False)
        assert (found.status_code, found.text) == (200, "page")
        assert found.headers.get_list("set-cookie") == ["one=1", "two=2"]
        # The product must see the address that the browser used, or it refuses the form.
        assert found.headers["x-host"] == address.removeprefix("http://")
        policy = found.headers["content-security-policy"]
        assert "http" not in policy and policy.startswith("default-src 'self'")
        page = httpx2.get(f"{address}/page", trust_env=False).content
        assert page == b"page" + door.LABEL and b"SIMULATED" in door.LABEL
        sent = httpx2.post(address, content=b"abc", trust_env=False)
        assert sent.status_code == 202 and Product.heard == [("", b"abc")]
        large = httpx2.post(address, content=b"x" * (door.LARGEST + 1), trust_env=False)
        assert large.status_code == 413
    finally:
        server.shutdown()
        server.server_close()


def demo(**changed: Any) -> play.Demo:
    given = local.play_environment() | changed
    return play.Demo.from_environment(given)


def test_no_printed_line_carries_a_secret_and_each_says_simulated(
    capsys: pytest.CaptureFixture[str],
) -> None:
    found = demo()
    given = local.values("api.env") | local.values("shop.env")
    for name in ("RECLAIMRAIL_RAZORPAY_KEY_SECRET", "SAMPLE_SHOP_SHARED_SECRET"):
        with pytest.raises(play.NotAsTold):
            found.say(f"look: {given[name]}")
        assert given[name] not in repr(found)
    found.say("fine")
    assert capsys.readouterr().out == "SIMULATED | fine\n"


@pytest.mark.parametrize("wrong", [play.NotAsTold("no credit"), OSError(), KeyError("x")])
def test_a_story_that_ends_otherwise_ends_the_command_with_1(
    wrong: Exception, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in local.play_environment().items():
        monkeypatch.setenv(name, value)

    def fails(*_: Any, **__: Any) -> None:
        raise wrong

    monkeypatch.setattr(play, "wait_for", fails)
    assert play.main() == 1
    heard = capsys.readouterr()
    assert "NOT AS TOLD" in heard.err and "ended as told" not in heard.out


def test_a_wrong_answer_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    found = demo()
    with pytest.raises(play.NotAsTold):
        found.checked(False, "one credit")
    body = json.dumps({"type": "purchase.result"})
    headers = {
        "X-ReclaimRail-Account": "acc_demo",
        "X-ReclaimRail-Event": "e",
        "X-ReclaimRail-Timestamp": "1",
        "X-ReclaimRail-Signature": "0" * 64,
    }
    assert not found.genuine({"headers": headers, "body": body})

    customer = play.Customer(found, "key")
    story = play.Recovered(customer, "case")
    shown = {"number": "A-1", "order": {"amount_minor": 49900}}
    monkeypatch.setattr(play.Customer, "shown", property(lambda _: shown))
    for credits in ([], [{"amount_minor": 49900}] * 2, [{"amount_minor": 1}]):
        monkeypatch.setattr(
            play.Demo,
            "ledger",
            lambda _, entry, __, found=credits: found if entry == "recovered" else [],
        )
        with pytest.raises(play.NotAsTold):
            play.one_credit(found, story)


def test_the_demo_without_containers_takes_nothing_from_this_computer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("RECLAIMRAIL_RAZORPAY_KEY_ID", "rzp_test_of_the_owner")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    database = "postgresql+asyncpg://me:word@127.0.0.1:5432/mine"
    wanted = local.commands(database, "redis://127.0.0.1:6379/15", tmp_path)
    assert {"razorpay", "shop", "api", "webhook", "workers", "door"} <= set(wanted)
    for _, environment in wanted.values():
        assert environment["HTTPS_PROXY"] == local.CLOSED
        assert "of_the_owner" not in str(environment)
        address = environment.get("RECLAIMRAIL_DATABASE_URL", f"/{local.DATABASE}")
        assert address.endswith(f"/{local.DATABASE}")
    assert set(wanted) <= set(local.LOGS), "a reset would leave a log behind"
    hosts = json.loads(wanted["workers"][1]["SIMULATED_HOSTS"])
    assert all(str(place).startswith("127.0.0.1:") for place in hosts.values())


class FakeRedis:
    kept: dict[str, bytes] = {}
    ends_after: dict[str, int | None] = {}
    after_the_flush: str | None = None

    @classmethod
    def from_url(cls, _: str) -> "FakeRedis":
        return cls()

    def exists(self, key: str) -> bool:
        return key in self.kept

    def get(self, key: str) -> bytes | None:
        return self.kept.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.kept[key] = value.encode()
        self.ends_after[key] = ex

    def dbsize(self) -> int:
        return len(self.kept)

    def flushdb(self) -> None:
        self.kept.clear()
        if self.after_the_flush:
            self.set(self.after_the_flush, "still alive")

    def close(self) -> None:
        pass


class FakeServer:
    """The database of the demo, or a foreign one with its name. `mark` is its comment."""

    def __init__(self) -> None:
        self.mark: str | None = None

    async def __call__(self, _: str, *statements: str) -> list[Any]:
        for line in statements:
            if line.startswith("SELECT"):
                return [] if self.mark is None else [self.mark]
            if line.startswith("DROP"):
                self.mark = None
            if line.startswith("COMMENT"):
                self.mark = line.partition(" IS '")[2].rstrip("'")
        return []


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    made = FakeServer()
    monkeypatch.setattr(FakeRedis, "kept", {})
    monkeypatch.setattr("redis.Redis", FakeRedis)
    monkeypatch.setattr(local, "_database", made)
    monkeypatch.setattr(local, "port_in_use", lambda: None)
    return made


DATABASE = "postgresql+asyncpg://me@127.0.0.1/mine"
REDIS = "redis://127.0.0.1:6379/15"


def test_a_reset_empties_the_demo_and_a_late_sign_of_life_does_not_stop_the_next_start(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "demo"
    for _ in range(2):
        local.prepare(DATABASE, REDIS, folder)
        run = (folder / local.MARK_FILE).read_text(encoding="utf-8")
        assert server.mark == run == FakeRedis.kept[local.MARK_KEY].decode()
        assert FakeRedis.ends_after[local.MARK_KEY] is None, "the mark of a run stays"
        # The same run may start again, also when Redis forgot everything.
        FakeRedis.kept.clear()
        local.prepare(DATABASE, REDIS, folder)
        (folder / local.INBOX).mkdir()
        for name in ("razorpay.json", "shop.sqlite3", "api.log", "mine.txt", "inbox/A-1001-1.eml"):
            (folder / name).write_text("x", encoding="utf-8")
        monkeypatch.setattr(FakeRedis, "after_the_flush", "worker-heartbeat")
        assert local.reset(DATABASE, REDIS, folder) == 0
        assert "empty again" in capsys.readouterr().out
        # Else a later reset would empty what somebody else put there.
        assert FakeRedis.ends_after[local.MARK_KEY] == local.MARK_STAYS_SECONDS
        assert [path.name for path in folder.iterdir()] == ["mine.txt"] and server.mark is None
        assert local.reset(DATABASE, REDIS, folder) == 1, "a file of somebody else is left"
        folder = tmp_path / "next"
    assert local.reset(DATABASE, "redis://127.0.0.1:6379/15", tmp_path / "none") == 0


def test_a_reset_leaves_a_strange_file_in_the_inbox(server: FakeServer, tmp_path: Path) -> None:
    local.prepare(DATABASE, REDIS, tmp_path / "demo")
    inbox = tmp_path / "demo" / local.INBOX
    inbox.mkdir()
    for name in ("A-1001-1.eml", "mine.eml"):
        (inbox / name).write_text("x", encoding="utf-8")
    assert local.reset(DATABASE, REDIS, tmp_path / "demo") == 0
    assert [path.name for path in inbox.iterdir()] == ["mine.eml"]


def test_a_customer_with_two_letters_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    customer = play.Customer(demo(), "key")
    letter = "Pay here: http://localhost:3300/r/" + "t" * 43
    shown: dict[str, Any] = {"number": "A-1", "inbox": [letter]}
    monkeypatch.setattr(play.Customer, "shown", property(lambda _: shown))
    assert customer.letter() == letter and "t" * 43 in customer.demo.hidden
    shown["inbox"].append(letter)
    with pytest.raises(play.NotAsTold):
        customer.letter()
    # What the shop said about it counts only once, and only when the product confirmed it.
    said = {"path": play.OUTCOME, "body": '{"outcome": "written"}', "confirmed_with": 202}
    for reports, right in (
        ([said], True),
        ([said, said], False),
        ([said | {"confirmed_with": None}], False),
        ([said | {"body": '{"outcome": "unclear"}'}], False),
        ([], False),
    ):
        shown["reports"] = reports
        assert customer.told("written") is right


def test_a_trace_is_simulated_and_holds_no_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    found = demo()
    token, key = "t" * 43, "k" * 32
    found.hidden |= {token, key}
    shown = {
        "number": "A-1",
        "order": {"razorpay_order_id": "order_1", "amount_minor": 49900},
        "inbox": [f"http://localhost/r/{token} http://localhost/orders/{key}/stop"],
        "letters": [{"sequence": 1, "state": "written", "reason": None, "changed_at": "now"}],
        "messages": [{"body": json.dumps({"pay_url": f"http://localhost/r/{token}"})}],
        "reports": [],
        "deliveries": [],
    }
    monkeypatch.setattr(play.Customer, "shown", property(lambda _: shown))
    found.keep_trace("E1", play.Customer(found, key), None)
    assert list(tmp_path.iterdir()) == [], "nothing is written without a folder"
    monkeypatch.setenv("DEMO_TRACE_FOLDER", str(tmp_path))
    found.keep_trace("E1", play.Customer(found, key), None)
    kept = (tmp_path / "E1.json").read_text(encoding="utf-8")
    assert json.loads(kept)["label"].startswith("SIMULATED")
    assert token not in kept and key not in kept and "[secret]" in kept


def test_a_reset_names_what_it_left_alone_and_does_not_say_empty(
    server: FakeServer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server.mark = ""
    FakeRedis.kept["of-somebody-else"] = b"x"
    for name in ("api.log", "razorpay.json"):
        (tmp_path / name).write_text("mine", encoding="utf-8")
    assert local.reset(DATABASE, REDIS, tmp_path) == 1
    said = capsys.readouterr().out
    assert said.count("Not touched") == 3 and "empty again" not in said
    assert len(list(tmp_path.iterdir())) == 2
    assert server.mark == "" and set(FakeRedis.kept) == {"of-somebody-else"}
    with pytest.raises(SystemExit):
        local.prepare(DATABASE, REDIS, tmp_path)
    assert server.mark == "" and set(FakeRedis.kept) == {"of-somebody-else"}


def test_a_reset_with_a_wrong_redis_number_or_folder_says_so(
    server: FakeServer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "demo"
    local.prepare(DATABASE, REDIS, folder)
    right = dict(FakeRedis.kept)
    # Number 3 is empty. The one of the demo keeps everything.
    FakeRedis.kept.clear()
    assert local.reset(DATABASE, "redis://localhost:6379/3", folder) == 1
    said = capsys.readouterr().out
    assert "number 15" in said and "empty again" not in said
    assert (folder / local.MARK_FILE).exists()
    FakeRedis.kept.update(right)
    # Another name for this computer is no other Redis.
    assert local.reset(DATABASE, "redis://localhost:6379/15", folder) == 0

    local.prepare(DATABASE, REDIS, folder)
    assert local.reset(DATABASE, REDIS, tmp_path / "wrong") == 1
    assert "another folder has them" in capsys.readouterr().out


def test_a_start_never_mixes_two_runs(server: FakeServer, tmp_path: Path) -> None:
    """An old database with a new folder gave numbers of orders twice, and story 1 hung."""
    local.prepare(DATABASE, REDIS, tmp_path / "one")
    before = server.mark, dict(FakeRedis.kept)
    with pytest.raises(SystemExit, match="same run"):
        local.prepare(DATABASE, REDIS, tmp_path / "two")
    assert (server.mark, FakeRedis.kept) == before and not (tmp_path / "two").exists()
    server.mark = None
    with pytest.raises(SystemExit, match="same run"):
        local.prepare(DATABASE, REDIS, tmp_path / "one")


def test_a_reset_waits_until_the_demo_has_ended(
    server: FakeServer, product: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    local.prepare(DATABASE, REDIS, tmp_path / "demo")
    monkeypatch.undo()
    monkeypatch.setattr("redis.Redis", FakeRedis)
    monkeypatch.setattr(local, "_database", server)
    # Only one port of the demo answers.
    monkeypatch.setattr(local, "ports", lambda: {"a": 9, "b": int(product.partition(":")[2])})
    before = server.mark, dict(FakeRedis.kept)
    assert local.reset(DATABASE, REDIS, tmp_path / "demo") == 1
    assert (server.mark, FakeRedis.kept) == before
    assert (tmp_path / "demo" / local.MARK_FILE).exists()


class Finished(play.Demo):
    """The demo after the nine stories. A test plants what must not happen."""

    def __init__(self) -> None:
        super().__init__(**vars(demo()))
        self.asked = ["GET x", *play.WHOLE_PLAY, "POST /v1/payment_links/plink_1/cancel"][1:]
        self.credits = [
            {"recovery_case_id": "one", "amount_minor": 49900},
            {"recovery_case_id": "link", "amount_minor": 349900},
        ]
        self.open = {"high": ["q1"], "day": ["q2"], "held": []}
        self.ended: list[dict[str, Any]] = []
        self.decided: list[dict[str, Any]] = []
        self.steps: dict[str, list[dict[str, str]]] = {}
        self.orders = {
            key: {
                "number": key,
                "order": {"pay_url": None, "amount_minor": 49900},
                "messages": [],
                "deliveries": [],
                "inbox": [],
            }
            for key in ("one", "high", "day", "held")
        }
        self.orders["one"]["inbox"] = ["a letter"]
        self.letters = [(play.Customer(self, "one"), 1), (play.Customer(self, "held"), 0)]
        self.pages: list[dict[str, Any]] = [
            {"verdicts": {"matches": 200, "difference": 0, "cannot_be_checked": 0}},
            {"verdicts": {"matches": 7, "difference": 0, "cannot_be_checked": 0}},
        ]
        for case_id, questions in self.open.items():
            customer = play.Customer(self, case_id)
            self.waiting.append(play.Waiting(customer, case_id, (questions or [None])[0]))

    def of_razorpay(self) -> dict[str, Any]:
        return {"links": {}, "asked": self.asked}

    def approvals(self, case_id: str, status: str = "pending") -> list[dict[str, Any]]:
        if status == "invalidated":
            return self.ended
        if status in ("approved", "rejected"):
            return [item for item in self.decided if item["status"] == status]
        return [{"approval_id": each, "decided_at": None} for each in self.open[case_id]]

    def case(self, case_id: str) -> dict[str, Any]:
        return {
            "actions": self.steps.get(case_id, []),
            "recovery_case": {"active_payment_link_id": None},
        }

    def ledger(self, entry: str, case_id: str | None = None) -> list[dict[str, Any]]:
        found = self.credits if entry == "recovered" else []
        return [item for item in found if case_id in (None, item["recovery_case_id"])]

    def read(self, path: str, **parameters: str) -> Any:
        assert path == "/recovery/money-check"
        number = int(parameters.get("after", "0"))
        last = number + 1 == len(self.pages)
        return self.pages[number] | {"next_after": None if last else str(number + 1)}


def later_link(after: Finished) -> None:
    after.asked.append(play.LINK)


def later_order(after: Finished) -> None:
    after.asked.append(play.ORDER)


def second_credit(after: Finished) -> None:
    after.credits.append(dict(after.credits[0]))


def credit_of_another_case(after: Finished) -> None:
    after.credits.append({"recovery_case_id": "high", "amount_minor": 49900})


def link_without_its_credit(after: Finished) -> None:
    after.credits.pop()


def late_change_of_an_earlier_story(after: Finished) -> None:
    after.later.append(lambda: after.checked(False, "it still says the same"))


def step_without_an_answer(after: Finished) -> None:
    after.steps["high"] = [{"action_type": "create_payment_link", "status": "scheduled"}]


def address_for_the_held(after: Finished) -> None:
    after.orders["held"]["order"]["pay_url"] = "http://localhost/r/x"


def second_letter(after: Finished) -> None:
    after.orders["one"]["inbox"].append("the same letter")


def letter_to_the_held(after: Finished) -> None:
    after.orders["held"]["inbox"].append("a letter")


def closed_question(after: Finished) -> None:
    after.open["day"].clear()


def asked_again(after: Finished, reason: str = "payment_evidence_changed") -> None:
    after.open["day"][:] = ["q5"]
    after.ended.append({"approval_id": "q2", "invalidation_reason": reason, "decided_at": None})


def asked_again_for_another_reason(after: Finished) -> None:
    asked_again(after, "policy_changed")


def asked_again_without_a_trace(after: Finished) -> None:
    after.open["day"][:] = ["q5"]


def asked_again_and_again(after: Finished) -> None:
    for _ in range(play.MOST_ASKED_AGAIN + 1):
        asked_again(after)


def approved_beside_a_new_question(after: Finished) -> None:
    asked_again(after)
    after.decided.append({"approval_id": "q6", "status": "approved"})


def second_question(after: Finished) -> None:
    after.open["high"].append("q3")


def question_too_early(after: Finished) -> None:
    after.open["held"].append("q4")


def difference_on_the_second_page(after: Finished) -> None:
    after.pages[1]["verdicts"]["difference"] = 1


@pytest.mark.parametrize(
    ("plant", "said"),
    [
        (None, ""),
        (later_link, "no more"),
        (later_order, "no more"),
        (second_credit, "exactly one credit"),
        (credit_of_another_case, "two credits more than before"),
        (link_without_its_credit, "two credits more than before"),
        (late_change_of_an_earlier_story, "it still says the same"),
        (step_without_an_answer, "began no step"),
        (address_for_the_held, "got no address"),
        (second_letter, "another number of letters"),
        (letter_to_the_held, "got no address"),
        (asked_again, ""),
        (asked_again_for_another_reason, "was asked again"),
        (asked_again_without_a_trace, "was asked again"),
        (asked_again_and_again, "was asked again"),
        (approved_beside_a_new_question, "nobody has decided"),
        (closed_question, "the question to a person"),
        (second_question, "more than once"),
        (question_too_early, "before the hold ends"),
        (difference_on_the_second_page, "purchases match"),
    ],
)
def test_what_happens_after_the_last_story_ends_the_play_with_1(
    plant: Any, said: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    after = Finished()
    for name, value in local.play_environment().items():
        monkeypatch.setenv(name, value)
    played = list(after.asked)
    after.asked.clear()
    credits = list(after.credits)
    after.credits.clear()

    def high_value(_: play.Demo) -> None:
        after.asked.extend(played)
        after.credits.extend(credits)

    # It comes while the command waits, so a look before the wait would miss it.
    monkeypatch.setattr(play.time, "sleep", lambda _: plant(after) if plant else None)
    monkeypatch.setattr(play.Demo, "from_environment", classmethod(lambda *_: after))

    def looks_once(what: str, look: Any, _: float = 0) -> Any:
        if what == "nine healthy workers" or (found := look()):
            return True if what == "nine healthy workers" else found
        raise play.NotAsTold(what)

    monkeypatch.setattr(play, "wait_for", looks_once)
    monkeypatch.setattr(play, "ask", lambda *_, **__: (200, {}, b""))
    monkeypatch.setattr(play.Customer, "buys", classmethod(lambda cls, d, _: cls(d, "day")))
    monkeypatch.setattr(play.Demo, "pays", lambda *_, **__: {"created_at": 1})
    monkeypatch.setattr(
        play.Customer, "shown", property(lambda customer: after.orders[customer.key])
    )
    monkeypatch.setattr(
        play, "clear_failure", lambda _: play.Recovered(play.Customer(after, "one"), "one")
    )
    monkeypatch.setattr(play, "already_paid", lambda _: lambda: None)
    for story in (
        "stop",
        "harmless",
        "unclear_failure",
        "late_success",
        "paid_another_way",
        "paid_link_and_refunds",
    ):
        monkeypatch.setattr(play, story, lambda *_: None)
    monkeypatch.setattr(play, "high_value", high_value)
    looks: list[str] = []
    after.later.append(lambda: looks.append("again"))
    monkeypatch.setattr(play.Customer, "order_id", property(lambda _: "order"))

    right = plant in (None, asked_again)
    assert play.main() == (0 if right else 1)
    heard = capsys.readouterr()
    assert ("NOT AS TOLD" in heard.err) != right and said in heard.err
    if right:
        assert "all 207 purchases match" in heard.out and looks == ["again"]


def once(what: str, look: Any, _: float = 0) -> Any:
    """Looks once where the demo would wait."""
    if found := look():
        return found
    raise play.NotAsTold(what)


class Returning(play.Demo):
    """A paid link of Rs 3,499 whose money is given back. ``wrong`` names one fault."""

    whole = 349_900

    def __init__(self, wrong: str = "") -> None:
        super().__init__(**vars(demo()))
        self.wrong = wrong
        self.refunds: dict[str, list[str]] = {}
        self.sizes: dict[str, int] = {}

    def sums(self) -> tuple[int, int, int]:
        """Returned, started and unclear, as the product has to tell them apart."""
        found = dict.fromkeys(("processed", "created", "unclear", "failed"), 0)
        for name, words in self.refunds.items():
            last = "unclear" if words[-2:] == ["failed", "processed"] else words[-1]
            if last == "created" and self.wrong == "started is returned":
                last = "processed"
            if last == "unclear" and self.wrong == "unclear is returned":
                last = "processed"
            if last == "failed" and self.wrong == "failed is returned":
                last = "processed"
            found[last] += self.sizes[name]
        return found["processed"], found["created"], found["unclear"]

    def send(self, url: str, sent: Any = None, **_: str) -> Any:
        assert url.endswith("/simulate/refunds")
        name = sent.get("refund_id") or f"rfnd_{len(self.refunds) + 1}"
        self.refunds.setdefault(name, []).append(sent["status"])
        self.sizes[name] = sent["amount"]
        return {"id": name}

    def purchase(self, case_id: str) -> dict[str, Any]:
        returned, started, unclear = self.sums()
        attempt = {
            "provider_payment_id": "pay_1",
            "refunded_minor": returned,
            "refund_started_minor": started,
            "refund_unclear_minor": unclear,
        }
        written = int(self.wrong == "a letter" and bool(self.refunds))
        return {"attempts": [attempt], "contact": {"messages_sent": written}}

    def case(self, case_id: str) -> dict[str, Any]:
        asked = [{}] if self.wrong == "a question" and self.refunds else []
        link = "again" if self.wrong == "an open link" and self.refunds else None
        return {
            "actions": [],
            "approvals": asked,
            "recovery_case": {"status": "recovered", "active_payment_link_id": link},
        }

    def ledger(self, entry: str, case_id: str | None = None) -> list[dict[str, Any]]:
        returned, _, unclear = self.sums()
        if entry == "at_risk":
            return [{}] if self.wrong == "at risk again" and self.refunds else []
        kept = self.whole - returned - unclear
        if self.wrong == "the ledger stays":
            kept = self.whole
        return [{"amount_minor": kept}] if kept else []

    def calculated_again(self, case_id: str) -> dict[str, Any]:
        returned, _, unclear = self.sums()
        doubt = unclear and self.wrong != "unclear is called right"
        last = [words[-1] for words in self.refunds.values()][-1:]
        if (self.wrong, last) in (
            ("an old answer", ["failed"]),
            ("an old answer after a return", ["processed"]),
            ("an old answer and a wrong sum", ["failed"]),
        ):
            return {
                "verdict": "cannot_be_checked",
                "paid_minor": self.whole,
                "returned_minor": returned + int(self.wrong.endswith("wrong sum")),
                "credited_minor": self.whole,
                "kept_payments": 1,
                "findings": ["newest_answer_may_be_old"],
            }
        return {
            "verdict": "cannot_be_checked" if doubt else "matches",
            "paid_minor": self.whole,
            "returned_minor": returned,
            "credited_minor": self.whole,
            "kept_payments": 1,
            "findings": ["refund_events_contradict_each_other"] if doubt else [],
        }

    def receipts(self, case_id: str) -> list[dict[str, Any]]:
        returned, _, unclear = self.sums()
        words = sum(map(len, self.refunds.values())) if self.wrong != "an old receipt" else 0
        return [{"id": words, "kind": "recovery_reversed" if returned + unclear else "recovered"}]

    def totals(self) -> dict[str, int]:
        kept = sum(item["amount_minor"] for item in self.ledger("recovered"))
        twice = int(self.wrong == "a double payment" and bool(self.refunds))
        return dict.fromkeys(play.TOTALS, 0) | {
            "verified_recovered_minor": kept,
            "recovered_case_count": int(kept > 0),
            "possible_double_payment_count": twice,
        }

    def money_requests(self) -> list[str]:
        return [play.LINK] * int(self.wrong == "a new link" and bool(self.refunds))


@pytest.mark.parametrize(
    "wrong",
    [
        "",
        "an old answer",
        "an old answer after a return",
        "an old answer and a wrong sum",
        "started is returned",
        "failed is returned",
        "unclear is returned",
        "unclear is called right",
        "the ledger stays",
        "an old receipt",
        "a double payment",
        "at risk again",
        "a question",
        "a letter",
        "an open link",
        "a new link",
    ],
)
def test_a_refund_that_is_told_wrongly_or_asks_for_money_is_noticed(
    wrong: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found = Returning(wrong)
    monkeypatch.setattr(play, "wait_for", once)
    monkeypatch.setattr(play.time, "sleep", lambda _: None)
    payment = json.dumps({"amount_refunded": 0, "status": "captured"}).encode()
    monkeypatch.setattr(play, "ask", lambda *_, **__: (200, {}, payment))
    before = dict.fromkeys(play.TOTALS, 0)
    paid = {"id": "pay_1", "amount": found.whole}
    story = play.Refunded(found, "case", "plink_1", paid, before)
    story.asking = story.asks()

    def all_refunds() -> None:
        first = story.refund("", "created", 100_000, returned=0, started=100_000)
        story.refund("", "processed", 100_000, first, returned=100_000)
        rest = story.refund("", "created", 249_900, returned=100_000, started=249_900)
        story.refund("", "failed", 249_900, rest, returned=100_000)
        story.refund("", "processed", 249_900, rest, returned=100_000, unclear=249_900)
        story.refund("", "failed", 249_900, rest, returned=100_000)

    if wrong and wrong != "an old answer":
        with pytest.raises(play.NotAsTold):
            all_refunds()
        return
    all_refunds()
    # The one known limit is told, and the trace keeps what the product really said.
    verdicts = [
        step["the_product_says"]["calculated_again"]["findings"]
        for step in story.steps
        if step["razorpay_said"]["is"] == "failed"
    ]
    assert verdicts == [["newest_answer_may_be_old"] if wrong else []] * 2
    assert ("(T-173)" in capsys.readouterr().out) is bool(wrong)
    kept = [step["the_product_says"]["recovered_in_the_ledger_minor"] for step in story.steps]
    assert kept == [349_900, 249_900, 249_900, 249_900, 0, 249_900]
    assert {step["links_and_orders_asked_for_since_the_payment"] for step in story.steps} == {0}


class AnotherWay(play.Demo):
    """The product after a customer paid another way. ``wrong`` names one fault."""

    def __init__(self, wrong: str = "") -> None:
        super().__init__(**vars(demo()))
        self.wrong = wrong
        self.paid = False

    def totals(self) -> dict[str, int]:
        risk = 49_900 * (self.paid and self.wrong == "still at risk")
        return dict.fromkeys(play.TOTALS, 0) | {"revenue_at_risk_minor": risk}

    def send(self, url: str, sent: Any = None, **_: str) -> Any:
        assert url.endswith("/pay-addresses/open")
        opened = self.wrong == "the address still takes money"
        return {"answer": "open", "checkout": {}} if opened else {"answer": "already_paid"}

    def case(self, case_id: str) -> dict[str, Any]:
        what = [] if self.wrong == "no word about the address" else ["action.pay_address.closed"]
        if self.wrong == "the address was opened":
            what.append("action.pay_address.opened")
        return {
            "recovery_case": {
                "status": "monitoring" if self.wrong == "the case is open" else "cancelled"
            },
            "audit_chain": {"events": [{"event_type": each} for each in what]},
        }

    def ledger(self, entry: str, case_id: str | None = None) -> list[dict[str, Any]]:
        return [{"amount_minor": 49_900}] if self.wrong == f"credit: {entry}" else []

    def calculated_again(self, case_id: str) -> dict[str, Any]:
        return {
            "verdict": "difference" if self.wrong == "the money differs" else "matches",
            "paid_minor": 49_900,
            "returned_minor": 0,
            "credited_minor": 0,
            "kept_payments": 1,
            "findings": [],
        }


@pytest.mark.parametrize(
    "wrong",
    [
        "",
        "still at risk",
        "the address still takes money",
        "no word about the address",
        "the address was opened",
        "the case is open",
        "credit: recovered",
        "credit: paid_while_address_open",
        "the money differs",
        "called recovered",
        "delivered twice",
        "a second letter",
        "one more word to the shop",
    ],
)
def test_whoever_pays_another_way_is_left_alone_and_gives_us_no_credit(
    wrong: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found = AnotherWay(wrong)
    letter = "Pay here: http://localhost:3300/r/" + "t" * 43
    result = {"type": "purchase.result", "result": "stopped", "reason": "paid_without_us"}
    if wrong == "called recovered":
        result = {"type": "purchase.result", "result": "recovered"}
    words = [{"type": "recovery.intent"}, result]
    if wrong == "one more word to the shop":
        words.append({"type": "recovery.intent"})
    shown: dict[str, Any] = {
        "number": "A-1",
        "order": {"amount_minor": 49_900, "pay_url": None, "razorpay_order_id": "order_1"},
        "inbox": [letter] * (2 if wrong == "a second letter" else 1),
        "messages": [{"body": json.dumps(word)} for word in words],
        "deliveries": [{"payment_id": "pay_2"}] * (2 if wrong == "delivered twice" else 1),
    }

    def pays(_: play.Customer, status: str, **__: Any) -> dict[str, Any]:
        found.paid = status == "captured"
        return {"id": "pay_2" if found.paid else "pay_1", "signature": "s"}

    monkeypatch.setattr(play, "wait_for", once)
    monkeypatch.setattr(play.Customer, "buys", classmethod(lambda cls, d, _: cls(d, "key")))
    monkeypatch.setattr(play.Customer, "shown", property(lambda _: shown))
    monkeypatch.setattr(play.Customer, "pays", pays)
    monkeypatch.setattr(play.Customer, "case_id", lambda _: "case")
    monkeypatch.setattr(play.Customer, "told", lambda *_: True)
    monkeypatch.setattr(play.Customer, "message", lambda *_: result)
    monkeypatch.setattr(play.Customer, "comes_back_from_checkout", lambda *_: None)
    monkeypatch.setattr(play.Customer, "letter", lambda _: letter)
    if wrong:
        with pytest.raises(play.NotAsTold):
            play.paid_another_way(found)
        return
    play.paid_another_way(found)
    assert "SECOND PAYMENT" in capsys.readouterr().out, "the stand-in is called what it is"
    # It is looked at again at the end, and a letter that comes late is noticed there.
    (look_again,) = found.later
    look_again()
    shown["inbox"].append(letter)
    with pytest.raises(play.NotAsTold):
        look_again()
