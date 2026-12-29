# One run in Razorpay Test Mode

A runbook for one person at a Windows PC. It covers priority "a current Test Mode proof" of `EFF-09` (T-17) and collects
what T-135 and T-137 need. **Nobody has played this run with Razorpay yet.** Only a rehearsal with a simulated Razorpay
exists (section 9), and that is no Test Mode evidence.

**Before you begin:** the owner must have approved the run. You need about three hours on day 1, and perhaps one hour on
day 2, at least 24 hours later. No real money moves. Never type a live key anywhere here.

| Word | Meaning |
| --- | --- |
| **Certain** | our own code does this. It was tested, most of it with a simulated Razorpay |
| **Observe** | Razorpay decides this. Write down what you see, also when it is something else |
| the door | a small program of ours. All events of Razorpay come in through it. It checks the signature over the exact bytes, passes the same bytes on, and keeps a **redacted copy**. The copy is no signed original |
| P1, O1, L1, R1 | short names that the door gives to payments, orders, links and refunds |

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
git switch main
```

```powershell
git pull
```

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

**2.3** Start the databases, and make an empty one for this run. If your `.env` in the main folder names another `POSTGRES_USER`
than `reclaimrail`, write that name after `-U`.

```powershell
docker compose up -d --wait postgres redis
```

```powershell
docker compose exec postgres createdb -U reclaimrail reclaimrail_test_mode_run
```

The second command says nothing when it worked.

**2.4** Type in the key and its secret, in **both** files. In each, find the two lines that end with `RAZORPAY_KEY_ID=` and
`RAZORPAY_KEY_SECRET=`, and write directly behind the `=`, without spaces or quotation marks. Save and close.

```powershell
notepad .env
```

```powershell
notepad ..\sample-shop\.env
```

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

## 3. Two webhooks at Razorpay

Dashboard in **Test Mode**, "Account & Settings", "Webhooks", "Add New Webhook". Make two. The secrets are in your files; copy only
what stands behind the `=`.

| | Webhook 1: ReclaimRail | Webhook 2: sample shop |
| --- | --- | --- |
| URL | your tunnel's address and then `/webhooks/razorpay` | your tunnel's address and then `/razorpay/events` |
| Secret | `RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET` in `apps\api\.env` | `SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET` in `apps\sample-shop\.env` |
| Alert e-mail | your own | your own |
| Events | `payment.authorized` `payment.captured` `payment.failed` `payment_link.paid` `payment_link.partially_paid` `payment_link.expired` `payment_link.cancelled` `refund.created` `refund.processed` `refund.failed` | `payment.captured` `order.paid` `refund.failed` |

If Razorpay asks for a one-time password, *observe* that and type what it says there. If you have another active webhook in Test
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

**4.4** In the browser open three tabs. For ReclaimRail sign in at <http://127.0.0.1:3000/access> with
`RECLAIMRAIL_REVIEWER_ACCESS_CODE` from `apps\web\.env.local`.

The sign-in lasts four hours. If a page suddenly asks for the code again or says "access denied", sign in again and reload.

- the shop: <http://127.0.0.1:8100>
- the payment lab: <http://127.0.0.1:3000/payment-lab>
- the cases: <http://127.0.0.1:3000/cases>

**Switch off the sleep mode of the PC** for the run. Keep a table on paper, one row per purchase. You need it on day 2:

| Scenario | Time of the failure | Order at the door (O...) | Case (`CASE-...`) | Address of the shop's order page or of the case page |
| --- | --- | --- | --- | --- |

A case page is found under "cases"; on the page of the payment lab the link **Case evidence** at the bottom opens it. It shows the number
of the purchase or the ID of the order. **Copy the addresses:** neither the shop nor the payment lab shows an earlier purchase again.

Rules for everything below:

- Use only Razorpay's test methods. As phone number and e-mail type invented ones, for example `9999999999` and `test@example.com`.
- **Do not use UPI for a failure.** In Test Mode a cancelled UPI payment counts as paid.
- Wait two minutes between two failures. Many failures at once look like an outage, and then recovery stops for everybody.
- Never pay an order again that is already paid.
- In the shop never press "Start a new payment", "Add a gift wrap" or "Cancel this order". They end what you are testing.
- In the payment lab never press "Open verified replay", and leave the box about a test e-mail empty.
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
4. Wait two to four minutes and reload the order in the shop until **Complete payment** appears. It stays usable for 60 minutes.
5. Press it, then **Continue**, then the button **Pay ₹499.00**. If it says "Check again", press that first. Choose **Netbanking** and press **Success**.
6. Reload the shop. Write down the short name of this payment from the door, for example P3. You need it in 5.5.

| | |
| --- | --- |
| Should appear | the shop: "Thank you, your order is paid". <http://127.0.0.1:3000/outcomes>: Rs 499.00 recovered, once. The door: `payment.failed` and `payment.captured` with the **same** order, for example O2 |
| Certain | after a clear failure the first order is opened again and no link is made. It counts as recovered once |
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
3. The door shows `payment.captured`, and `payment_link.paid` with a payment, an order and a link, for example P6, O5 and L2.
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
| Observe | everything about how the payment names its link. That is the question |
| Fallback | as in 5.3. Without a paid link T-137 stays open |

### 5.5 A full refund

Take the payment of 5.2 (or of section 6). Write its short name in place of P3.

1. Window E, **before** you do anything:

   ```powershell
   uv run python -m studies.test_mode_run look P3 before
   ```

2. Dashboard in Test Mode, "Transactions", "Payments". Open the payment of Rs 499 and choose "Issue Refund": **full**, normal speed.
3. At once:

   ```powershell
   uv run python -m studies.test_mode_run look P3 during
   ```

4. When the door shows `refund.processed`:

   ```powershell
   uv run python -m studies.test_mode_run look P3 after
   ```

| | |
| --- | --- |
| Should appear | the door: `refund.created`, `refund.processed`. "Outcomes" no longer counts these Rs 499. The page of the shop's staff, <http://127.0.0.1:8100/staff>, shows the order under "Needs a person". Sign in there with any name and `SAMPLE_SHOP_STAFF_PASSWORD` from `apps\sample-shop\.env`. **The customer's page still says "paid"; that is no error** |
| Certain | once Razorpay reports the money as returned, it is no longer counted as recovered |
| Observe | when the returned total changes: at `created` or at `processed` |
| Fallback | no `refund.processed` after 30 minutes: run `look P3 after` all the same. The Dashboard refuses the refund: the test balance may be too low. Then pay one more order in the shop, and try once more |

### 5.6 A refund that is meant to fail

Take the payment of the link from 5.4: it is large enough for a part of Rs 24.68. Write its short name in place of P6.

1. ```powershell
   uv run python -m studies.test_mode_run look P6 before
   ```

2. Dashboard, the payment of Rs 3,499, "Issue Refund": **partial**, `24.68`, normal speed. **NOT VERIFIED:** Razorpay documents that
   this amount fails; nobody has seen it with our payments.
3. At once `look P6 during`, in the same way. When the door shows `refund.failed`, or after 30 minutes, `look P6 after`.

| | |
| --- | --- |
| Should appear | the door: `refund.created`, `refund.failed`. "Outcomes" counts Rs 3,499.00 again, in full |
| Certain | our side takes `refund.failed` in, and a failed refund does not count as returned when Razorpay's total says the same |
| Observe | whether it fails at all, and **whether the returned total goes back**. That is the question of T-135 |
| Fallback | the refund is processed: that is a result, write it down. The part of T-135 about failed refunds then stays **NOT SEEN**. Try no other amounts. Ask Razorpay's support how to make a refund fail |

## 6. Day 2: the way without a clear failure

Only for what did not work in 5.2 to 5.4. ReclaimRail then waits the full 24 hours and asks a person. Nothing shortens this wait.

1. Keep the PC awake with Docker and all windows running, or stop (section 8.1) and start again: 2.3 (only its first command), 2.5, then 4.1
   to 4.3. **After a new start of the tunnel, change its address in both webhooks.** Sign in again at <http://127.0.0.1:3000/access>. Do not run `check` again: the database is no longer empty, and that is right.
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
| a page shows nothing new | Wait two minutes, reload. Then `powershell -ExecutionPolicy Bypass -File ..\..\scripts\ReclaimRail-Local.ps1 -Action Status` in window A |
| anything else | Take no second try with money. Write down the time and stop. The logs are in `.runtime\logs` |

`uv run python -m studies.test_mode_run list` shows again which event named which P, O, L and R.

## 8. Stop, and clean up

**8.1 Stop.** `Ctrl+C` in window D (shop). In window A:

```powershell
powershell -ExecutionPolicy Bypass -File ..\..\scripts\ReclaimRail-Local.ps1 -Action Stop
```

Then `Ctrl+C` in window C (door) and in window B (tunnel).

**8.2 Read the answers.** Window A:

```powershell
uv run python -m studies.test_mode_run answers
```

`NOT SEEN` means nobody saw it. It never means "no". Save the text together with your notes: date, what you did, what was different.
**Hand over only** `.runtime\test-mode-run\evidence.jsonl`. Read it before; it must hold no phone number, e-mail or name. The file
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
Remove-Item ..\sample-shop\test-mode-run.sqlite3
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
`look`, `answers`, product and sample shop. It needs no key and contacts nobody. Not played: the tunnel, the Dashboard, Razorpay's
window, the pages of ReclaimRail in a browser, and `reopen`. It takes about four minutes and needs ports 8000 to 8002 and 8100 free.
It makes a database of its own and empties it afterwards. In `apps\api`, with the user and password of your `.env` in the main folder:

```powershell
uv run python -m studies.test_mode_run.rehearsal --database-url "postgresql+asyncpg://USER:PASSWORD@127.0.0.1:5432/postgres" --redis-url "redis://127.0.0.1:6379/14"
```

Every line begins with SIMULATED. **What the stand-in answers about links and refunds is made up,** so its answers to T-135 and T-137 say
nothing about Razorpay.

## 10. What this run can prove

- With 5.1, 5.2 and 5.3 all seen: one recovery, one blocked case and one withdrawn link in Test Mode. That is what `EFF-09` still asks
  for in Test Mode; whether the row changes is decided afterwards from the evidence. The set-up by a stranger is a separate condition.
- With 5.4: which field connects a payment with its link (T-137).
- With 5.5 and 5.6: how the returned total moves (T-135). Whether the rule changes is the owner's decision.
- It never proves an effect on sales, real banks or real customers.
