# The simulated demo

The whole product on one computer, with a simulated Razorpay. **Everything in it is SIMULATED**: no money, no
bank, no real customer, no model, and no way to the outside. It proves that the parts work together. It proves
nothing about the real Razorpay and measures no effect.

You need Docker with Compose. Run these from the root of the repository.

| | |
| --- | --- |
| Start | `docker compose --env-file demo/ports.env -f compose.demo.yaml up --build --wait` |
| Play and check | `docker compose --env-file demo/ports.env -f compose.demo.yaml run --rm play` |
| Reset | `docker compose --env-file demo/ports.env -f compose.demo.yaml down --volumes` |

Playing takes about six minutes, can be repeated without a reset, and ends with 1 when a story did not end as told.
At the end `play` waits 20 seconds and looks at everything again, because a wrong step may come late.
Leave `--volumes` away to stop the demo and keep its data. After a reset, start it again.

Look at it on <http://localhost:3300> (the access code is in `web.env`), and at the shop on <http://localhost:8310>.
The ports stand in `ports.env`.

## The stories

Letters are counted where they lie: in the test inbox of the shop. A message to the shop is not a letter.

1. **A clear failure comes back (E1).** One letter. The customer pays from it, on the first order. Razorpay reports each
   event more than once, and there is one credit, one delivery, a signed result for the shop and a receipt. The printing
   side calculates the signature and the hash again.
2. **"Already paid" (E3).** The customer says so before a letter left. Nobody writes, and ReclaimRail asks Razorpay again.
   The order is not called paid: only Razorpay's word can do that.
3. **"Stop" (E4).** The customer presses it in the first letter. Another purchase of the same customer fails, and no
   letter leaves. Other customers still get theirs. That another *shop* is not affected is proved by the automated tests,
   because this demo has one shop.
4. **A message that may be a stop (E4).** It holds the first letter about another purchase of this customer. A person
   finds it harmless, everything is checked again, and one letter leaves.
5. **An unclear failure is held (E2).** No link, no address, no letter. After 24 hours a person is asked. After the yes
   one letter leaves.
6. **A late success (E5).** The first payment succeeds after all, and the open Payment Link is withdrawn. ReclaimRail takes
   no credit.
7. **Paid another way (E5).** The customer has a letter with an open address, and pays in the first payment window instead.
   This is a second payment on the first order, and it stands in for a late success. The address ends, nobody writes again,
   the shop hears "paid without us", and there is no credit of either kind.
8. **A paid link, then refunds (E6).** One credit for one purchase. Then Razorpay says that a refund has started, is done, has
   failed, and contradicts itself. After each word the ledger, the totals, the receipt and the second calculation are
   right, and nobody is asked for money. The link belongs to the Payment Lab, so the shop hears nothing of it.
9. **A high amount.** From Rs 10,000 on a person is asked first, and nothing is sent.

Stories 6 to 8 are looked at once more at the end.

With `DEMO_TRACE_FOLDER` set, `play` keeps one file for each of E1 to E6 (two for E4 and for E5), without any secret. Those of
one play are in `docs/product/evidence/package-1/` and `docs/product/evidence/package-e5-e7/`. E7 is not played: it reads saved
simulations.

## How it is made

- **The simulated Razorpay** is the stand-in of the tests (`apps/api/tests/simulated_razorpay.py`). `razorpay.py` adds
  Payment Links, signed notices and a memory that a restart does not empty. The product has no setting that sends its
  requests elsewhere: `apps/api/tests/start_simulated.py` starts it with a client that reaches only the stand-ins.
- **No way outside.** Every container of the product is only in a network that Docker closes to the outside. Such a
  network cannot open a port, so `door.py` stands in front and passes requests on to three fixed places. It writes
  SIMULATED on every page, because the product itself says "Test Mode". It also tells the browser to load nothing from
  elsewhere. So Razorpay's own payment window does not open: `play` plays the customer.
- **24 hours are 24 hours.** The hold is not shortened. So that you can see its end, the demo dates one failure back: in
  story 5 the simulated Razorpay reports for a second customer a failure of 23 hours and 58 minutes ago. `play` then
  waits for the real end of the 24 hours. Most other failures are dated back by ten minutes, so that a story need not
  wait until a failure has settled.
- **A question may be asked twice.** When ReclaimRail reads the payment at Razorpay again, an open question ends and is
  asked anew about a minute later, so that nobody decides on old evidence. `play` waits for that and says so.
- **The letters** are files in the shop's folder `inbox`, inside its volume. Nothing sends them. See them on the staff page
  of the shop, `/staff/inbox` (the password is in `shop.env`). Every customer has a made-up number that nobody can have.
- **It also works at night.** The demo sets the two existing settings for contact hours to 0 and 24, as the main README
  describes for a demo. Nothing else about contact changes.
- **What is switched on** stands in `api.env`: paying again on the order of the one sample shop, and the Payment Lab.
  The intake for all shops stays off. Two other lines only make workers look more often, and so does one in `shop.py`.
- **It is apart from your data**: its own project name, images, volumes and ports. It reads no `.env`. Every key in this
  folder is made up and opens nothing.
- The dashboard's total of withdrawn links follows up to some minutes later. The worker asks about one link every two
  minutes, and the demo does not change that.

## Without Docker

With PostgreSQL, Redis and the Python of the API (`uv sync` in `apps/api`). The pages come too when `apps/web` was built.

```
python -m demo.local start --database-url postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/postgres --redis-url redis://127.0.0.1:6379/15
python -m demo.local play
python -m demo.local reset --database-url ... --redis-url ...
```

It makes its own database `reclaimrail_simulated_demo`, and takes a Redis database and a folder (`--folder`, else
`.runtime/demo`) only when they are empty. It marks all three with the same run. It starts only when they belong
together, and deletes nothing without its mark. A reset is refused while the demo runs. What it leaves alone it names, and
then it ends with 1. One key stays in Redis for five minutes after a reset: the mark, so that the next start may use it.
Here nothing but the client of the product and a closed proxy keep it from the outside, so the containers are the better
proof.

## The rehearsal of the Test Mode run

`docs/product/TEST-MODE-RUN.md` is the runbook for one real run in Razorpay Test Mode. Its rehearsal uses this demo: the same
stand-in for Razorpay, the same start without Docker, and one more process, the door that keeps redacted copies. For it
`razorpay.py` can also tell the shop through a second webhook. Like story 8 it lets a link be paid (`/simulate/links/pay`) and
money be given back or not (`/simulate/refunds`). **Which names a link payment carries, and when the returned total of a payment changes, is made up
there.** Razorpay documents neither, and the real run is made to find it out.
