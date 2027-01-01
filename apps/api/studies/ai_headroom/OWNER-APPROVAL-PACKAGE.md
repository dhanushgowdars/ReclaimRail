# AI: what is ready, and what the owner has to decide

1 January 2027, session B, `main` at `7d96f44`. **This file approves nothing.** No model was asked, no plan, case, label or lock
was changed, and the locked Stage 2.6 was not touched. Status of requirements stays in `ACCEPTANCE-MATRIX.md`.

## 1. In short

**No AI part is live, and none has shown added money or saved work (EFF-07: 0).** The code is not what holds it back.
Approvals and messages by people outside the project are.

| Order | Decision | Costs at most | You do | Then |
| --- | --- | --- | --- | --- |
| **1** | **Run the frozen second pilot** | $0 | one sentence (section 2) | a result the same day |
| **2** | **Find the people for independent messages.** It takes longest and blocks most | their time | name 5 people or more (section 4) | 120 messages, later 300 |
| **3** | **Build the hints O1 and O2 as rules**, off by default | $0 | three answers (section 6) | one batch of session A |
| 4 | Let the reader of messages run **in the shadow, Test Mode only** | $0 on the free plan | a daily budget (section 5) | first real AI answers inside the product, beside the rules |
| 5 | Compare the two models on 40 known messages | $1.50 | read prices and limits (section 3) | may rule one out, can choose none |
| later | EFF-03 with the strategist | open, about $2 to $20 | only after 3 works and the declaration exists | the money question |

**If you do only one thing today: 1. If you do two: 1 and 2.**

## 2. Second pilot of the investigator: ready

| Check, 1 January 2027 | Result |
| --- | --- |
| Cases and rules; instruction, form, tools and the 12 first requests | `second_live --show`: both hashes are the frozen ones |
| The same command on the code of the freeze (`5d34265`) | output identical, byte for byte |
| Code that the hashes do **not** cover | the pilot's own folders changed in one place: four new reasons to hold contact in `advice.py` (`339c3d0`). None occurs in the six cases. Shared code that is only imported changed much more (about 65 files of the product). The tests of the pilot are unchanged since the freeze and pass, and the run notes its commit |
| Lock | a run is refused |

Plan `602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea`: 6 cases, two approaches, Groq `openai/gpt-oss-120b`,
at most 36 requests and 144,000 tokens, free plan. By the limits of a minute it takes up to about 20 minutes. The first pilot used 20
requests and 57,861 tokens.

**What can be expected, honestly.** Four of the six cases can show value and three must. Six invented cases by the author of the
rules show a direction and no quality. A failure is a useful answer too: then the rules stay alone and no third pilot
follows without a new reason.

**Where it runs must be decided too.** The handoff says "no keys in the cloud". This cloud session holds no key, but its network adds
a Groq account by itself to every request to `api.groq.com`. Nothing was sent there. Whose account that is, and whether it is the free
plan, is not known here; the pilot stops by itself if the limits it reads are not those of a free plan.

> Sentence to approve: "I approve one run of the plan 602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea, at most 36
> requests and 144,000 tokens, $0, and that its six invented cases go to Groq. It runs in [this cloud session / on my computer]."

After it: session A gives the decision number. One commit records it and sets `SECOND_APPROVED_PLAN`; `--check`; the run; `--report`; the lock
goes back to `None`; raw answers are kept whatever they say. A person reads the words of the model, because the score reads only what is cited.

## 3. T-182, comparison of models: tool ready, plan not

| Check | Result |
| --- | --- |
| `estimate`, `draft-2.json` | hash `4ea67831a83e72c01001bab641163be6f0dfc547ea5792eedaa9fe9169ee07fb`; six things are missing |
| `rehearse` | finished and complete, 40 messages with each of two invented providers. It says nothing about a model |
| `run` | refused |
| A copy filled with invented confirmations, outside the repository | only the approval is missing, and it rehearses completely |

**The draft's hash must not be approved.** The confirmed numbers change the plan and so its hash.

What you read, on the pages of the providers. They cannot be opened from here; a web search on 1 January still names other people's pages only:

| | Groq | Gemini |
| --- | --- | --- |
| Plan of the account | free? | paid, with billing: on a free plan people may read what is sent |
| Price | **not needed if it is free:** the plan allows `"price": null`. So the conflict ($0.33 / $0.71 or $0.15 / $0.60) stops nothing. The report then names no cost for Groq | $1.50 / $7.50 for a million tokens from today; confirm |
| Limits | requests a minute and a day, tokens a minute and a day. Our runs saw 100 a day and 8,000 a minute | the same four numbers |

Highest cost: $1.50 (Gemini, limited by the plan), $0 for Groq on the free plan.

- **Not on the same day as the pilot, if both use one Groq account.** 144,000 and 150,000 tokens are more than the 200,000 of a day.
- It can rule a candidate out. It passes no gate: the 40 messages are known, and the draft gives an answer 4,096 tokens, the product
  2,048. GPT-OSS never used more than 895 in the second run. So a later plan that should count for the product can keep 2,048 for Groq.
- **Why it stands fifth:** Groq answered these 40 messages before (31 exactly right, the rules 9). What is new is the privacy step and Gemini.

> Sentence to approve, after the plan is committed: "I approve one run of the plan [hash], at most 45 requests and 150,000 tokens with
> Groq and 45 requests, 220,000 tokens and $1.50 with Gemini, and that these 40 invented messages go to both."

## 4. Independent messages: start now

They open T-84, T-87, T-123, T-124, T-165 and the gates `QUALITY` and `MISSED_STOPS`. No model and no code can replace them.

| | First set | Full set |
| --- | --- | --- |
| Messages | 120: 60 clear stops (20 in each of English, Hindi, Hinglish) and 60 others | 300: 80 in each language, 20 for each kind, 60 clear stops |
| People outside the project | writers, two who label alone, a third who settles. Nobody labels a set they wrote for | the same, at least two writers |
| Answers | how many stops the rules miss and a model sees (`MISSED_STOPS`, your decision about the share) | all kinds (`QUALITY`) |
| Model cost at most, unconfirmed prices | Groq $0.41 or two days of the free plan; Gemini $3.95 | Groq $1.02 or three days; Gemini $9.88 |

If the same people can do 300 at once, take 300: a message that was opened once is known afterwards.
Instructions: `benchmarks/missed-stops/README.md` and `MESSAGE-EVALUATION.md`, "Protected messages". An AI is not a second person.
Before the full set is opened, the text of "When an AI is good enough" must be final.

## 5. Reader of messages in the shadow: the fastest real AI in the product

`shadow` needs one gate only, the budget (`GATES` in `ai_modes.py`). `assist` and `live` need all five and stay closed.

- **It shows:** a real model reads each message of the sample shop beside the rules, and staff see both. That is use, cost and failures
  in the real path. **It shows no quality and no gain,** and it changes no contact, pause or payment.
- **Proposed budget, the limits that exist:** 60 questions and 120,000 tokens a day for a shop, 90 and 180,000 for the provider. Free with Groq;
  if it were paid, at most about $0.13 a day at the higher price.
- **Reader:** `p2+v2:groq:openai/gpt-oss-120b`, the one that read 31 of 40 right, there still without the privacy step.
- **Needed from session A:** one `GatePass` for exactly this reader, handed to the worker and the services, with its test. Then the settings and the key where it runs, and the mode `shadow` stored for the shop; both ways exist.
- Invented messages only, until you decide about texts of real customers. Not in the clone of the Test Mode run.

> Sentence to approve: "I approve the reader p2+v2:groq:openai/gpt-oss-120b in the shadow, Test Mode only, invented messages only, at most
> 90 requests and 180,000 tokens a day, free plan, until [date]."

## 6. Strategist (T-159): rules first

[`OPTIONS-PROPOSAL.md`](OPTIONS-PROPOSAL.md) has the options, the blocks and the tests. In short: **a longer list is needed and is not enough.**
In a shop without outcomes nobody is asked unless a customer wrote something, only the fixed rule can be accepted, and a model is shown
nothing that a table does not know. All three are proven by tests.

So the hints come first as plain rules. They help without any AI, and they are what the strategist must beat later. Three answers are needed:

1. May a cause that is only favoured bring a hint? Recommended: no.
2. Where does the sentence stand first? Recommended: on our own pay page.
3. May O1 and O2 be built, off by default? Recommended: yes, after T-184.

## 7. Milestones, ready to start

| | Milestone | Who | Needs first | Done when |
| --- | --- | --- | --- | --- |
| **B5** | Run and report the second pilot | B; decision number from A | approval, section 2 | all six criteria reported as they are; raw files kept; lock closed |
| **A-H** | Hints O1, O2 | A | T-184 merged; section 6 | the tests in the proposal; one migration up, down, up; off by default; whole way passes |
| **A-G** | Gate entry for the shadow reader | A | approval, section 5 | only this reader, part and mode can ask; every other one stays at 0 attempts; taking it back stops it |
| **B6** | Shadow check on invented messages | B | A-G | answers, failures, tokens and time reported; no effect on any decision |
| **B7** | Plan and run of the comparison | B | section 3; another day than B5 | committed plan, one run, complete report, no winner claimed |
| **B8** | `named_method`, `named_time` as evidence; a reason needs its evidence | B, and A for the words found in messages | A-H | tests of the proposal, no free text leaves |
| **B9** | Score the rules, then a model, on independent messages | B | section 4, own plan and approval | counts by language; you decide about the share |
| **C5** | Customers who write, and the arm "options by rule", in the commercial simulation | C | A-H | declared before any run |
| **EFF-03** | Declaration, then the run | C, B | C5, B8, T-159; own approval | the gate as written, missed or met |

B5, the search for people, and A-H do not wait for each other.

**If the pilot is passed:** next is the plan of 24 cases, with its own approval. An investigator on request would then help staff; it still decides nothing.
**If it is missed:** the investigator rests, and the work goes to messages and hints.

**Not recommended now:** the guess about the cause (a model could improve 1 of 24 cases, T-160), a third provider (`DEC-271`), a third pilot, a migration for the
strategist's mode before O1 works, and any change to what an AI may decide.

## 8. What stays true whatever is approved

- The most that sections 2, 3 and 5 can cost together is $1.50 while Groq is free.
- No AI result releases contact, changes a payment or approves anything. A missed gate is reported as missed.
- 2.6 stays locked, and the Test Mode run stays apart.
