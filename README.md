# ReclaimRail

**An evidence-first, policy-bounded payment recovery control plane for Razorpay.**

ReclaimRail turns a provider-confirmed payment failure into a controlled recovery
workflow: written rules plan a bounded action, deterministic policy decides whether it is
allowed, an authorised merchant reviews protected high-value actions, and Razorpay
provider evidence proves the financial result.

> Rules and authorised humans decide. AI may only advise, and is off by default. Razorpay proves the outcome.

[Demo video](#demo-video) · [Architecture](#architecture) · [Run locally](#local-setup) · [Demo walkthrough](#demo-path)

## Why it exists

A failed payment is not automatically lost revenue, but retrying blindly can create
duplicate collection, customer fatigue, or unsafe actions during an incident.
ReclaimRail provides one auditable workflow for deciding **whether**, **when**, and
**how** recovery may proceed.

## Core capabilities

- Signature-verified Razorpay webhook ingestion and idempotent event processing.
- Live payment-failure workflow backed by Razorpay Test Mode evidence.
- Rule-based recovery planning. Code connects the payments, orders, approvals, outages and customer
  claims of a purchase and says who vouches for each. An AI may read messages in shadow and investigate a
  case when an operator asks. It cannot change a decision, and it is off by default.
- Messages to customers only during the hours of the shop, checked again before they leave.
- Deterministic policy checks for payment state, incident state, retry limits, amount,
  currency, active links, and permitted channels.
- A person decides about every request for money of ₹10,000 or more, and about every one after an unclear failure. The question ends after 24 hours.
- Idempotent Razorpay Payment Link execution with bounded retry and 429 backoff.
- Late-authorisation and duplicate-collection protection.
- Provider-confirmed Outcome Ledger: pending links are not counted as revenue.
- Tamper-evident audit chain connecting failure, plan, policy, approval, action, and
  outcome evidence.

## What makes ReclaimRail different

Razorpay already supplies payment primitives. ReclaimRail is the control layer around
those primitives: it decides whether recovery is safe, records why an action was
allowed, and refuses to count revenue until Razorpay confirms the payment.

| Concern | ReclaimRail response |
|---|---|
| AI can be uncertain | AI output is schema-constrained and advisory; rules keep the workflow available without it |
| A retry may duplicate collection | Current provider state, active links and prior attempts are checked before execution |
| High-value and unclear cases need accountability | A request for money at or above ₹10,000, or after an unclear failure, enters a time-limited human approval gate |
| Provider incidents make retries unsafe | Incident checks and circuit breakers can defer automated intervention |
| A link is not revenue | The Outcome Ledger remains pending until signed Razorpay evidence confirms payment |
| Decisions must be explainable | Evidence references, policy checks, approvals, provider actions and outcomes form one audit chain |

## Architecture

```mermaid
flowchart TD
    R["Razorpay Test Mode"] --> W["Signed webhook ingress"]
    W --> S["Canonical payment state"]
    S --> A["Planned action + advisory AI evidence"]
    A --> G["Deterministic policy gate"]
    G -->|low risk| X["Idempotent executor"]
    G -->|protected| H["Authorised human review"]
    H --> X
    X --> R
    R --> O["Outcome reconciliation"]
    O --> L["Ledger + tamper-evident audit"]
```

PostgreSQL is the source of truth. Redis carries temporary background work. The
Next.js operations UI reads the same persisted records used by the FastAPI control
plane and workers.

### Runtime responsibilities

| Layer | Responsibility |
|---|---|
| Next.js operations console | Live demo, command centre, cases, approvals, ledger, policy explanation and evidence inspection |
| FastAPI control plane | Authenticated APIs, webhook ingress, validation and orchestration boundaries |
| PostgreSQL | Authoritative payments, cases, plans, approvals, actions, outcomes and audit events |
| Redis Streams | Durable-work hand-off, consumer groups, retry scheduling and worker coordination |
| Recovery workers | Projection, detection, planning, execution, messaging, compensation and reconciliation |
| Razorpay Test Mode | Payment orders, hosted recovery links and signed financial outcome evidence |
| AI provider | Off by default. When switched on: an investigation that an operator asks for, and a shadow reading of messages whose gate has not passed. No plan uses its answer, and it has no provider credentials or execution authority |

Detailed trust boundaries and failure handling are documented in
[`docs/architecture.md`](docs/architecture.md).

## Product surfaces

| Page | What a judge can verify |
|---|---|
| **Live demo** | One Razorpay Test Mode payment that you make yourself, moving through the controlled workflow. No saved run of today's version exists yet |
| **Command center** | Open recovery workload, value under control, confirmed recovery and worker health |
| **Recovery cases** | Case lifecycle, AI trace, policy receipt, provider action and outcome evidence |
| **Human reviews** | Protected high-value decisions with an operator reason and expiry boundary |
| **Outcome ledger** | Pending provider actions separated from provider-confirmed recovered value |
| **Safety controls** | Executable policy contract, enforcement point, reason and stored proof for each rule |
| **Recovery Brain** | The stored evidence, the planned action, deterministic verdict and final authority. An AI trace appears only if AI was switched on |
| **Evidence Lab** | Repeatable Test Mode scenarios and the exact evidence expected from each run |

### Backend without a page yet

| Backend | What it shows |
|---|---|
| **Recovery receipts** | One hashed document for a whole recovery: payments, claims, decision, approval, action, outcome, AI. An address checks it: valid, changed, or incomplete. It is not signed; its limits are written down |
| **Two futures** | 1,200 **simulated** purchases with ReclaimRail and with a simpler approach. ReclaimRail earns less there and causes fewer double payments and late messages. No real income |
| **Recovery on the original order** | A failed payment is finished on the same order instead of a second one, credited once, and the shop gets a signed result. **Off by default, tested with a simulated Razorpay only**, also through all running processes with a sample shop. The page for the customer works and is not designed yet. For a known cause it can add one fixed sentence ("You can also pay in another way."), also off; whether that sells anything is not measured. **The shop writes to its customer:** right before each letter it asks for a signed permission of at most 60 seconds, and then it reports what became of the letter. The sample shop writes into a test inbox on the same computer; no real letter was ever sent |
| **A purchase that ended** | The shop reports "cancelled", "expired" or a new amount. Every open step stops, an open link is cancelled, and money that comes all the same goes to a person |
| **"May I collect?"** | Other agents of a shop ask before they charge or write, over HTTP or MCP. The answer is allow, wait or deny, for two minutes. It only reads. **Off by default** |
| **Promised days and waiting approvals** | A person confirms each day that a customer names; until then nobody writes. A waiting approval gets a notice with a link that works once. **Off by default; no notice was ever really sent.** An e-mail transport exists, tried with a stand-in server, and waits for a sender |

All: [`docs/contracts.md`](docs/contracts.md), sections 33, 34, 36 and 38 to 43.

## Technology

- Next.js 16, React 19, TypeScript
- FastAPI, Python 3.11, SQLAlchemy, Alembic
- PostgreSQL and Redis
- Razorpay Test Mode and signed webhooks
- Deterministic planning; advisory AI, off by default
- Docker Compose for the databases or for everything, and a tracked Windows PowerShell process controller

## Local setup

Prerequisites: Docker Desktop, Python 3.11, `uv`, Node.js, npm, and a Razorpay Test
Mode account.

Copy each example file and fill in your own values. Git ignores the copies:

```powershell
Copy-Item .env.example .env
Copy-Item apps\api\.env.example apps\api\.env
Copy-Item apps\web\.env.example apps\web\.env.local
```

The root `.env` holds the database name, user and password for Docker Compose. The same user and
password belong in `RECLAIMRAIL_DATABASE_URL`. `apps/api/.env.example` lists every setting with its
default. These need a value of your own:

```dotenv
RECLAIMRAIL_DATABASE_URL=postgresql+asyncpg://...
RECLAIMRAIL_REDIS_URL=redis://127.0.0.1:6379/0
RECLAIMRAIL_RAZORPAY_KEY_ID=rzp_test_...
RECLAIMRAIL_RAZORPAY_KEY_SECRET=...
RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET=...
RECLAIMRAIL_REVIEWER_ACCESS_TOKEN=...
RECLAIMRAIL_RESEND_API_KEY=...
RECLAIMRAIL_PAYMENT_LAB_DEMO_EMAIL_RECIPIENT=your-allowlisted-test-address
RECLAIMRAIL_RECOVERY_APPROVAL_THRESHOLD_MINOR=1000000
RECLAIMRAIL_RECOVERY_APPROVAL_TTL_SECONDS=86400
RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN=...
RECLAIMRAIL_PAYMENT_LAB_ACCESS_TOKEN=...
```

The start script stops with a message when `RECLAIMRAIL_REVIEWER_ACCESS_TOKEN` is missing.

**Outside AI is off by default.** Without `RECLAIMRAIL_GROQ_API_KEY` nothing is sent to a model, and
every recovery decision works without one.

Messages to customers leave from 9:00 to 21:00 in the shop's time zone (`RECLAIMRAIL_CONTACT_HOURS_*`, single shops in
`RECLAIMRAIL_MERCHANT_CONTACT_HOURS`). For a demo at night set 0 and 24.

An approval request ends after 24 hours (`86400` seconds) and never renews itself.

`RECLAIMRAIL_RESEND_API_KEY` and the demo recipient are optional and used only for the controlled
recovery-email demonstration of the Payment Lab, to that one inbox. No delivery record of it was kept, and an answer to the
e-mail is read by nobody. Leave both empty for the Test Mode run. The sample values above are names, never real secrets.

Configure the frontend server bridge in `apps/web/.env.local`. Keep its reviewer, operator and
Payment Lab tokens equal to the backend values; never expose any provider secret to browser code.

Start or restart the complete local control plane from Windows PowerShell:

```powershell
.\scripts\ReclaimRail-Local.ps1 -Restart
```

Open `http://127.0.0.1:3000`. The controller starts PostgreSQL, Redis, FastAPI,
webhook ingress, the nine workers of `ops/local-processes.json`, and Next.js, applies migrations, and waits for
health checks.

Or start everything in containers, on Linux, macOS or Windows (`docs/operations/local-control-plane.md`, "Containers"):

```bash
docker compose -f compose.yaml -f compose.app.yaml up --build
```

For signed Razorpay webhooks, expose port `8001` through a tunnel and configure this
Test Mode endpoint in Razorpay:

```text
https://<current-tunnel-host>/webhooks/razorpay
```

Enable the Test Mode events used by the demonstration:

- `payment.failed`
- `payment.authorized`
- `payment.captured`
- `payment_link.paid`
- `refund.created`, `refund.processed`, `refund.failed`

The tunnel URL is temporary. If it changes, update only the webhook URL in the
Razorpay Test Mode dashboard; API keys and source code do not need to change.

## Demo path

1. Start a Razorpay Test Mode payment from **Live demo**.
2. Produce a provider-recorded failed payment.
3. Watch ReclaimRail open the recovery case and save the planned action and any AI evidence.
   A clear failure, such as a wrong PIN, goes on at once. **An unclear one waits 24 hours,** and then a person decides.
4. For an amount of ₹10,000 or more, open **Human reviews**, record a reason, and
   approve or reject the exact protected action.
5. On approval, inspect the real hosted Razorpay Test Payment Link under
   **Recovery cases**.
6. Complete the test payment and verify that the signed provider result updates the
   **Command center** and **Outcome ledger**.

These steps use the Payment Lab. **An ordinary failed payment of a shop opens a case only when intake is
switched on** (`RECLAIMRAIL_RECOVERY_GENERAL_INTAKE_ENABLED`, off by default, or the one shop of recovery on the
original order, also off). Otherwise it is stored and shown, and nothing is asked of the customer.

### The whole product with one command, simulated

Everything in it is **SIMULATED**: no money, no real Razorpay, no model, no customer, and no way to the outside. It needs Docker
and no key. It reads no `.env` and has its own volumes and ports.

```powershell
docker compose --env-file demo/ports.env -f compose.demo.yaml up --build --wait
docker compose --env-file demo/ports.env -f compose.demo.yaml run --rm play
```

The first command starts the databases, the API, the entry for events, all workers, the pages, the sample shop and a simulated Razorpay
that remembers. The second plays and checks nine stories in about six minutes, and ends with 1 when one does not end as told:

1. a clear failure comes back: one letter in the shop's test inbox, one credit, a signed result for the shop and a receipt;
2. "already paid" holds contact and is checked at Razorpay, and proves nothing by itself;
3. "stop" ends contact for this customer, and others still get their letter;
4. a message that may be a stop holds a first letter until a person finds it harmless;
5. an unclear failure is held for 24 hours, then a person is asked, and after the yes one letter leaves. The demo dates one failure back so that you can see the end; the hold is not shorter;
6. a late success, and the open link is withdrawn;
7. a customer pays another way while an address is open: the address ends, nobody writes again, no credit for us;
8. a link is paid once, then refunds start, end, fail and contradict each other, and nobody is asked for money;
9. a high amount waits for a person.

Pages: <http://localhost:3300> (access code in `demo/web.env`), shop: <http://localhost:8310>. Empty it and begin again:

```powershell
docker compose --env-file demo/ports.env -f compose.demo.yaml down --volumes
```

It shows that the parts work together. It proves nothing about the real Razorpay and measures no effect. How it is made, and how it
runs without Docker: [demo/README.md](demo/README.md).

### Two paths worth showing

- **₹3,499 low-value path:** after a **clear** failure, such as a wrong PIN, policy permits the bounded
  recovery action without a person. After an **unclear** one, such as a timeout or a missing reason,
  ReclaimRail waits 24 hours and then a person decides, whatever the amount. The case closes only after the
  recovery link is paid and reconciled.
- **₹12,312 protected path:** policy pauses execution, an authorised operator records
  approval, and only then may the exact payment link be created.

What Razorpay Test Mode has shown: one recovery with approval, of ₹10,001, on 2 September 2026 with an older
version. **The low-value path has no saved Test Mode record, and neither path was run there with today's version.**
Both are covered by automated tests with a simulated Razorpay. No real money moved.

For a deterministic recorded walkthrough, use one case at a time. Razorpay may return
HTTP 429 when a Test Mode account exceeds its provider request quota; ReclaimRail
records that truth and backs off instead of fabricating a link or financial outcome.

## Safety invariants

- Invalid or duplicate webhooks cannot repeat a state transition.
- The AI cannot execute provider actions or override deterministic policy.
- Amount and currency are immutable throughout recovery.
- Rejected or expired approvals execute no provider action.
- An authorised, captured, or already-recovered payment cannot receive another link.
- A created link is pending value, never recovered revenue.
- Only provider-confirmed payment evidence changes recovered revenue.

## What is verified, and what is not

Every number, its raw file and how to rebuild it: [`ENGINEERING-EVIDENCE.md`](docs/product/ENGINEERING-EVIDENCE.md).

| Result | Kind of evidence |
| --- | --- |
| A crash, a lost answer or two workers never led to a second recovery link | automated tests, simulated Razorpay |
| 2 messages after a payment, against 136 for simple rules, on 1,200 invented purchases | simulation |
| **It earns less than simple rules there:** Rs 240,199 against Rs 364,559. The price is the 24-hour wait after unclear failures (Rs 182,116 behind); after clear failures it is Rs 57,756 ahead | simulation |
| One AI call read 31 of 40 invented customer messages exactly right, the written rules 9 | real model, invented messages |
| **The AI investigator did not pass either of its two pilots:** each time 1 of 6 answers accepted and nothing added to the rules. It stays off | real model, invented purchases |
| A newer simulation reacts to the cause of a failure. In its first small run (120 invented checkouts) no approach was clearly better than another | simulation, too small to decide |
| A failed payment runs through API, nine workers, customer page and sample shop to one credit, one delivery and a receipt. Off by default | automated tests with the real processes, simulated Razorpay. The shop shows the address itself; no message to the customer is part of it |
| Written rules name why an invented purchase failed in 24 of 24 cases. For Razorpay's documented reasons the goal of 90% was **missed first (83 of 93)**, then 85 of 93 after corrections. No decision uses it | automated tests, cases of our own |
| Our estimate of extra money held a known truth in 94 to 98% of the runs. **No learned choice has been shown to beat today's product,** and in one of two invented worlds a simple rule beat the learner | simulation |
| An agent that asks our guard first wrote 519 instead of 14,926 messages after a payment, and 299 instead of 4,250 customers paid twice. **It missed three of its five goals, and fewer purchases were paid in the end:** 7,379 instead of 8,752 of 10,000 | simulation; the same with the last rules |
| **The guard is right about what our records hold and blind to the rest:** with the fact in our records 0 of 22 dangerous questions got through and 0 of 22 harmless ones were held back; without it 5 of 9 and 4 of 9 | automated tests, invented pairs |
| The written rules let no "stop" of 60 through. **But they understand only 20 of them: 40 wait until a person has read them.** Until then the other purchases of the same customer at that shop wait too. They also hold back all 60 harmless twins | invented messages, written and labelled by an AI helper |
| **A payment link counts as ending only if Razorpay says so itself.** Without that nobody is written to and the link is taken back: 18 of 25 stories failed before, all pass. After a person finds a possible stop harmless, the shop hears once, never twice | automated tests, answers written by us; how Razorpay really answers was not seen |
| **Our rules for promised days are not good enough to act alone:** in three new sets of messages they accepted 7 of 80, 2 of 100 and 8 of 100 wrong days. So a person confirms each one | invented messages, labels by an AI helper |
| When a refund of a double payment fails at Razorpay, the warning about it comes back and nothing counts as recovered. Refunds that contradict each other go to a person. Nobody is charged, written to or asked because of a refund | automated tests, simulated Razorpay. How Razorpay really changes the returned total is not known yet |
| A second calculation, which shares no code with the first, works out paid, returned and credited money from the stored events alone. It found all 28 faults that were planted, and no difference in the stories, replays and the run with all processes. A difference is shown to a person; it pauses nobody and corrects nothing. **It cannot see an event that never reached us** | automated tests, simulated Razorpay |
| A model can be asked beside the payment rules, but **no request can leave** before a gate passes. With perfect choices from the saved runs a strategist would have brought at most Rs 718 more on 120 purchases, one sale; with the two steps the product offers today, no sale | automated tests with a stand-in; simulation, an upper limit |
| All eight situations of a connected shop run through a sample shop, with a page for its staff. Nobody outside the project has set it up yet | automated tests with the real processes, simulated Razorpay |
| One ₹10,001 recovery with approval, on 2 September 2026 with an older version | Razorpay Test Mode, described in pull request 14 |

Not shown yet: real customers or income, a Test Mode run with today's version (its tools and [runbook](docs/product/TEST-MODE-RUN.md) are ready),
a letter that reaches a real customer on the original order, and any money that AI adds.

## Verification

```powershell
cd apps\api
uv sync --locked --group dev
uv run alembic upgrade head
uv run ruff format --check .
uv run ruff check .
uv run mypy app
uv run pytest
uv run alembic check

cd ..\web
npm run lint
npm run build
```

Browser tests start the real API and web app against a separate database. Its name must end in
`_browser`, because the tests fill it with simulated payments. Create it once, then:

```powershell
$env:RECLAIMRAIL_BROWSER_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/reclaimrail_browser"
$env:RECLAIMRAIL_DATABASE_URL = $env:RECLAIMRAIL_BROWSER_DATABASE_URL
cd ..\api
uv run alembic upgrade head
cd ..\web
npx playwright install chromium
npm run build
npm run test:browser
```

The final frontend production build completes successfully with TypeScript validation
and route generation. Run the complete backend suite locally before release because
provider credentials and Docker-backed integration state remain environment-specific.

## Repository structure

```text
ReclaimRail/
├── apps/api/                 FastAPI control plane, domain logic and workers
│   ├── app/api/              HTTP and webhook routes
│   ├── app/domain/           Payment, incident and recovery policy models
│   ├── app/integrations/     Razorpay, AI and notification adapters
│   ├── app/services/         Recovery orchestration and reconciliation
│   ├── app/workers/          Independently supervised background workers
│   ├── migrations/           Alembic schema history
│   └── tests/                Unit and integration coverage
├── apps/web/                 Next.js operations console
├── apps/sample-shop/         A small shop that uses the product
├── demo/                     The simulated demo, outside the product
├── docs/                     Architecture, contracts, decisions and operations
├── ops/                      Local process manifest
├── scripts/                  Windows control-plane launcher
├── compose.yaml              PostgreSQL and Redis dependencies
├── compose.app.yaml          The product in containers
└── compose.demo.yaml         The simulated demo in containers
```

## Demo video

The submission video should show, in this order:

1. The problem and ReclaimRail control boundary.
2. A provider-recorded failed Test Mode payment.
3. The planned action with its evidence, and the deterministic policy verdict.
4. The automatic low-value path after a clear failure, or the protected high-value approval path.
5. The hosted Razorpay recovery link and successful Test Mode payment.
6. The recovered Outcome Ledger entry and tamper-evident case audit chain.

Add the final public/unlisted demo URL here before submission:

```text
Demo: <add-video-link>
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — architecture, trust boundaries, and
  end-to-end event flow.
- [`docs/product/MASTER-ROADMAP.md`](docs/product/MASTER-ROADMAP.md) — vision, features and stages.
- [`docs/product/PROGRESS.md`](docs/product/PROGRESS.md) — what works today and what is next.
- [`docs/domain-model.md`](docs/domain-model.md) — payment and recovery domain model.
- [`docs/contracts.md`](docs/contracts.md) — webhook, agent, and policy contracts.
- [`docs/operations/local-control-plane.md`](docs/operations/local-control-plane.md) —
  local startup, health, and human-review operations.
- [`docs/decisions/0001-bounded-recovery-agent.md`](docs/decisions/0001-bounded-recovery-agent.md)
  — bounded-agent design decision.
- [`docs/product/ENGINEERING-EVIDENCE.md`](docs/product/ENGINEERING-EVIDENCE.md) — every result and failed
  experiment since Phase 1, with raw files, commits and CI runs.

## Test-mode notice

ReclaimRail uses synthetic customer data and Razorpay Test Mode. No real money moves.
Secrets, raw card data, and customer credentials are never sent to an AI provider or committed
to the repository.
