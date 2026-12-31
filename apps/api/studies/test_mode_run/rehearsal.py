"""SIMULATED. Plays the scenarios of the runbook with the stand-in for Razorpay, on this computer.

It uses the real processes of the product, the sample shop, and the tools of the run: `prepare`,
`check`, the door, `look`, `verify` and `answers`. Razorpay, its customers and their banks are
played. **It is no evidence about Razorpay**: what the stand-in fills into a link payment, and when
it changes a returned total, is made up. It shows only that our side works.

It needs PostgreSQL and an empty number of Redis, as the simulated demo does (`demo/README.md`):

    uv run python -m studies.test_mode_run.rehearsal

Without `--database-url` and `--redis-url` it takes the databases of `compose.yaml`, with the
password from the `.env` in the main folder and number 14 of Redis. It makes a database of its own.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import dotenv_values, set_key
from sqlalchemy.engine import make_url

from studies.test_mode_run import own_files, preflight, verify
from studies.test_mode_run.capture import PORT, PRODUCT, SHOP
from studies.test_mode_run.store import FOLDER, SIMULATED, Store

sys.path.insert(0, str(own_files.ROOT))

from demo import local, play  # noqa: E402

WORK = own_files.ROOT / ".runtime/test-mode-rehearsal"
PUBLIC = "https://rehearsal.example"
# The ports of a real run, so that the same settings are checked and used.
os.environ |= {
    "DEMO_API_INSIDE_PORT": "8000",
    "DEMO_WEBHOOK_INSIDE_PORT": "8001",
    "DEMO_SHOP_INSIDE_PORT": "8100",
}
# What the test card of the runbook is said to give, and what Netbanking gave in M1.
NO_MONEY = {"error_reason": "insufficient_funds", "error_source": "customer"}
VAGUE = {"error_reason": "payment_failed", "error_source": "bank"}
FAILING_REFUND = 2_468
# Two refunds side by side, together the whole Rs 499.00 (section 5.5).
SIDE_BY_SIDE = (19_900, 30_000)
WAIT = 420
Processes = dict[str, tuple[Any, ...]]


def say(text: str) -> None:
    print(f"SIMULATED | {text}", flush=True)


def own_databases(root: Path) -> tuple[str, str]:
    """The ones of `compose.yaml`. So nobody has to type a password into a command."""
    database, redis = own_files.places(root)
    server = make_url(database).set(database="postgres")
    return server.render_as_string(hide_password=False), f"{redis.rpartition('/')[0]}/14"


class Rehearsal:
    def __init__(self, database_url: str, redis_url: str) -> None:
        self.database_url, self.redis_url = database_url, redis_url
        self.files, self.data = WORK / "files", WORK / "data"
        self.demo: play.Demo

    # --- The owner's part of the runbook: files, keys, check. ---

    def write_files(self) -> None:
        url = make_url(self.database_url)
        for example in (".env.example", *own_files.EXAMPLES.values()):
            (self.files / example).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(own_files.ROOT / example, self.files / example)
        shutil.copy(self.files / ".env.example", self.files / ".env")
        self.type_into(
            ".env",
            POSTGRES_USER=url.username or "",
            POSTGRES_PASSWORD=url.password or "",
            POSTGRES_PORT=str(url.port or 5432),
        )
        for line in own_files.prepare("acc_Rehearsal1", self.files):
            say(f"  prepare: {line}")

    def type_into(self, name: str, **values: str) -> None:
        for key, value in values.items():
            set_key(self.files / name, key, value, quote_mode="never")

    def type_the_keys(self) -> None:
        """As the owner does with Notepad. These two are the keys of the stand-in."""
        key = local.values("api.env")
        for name, start in ((own_files.API, "RECLAIMRAIL"), (own_files.SHOP, "SAMPLE_SHOP")):
            typed = {
                f"{start}_RAZORPAY_{each}": key[f"RECLAIMRAIL_RAZORPAY_{each}"]
                for each in ("KEY_ID", "KEY_SECRET")
            }
            self.type_into(name, **typed)
        # The rehearsal has a marked database of its own, and must also work at night.
        self.type_into(
            own_files.API,
            RECLAIMRAIL_DATABASE_URL=local.own_address(self.database_url),
            RECLAIMRAIL_REDIS_URL=self.redis_url,
            RECLAIMRAIL_CONTACT_HOURS_START="0",
            RECLAIMRAIL_CONTACT_HOURS_END="24",
        )
        # What `verify` and the check read is what the shop of the rehearsal uses.
        self.type_into(
            own_files.SHOP,
            SAMPLE_SHOP_DATABASE=str(self.data / "shop.sqlite3"),
            SAMPLE_SHOP_TEST_INBOX=str(self.data / local.INBOX),
        )

    def check(self) -> bool:
        found = preflight.check(
            self.files, PUBLIC, datetime.now(UTC), local.base(), {local.MARK_KEY}
        )
        lines, ready = preflight.report(found)
        for line in lines:
            say(f"  check: {line}")
        return ready

    def values(self, name: str) -> dict[str, str]:
        found = dotenv_values(self.files / name, interpolate=False)
        return {key: value for key, value in found.items() if value}

    def arrange(self, wanted: Processes) -> Processes:
        """The settings that were checked are the settings that run. All events use the door."""
        say("The settings before the keys are typed in:")
        if self.check():
            raise play.NotAsTold("the check did not notice the missing keys")
        self.type_the_keys()
        say("The settings with the keys of the stand-in:")
        if not self.check():
            raise play.NotAsTold("the check found something wrong")
        product, shop = self.values(own_files.API), self.values(own_files.SHOP)
        razorpay = f"127.0.0.1:{local.ports()['DEMO_RAZORPAY_INSIDE_PORT']}"
        self.outside = {
            "SIMULATED_HOSTS": json.dumps({"api.razorpay.com": razorpay}),
            "SIMULATED_RUN_ROOT": str(self.files),
        }
        for name in ("api", "webhook", "workers"):
            wanted[name] = (wanted[name][0], local.base() | product | self.outside)
        wanted["shop"] = (
            wanted["shop"][0],
            local.base() | shop | {"DEMO_RAZORPAY_URL": f"http://{razorpay}"},
        )
        told = f"http://127.0.0.1:{PORT}"
        wanted["razorpay"] = (
            wanted["razorpay"][0],
            local.base()
            | product
            | shop
            | {
                "DEMO_RAZORPAY_FILE": str(self.data / "razorpay.json"),
                "DEMO_WEBHOOK_URL": told + PRODUCT,
                "DEMO_SHOP_WEBHOOK_URL": told + SHOP,
            },
        )
        wanted["capture"] = (self.command("door"), local.base() | self.outside)
        wanted.pop("web", None)
        self.demo = play.Demo.from_environment(product | shop | self.play_addresses())
        return wanted

    @staticmethod
    def play_addresses() -> dict[str, str]:
        found = local.play_environment()
        return {name: found[name] for name in found if name.startswith("DEMO_")} | {
            "DEMO_WEB_URL": ""
        }

    # --- The tools of the run, as commands. ---

    @staticmethod
    def command(*words: str) -> list[str]:
        return [sys.executable, "-m", "tests.start_simulated", "studies.test_mode_run", *words]

    def tool(self, *words: str) -> str:
        done = subprocess.run(  # noqa: S603
            self.command(*words),
            cwd=self.data,
            env=local.base() | self.outside,
            capture_output=True,
            text=True,
            check=False,
        )
        for line in done.stdout.splitlines():
            say(f"  {words[0]}: {line.removeprefix('SIMULATED | ')}")
        if done.returncode:
            raise play.NotAsTold(f"'{' '.join(words)}' did not work: {done.stderr.strip()[-300:]}")
        return done.stdout

    def label(self, name: str) -> str:
        lines = (self.files / ".runtime/test-mode-run/names.jsonl").read_text("utf-8").splitlines()
        found = {each["label"] for each in map(json.loads, lines) if each["name"] == name}
        if len(found) != 1:
            raise play.NotAsTold("the door did not name what it saw")
        return str(found.pop())

    # --- The scenarios. ---

    def new_lab_run(self) -> dict[str, Any]:
        found: dict[str, Any] = self.demo.send(
            f"{self.demo.api}/payment-lab/runs",
            {"client_request_id": str(uuid4()), "mode": "guided"},
            **{"X-ReclaimRail-Lab-Token": self.demo.lab},
        )
        return found

    def link_of(self, run: dict[str, Any], seconds: float = play.PATIENCE) -> str:
        path = f"/payment-lab/runs/{run['payment_lab_run_id']}"

        def look() -> str | None:
            steps = self.demo.read(path)["actions"]
            return next((s["provider_action_id"] for s in steps if s["provider_action_id"]), None)

        return play.wait_for("the Payment Link", look, seconds)

    def pays_at_the_address(self, customer: play.Customer) -> dict[str, Any]:
        """The shop writes one letter with an address of ReclaimRail. The customer pays there."""
        demo = self.demo
        intent = play.wait_for(
            "the address in the shop", lambda: customer.message("recovery.intent"), WAIT
        )
        token = intent["pay_url"].rsplit("/", 1)[1]
        demo.hidden.add(token)
        # The shop asked for a signed permission before it wrote, and told what became of it.
        letter = customer.letter()
        play.wait_for("the word of the shop about its letter", lambda: customer.told("written"))
        demo.checked(
            intent["pay_url"] in letter
            and all(f"/orders/{customer.key}/{each}" in letter for each in ("already-paid", "stop"))
            and "action.pay_address.letter_written" in play.happened(demo, customer.case_id()),
            "one letter lies in the test inbox: with this address, 'already paid' and 'stop'",
        )
        opened = demo.send(f"{demo.api}/pay-addresses/open", {"token": token})
        demo.checked(
            opened["answer"] == "open" and opened["checkout"]["order_id"] == customer.order_id,
            "the address in the shop opens the first order again",
        )
        paid = demo.pays(customer.order_id, "captured", method="card")
        demo.send(
            f"{demo.api}/pay-addresses/report",
            {
                "token": token,
                "razorpay_payment_id": paid["id"],
                "razorpay_signature": paid["signature"],
            },
        )
        result = play.wait_for("the result", lambda: customer.message("purchase.result"))
        demo.checked(
            result["result"] == "recovered"
            and [row["payment_id"] for row in customer.shown["deliveries"]] == [paid["id"]],
            "ReclaimRail tells the shop 'recovered', and the shop delivered once",
        )
        return paid

    def recovery(self) -> tuple[play.Recovered, dict[str, Any]]:
        say("SCENARIO 1: a recovery after a clear failure")
        customer = play.Customer.buys(self.demo, "shirt")
        began = time.monotonic()
        self.demo.pays(customer.order_id, "failed", method="card", reason=NO_MONEY)
        case_id = customer.case_id()
        play.wait_for("the address", lambda: customer.message("recovery.intent"))
        say(f"  The address came {time.monotonic() - began:.0f} seconds after the failure.")
        paid = self.pays_at_the_address(customer)
        story = play.Recovered(customer, case_id)
        play.wait_for("the credit", lambda: self.demo.ledger("recovered", case_id))
        play.one_credit(self.demo, story)
        return story, paid

    def blocked(self) -> None:
        say("SCENARIO 2: an unclear failure is blocked for 24 hours")
        customer = play.Customer.buys(self.demo, "shirt")
        before = self.demo.money_requests()
        self.demo.pays(customer.order_id, "failed", method="netbanking", reason=VAGUE)
        case_id = customer.case_id()
        held = play.wait_for("the decision to wait", lambda: play.held(self.demo, case_id))
        say(f"  ReclaimRail decides: {held['intervention']}, because {held['reasons'][0]}")
        play.nothing_was_asked(self.demo, customer, case_id, before)

    def withdrawn(self) -> None:
        say("SCENARIO 3: the first order is paid after all, and the open link is withdrawn")
        run = self.new_lab_run()
        order_id = run["checkout"]["order_id"]
        self.demo.pays(order_id, "failed", method="card", reason=NO_MONEY)
        link = self.link_of(run)
        # As in the real run: a second try on the same order, not the same payment.
        self.demo.pays(order_id, "captured", method="card")
        play.wait_for(
            "the end of the link",
            lambda: self.demo.of_razorpay()["links"][link]["status"] == "cancelled",
            WAIT,
        )
        case_id = play.case_of_link(self.demo, link)
        play.wait_for(
            "the end of the case",
            lambda: self.demo.case(case_id)["recovery_case"]["status"] == "cancelled",
        )
        self.demo.checked(
            self.demo.ledger("recovered", case_id) == [],
            "the link is cancelled, and ReclaimRail takes no credit",
        )

    def link_paid(self) -> tuple[str, dict[str, Any]]:
        say("SCENARIO 4: a link is paid. Without it nobody can answer T-137")
        run = self.new_lab_run()
        self.demo.pays(run["checkout"]["order_id"], "failed", method="card", reason=NO_MONEY)
        link = self.link_of(run)
        paid = self.demo.send(f"{self.demo.razorpay}/simulate/links/pay", {"link_id": link})
        case_id = play.case_of_link(self.demo, link)
        credit = play.wait_for("the credit", lambda: self.demo.ledger("recovered", case_id), WAIT)
        self.demo.checked(
            [each["amount_minor"] for each in credit] == [paid["amount"]],
            "the paid link is credited once",
        )
        # The link first: only its answer or `payment_link.paid` names the payment.
        self.tool("look", self.label(link))
        self.tool("look", self.label(paid["id"]))
        self.tool("look", self.label(paid["order_id"]))
        return case_id, paid

    def tell_refund(
        self, payment: dict[str, Any], amount: int, status: str, refund_id: str | None = None
    ) -> str:
        """The person presses the button in the Dashboard, or Razorpay goes on with the refund."""
        about = {"payment_id": payment["id"], "amount": amount, "status": status}
        made = self.demo.send(
            f"{self.demo.razorpay}/simulate/refunds",
            about | ({"refund_id": refund_id} if refund_id else {}),
        )
        return str(made["id"])

    def full_refund(self, story: play.Recovered, paid: dict[str, Any]) -> None:
        say("SCENARIO 5: the recovered payment is given back in full, in two refunds side by side")
        if sum(SIDE_BY_SIDE) != paid["amount"]:
            raise play.NotAsTold("the two refunds are not the whole payment")
        label = self.label(paid["id"])
        self.tool("look", label, "before")
        made = [(amount, self.tell_refund(paid, amount, "created")) for amount in SIDE_BY_SIDE]
        self.tool("look", label, "during")
        for amount, name in made:
            time.sleep(1.1)  # Razorpay names whole seconds. The end shall not be in the same one.
            self.tell_refund(paid, amount, "processed", name)
            self.tool("look", label, "after")
        play.wait_for(
            "the ledger without this money",
            lambda: not self.demo.ledger("recovered", story.case_id),
            WAIT,
        )
        told = play.wait_for(
            "the news in the shop",
            lambda: self.newest_result(story.customer, "payment_returned"),
            WAIT,
        )
        self.demo.checked(
            told["result"] == "needs_attention", "the shop hears that this payment went back"
        )

    @staticmethod
    def newest_result(customer: play.Customer, reason: str) -> dict[str, Any] | None:
        found = customer.message("purchase.result")
        return found if found is not None and found.get("reason") == reason else None

    def failing_refund(self, case_id: str, paid: dict[str, Any]) -> None:
        say("SCENARIO 6: a refund of Rs 24.68 fails")
        label = self.label(paid["id"])
        self.tool("look", label, "before")
        name = self.tell_refund(paid, FAILING_REFUND, "created")
        self.tool("look", label, "during")
        time.sleep(1.1)
        self.tell_refund(paid, FAILING_REFUND, "failed", name)
        self.tool("look", label, "after")
        time.sleep(play.LOOK_AGAIN_AFTER)
        self.demo.checked(
            [each["amount_minor"] for each in self.demo.ledger("recovered", case_id)]
            == [paid["amount"]],
            "the money is still counted, because it never went back",
        )

    def approve(self, case_id: str) -> None:
        asked = play.question(self.demo, case_id, WAIT)
        say(f"  ReclaimRail asks a person: {asked['request_reason']}. The person says yes.")
        self.demo.send(
            f"{self.demo.api}/recovery/approvals/{asked['approval_id']}/decision",
            {
                "decision": "approve",
                "reviewer_id": "rehearsal",
                "reason": "Looked at Razorpay: this payment failed and no money came",
                "expected_version": asked["version"],
            },
            **{"X-ReclaimRail-Operator-Token": self.demo.operator},
        )

    def day_after(self, customer: play.Customer, run: dict[str, Any]) -> None:
        say("FALLBACK: no clear failure could be made, so a person decides after 24 hours")
        case_id = customer.case_id()
        self.approve(case_id)
        self.pays_at_the_address(customer)
        say("  The same for the Payment Lab: its link comes only after the 24 hours and a yes.")
        lab_case = self.demo.read(f"/payment-lab/runs/{run['payment_lab_run_id']}")["agent"]
        self.approve(lab_case["recovery_case_id"])
        self.demo.checked(self.link_of(run, WAIT).startswith("plink_"), "the link was made")

    def verified(self) -> None:
        """The same command as in the real run, over the log that the workers wrote until now."""
        logs = self.files / verify.LOGS
        logs.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.data / "workers.log", logs / "workers.err.log")
        self.tool("verify")
        (kept,) = (self.files / FOLDER).glob("verify-*.json")
        result = json.loads(kept.read_text("utf-8"))
        credited = [row for row in result["purchases"] if row["ledger"].get("recovered")]
        self.demo.checked(
            all(row["receipts"] and row["receipts"][0]["integrity"] == "valid" for row in credited)
            and all(
                row["shop_receipt_sha256"] == row["receipts"][0]["sha256"]
                for row in credited
                if row["purchase"].startswith("A-")
            )
            and result["requests_to_razorpay_in_the_logs"] != {},
            f"the {len(credited)} recoveries have a valid receipt, and the shop holds its hash",
        )

    def evidence_is_clean(self) -> None:
        folder = self.files / FOLDER
        text = "".join(
            each.read_text("utf-8")
            for each in (folder / "evidence.jsonl", *folder.glob("verify-*.json"))
        )
        contact = "9999999999"  # The stand-in puts this phone number into every payment.
        self.demo.checked(
            contact not in text
            and not any(secret in text for secret in self.demo.hidden)
            and all(line["kind"] == "SIMULATED" for line in Store(folder, SIMULATED).lines()),
            "the kept copies hold no phone number and no secret, and each says SIMULATED",
        )

    def play_all(self) -> None:
        demo = self.demo
        play.wait_for(
            "nine healthy workers", lambda: demo.read("/health/workers")["healthy_count"] == 9
        )
        # Almost a day ago, so that the end of the 24 hours comes while we play.
        early = play.Customer.buys(demo, "shirt")
        how = {"method": "netbanking", "reason": VAGUE, "age": play.NEARLY_A_DAY}
        demo.pays(early.order_id, "failed", **how)
        early_run = self.new_lab_run()
        demo.pays(early_run["checkout"]["order_id"], "failed", **how)

        story, paid = self.recovery()
        say('SCENARIO 7: "already paid" holds contact, played as in the simulated demo')
        still_silent = play.already_paid(demo)
        self.blocked()
        self.withdrawn()
        case_id, on_link = self.link_paid()
        self.full_refund(story, paid)
        self.failing_refund(case_id, on_link)
        self.day_after(early, early_run)
        # The customers of the other scenarios share one phone number. This one has its own, or
        # the stop would silence them too.
        say('SCENARIO 8: "stop" ends contact, played as in the simulated demo')
        play.stop(demo)
        still_silent()
        # More than five minutes after the failure only if the scenarios between took that long. The
        # tool looks at the times and says which it was.
        self.tool("look", self.label(on_link["id"]), "later")
        play.money_matches(demo)
        say("What the ledger, the receipts and the shop say in the end:")
        self.verified()
        say("What the tool answers from this evidence:")
        self.tool("answers")
        self.evidence_is_clean()

    def run(self) -> int:
        if port := local.port_in_use():
            say(f"Not started: something already answers on port {port}. Stop it first.")
            return 1
        shutil.rmtree(self.files, ignore_errors=True)
        self.write_files()
        done = 1
        try:
            with local.running(self.database_url, self.redis_url, self.data, self.arrange):
                self.play_all()
            say("All scenarios ended as told. This is NO Test Mode evidence.")
            done = 0
        except play.NotAsTold as error:
            say(f"NOT AS TOLD: {error}. Logs: {self.data}")
        if done == 0:
            local.reset(self.database_url, self.redis_url, self.data)
        return done


def main() -> int:
    asked = argparse.ArgumentParser(description="The simulated rehearsal of the Test Mode run")
    asked.add_argument("--database-url")
    asked.add_argument("--redis-url")
    given = asked.parse_args()
    databases = (given.database_url, given.redis_url)
    if None in databases:
        try:
            databases = own_databases(own_files.ROOT)
        except own_files.NotDone as stop:
            say(f"Not started: {stop}")
            return 1
    return Rehearsal(*databases).run()


if __name__ == "__main__":
    sys.exit(main())
