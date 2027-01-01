# One run in Razorpay Test Mode

A runbook for one person at a Windows PC. It covers priority "a current Test Mode proof" of `EFF-09` (T-17) and collects
what T-135, T-137, T-173 and T-174 need. **Nobody has played this run with Razorpay yet.** Only a rehearsal with a simulated Razorpay
exists (section 9), and that is no Test Mode evidence.

**Before you begin:** the owner must have approved the run (section 11 has the sentence). You need two and a half to four hours on day 1.
Day 2, at least 24 hours later, is needed only when no clear failure could be made; it takes one to two and a half hours. No real money
moves. Never type a live key anywhere here. An agent can do the typing in PowerShell: section 12.

| Word | Meaning |
| --- | --- |
| **Certain** | our own code does this. It was tested, most of it with a simulated Razorpay |
| **Observe** | Razorpay decides this. Write down what you see, also when it is something else |
| the door | a small program of ours. All events of Razorpay come in through it. It checks the signature over the exact bytes, passes the same bytes on, and keeps a **redacted copy**. The copy is no signed original |
| P1, O1, L1, R1 | short names that the door gives to payments, orders, links and refunds |

**Why this computer and a tunnel** (`DEC-290`), and no server in the internet: no new account, password or cost, and the tools of this run expect `127.0.0.1`. The run needs the computer awake for about 2:40 to
3:55 hours on day 1 and 1:00 to 2:30 hours on day 2 (**estimated**), and ReclaimRail is stopped in between. A server that runs all the time could use up the 9,000 requests of section 11 in under 10 hours (T-176).
A small private server is the second choice, if Razorpay refuses every tunnel; it would need its own runbook and approval. The owner confirmed the computer and the tunnel on 31 December 2026 (`DEC-292`).

**Prepared, not executed (T-181):** two refunds side by side (5.5), and a second look more than 5 minutes after the failed refund (5.6). Both belong to the run that the
sentence of section 11 approves. The limits of that sentence did not change.

## 1. What you need

1. Programs: [Git](https://git-scm.com/download/win), [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running),
   [Node.js](https://nodejs.org) 24, [uv](https://docs.astral.sh/uv/getting-started/installation/) and
   `cloudflared`. The last two in PowerShell:

   ```powershell
   winget install --id astral-sh.uv
   ```

   ```powershell
   winget install --id Cloudflare.cloudflared
   ```

   Close PowerShell afterwards and open it again. It finds new programs only then.
2. A Razorpay account. Switch the Dashboard to **Test Mode**.
3. The Test Mode key: Dashboard, "Account & Settings", "API Keys", "Generate Key". Razorpay shows the secret only once. Leave
   the page open until step 2.4 is done.
4. The Merchant ID: Dashboard, the menu of your account. Your **account ID** is `acc_` and then the Merchant ID. If it already
   begins with `acc_`, take it as it is. *Observe:* the door tells you when an event names another account.

The names of buttons in the Dashboard change now and then. If one is missing, use the search field of the Dashboard.

## 2. Prepare

All commands are for Windows PowerShell. **"Window A" and so on are PowerShell windows that stay open side by side.**

**2.1** Window A. Go to the folder of the repository. If it is not on this PC yet, first run
`git clone https://github.com/dhanushgowdars/ReclaimRail.git`, then `cd ReclaimRail`. Then:

```powershell
git fetch origin
```

```powershell
git status --short --branch
```

It must show one line only, beginning with `##`, and without the word "ahead". **Anything else is work of yours: do not reset, clean or stash it.** Leave this
folder as it is and take a second one beside it, with the same local password for the database:

```powershell
git worktree add --detach ..\ReclaimRail-test-mode origin/main
```

```powershell
Copy-Item .env ..\ReclaimRail-test-mode\.env
```

```powershell
cd ..\ReclaimRail-test-mode
```

With the one line only, no second folder is needed:

```powershell
git switch main
```

```powershell
git pull --ff-only
```

Compare the commit with the one that was approved:

```powershell
git log -1 --oneline
```

Then, in the folder that you use:

```powershell
cd apps\web
```

```powershell
npm.cmd ci
```

```powershell
cd ..\api
```

```powershell
uv sync --locked --group dev
```

**2.2** Make the settings files. Put your own account ID in. It asks nobody and shows no secret. Files that you already have are
renamed and come back in section 8.

```powershell
uv run python -m studies.test_mode_run prepare --account acc_YOURMERCHANTID
```

It says "Made" for three or four files. Was the account ID wrong? Run `uv run python -m studies.test_mode_run restore`, then this again.

**2.3** Start the databases, and make an empty one for this run. The second command takes the user's name from the container, so nobody
has to open `.env`.

```powershell
docker compose up -d --wait postgres redis
```

```powershell
docker compose exec -T postgres sh -c 'createdb -U $POSTGRES_USER reclaimrail_test_mode_run'
```

The second command says nothing when it worked. **"already exists" means an earlier run is still there.** Do not delete it: look first whether its
evidence was handed over (section 8.3).

These are the same two containers as for your other work. The run has its own database, `reclaimrail_test_mode_run`, and its own number
of Redis, 5. It touches no other. Never run `docker compose down -v`: that deletes the data of all of them.

**2.4** Type in the key and its secret, in **both** files. In each, find the two lines that end with `RAZORPAY_KEY_ID=` and
`RAZORPAY_KEY_SECRET=`, and write directly behind the `=`, without spaces or quotation marks. Save and close.

```powershell
notepad .env
```

```powershell
notepad ..\sample-shop\.env
```

Nobody else needs these values: put them into no chat, no screenshot and no command. Git ignores all three files.

**2.5** Window B, for the tunnel. It gives you a public HTTPS address without an account:

```powershell
cloudflared tunnel --url http://127.0.0.1:8002
```

Copy the address that looks like `https://some-words.trycloudflare.com`. **Leave this window open until the end of the run.** A
new start gives a new address; then change it in both webhooks of section 3.

**2.6** Window A. Check everything. Put your tunnel's address in:

```powershell
uv run python -m studies.test_mode_run check --public-url https://some-words.trycloudflare.com
```

It contacts nobody and never shows a value. The last line must be `READY. Nobody was contacted.`

- `WRONG` names the setting. Correct it and run the check again.
- `LOOK now is outside the contact hours`: messages to the shop leave only from 9:00 to 21:00 in India. Come back then, or set the
  two values that it names in `apps\api\.env`.
- Before the keys and the tunnel exist, exactly six lines are `WRONG`: twice the key ID and its secret at the product, once the key ID at the
  shop, and the public address.

## 3. Two webhooks at Razorpay

Dashboard in **Test Mode**, "Account & Settings", "Webhooks", "Add New Webhook". Make two. The secrets are in your files; copy only
what stands behind the `=`.

| | Webhook 1: ReclaimRail | Webhook 2: sample shop |
| --- | --- | --- |
| URL | your tunnel's address and then `/webhooks/razorpay` | your tunnel's address and then `/razorpay/events` |
| Secret | `RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET` in `apps\api\.env` | `SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET` in `apps\sample-shop\.env` |
| Alert e-mail | your own | your own |
| Events | `payment.authorized` `payment.captured` `payment.failed` `payment_link.paid` `payment_link.partially_paid` `payment_link.expired` `payment_link.cancelled` `refund.created` `refund.processed` `refund.failed` | `payment.captured` `order.paid` `refund.failed` |

If Razorpay asks for a one-time password: its documentation names `754081` for Test Mode (read on 31 December 2026, not tried). *Observe* it.

**Razorpay refuses the addresses of some tunnels.** Its documentation names `ngrok.io` and `loca.lt`; it does not name `trycloudflare.com`. You see it only when you save the webhook. If it
refuses: stop, change nothing, and tell the session. Another tunnel needs a new approval sentence, because section 11 names cloudflared.

If you have another active webhook in Test
Mode, switch it off for the run and on again afterwards.

## 4. Start

**4.1** Window C, in the folder `apps\api`. The door:

```powershell
uv run python -m studies.test_mode_run door
```

It says `RAZORPAY TEST MODE | The door is open`. **If it says SIMULATED, stop.** Keep this window in sight: every event of Razorpay
becomes one line here. A paid order gives **two** lines, one "for the product" and one "for the shop". That is one payment, told twice.

**4.2** Window A. ReclaimRail:

```powershell
powershell -ExecutionPolicy Bypass -File ..\..\scripts\ReclaimRail-Local.ps1 -StartupTimeoutSeconds 180
```

About twelve windows open, most of them empty. **Close none of them.** If the Windows firewall asks about Python, choose **Cancel**: the tunnel does not need that.
It ends with `ReclaimRail is ready.`

**4.3** Window D. The shop. Go to `apps\sample-shop` in the folder of the repository, then:

```powershell
Get-Content .env | Where-Object { $_ -match '^\w+=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2; Set-Item "Env:$name" $value
}
```

```powershell
uv run --no-project --python 3.11 python shop.py
```

It says `Sample Shop on http://127.0.0.1:8100`. **Use this window for nothing else,** because it now holds the shop's settings.

The shop writes its letters into a **test inbox**, a folder on this PC (`apps\sample-shop\inbox\test-mode-run`). It has no way to send
an e-mail. Before each letter it asks ReclaimRail for a signed permission, and afterwards it reports what became of the letter.

**4.4** In the browser open four tabs. For ReclaimRail sign in at <http://127.0.0.1:3000/access> with
`RECLAIMRAIL_REVIEWER_ACCESS_CODE` from `apps\web\.env.local`.

The sign-in lasts four hours. If a page suddenly asks for the code again or says "access denied", sign in again and reload.

- the shop: <http://127.0.0.1:8100>
- the payment lab: <http://127.0.0.1:3000/payment-lab>
- the cases: <http://127.0.0.1:3000/cases>
- the test inbox: <http://127.0.0.1:8100/staff/inbox>. Sign in with any name and `SAMPLE_SHOP_STAFF_PASSWORD` from `apps\sample-shop\.env`

**Switch off the sleep mode of the PC** for the run. Keep a table on paper, one row per purchase. You need it on day 2:

| Scenario | Time of the failure | Order at the door (O...) | Case (`CASE-...`) | Address of the shop's order page or of the case page |
| --- | --- | --- | --- | --- |

A case page is found under "cases"; on the page of the payment lab the link **Case evidence** at the bottom opens it. It shows the number
of the purchase or the ID of the order. **Copy the addresses:** neither the shop nor the payment lab shows an earlier purchase again.

Rules for everything below:

- Use only Razorpay's test methods. As phone number and e-mail type invented ones: `9999999999` and `test@example.com`.
- **5.7 and 5.8 have a phone number and an e-mail of their own.** ReclaimRail knows a person by either of the two. A "stop" of this person
  ends contact for **every** purchase with the same number or address. *Observe:* Razorpay's window may fill in what you typed before, so
  play these two in a private browser window and look before you go on.
- **Do not use UPI for a failure.** In Test Mode a cancelled UPI payment counts as paid.
- Wait two minutes between two failures. Many failures at once look like an outage, and then recovery stops for everybody.
- Never pay an order again that is already paid.
- In the shop never press "Start a new payment", "Add a gift wrap" or "Cancel this order". They end what you are testing.
- In the payment lab never press "Open verified replay", and leave the box "Send one controlled test-email notification" empty. Then nobody is
  asked to send a message for the lab.
- After each step look at the door. No line within two minutes: see section 7.

## 5. The scenarios

Play them in this order. The payment that fails unclearly comes first, because its fallback needs 24 hours.

### 5.1 One blocked case

1. Shop: at the shirt tick the box "If my payment does not work ...", press **Buy**, then **Pay**.
2. In Razorpay's window choose **Netbanking**, any bank, and on the test page press **Failure**. Close Razorpay's window.
3. Fill in your table: the time, and the address of the shop's order page. This is also the start of the fallback on day 2.
4. Wait three minutes. Open the newest case under "cases" and write it down too. Reload the page of the order in the shop.

| | |
| --- | --- |
| Should appear | the door: `payment.failed ... reason payment_failed, source bank`. The case page: "Not paid yet, and no new link may be sent" and "Razorpay's failure is not final yet", with the time until which it waits. The shop shows **no** button "Complete payment" |
| Certain | with this reason ReclaimRail asks for no money before 24 hours are over |
| Observe | the reason. In our earlier test (M1) Netbanking gave `payment_failed` and `bank` both times |
| Fallback | another reason in the line: write it down. Only `insufficient_funds` and `incorrect_pin` are clear for ReclaimRail; every other reason is blocked too |

### 5.2 One recovery after a clear failure

1. Open <http://127.0.0.1:8100> in a **new tab**. Buy another shirt with the box ticked, then **Pay**. Write down the address of its page.
2. Choose **Card**. Number `4100 2800 0008 0001`, any date in the future, any CVV. If the bank's test page opens, press **Failure**
   or type a wrong one-time password. **NOT VERIFIED:** Razorpay documents this card on a page about another way of paying.
3. Close Razorpay's window. **Look at the door before you go on.**
   - `reason insufficient_funds`: go on with 4.
   - any other reason, no failure, or the card is refused: go to the fallback.
   - `payment.captured`: the order is simply paid. Use the fallback.
4. Wait two to four minutes and reload the test inbox until **one letter** with the number of this order is there. Open it. The order page now shows
   **Complete payment** too. The address stays usable for 60 minutes.
5. Press **Complete payment** in the letter, then **Continue**, then the button **Pay ₹499.00**. If it says "Check again", press that first. Choose **Netbanking** and press **Success**.
6. Reload the shop. Write down the short name of this payment from the door, for example P3. You need it in 5.5.

| | |
| --- | --- |
| Should appear | one letter in the test inbox, with "Tell us that you have paid" and "Stop messages about this payment". The case page: "Shop reported its letter as handed over. Arrival is not known". After the payment, the shop: "Thank you, your order is paid". <http://127.0.0.1:3000/outcomes>: Rs 499.00 recovered, once. The door: `payment.failed` and `payment.captured` with the **same** order, for example O2 |
| Certain | after a clear failure the first order is opened again and no link is made. The shop writes one letter, and only with a signed permission of at most 60 seconds. It counts as recovered once |
| Observe | whether this card fails in Checkout, and with which reason. Whether Razorpay takes the second payment on the order (yes in M1) |
| Fallback | the order of 5.1, on day 2, section 6. **Do not try more cards.** One more try with the same card is enough |

### 5.3 A late success, and the link is withdrawn

**This is not a real late success.** Razorpay cannot turn a failed test payment into a paid one. You make a second payment on the
same first order while our link is open. For ReclaimRail that ends the same way. Call it "paid afterwards by a second payment".

**Did the card not give `insufficient_funds` in 5.2?** Then do not try it again. Play steps 1 and 2 of 5.3 **and** of 5.4 today with Netbanking
**Failure**: two demos, each with its own row in your table. The rest follows on day 2. During the wait the lab says "Bounded provider action
in progress". No link comes before a person has said yes.

1. Payment lab: choose **Auto-recovery · ₹3,499**, press **Start this Test Mode demo**.
2. Pay with the same card as in 5.2. It must fail with `insufficient_funds`. Close Razorpay's window. Fill in your table: the order's
   short name from the door, for example O3, and the address of the case page.
3. Wait until the page of the lab or of the case shows a link, one to three minutes. **Do not open it.**
4. Window E, in the folder `apps\api`, with the order's short name:

   ```powershell
   uv run python -m studies.test_mode_run reopen O3
   ```

5. Open <http://127.0.0.1:8765>, press **Open order O3**, choose Netbanking, press **Success**. Then stop window E with `Ctrl+C`.
6. Wait up to five minutes and look at the case page.

| | |
| --- | --- |
| Should appear | the link is cancelled, on the case page and in the Dashboard under "Payment Links". The case has ended. Nothing more was recovered |
| Certain | ReclaimRail asks Razorpay to cancel the link when the first order is paid, and takes no credit |
| Observe | whether Razorpay makes the link (M1 got "too many requests", HTTP 429), and whether it cancels it. Whether `payment_link.cancelled` comes |
| Fallback | no `insufficient_funds`: see above. No link after five minutes: open the case page. If it says "The payment link is delayed", Razorpay refused it for now, for example with 429. ReclaimRail tries again by itself for up to six hours, and the page shows when. **Start no other demo meanwhile.** If no link comes at all, this scenario is **not shown**; write that down |

### 5.4 A link is paid

Without this nobody can answer T-137.

1. Payment lab: first be sure that the case page of 5.3 is in your table. Then press **Start another run** at the bottom (its text may go
   on with "leave this link active"), and do steps 1 to 3 of 5.3 again.
2. Press **Open Test Link** (on the case page: **Open hosted Razorpay Test Link**) and pay with Netbanking, **Success**.
3. The door shows `payment.captured`, and `payment_link.paid` with a payment, an order and a link, for example P6, O5 and L2. If the line of `payment.captured` also says
   `its text names link L2`, the payment alone names its link: write that down.
4. Window E. Ask Razorpay about all three. This only reads:

   ```powershell
   uv run python -m studies.test_mode_run look L2
   ```

   ```powershell
   uv run python -m studies.test_mode_run look P6
   ```

   ```powershell
   uv run python -m studies.test_mode_run look O5
   ```

| | |
| --- | --- |
| Should appear | Rs 3,499.00 recovered under "outcomes", within about five minutes |
| Certain | the money counts once, and only after Razorpay confirmed the link as paid |
| Observe | everything about how the payment names its link. That is the question. Razorpay's documentation shows a `description` like `#QflcnnZqCekuvL`: the number of the link without `plink_`. The tool keeps of it only the short name of the link, `#L2`, and hides every other text |
| Fallback | as in 5.3. Without a paid link T-137 stays open |

**Now, before any refund, run the check of 5.9 once.** Only now both recoveries stand in the ledger at the same time.

### 5.5 A full refund, in two refunds side by side

**Prepared, not executed.** It needs the owner's sentence of section 11, like the whole run. Take the payment of 5.2 (or of section 6). Write its short name in place of P3.
Together the two refunds are the whole Rs 499.00. The sample shop makes no refund, it only reads them. So both are made in the Dashboard.

1. Window E, **before** you do anything:

   ```powershell
   uv run python -m studies.test_mode_run look P3 before
   ```

2. Dashboard in Test Mode, "Transactions", "Payments". Open the payment of Rs 499 in **two browser tabs** side by side. In both choose "Issue Refund", **partial**, normal
   speed. Type `199.00` in the first tab and `300.00` in the second. Do not send them yet.
3. Send the first, and **within about ten seconds** the second. Write down both times.
4. At once:

   ```powershell
   uv run python -m studies.test_mode_run look P3 during
   ```

5. Each time the door shows `refund.processed`, so twice:

   ```powershell
   uv run python -m studies.test_mode_run look P3 after
   ```

| | |
| --- | --- |
| Should appear | the door: `refund.created` and `refund.processed`, each twice, in any order, with "returned in all" behind it. When both are processed, "Outcomes" no longer counts these Rs 499. The page of the shop's staff, <http://127.0.0.1:8100/staff>, shows the order under "Needs a person". Sign in there with any name and `SAMPLE_SHOP_STAFF_PASSWORD` from `apps\sample-shop\.env`. **The customer's page still says "paid"; that is no error** |
| Certain | once Razorpay reports the money as returned, it is no longer counted as recovered. While only one of the two is back, the rest still counts; after both nothing does |
| Observe | whether the Dashboard takes a second refund while the first is open. When the returned total changes: at `created` or at `processed`. Whether it ever holds one of the two and not the other, or only a part of one (T-135): 199.00, 300.00 and 499.00 can be told apart |
| Fallback | the first was processed before you sent the second: go on, the end is the same. `answers` then says `NOT SEEN` or `cannot be said` behind "open side by side"; make no more refunds for it. The Dashboard refuses the second one: write down its exact text, wait until the first is processed, then send Rs 300.00 once more. No `refund.processed` after 30 minutes: run `look P3 after` all the same. The Dashboard refuses the first one: the test balance may be too low. Then pay one more order in the shop, and try once more. **A refused refund is none, but never send a fourth one that is accepted** (section 11) |

### 5.6 A refund that is meant to fail, and a second look

**Prepared, not executed.** The same sentence of section 11. Take the payment of the link from 5.4: it is large enough for a part of Rs 24.68. Write its short name in place of P6.
Make no other refund on this payment, or nobody can say what the total means.

1. ```powershell
   uv run python -m studies.test_mode_run look P6 before
   ```

2. Dashboard, the payment of Rs 3,499, "Issue Refund": **partial**, `24.68`, normal speed. **NOT VERIFIED:** Razorpay documents that
   this amount fails; nobody has seen it with our payments.
3. At once `look P6 during`, in the same way.
4. **At once** when the door shows `refund.failed`, or after 30 minutes: `look P6 after`. Write down the time of the line at the door.
5. **Six minutes after that line, not earlier.** You may play on meanwhile. Then:

   ```powershell
   uv run python -m studies.test_mode_run look P6 later
   ```

   Then `verify` (5.9). It keeps what ReclaimRail itself heard about this payment, and when it asked.

| | |
| --- | --- |
| Should appear | the door: `refund.created`, `refund.failed`. "Outcomes" counts Rs 3,499.00 again, in full |
| Certain | our side takes `refund.failed` in, and a failed refund does not count as returned when Razorpay's total says the same. ReclaimRail takes an answer from less than 5 minutes after another word for one that may be old |
| Observe | whether it fails at all, and **whether the returned total goes back** (T-135). Whether list and total agree right after the failure and six minutes later (T-173). Whether an answer from after the failure still names the higher total (T-174). Whether ReclaimRail asks by itself in these minutes: nobody can force that |
| Fallback | the refund is processed: that is a result, write it down. The parts about failed refunds then stay **NOT SEEN**. Try no other amounts. Ask Razorpay's support how to make a refund fail. Too late for step 4: run it all the same; `answers` reads the times. **One run that shows no old answer does not say that there are none** |

### 5.7 "I have already paid" holds contact

Needs the card with `insufficient_funds` of 5.2. Without a clear failure ReclaimRail would be silent anyway, and this shows nothing.

1. A **private** browser window, <http://127.0.0.1:8100>. Buy a shirt with the box ticked, then **Pay**. Phone `9999999997`, e-mail `paid@example.com`.
   Same card as in 5.2. Close Razorpay's window.
2. **At once, within 30 seconds:** put `/already-paid` behind the address of the order page, press Enter, then **Yes, I have already paid**.
3. Wait five minutes. Reload the test inbox and the order page (its address without `/already-paid`).

| | |
| --- | --- |
| Should appear | "Thank you, we are checking it". No letter with this number in the test inbox, no **Complete payment**. The case page still says that the payment failed |
| Certain | the words of a customer hold contact until a person has read them. They never make an order paid |
| Observe | only whether the card fails as before |
| Fallback | a letter came first: you were too slow. Write it down; 5.8 needs a letter anyway, so go on there with this order and its phone number |

### 5.8 "Stop" ends contact

1. A new **private** window. Buy a shirt with the box ticked. Phone `9999999998`, e-mail `stop@example.com`, same card. Wait for its letter as in 5.2.
2. In the letter press **Stop messages about this payment**, then **Stop these messages**.
3. Wait two minutes. In the same window open <http://127.0.0.1:8100>, buy **another** shirt with the box ticked, **the same phone and e-mail**, same card.
4. Wait five minutes. Look at both case pages and at the test inbox.

| | |
| --- | --- |
| Should appear | "We will not write to you about this again". One letter for the first order, **none** for the second. Both cases are closed because the customer asked to stop |
| Certain | a stop covers this shop's other purchases of the same person too, and an address that is still open is closed |
| Observe | whether Razorpay gives both payments the phone number that you typed. ReclaimRail knows the person only by that |
| Fallback | no clear failure: on day 1 buy one shirt with this phone number and e-mail, Netbanking **Failure**. On day 2 approve its question, take its letter, and go on with 2. For the second shirt write down what you see: nobody has tried a stop beside an unclear failure in this run |

### 5.9 Do ledger, receipts and shop agree?

Run this after 5.4, after the last scenario, and **before every stop**. It asks nobody and changes nothing.

```powershell
uv run python -m studies.test_mode_run verify
```

For each purchase it compares four things: ReclaimRail's ledger; a second calculation from the stored events alone, by other code (`app/reconciliation`);
the newest receipt with every record behind it; and the hash of that receipt that the shop keeps in its own database. It also counts letters, deliveries, and
how often our programs asked Razorpay. Of each payment with a refund it keeps what ReclaimRail stored about it and every word of Razorpay behind that, **also the answers to
ReclaimRail's own questions with their times** (T-173, T-174). They stand only in the database, which 8.3 deletes. An answer that told nothing new was never stored. It writes `verify-<time>.json` beside `evidence.jsonl`, without personal data.

| After 5.4 | After 5.6 |
| --- | --- |
| the order of 5.2: recovered Rs 499.00, 1 entry, receipt `recovered (valid), the shop holds its hash` | returned Rs 499.00, recovered Rs 0.00, receipt `recovery_reversed (valid)` |
| the order of 5.3: paid Rs 3,499.00, recovered Rs 0.00, `already_paid (valid)` | the same |
| the order of 5.4: recovered Rs 3,499.00, 1 entry, `recovered (valid)`. The shop has no part in it | the same, if the refund of Rs 24.68 failed |

- `matches`: both calculations say the same. `cannot_be_checked`: nobody can tell yet, for example while a worker is still at it, or after a failed refund (T-173).
  Wait 15 minutes and run it again. After the failed refund of 5.6 it can stay for good: then compare with the list of refunds that `look` shows. It is no fault, and no proof.
  Between the two refunds of 5.5 the order of 5.2 shows Rs 199.00 or Rs 300.00 as returned; the table holds when both are processed.
- **`matches` is no proof that every event arrived.** Compare the refunds with `look` too.
- **One known false alarm (T-174):** `difference` right after the refund of 5.6 failed can come from an answer that was read in the same moment. Treat it as a `PROBLEM`
  all the same: stop, keep everything, report it. It says nothing about the ledger yet.
- `PROBLEM` or `NOT IN ORDER`: **stop, change nothing, keep everything,** and report it.
- The shop orders are named by their number, `A-1001` and so on. The orders of the lab have the short names of the door.

To see the same in the browser: <http://127.0.0.1:3000/outcomes>, and the receipt on each case page.

## 6. Day 2: the way without a clear failure

Only for what did not work in 5.2 to 5.4. ReclaimRail then waits the full 24 hours and asks a person. Nothing shortens this wait.

1. **For the night stop ReclaimRail and the shop** (section 8.1), and leave Docker, the tunnel and the door open. The 24 hours go on by the clock, and
   the address in the webhooks stays right. ReclaimRail asks Razorpay about each open demo of the lab every 15 seconds, without an end (section 11), so do not leave it running. The
   next day start with 4.2 and 4.3. If the PC was off, first 2.3 (only its first command), 2.5 and 4.1. **After a new start of the tunnel, change its address in both webhooks.** Sign in again at <http://127.0.0.1:3000/access>. Do not run `check` again: the database is no longer empty, and that is right.
2. More than 24 hours after the failure, between 9:00 and 21:00 in India, open <http://127.0.0.1:3000/reviews>.
3. **There can be several questions. Find yours by its `CASE-...` in your table,** and answer one after the other, not all at once. Open its case
   page; it names the payment (`pay_...`). Search for that in the Dashboard: it must still be **failed**. Then write a reason and press **Approve recorded action**. If the
   question disappears and comes back within some minutes, ReclaimRail has read the payment again. Answer the new one. You have 24 hours.
4. For the shop: open the address of the order page of 5.1 from your table and go on with 5.2, step 4.
5. For the lab: use the **case pages** in your table; the lab itself does not show an earlier demo. Finish 5.3 from step 3 with its own order.
   Only then approve the other question and finish 5.4 from step 2.

**Certain:** without a yes no money is asked for. **Observe:** nothing new; Razorpay does not take part in the wait.

## 7. When something is missing

| You see | Do this |
| --- | --- |
| no line at the door | Is window B still running? Is the address in both webhooks right, with its path? Dashboard, "Webhooks", shows what Razorpay sent |
| `REFUSED ... no right signature` | The secret of this webhook in the Dashboard is not the one in your file. Copy it again. If it only happens once, somebody else found your address; nothing was passed on |
| `It answered 502` | ReclaimRail or the shop is not running. Start it. Razorpay sends the event again later |
| `ANOTHER ACCOUNT` | The account ID in your files is wrong. Stop, clean up (section 8, also the folder with the evidence) and begin again with the right one |
| `look` says "too many requests" | Wait ten minutes. The tool asks nothing before that |
| `verify` counts "too many requests" more than five times | Stop ReclaimRail (8.1), wait ten minutes, start it again (4.2). The lab goes on asking every 15 seconds, without a growing pause (section 11) |
| `A letter did not leave` in window D, or no letter ten minutes after a clear failure | Open the case page and write down what it says. Do not buy again. The shop writes nothing without a permission of ReclaimRail |
| a page shows nothing new | Wait two minutes, reload. Then `powershell -ExecutionPolicy Bypass -File ..\..\scripts\ReclaimRail-Local.ps1 -Action Status` in window A |
| anything else | Take no second try with money. Write down the time and stop. The logs are in `.runtime\logs` |

`uv run python -m studies.test_mode_run list` shows again which event named which P, O, L and R.

## 8. Stop, and clean up

**8.1 Stop.** First `verify` (5.9), because each start begins new logs. Then `Ctrl+C` in window D (shop). In window A:

```powershell
powershell -ExecutionPolicy Bypass -File ..\..\scripts\ReclaimRail-Local.ps1 -Action Stop
```

For the night leave the door (window C) and the tunnel (window B) open. At the end of the run close both with `Ctrl+C`.

**8.2 Read the answers.** Window A:

```powershell
uv run python -m studies.test_mode_run answers
```

`NOT SEEN` means nobody saw it. It never means "no". `cannot be said` means that the evidence allows more than one answer, for example when two things happened in the same second.
Run `verify` before: `answers` takes ReclaimRail's own questions from its files. Save the text together with your notes: date, what you did, what was different.
**Hand over only** `evidence.jsonl` and the files `verify-*.json` in `.runtime\test-mode-run`. Read them before; they must hold no phone number, e-mail or
name. This must print nothing:

```powershell
Select-String -Path ..\..\.runtime\test-mode-run\*.json* -Pattern '99999999','example\.com','rzp_test_','rzp_live_' -List
```

The logs in `.runtime\logs` hold full IDs of Razorpay and are not handed over. The file
`names.jsonl` and the folder `reopened` beside it hold full IDs of Razorpay and stay on this PC.

**8.3 Clean up,** when nobody needs the run any more. The database holds the signed originals as Razorpay sent them, with whatever
you typed into Checkout. The first command deletes them for ever.

```powershell
docker compose exec postgres dropdb -U reclaimrail reclaimrail_test_mode_run
```

```powershell
docker compose exec redis redis-cli -n 5 flushdb
```

```powershell
Remove-Item ..\sample-shop\test-mode-run.sqlite3*
```

```powershell
Remove-Item -Recurse ..\sample-shop\inbox\test-mode-run
```

```powershell
uv run python -m studies.test_mode_run restore
```

Move the folder `.runtime\test-mode-run` out of the repository, or delete it once the evidence is handed over. A later run refuses to begin
while it is there, so that two runs are never mixed. `docker compose stop` ends the databases. A main `.env` that `prepare` made stays; it holds
only the password of the local database.

`restore` deletes the three files of the run, with your keys in them, and puts your own files back. Then delete both webhooks in
the Dashboard, and make a new Test Mode key if you ever showed the old one to anybody. Close all windows.

## 9. The rehearsal (SIMULATED)

`apps/api/studies/test_mode_run/rehearsal.py` plays sections 2 and 4 to 6 with a stand-in for Razorpay: the same `prepare`, `check`, door,
`look`, `verify`, `answers`, product and sample shop, with its letters. It needs no key and contacts nobody. Not played: the tunnel, the Dashboard, Razorpay's
window, the pages of ReclaimRail in a browser, `reopen`, the six minutes of 5.6 (so `answers` says `NOT SEEN` there), and the text by which a payment names its link: the stand-in sends none. It takes five to six minutes and needs ports 8000 to 8002, 8100 and 9320 free.
It takes the user and the password from your `.env` in the main folder, makes a database of its own (`reclaimrail_simulated_demo`) and uses number 14 of
Redis. It empties both afterwards. In `apps\api`, after 2.3:

```powershell
uv run python -m studies.test_mode_run.rehearsal
```

It ends with `All scenarios ended as told. This is NO Test Mode evidence.` Every line begins with SIMULATED. **What the stand-in answers about links and refunds is made up,** so its answers to T-135, T-137, T-173 and T-174 say
nothing about Razorpay.

## 10. What this run can prove

- With 5.1, 5.2 and 5.3 all seen: one recovery, one blocked case and one withdrawn link in Test Mode. That is what `EFF-09` still asks
  for in Test Mode; whether the row changes is decided afterwards from the evidence. The set-up by a stranger is a separate condition.
- With 5.4: which field connects a payment with its link (T-137).
- With 5.7 and 5.8: that a customer's "already paid" and "stop" hold letters after a real Test Mode failure. The letters stay in a test inbox: **nothing about
  the delivery of a real e-mail.**
- With 5.9: that ledger, second calculation, receipt and the shop's copy of its hash agree for these purchases.
- With 5.5 and 5.6: how the returned total moves, for these refunds (T-135). Whether the rule changes is the owner's decision.
- With 5.6: what total and list say right after a failed refund and more than 5 minutes later (T-173), and whether one of the answers of this one run was old (T-174). It
  cannot show how often that happens. ReclaimRail itself still asks for no list of refunds.
- It never proves an effect on sales, real banks or real customers.

## 11. What asks Razorpay, how often, and the approval

| Who | What it asks | How often |
| --- | --- | --- |
| you | orders (shop **Buy**, lab **Start**), payments in Razorpay's window, refunds in the Dashboard | only when you press |
| ReclaimRail, one step | makes a link, cancels it | once each; after "too many requests" again for up to six hours, with growing pauses |
| ReclaimRail, the lab | the payments of each lab order | **every 15 seconds (240 an hour) for each demo, until its first order is paid. It does not end when its link is paid or when it waits for a person** |
| ReclaimRail, open cases | the payments of each open case | every 2 minutes (30 an hour) |
| ReclaimRail, the rest | a new order once; an open link at most every 2 minutes; order, payments and customer before each address or message; the page for payments at most 30 times for one address | small |
| the shop | order and payments before a letter, after a payment, and on the page of the staff | small |
| `look` | what you name. A payment takes three questions: its total, its refunds, its total again | at most 90 in a run; about 30 are planned |

**Known limit (T-176):** a question of the lab that Razorpay refuses is asked again after the same 15 seconds, so a refusal does not raise the number. But there is no
growing pause and no end (`app/services/payment_lab_provider_verification.py`). So start no more demos than needed, and see section 7.

| | Planned | At most |
| --- | --- | --- |
| orders | 7: five in the shop (5.1, 5.2, 5.7, two in 5.8), two in the lab (5.3, 5.4) | 10 |
| payment links | 2 | 3 |
| refunds | 3: Rs 199.00 and Rs 300.00 side by side, together the whole Rs 499.00; Rs 24.68 of Rs 3,499.00 | 3, so there is none to spare |
| payments tried in Razorpay's test window | 10 | 16 |
| requests of our programs | 1,500 to 3,000, **calculated, not measured** | 9,000: 5 hours on day 1 and 3 on day 2, with three demos and eight open cases all the time (7,680), and room for the rest |

**The owner begins the run with this sentence, and with nothing shorter:**

> I approve one Razorpay Test Mode run as written in docs/product/TEST-MODE-RUN.md, with a Test Mode key only: at most 10 orders, 3 payment links, 3 refunds, 16 test
> payments and 9,000 requests to Razorpay by our programs, through one cloudflared tunnel, within 3 days. T-116 has not been run; I accept that for this
> run only. No live key, no real e-mail, no SMS, no AI model.

**T-116 has passed** (31 December 2026, `DEC-288`). Once its pull request is merged, its sentence is instead: "T-116 is done."

| Step | Who | Contacts Razorpay? |
| --- | --- | --- |
| 2.1 to 2.3, section 9, `check` without keys | agent alone | no. Git, npm, PyPI and Docker images are loaded |
| the sentence above | **owner, approval** | no |
| the Test Mode key; typing it in (2.4) | **owner's hand** | Dashboard |
| tunnel (2.5) | agent, after the approval | no, Cloudflare |
| `check` with the address (2.6) | agent | no |
| both webhooks (3) | **owner's hand** | Dashboard |
| door, ReclaimRail, shop (4.1 to 4.3) | agent, after the approval | yes, from the first order on |
| sign in, buy, pay, press in letters (5) | **owner's hand** | yes |
| `reopen`, `look` | agent | `look` reads; with `reopen` the owner pays |
| `verify`, `list`, `answers` | agent | no |
| the three refunds (5.5, 5.6) | **owner's hand** | Dashboard |
| approve after 24 hours (6) | **owner's hand**, only without a clear failure | yes, by what follows |
| stop (8.1), read the answers (8.2) | agent | no |
| clean up (8.3), delete the webhooks and the key | agent only when the owner says so; Dashboard **owner's hand** | Dashboard |
| one real e-mail | **not part of this run**; a separate approval | |

**Real e-mail.** The letters of 4.3 need no provider and no approval. For a real e-mail the code has two ways, both off, and `check` refuses the run while one is
on: (1) the link of a **lab** demo to one address of the owner through Resend (`RECLAIMRAIL_RESEND_API_KEY`, `RECLAIMRAIL_PAYMENT_LAB_DEMO_EMAIL_RECIPIENT`, and the box in the
lab); its sender is fixed in the code; (2) the notice to the operator that a question waits (`RECLAIMRAIL_APPROVAL_NOTICE_TRANSPORT=email` with four more values, `DEC-252`). **The letter
of the shop about an original order has no real transport at all.** An e-mail test needs the owner's own approval that names service, sender, address and number.

| Time | Day 1 | Day 2, only without a clear failure |
| --- | --- | --- |
| before | agent: 30 to 45 minutes for the first part of section 12, without you | |
| you | keys, tunnel, webhooks, start: 40 minutes. 5.1 to 5.4: 50 to 70. 5.5 and 5.6: 30 to 80, because a refund may take 30 minutes and the second look waits six. 5.7 and 5.8: 25 to 30. Check and stop: 15 | start 15, questions and the rest of 5.2 to 5.4: 30 to 45, refunds 30 to 80 if not done, stop 10 |
| together | **2 hours 40 to 3 hours 55** | **1 hour to 2 hours 30**, between 9:00 and 21:00 in India |

The times are added up from the waiting times above. Nobody has measured them.

## 12. Instruction for Claude Code on the owner's computer

Copy the whole block. Put the commit in the place of `<COMMIT>`: `main` at or after the merge that contains this section.

**Was phase 0 done with a `main` from before T-181 was corrected** (its section 5.5 has only one refund)? It stays valid, but **do not begin phase 1 with that version**: its tools
hide which link a payment names, know no `look P6 later`, and keep none of ReclaimRail's own answers. After the merge give the session on the laptop **the whole block below once more** and
say that phase 0 was done before, with which commit. It must read the runbook again: the block that it holds knows neither the two refunds of 5.5 nor `look P6 later`. Then it repeats only
this, in the same folder:

1. 0.3: `git status --short --branch`, then `git pull --ff-only` on `main`. In a second folder of 2.1 (`git worktree`): `git fetch origin`, then `git switch --detach origin/main`.
2. 0.4: `npm.cmd ci` and `uv sync --locked --group dev`. Other work may have been merged too.
3. 0.5: the tests of the tools.
4. 0.8: the rehearsal, once, about six minutes. It covers exactly the parts that changed.
5. 0.9: `check` without an address: the same six lines.

**The same five steps once more** when T-180 (`DEC-298`) is merged: it changed how ReclaimRail asks about payments. Phase 1 begins only with a `main` that holds it. If they were not repeated since T-181, one repetition covers both.

**Not again:** the account ID, `prepare` (it would refuse), the password and the empty database of 2.3. If `check` or the tools name a setting that is new, stop and tell the session.

````text
You work in the repository ReclaimRail on my Windows laptop. Task: prepare and accompany ONE Razorpay Test Mode run.
This text replaces every earlier version of it, and an earlier reading of the runbook does not count.
The runbook is docs/product/TEST-MODE-RUN.md. Read it completely, then AGENTS.md and docs/INVARIANTS.md. The runbook has the
exact commands; "R 2.3" below means section 2.3 there. Use Windows PowerShell. Expected commit: <COMMIT> or a later main.

NEVER
- Never use, accept or ask for a live key (rzp_live_). If one appears anywhere: stop and tell me, without repeating it.
- Never open, print, search, copy into chat or commit the contents of .env, .env.local, names.jsonl, the logs' IDs, or letters
  (*.eml). Never ask me to paste a key, secret, code or password. I type them myself in Notepad. You may open Notepad for me.
- Change no code, test, threshold, money rule, setting or document. Do not shorten the 24 hours. Leave AI, reminders, e-mail and SMS off.
- No push, commit, merge, pull request, reset, clean, stash, checkout of other work, or force.
- Never repeat a step with money. Never approve, pay, refund, buy or press a button in a browser in my place.
- Delete nothing outside this run. Never "docker compose down -v", never another database, volume or Redis number. End only programs
  that you started or that scripts\ReclaimRail-Local.ps1 started.
- Never call simulated evidence Test Mode evidence, and never say "shown" for something nobody saw.

IF ANYTHING IS UNEXPECTED (another text, an error, a missing step, "PROBLEM", "SIMULATED" at the door in phase 1, a file that is
already there): stop. Write down time, step and exact text without secrets. Leave everything as it is. Tell me. Do not repair by trial.

PHASE 0: PREPARE. No contact with Razorpay, no tunnel, no key. Needs no further approval. Loading packages and Docker images is allowed.
0.1 Versions: git, docker (running), node 24, uv, cloudflared (R 1). Something is missing: tell me the install command, wait.
0.2 Ports 3000, 8000, 8001, 8002, 8100, 8765, 9320 must be free:
    Get-NetTCPConnection -State Listen -LocalPort 3000,8000,8001,8002,8100,8765,9320 -ErrorAction SilentlyContinue
    One is used: name the program, end nothing, ask me.
    Ports 5432 and 6379 may be used only by the containers of "reclaimrail" (docker ps). Another program has one: stop and ask me.
0.3 "git status --short --branch" first. Then "git fetch origin".
    Clean and on main: "git pull --ff-only". Anything uncommitted, unpushed, or another branch: touch nothing there and use the second
    folder of R 2.1 (git worktree). From then on work only in that folder.
    Check: "git merge-base --is-ancestor <COMMIT> HEAD" and then "$LASTEXITCODE" must give 0, and "git status --short" nothing.
    There is no .env, but "docker volume ls --quiet --filter name=reclaimrail_postgres_data" shows a volume: stop and ask me. A new
    password would not open the old database.
0.4 Dependencies: R 2.1 (npm.cmd ci, uv sync --locked --group dev).
0.5 In apps\api: "uv run pytest -q studies/test_mode_run". Tests that need a database are skipped. None may fail.
0.6 Ask me for my account ID (acc_...; this is no secret). Then "prepare" (R 2.2). It keeps my own settings files under another name.
0.7 Databases: R 2.3. "already exists": stop and ask me.
0.8 Rehearsal: R 9. It took about six minutes on Linux, so give the command 10 minutes or more, or run it in the background and wait for its end.
    It must end with "All scenarios ended as told." This is SIMULATED. Then the ports of 0.2 must be free again.
0.9 "uv run python -m studies.test_mode_run check" without an address. Exactly the six WRONG lines of R 2.6 are right now.
    A LOOK line about the contact hours is no error outside 9:00 to 21:00 in India.
STOP 1. Report phase 0: folder, commit, versions, test and rehearsal results, the six lines, what was not as told. Then wait.

PHASE 1: TEST MODE. Begin ONLY when I have written the complete approval sentence of R 11 in this chat. "Go on" or "yes" is not enough.
Its numbers are limits. Count orders, links, refunds and payments in a table; before one more would pass a limit, stop.
1.1 STOP 2, my hand: I make the Test Mode key and type it into both files (R 2.4). Open Notepad for me and wait for "typed".
1.2 Tunnel in the background (R 2.5). Give me its address. "check --public-url <address>" must say READY. LOOK about the contact hours: tell me.
1.3 STOP 3, my hand: both webhooks (R 3). I copy the secrets from Notepad. Wait for "webhooks ready".
1.4 Start door, ReclaimRail and shop in the background, in this order (R 4.1 to 4.3). Load the shop's settings and start shop.py in ONE command, so
    that its settings stay in that process and nothing is printed. The door must say RAZORPAY TEST MODE. Read the door's output yourself.
1.5 Lead me through R 5.1, 5.2, 5.3, 5.4, then "verify", then 5.5, 5.6, 5.7, 5.8, then "verify", one step at a time. For each: tell me what to press,
    wait for my word, read the door, say what came (short names P1, O1, L1, R1 only) and whether it is "certain" or "observed". Keep the table of R 4.4.
    STOP for my hand at every purchase, payment, button in a letter, and refund. You run "reopen", "look" (before, during, after, later) and "verify".
    R 5.5: two refunds in two tabs of the Dashboard, the second within ten seconds. R 5.6: "look P6 after" at once when the door says refund.failed,
    and "look P6 later" six minutes after that line, by your own clock. Then "verify". Three refunds are planned and three are allowed: never a fourth.
    No clear failure (insufficient_funds) in 5.2: one more try with the same card at most, then the fallback of R 5.3 and R 6. Try no other cards.
1.6 After each scenario run "verify". Its number of requests begins at 0 after each start: total = the last number before each stop + the present one. More than five "too many requests": R 7.
    At 7,000 requests tell me; at 9,000 stop ReclaimRail.
1.7 Night or a break of more than one hour: "verify", then stop shop and ReclaimRail (R 8.1). Leave door, tunnel and Docker open.
1.8 Day 2 only if needed (R 6), at least 24 hours after the failure, 9:00 to 21:00 in India. STOP 4, my hand: I look at the payment in the Dashboard and
    press approve myself, one question after the other.
A real e-mail is not part of this. If I ask for one, tell me that it needs its own approval with service, sender, address and number.

END
2.1 "verify", then "answers" (R 8.2). Then stop shop, ReclaimRail, door and tunnel (R 8.1). Check with "-Action Status" that nothing of ours runs.
2.2 Run the search of R 8.2 over the evidence. It must print nothing. Otherwise hand over nothing and tell me the file name only.
2.3 Do NOT clean up. Database, files and folder stay until I write "clean up"; then R 8.3 exactly, and nothing beyond it. "restore" puts my own settings
    back. Remind me to delete both webhooks and the Test Mode key in the Dashboard.

FINAL REPORT, in this form, in simple English:
1. Commit, folder, dates and times. Kind: RAZORPAY TEST MODE (phase 1) or SIMULATED (rehearsal), never mixed.
2. Table: scenario | shown / not shown / different | what the door said | what the pages said | certain or observed.
3. T-137, T-135, T-173 and T-174: the text of "answers", unchanged. NOT SEEN stays NOT SEEN, and "cannot be said" stays "cannot be said".
4. "verify" after 5.4 and at the end: one credit for each recovery? receipt valid? does the shop hold its hash? problems, open ones.
5. "Already paid" and "stop": letters before and after, for each order.
6. Counts: orders, links, refunds, payments, requests, "too many requests", each beside its limit.
7. Everything unexpected, with time and exact text. What was not done, and why.
8. Files to hand over: .runtime\test-mode-run\evidence.jsonl and verify-*.json, redacted, with the result of the search. Nothing else.
9. What still runs, what is still stored, what only I can do.
````
