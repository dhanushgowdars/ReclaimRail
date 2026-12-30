# Traces of the joined journey (Package 1)

**SIMULATED.** One play of the demo on 30 December 2026: no real Razorpay, bank, money, customer, model or mail service. They show
that the parts work together. They show no real delivery and measure no effect.

| File | Scenario of `MASTER-ROADMAP.md`, "End-to-end delivery" | Letters |
| --- | --- | --- |
| `E1-clear-failure.json` | E1: a clear failure, one letter, paid on the first order, one credit, one delivery, one receipt | 1 |
| `E2-unclear-failure.json` | E2: nothing for 24 hours, then a person, then one letter. The demo dates the failure back; the wait is not shorter | 1, after the yes |
| `E3-already-paid.json` | E3: the customer says "already paid"; contact is held and Razorpay is asked; the order is not called paid | 0 |
| `E4-stop.json` | E4: another purchase of a customer who pressed "stop" in an earlier letter | 0 |
| `E4-harmless-message.json` | E4: a message that may be a stop holds the first letter until a person finds it harmless | 1, after the finding |

Each file is about one purchase of the same build. `demo/play.py` writes them when `DEMO_TRACE_FOLDER` is set. Secrets of
addresses, the keys of order pages and the made-up numbers are replaced or left out. "Written" means that a letter lies in
the test inbox. Nobody can say from it that a letter arrived or was read. That a stop does not reach another *shop* is
shown by automated tests, because the demo has one shop.
