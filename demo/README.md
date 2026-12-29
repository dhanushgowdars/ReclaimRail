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

Playing takes about two and a half minutes, can be repeated without a reset, and ends with 1 when a story did not end as told.
Leave `--volumes` away to stop the demo and keep its data. After a reset, start it again.

Look at it on <http://localhost:3300> (the access code is in `web.env`), and at the shop on <http://localhost:8310>.
The ports stand in `ports.env`.

## The stories

1. **A clear failure comes back.** Razorpay reports each event more than once. There is one credit, one delivery, a
   signed result for the shop and a receipt. The printing side calculates the signature and the hash again.
2. **An unclear failure is held.** No link, no address, no message. After 24 hours a person is asked.
3. **A late success.** The first payment succeeds after all, and the open Payment Link is withdrawn. ReclaimRail takes
   no credit.
4. **A high amount.** From Rs 10,000 on a person is asked first, and nothing is sent.

## How it is made

- **The simulated Razorpay** is the stand-in of the tests (`apps/api/tests/simulated_razorpay.py`). `razorpay.py` adds
  Payment Links, signed notices and a memory that a restart does not empty. The product has no setting that sends its
  requests elsewhere: `apps/api/tests/start_simulated.py` starts it with a client that reaches only the stand-ins.
- **No way outside.** Every container of the product is only in a network that Docker closes to the outside. Such a
  network cannot open a port, so `door.py` stands in front and passes requests on to three fixed places. It writes
  SIMULATED on every page, because the product itself says "Test Mode". It also tells the browser to load nothing from
  elsewhere. So Razorpay's own payment window does not open: `play` plays the customer.
- **24 hours are 24 hours.** No setting is shortened and no clock is moved. In story 2 a second customer had the same
  failure two minutes less than a day ago, so that `play` can wait for the real end.
- **It also works at night.** The demo sets the two existing settings for contact hours to 0 and 24, as the main README
  describes for a demo. Nothing else about contact changes.
- **What is switched on** stands in `api.env`: paying again on the order of the one sample shop, and the Payment Lab.
  The intake for all shops stays off. The other lines only make the workers look more often.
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

It makes its own database `reclaimrail_simulated_demo`, and takes the Redis database only when it is empty. It marks
both, and deletes nothing without its mark. Here nothing but the client of the product and a closed proxy keep it from
the outside, so the containers are the better proof.
