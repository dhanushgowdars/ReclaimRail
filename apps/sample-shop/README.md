# Sample shop

A small shop that uses ReclaimRail as any other shop would. One file, `shop.py`, and nothing beside Python 3.11 or
newer. It shares no code and no database with ReclaimRail. **Razorpay Test Mode only:** it refuses to start with a live key.

## Start it

ReclaimRail must run first (see the README at the top of the repository). Then, in Windows PowerShell:

```powershell
cd apps\sample-shop
Copy-Item .env.example .env   # fill in the values; Git ignores the copy
Get-Content .env | Where-Object { $_ -match '^\w+=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2; Set-Item "Env:$name" $value
}
python shop.py
```

Open <http://127.0.0.1:8100>. The comments in `.env.example` explain each value. Two of them must match ReclaimRail:

| Here | In `apps/api/.env` |
| --- | --- |
| `SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID` | `RECLAIMRAIL_RAZORPAY_ACCOUNT_ID` |
| `SAMPLE_SHOP_SHARED_SECRET` | the secret of this account in `RECLAIMRAIL_MERCHANT_MESSAGE_KEYS` |

Selling works also while ReclaimRail is down. What it has to hear waits here and is sent again.

## What the shop tells ReclaimRail

Every request is signed as in `docs/contracts.md`, section 28.

| When | Address | Repeated until |
| --- | --- | --- |
| an order was made at Razorpay, before anybody can pay it | `POST /merchant/orders` | 200, 202 or 409 |
| the customer wrote something about the order | `POST /merchant/customer-messages` | 200, 202 or 409 |
| an order was cancelled, expired, or costs something else now | `POST /merchant/purchase-status` | 200, 202 or 409 |

**The last address does not exist in ReclaimRail yet** (it comes with batch A4). Until then these reports stay in the
table `reports` and are repeated, at most once an hour. A cancelled order stops the shop itself, but not ReclaimRail.

## What the shop does with an order

- It delivers once, and only when Razorpay or ReclaimRail confirms the payment. The word of a browser is not enough.
- A cancelled or expired order is never delivered. If a payment for it arrives all the same, a person looks at it.
- What only a person can settle stands in the column `needs_person` of the table `orders`, for example `paid_twice`.
  The shop has no page for its staff.
- An order expires only after Razorpay answered that nobody paid. A customer can cancel also while Razorpay is silent;
  then it is asked afterwards.
- "Start a new payment" makes a second Razorpay order for the same purchase. "Add a gift wrap" does the same with a
  new amount. The old Razorpay order cannot be closed, so a payment on it is still noticed.
- The silk saree costs enough that ReclaimRail asks a person before it asks the customer for the money again.
