# Results on the frozen sets

Made with `uv run python -m app.evaluation.diagnosis --report <file>`. Automated runs on invented cases and on
published texts. No real payment and no model.

| Run | EFF-01, rules | EFF-01, last report alone | Documented reasons (gate: 90 %) |
| --- | --- | --- | --- |
| `run-1.json`, the first one | 24 of 24, 6 of 6 unknown, 0 invented | 18 of 24, 6 of 6, 1 invented | **83 of 93 = 89.2 %, missed** |
| `run-2.json` | the same | the same | 85 of 93 = 91.4 %, passed |

**What changed between the runs.** Each of the ten differences of run 1 was compared with the published text. Two
entries of our table contradicted it and were corrected:

- `payment_cancelled` named a downtime of the bank for every method. Only the page about cards says that.
- `otp_expired` counted as "wrong details". The text says that the code ran out.

In the other eight the text allows both readings, so our table stays as it was. They are listed in the files.

**How far this goes.** Run 2 came after we had seen the labels, so it shows a repaired table and is no second
independent test. The 24 cases have the same author as the rules, so 24 of 24 shows that the rules do what they say.
Neither says anything about real purchases. The value of a model was **not measured**.
