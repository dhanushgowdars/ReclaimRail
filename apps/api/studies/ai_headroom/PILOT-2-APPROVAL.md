# Second investigator pilot: approval and steps

1 January 2027, session B, branch `claude/second-pilot-run` from `main` at `2a422f1`. **Run once on 1 January 2027 and not passed (`DEC-310`, `DEC-311`). The lock is closed; the steps below are history and start nothing.**
Why it failed: [`PILOT-2-DIAGNOSIS.md`](PILOT-2-DIAGNOSIS.md).
Criteria, cases and limits stand in `INVESTIGATION-EVALUATION.md`, "Second pilot". They are not changed here.

**It runs on the owner's computer with the owner's own Groq key.** A cloud session cannot use that key: its network replaces every key for
`api.groq.com` with the one saved on the cloud environment "ReclaimRail", named "Groq API key (free plan)". The command refuses to run there.

## 1. The final approval

> I approve one run of the plan `602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea` with Groq `openai/gpt-oss-120b`:
> at most 36 requests and 144,000 tokens, $0, free plan only, with my own Groq account on my computer. Its six invented cases may go to
> Groq. Session B may open the lock for this plan, close it after the run, and write both decisions into `DECISIONS.md`.

## 2. Before it: set up, without any request (Windows PowerShell)

**In the Groq console:** choose your own organization, check that it is on the free plan, and make a new key only for this run, for example
`reclaimrail-pilot-2`. Use the account for nothing else that day: the pilot may need 144,000 tokens, and our runs so far met 100 requests a
day and 8,000 tokens a minute. **Put the key nowhere but into step 3:** not into a chat, a file, `.env` or a command.

1. A new clone. **Never the clone of the Test Mode run.**

```powershell
git clone --single-branch --branch claude/second-pilot-run https://github.com/dhanushgowdars/ReclaimRail.git "$HOME\ReclaimRail-pilot-2"
```

2. What it needs:

```powershell
cd "$HOME\ReclaimRail-pilot-2\apps\api"; uv sync --locked --group dev
```

3. The key, for this window only. You are asked for it, and it is not shown or kept in the history:

```powershell
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Groq key" -AsSecureString)).Password
```

4. The trial:

```powershell
uv run --frozen python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2 --check
```

It must say exactly: `Nothing was sent. The owner has not approved this plan`. Then cases, questions, plan and the form of the key are right, and only
the approval is missing. Whether Groq accepts the key is not known before the first real request.

| It says instead | Do |
| --- | --- |
| `GROQ_API_KEY holds no Groq key` | step 3 again, in the same window |
| `The cases or rules are not the frozen ones`, or the same about the text | stop and tell session B |

**Stop here.** Give the sentence of section 1. Session B then opens the lock in one commit on this branch and says so.

## 3. After the approval: the run

In the same window. If it was closed: `cd` as in step 2, then step 3.

5. Get the approval:

```powershell
git pull --ff-only
```

6. One small request. It must print `"x-ratelimit-limit-requests"` and `"requests": 1`:

```powershell
uv run --frozen python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2 --check
```

7. The run, up to about 20 minutes. Leave the window open. It ends with `finished` and the numbers of requests and tokens:

```powershell
uv run --frozen python -m app.evaluation.investigations.second_live benchmarks/investigation-pilots/pilot-2
```

8. Forget the key, then delete it in the Groq console as well:

```powershell
Remove-Item Env:GROQ_API_KEY
```

9. Hand over the raw answers, **also if it stopped or went badly**. They hold no key:

```powershell
git add benchmarks/investigation-pilots/pilot-2; git -c user.name="Dhanush R S" -c user.email="dhanushrs981@gmail.com" commit -m "Keep the raw answers of the second investigator pilot"; git push
```

| It says | Do |
| --- | --- |
| `Stopped after 1 requests: …` at step 6 | do not repeat. Step 9, and tell session B the words after the colon |
| a long error about the connection at step 6 | step 6 once more. The lost request counts |
| `stopped: The provider's allowance is used up` or another limit of Groq at step 7 | step 9. Step 7 may go on another day, and asks nothing again that is finished |
| `stopped: an accepted answer was wrong` | step 9. It is over, and that is a result |

## 4. What keeps it inside the budget

| Limit | How |
| --- | --- |
| 36 requests, 144,000 tokens | counted in `responses.jsonl` before a request is sent, over all starts. A lost request counts in full. **Never delete this file** |
| planned | 1 check, at most 6 single calls and 24 for the investigator, 5 left for failures of the network |
| $0 | the command stops at the first answer that shows limits above those of a free plan. **That one request is sent before it is known**, so check the plan in the console first |
| only this account | your key, on your computer; refused in a cloud session and without a key |
| no accident | tests close the lock for themselves and have no way to the network. Before, one test called the real command and would have started the run while it was open |
| what is sent | instruction, form, tools and the facts of six invented purchases. No customer, shop or Razorpay data |

## 5. After the run: session B

1. `--report` from the raw answers, which needs no key. The words of the model are read one by one.
2. Lock back to `None` with a test, a test that rebuilds the report, and the result as a decision, whatever it is.
3. Draft pull request with texts for session A. No merge without the owner.

| Result | Then |
| --- | --- |
| all six criteria met, and at least two cases more than the single call | proposal of the plan with 24 cases, with its own approval |
| the single call meets the same bar | the single call is proposed instead |
| anything else | the rules stay alone. No third pilot without a new reason |

Nothing is switched on in any of them. Six invented cases show a direction and no quality.

**Session A:** T-159 changes files that the pilot imports. The clone above stays as it is, so the work can go on. Only the merge waits until the
pilot has run or was put off, as session A planned it; otherwise the report may not be rebuilt on `main`.

## 6. Checked on 1 January 2027, without a network (TEST)

- Both frozen hashes, and the output of `--show` byte for byte as at the freeze (`5d34265`). Only who may start the run was changed.
- The trial of step 4 with an invented key, here on Linux. **Not tried on Windows.**
- Steps 6, 7 and the report with the lock open in a copy and invented answers: 15 requests, finished; a second start asked nothing; the key is in no saved file; the 40 tests of
  the pilot pass with the lock open and the files present.
- [`pilot-2-approval.patch`](pilot-2-approval.patch) is the one line that opened the lock.
