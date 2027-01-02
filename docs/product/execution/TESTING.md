# How we test, without losing time

The commands stand in `README.md` and `.github/workflows/ci.yml`. The rules of `AGENTS.md` about evidence stay. This file says what runs when.

| When | What runs | Where |
| --- | --- | --- |
| while building | tests of the changed files and of those that import them | session |
| before a push | the same, `ruff`, `mypy`; for pages `eslint`, types, build | session |
| a package is done | the whole way of its journey with real processes and a simulated Razorpay, one worker killed | session |
| each pull request | the whole suite in its parts, studies, browser, containers, demonstration | GitHub Actions, required |
| a milestone of a phase is joined | whole-way tests, random stories, second calculation, upgrade with old data, on `main` | session A |
| W5.3, W5.6 | Razorpay Test Mode on a named commit; stories by somebody else | Local, V |
| release | everything, once, on one commit | W8.1, W8.4 |

**Eight steps, never mixed:** designed, built, joined, tested, seen end to end, active, judged independently, in production. What each word means, and what counts as delivered, stands in [`TRACKER.md`](TRACKER.md), "The words".

**A feature is finished when** its journey passes from the first event to what the shop or the customer sees, also when something fails on the way. These are the questions for each package:

1. Which event starts it, and what if the event comes twice, late, or never?
2. What if the worker dies in the middle, or two work at once?
3. What if the provider is silent, refuses, or contradicts itself?
4. What if a stop, a payment, a refund or a dispute comes in between?
5. Can one shop see or touch another?
6. What does the shop see, what does the customer see, what stands in the history?
7. What happens with the switch off? Exactly today's behaviour.

**What must be read by somebody who did not write it:** every change of a money rule, of permission to contact, of approvals, of login and keys; every migration that changes existing rows.

**Migrations:** up, down, up again; on an empty database and on one with rows of every state; old code against the new table; row counts and sums of money before and after.

**Results that stay valid:** evidence is reused if neither the code it covers nor its inputs changed. The pull request names it with its commit. What changed is run again, not everything.

**CI:** a cancelled run is no failure and no success; say which. A red test is corrected, or it is shown that `main` fails in the same way. It is never skipped, loosened or repeated until it is green. A test that fails by chance is a defect with its own entry. New test files are added to `tests/seconds_of_test_files.json`, so that the parts stay even.

**AI:** saved answers and stand-ins in CI, never a real model. A real run is a study with its own yes: fixed cases, criterion, budget and output path, written before.

**Effect:** a simulation is run only on a written declaration. Development sets may be looked at; protected ones are opened once.

**Kinds are never mixed:** TEST, SIMULATION, REAL MODEL, TEST MODE, REPLAY, browser. A simulated success is not a Razorpay success, and built is not active.
