# Sample shop

A small shop that uses ReclaimRail as any other shop would. One file, `shop.py`, and nothing beside Python 3.11 or
newer. It shares no code and no database with ReclaimRail. **Razorpay Test Mode only:** it refuses to start with a live key.

## Before you start

- Python 3.11 or newer, or Docker. Nothing else is installed.
- A Razorpay account in **Test Mode**: its account ID (`acc_...`) and a Test Mode key ID with its secret (`rzp_test_...`).
- ReclaimRail on this computer (see the README at the top of the repository). The shop also starts and sells without it.
- A secret that only the shop and ReclaimRail know, and a password for the page of the staff. This makes one; run it twice:

```powershell
python -c "import secrets; print(secrets.token_hex(24))"
```

Without Python, any other random text of at least 32 characters will do.

## Start it

Copy the example and fill in the values. Git ignores the copy. In Windows PowerShell:

```powershell
cd apps\sample-shop
Copy-Item .env.example .env
notepad .env
```

On macOS or Linux: `cd apps/sample-shop`, then `cp .env.example .env`, and open `.env` in an editor.

**With Python**, in Windows PowerShell:

```powershell
Get-Content .env | Where-Object { $_ -match '^\w+=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2; Set-Item "Env:$name" $value
}
python shop.py
```

or on macOS or Linux:

```bash
set -a; . ./.env; set +a
python3 shop.py
```

**With Docker**, on every system. The orders stay in the volume `sample-shop-data`:

```powershell
docker build -t reclaimrail-sample-shop .
docker run --rm --name sample-shop --env-file .env -e SAMPLE_SHOP_HOST=0.0.0.0 -e SAMPLE_SHOP_DATABASE=data/shop.sqlite3 -v sample-shop-data:/srv/sample-shop/data -p 127.0.0.1:8100:8100 reclaimrail-sample-shop
```

In a container `127.0.0.1` is the container itself. With Docker Desktop, a ReclaimRail outside of it is reached with
`SAMPLE_SHOP_RECLAIMRAIL_URL=http://host.docker.internal:8001`. On Linux start the shop with Python instead. If ReclaimRail
runs in containers too, start the shop together with it: `docs/operations/local-control-plane.md`, "Containers, on Linux, macOS or Windows".

The shop says `Sample Shop on http://...` when it runs. If a value is missing or unusable it stops and names it. `Ctrl+C` ends it.

Open <http://127.0.0.1:8100>. The comments in `.env.example` explain each value. Two of them must match ReclaimRail:

| Here | In `apps/api/.env` |
| --- | --- |
| `SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID` | `RECLAIMRAIL_RAZORPAY_ACCOUNT_ID` |
| `SAMPLE_SHOP_SHARED_SECRET` | the secret of this account: `RECLAIMRAIL_MERCHANT_MESSAGE_KEYS={"acc_...":"the secret"}` |

To hear results, ReclaimRail also needs to know the shop:
`RECLAIMRAIL_ORIGINAL_ORDER_SHOP_URL=http://127.0.0.1:8100/reclaimrail/messages`. The switch for it and the other values are in
`docs/operations/local-control-plane.md`.

**See that it works:** buy a shirt. The page then shows the order with a button to pay. Pay with a Test Mode method of Razorpay.
"Thank you, your order is paid" means that the shop asked Razorpay and got its yes.

Selling works also while ReclaimRail is down. What it has to hear waits here and is sent again.

## What the shop tells ReclaimRail

Every request is signed as in `docs/contracts.md`, section 28.

| When | Address | Repeated until |
| --- | --- | --- |
| an order was made at Razorpay, before anybody can pay it | `POST /merchant/orders` | 200, 202 or 409 |
| the customer wrote something about the order | `POST /merchant/customer-messages` | 200, 202 or 409 |
| an order was cancelled, expired, or costs something else now | `POST /merchant/purchase-status` | 200, 202 or 409 |

A report is kept before it is sent. It is repeated with exactly the same bytes until ReclaimRail confirms it, after 15
seconds at first and at most once an hour later. Only the time and its signature are new. If the answer was lost,
ReclaimRail says 200 the second time and counts the report once.

After 409 the report is not repeated: ReclaimRail kept it, but it contradicts something it knew. A person looks at it there.

## What the shop does with an order

- It delivers once, and only when Razorpay or ReclaimRail confirms the payment. The word of a browser is not enough.
- A cancelled or expired order is never delivered. If a payment for it arrives all the same, a person looks at it.
- What only a person can settle is shown on the page of the staff, for example two payments for one order.
- ReclaimRail numbers its messages. A newer one counts, a late older one does not. So a warning can go away, and come back
  when a refund fails afterwards. It never delivers twice.
- An order expires only after Razorpay answered that nobody paid. A customer can cancel also while Razorpay is silent;
  then it is asked afterwards.
- "Start a new payment" makes a second Razorpay order for the same purchase. "Add a gift wrap" does the same with a
  new amount. The old Razorpay order cannot be closed, so a payment on it is still noticed.
- The silk saree costs enough that ReclaimRail asks a person before it asks the customer for the money again.

## Writing to the customer: the test inbox

Off by default. ReclaimRail tells the shop that a customer may finish an order; writing to the customer is the shop's part. Here the
letters go into **a folder on this computer and nowhere else**: the shop has no code that sends an e-mail, and it asks for no address.

```
SAMPLE_SHOP_TEST_INBOX=inbox
SAMPLE_SHOP_PAY_PAGE_URL=http://127.0.0.1:3000
```

The second value is that of `RECLAIMRAIL_ORIGINAL_ORDER_PAGE_URL`. In a container use `data/inbox`, so that the letters stay in the volume. Then the
checkbox asks for permission to send **an e-mail**, and the order says `recovery_contact: email`. Orders from before did not agree to that and get no letter.

**Look at it:** <http://127.0.0.1:8100/staff/inbox> shows each letter as the customer would see it, or says why there is none. It needs
`SAMPLE_SHOP_STAFF_PASSWORD`. Each letter is also one `.eml` file in the folder, which every mail program and every editor opens. Anybody
who can read the folder can open the addresses in it.

**A permission first.** As the last step before a letter the shop asks ReclaimRail whether it may write now. Only a signed
"write" counts, for this one letter and at most 60 seconds, and the shop looks at that end again directly before the letter
leaves. Without an answer it asks again within the five minutes, and then writes nothing. A stop that reaches ReclaimRail
within those 60 seconds can come too late. Afterwards the shop reports, signed and until it is confirmed: `written`,
`not_written` with the reason, or `unclear`. "Written" means that the letter lies in the folder, not that somebody read it.

**One letter for each message of ReclaimRail,** also after repeats, a restart, or two tries at once. Just before it leaves, the shop asks Razorpay
and looks at everything it knows. There is no letter if the order is paid, over, replaced or unclear; if the customer tried again, wrote,
pressed "stop" or never agreed to an e-mail; after the end of the address; if the address is not on the page above; or if ReclaimRail's
check is older than the five minutes for which its signature counts. If Razorpay does not answer, the letter waits, but not longer than that.

If the shop stops while a letter leaves, nobody knows whether it arrived. It then stands on the page of the staff and is **not sent again**.

**What the customer can do from the letter:** pay at the one address, say "already paid", or stop these messages. The last two open a page with
one button, and only the button does something: a program that checks the links of a letter changes nothing. Both go to ReclaimRail as
words of the customer. "Already paid" is checked at Razorpay until it answers, and never counts as a payment. After "stop" the shop writes no more about this order at once.

The two pages stay when the inbox is switched off, so that the links of old letters go on working.

All words of the letter stand in `letter_to_customer`. When a letter may leave is decided elsewhere, so another language can be added there.

## The page of the staff

<http://127.0.0.1:8100/staff>. It exists only with `SAMPLE_SHOP_STAFF_PASSWORD`. Sign in with your own name and this password.
The name stands beside each decision. **One password is shared by all, so the name is what the person typed and no proof.**
Outside this computer, use the page only over HTTPS.

It shows

- every order that needs a person, why, and what can be done;
- payments that Razorpay has not answered about yet. The shop asks again by itself, after 15 seconds at first and at most once an hour;
- every report and order that ReclaimRail did not confirm, how often it was sent, the last answer, and a button to send it now;
- what was decided before.

An order's page asks Razorpay for its payments and refunds at that moment. **Nothing on it delivers, gives money back,
charges or writes to a customer.** That happens at Razorpay or by hand. Afterwards a person notes one of three things:

| Choice | Possible when | After that |
| --- | --- | --- |
| The money went back | Razorpay shows the refund as **processed**, and nothing more than the delivered payment is still with the shop | an order without a delivery is over, and ReclaimRail is told |
| Nobody paid | Razorpay shows no payment, and nothing was delivered | the order is over, and ReclaimRail is told; the customer can start a new one |
| Settled in another way | no payment is on its way | the shop never delivers this order by itself |

No choice opens an order for payment again: ReclaimRail may know of a payment that the shop cannot see. If several things are wrong
with an order, all of them are shown, and none hides another.

A refund that only started or that failed does not count as given back. A decision counts for exactly what the person saw: if a
payment, a refund or a message came in between, the page asks to look again. A payment or a failed refund that the shop
hears of later brings the order back to the list. It hears of them from its own webhook, from the browser or from ReclaimRail.

To hear about a failed refund from Razorpay itself, also choose the event `refund.failed` in the shop's own webhook.
