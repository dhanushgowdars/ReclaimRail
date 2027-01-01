# "Money was debited", and it was sent back (T-190)

1 January 2027, `main` at `245dcad`. TEST. Nothing was corrected here: the frozen label and the results of pilot 2 stay as
they are, and the product code belongs to session A.

**Since then, the same day:** session A corrected the check of customer messages (`DEC-305`). Such a message now goes to a person, and the claim says that the money
was returned, or that a refund is not clear. `PurchaseFacts.supports` and the frozen label are unchanged. What follows is the state before.

## 1. What is wrong

A customer paid, the shop sent everything back, and the customer writes "Money was debited from my account". The customer
is right, the money is no longer with the shop, and somebody should say when it was returned. The repository gives three
answers:

| Where | Answer | Why |
| --- | --- | --- |
| frozen pilot case `debited_and_given_back`, and `PurchaseFacts.supports` | **not backed** | it asks only whether money was **kept** |
| check of customer messages, `check_claim` | **confirmed**, and **nobody is asked to look** | the payment truth counts a refunded payment as confirmed |
| what is true | **debited, then returned in full** | neither of them has a word for it |

So the label of the case is wrong, and it repeats a mistake in the code from which it was made. The second row is the one
that matters for customers: no pause, no person, no answer. [`test_claim_links.py`](../../tests/test_claim_links.py) shows
both answers for the same payment, and fails when one of them changes.

## 2. What it did to the pilot

Nothing that helps the model. The pilot stays **not passed**: the label was the same for the rules and for the model, and no
answer would have passed with another label (`PILOT-2-DIAGNOSIS.md`, pull request 74). The case stays frozen with its
mistake, and this page stands beside it.

## 3. What was done and what is proposed

- The new links say `returned` or `partly_returned` instead of yes or no. They are used by nothing yet.
- In the new experiment the arms with links send such a message to a person. That step only adds care.
- **For session A, after the owner agrees:** `PaymentFact` gets the amount that was sent back; `check_claim` keeps
  "supported" and adds a reason for a person, "the money was returned". A claim is checked, so this changes no payment
  truth, no amount and no approval. It can only add a pause. Old stored answers stay as they are.
- `PurchaseFacts.supports` should change only together with a new version of the investigator. The frozen pilot rests on it.

Not known: how often this happens at a shop.
