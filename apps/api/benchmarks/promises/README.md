# Does the code find the right day in a promise to pay? (AR-14)

280 invented messages in English, Hinglish and Hindi. **An AI helper wrote and labelled them, and nobody checked the
labels a second time.** It saw neither the code nor these results. So the sets are unseen, but they are not the
independent messages that AR-14 asks for. No model reads anything here: the words of the promise are given, as a
perfect reader would copy them, and only the date rules are measured.

Each set was committed before its first run. The `.sha256` files hold the digests. No result is written over.

| Run | Set | Seen before by the rules | Right | A day accepted that must not be | Named time missed | Person asked without need |
| --- | --- | --- | --- | --- | --- | --- |
| `run-1` | v1, 80 | **no** | 66 | **7** (one of them a wrong day) | 2 | 5 |
| `run-2-same-messages` | v1 | yes | 79 | 0 | 0 | 1 |
| `run-3-v2-first` | v2, 100 | **no** | 85 | **2** | 4 | 9 |
| `run-4-v1-seen` | v1 | yes | 78 | 0 | 0 | 2 |
| `run-5-v2-seen` | v2 | yes | 91 | 0 | 0 | 9 |
| `run-6-v3-first` | v3, 100 | **no** | 63 | **8** | 12 | 17 |
| `run-7-v3-seen` | v3 | yes | 77 | 0 | 6 | 17 |
| `run-8-v3-seen` | v3 | yes | 81 | 0 | 2 | 17 |

**Only the runs 1, 3 and 6 say something about new messages.** The others show that the known faults are corrected.
The third set asked for harder wordings on purpose, and the rules had just been corrected: 8 of 100 days were still
accepted wrongly. So new wordings will keep getting through, and the date alone is not safe enough to act on without a
person. Whether three readings of a model filter these cases is **not measured**: no such readings exist.

"Missed" means that nothing holds contact back although the customer named a time. Between runs 7 and 8 a clock time
without a day began to go to a person. With the last code, the sets 1 and 2 give the numbers of runs 4 and 5 again.

## Acceptance blocker: stop requests that only the AI understands

**Open. AR-14 may not be switched on for real customers before it is closed.** Outside live mode, what a reading sees
changes no contact. So a stop that the written rules miss does not end contact by itself.

What protects the customer today, tested in `tests/test_guard_beside_endings_integration.py`:

1. When the rules do not understand a whole message, all contact waits for a person, with the AI off as well.
2. A dated promise in it waits for a person a second time, and shows the stop as `noticed`.

What is missing: a message that the rules believe to understand while they miss the stop, and a person who settles a
message without seeing it. Then contact goes on. How often this happens is **not measured**.

It is closed when all of these are true, and nothing here lowers another gate:

- the share of stops that the rules miss is measured on messages that other people wrote and labelled;
- the person sees what was noticed, for every message and not only for promises, before contact can go on;
- the owner has accepted the result in writing.

Live mode asks for it as well (`Gate.MISSED_STOPS`). No gate has passed.

    uv run --frozen python -m app.evaluation.promises --dataset v3 --output new.json
