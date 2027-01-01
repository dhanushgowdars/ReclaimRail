# Approval of the second investigator pilot

1 January 2027, session B, checked on `main` at `2cb3aa6`. **This file approves nothing, and no model was asked.**
Criteria, cases and limits stand in `INVESTIGATION-EVALUATION.md`, "Second pilot". They are not changed here.

## 1. The sentence

> I approve one run of the plan `602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea` with Groq `openai/gpt-oss-120b`:
> at most 36 requests and 144,000 tokens, $0, free plan only. Its six invented cases may go to Groq. It runs in this cloud session,
> with the Groq account that its network adds. Session B may make the two commits of section 3, with their rows in `DECISIONS.md`,
> on the branch `claude/second-pilot-run`, and push the raw answers.

To run it on your computer instead, replace the third sentence by: "It runs on my computer, in a new clone, with my own key."
**Never in the clone of the Test Mode run.**

| | This cloud session (recommended) | Your computer |
| --- | --- | --- |
| For it | the command was made for it, and what it needs is installed | no account in the cloud |
| Against it | an exception to "no keys in the cloud". Whose Groq account it is, is not known here. The session never sees the key | a second clone, `uv` and your key are needed, and you start each command |

## 2. What is sent, and when it stops by itself

- **Sent:** instruction, form, tools and the facts of six invented purchases. No customer, no shop, no Razorpay data.
- **Most it can use:** 1 check, 6 single calls, 24 for the investigator, 5 for failures of the network. Each request is counted before it is sent, and one without an answer counts in full.
- **Time:** up to about 20 minutes, because of 8,000 tokens a minute.
- **It stops** if the limits that Groq names are missing or not those of the free plan, if Groq refuses the form or the key, if a limit could be passed, or if our check
  accepts a wrong finding. The plan of the account is read from the answer to the first request, so **that one request is sent before it is known**.
- **Not known before:** how many tokens the account used today. If the day is used up, the run stops, and the same command goes on another day. What is finished is not asked again.
- No other large run with the same account on that day.

## 3. The steps after your yes

1. Branch `claude/second-pilot-run` from the newest `main`. `second_live --show` must still give `ab74a4fb…` and `44d8aa50…`; if not, nothing runs and you are told.
2. **First commit:** [`pilot-2-approval.patch`](pilot-2-approval.patch) and the next free row of `DECISIONS.md` (`DEC-301` today) with your words. The patch opens the lock for
   this one hash and closes it inside two tests. **Without that, the tests themselves could start the run:** one calls the real command.
3. In `apps/api`, each once:

```bash
uv run python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2 --check
```

```bash
uv run python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2
```

```bash
uv run python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2 --report
```

4. **Second commit, whatever the result:** the lock is `None` again and a test checks it; `start.json`, `responses.jsonl`, `results.jsonl` and `report.json` are kept; a test
   rebuilds the report from the raw answers; a decision records the result. The words of the model are read one by one.
5. Draft pull request. Session A brings in the other documents. No merge without you.

## 4. What the result decides

| Result | Then |
| --- | --- |
| All six criteria met, and at least two cases more than the single call | proposal of the plan with 24 cases, with its own approval |
| The single call meets the same bar | the single call is proposed instead |
| Anything else | the rules stay alone. No third pilot without a new reason |

Nothing is switched on in any of them. Six invented cases show a direction and no quality.

## 5. Rehearsed on 1 January 2027, without a network

In a copy outside the repository, with the patch and **invented** answers (TEST): the run refuses to start before the check; check, run and report finished with 15 requests;
a second start asked nothing; the report was complete; the 31 tests of the pilot passed with the lock open and the files present. The limits of a minute would have
meant about 13 minutes of waiting. The pilot's questions are the same bytes before and after [72](https://github.com/dhanushgowdars/ReclaimRail/pull/72), which changed a file they are built from.

If the network fails at the check, no `start.json` is written and the request counts. The check may then be made again, inside the same 36.
