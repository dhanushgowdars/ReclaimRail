# More options for the strategist: a proposal (T-159)

1 January 2027, `main` at `7d96f44`. `AR-03`, `AR-02`, T-24; EFF-03. **A proposal. Nothing here is built or approved.** No
model was asked and no simulation was played. The code of today was read, and
[`test_strategist_readiness.py`](../../tests/test_strategist_readiness.py) holds what is said about it.

## 1. A longer list is needed, and it is not enough

The tracker names two steps: options as rules, then the table for the mode. The code shows four more blocks.
With only the two steps done, a strategist would still change nothing.

| | Block today | Shown by | What removes it |
| --- | --- | --- | --- |
| a | The list holds today's step and "no contact" | `recovery_options.py` | section 2 |
| b | **Without a statement of the customer nobody is asked.** An option needs 30 finished outcomes before it can win. No choice was ever in force, so only the fixed rule wins and no two options are "close" | `test_a_longer_list_alone_does_not_make_anybody_ask` | outcomes in force, or a question of its own for the evaluation (section 4) |
| c | **An accepted answer can only name the fixed rule.** Every other option gets `option_has_too_few_outcomes` | `test_without_outcomes_only_the_fixed_rule_can_be_accepted` | the same. At a floor of 5% about 600 contacted purchases give 30 outcomes for each option |
| d | **The packet tells a model nothing that a table does not know.** It holds the cause, the band of the amount and kinds of statements. It has no word for a method or a time that the customer named, though both are allowed as reasons | `test_a_reason_about_the_customers_words_is_not_checked_against_them` | two closed words as evidence (section 3) |
| e | The plan ignores the choice, and the database refuses `in_force` | `ck_strategy_choices_shadow` | a migration, only after EFF-03 |
| f | No table keeps the mode of the strategist | `NOT_STORED_YET` | the small migration of pull request 52 |

b and c are careful on purpose and should stay in the product. They mean that EFF-03 cannot be measured through the
adjudicator of a new shop.

In `short_list` a cause that is only **favoured** brings its hint onto the list like a proven one: it gets the word and not
how certain it is. That does no harm while no hint is allowed. It must be settled before the first one is (section 5, question 1).

## 2. The options, one at a time

Each one comes as a **fixed rule first**, off by default, and is useful without any AI. In the saved study C1 (SIMULATION,
invented worlds) a plain rule got 57% and 73% of what the best possible choice gains in the large shop.

| Step | Option | May be on the list when | Who carries it out | Migration |
| --- | --- | --- | --- | --- |
| **O1** | `original_order/other_method` | the cause is fresh and known, the rule table names this hint, the original order is today's step, the switch is on | our own pay page shows one fixed sentence: "You can also pay in another way." Later the letter of the shop | the hint stored with the address |
| **O2** | `original_order/correct_details` | the same, cause `wrong_details` | the same page, another fixed sentence | none beside O1 |
| **O3** | `.../next_window` | it is open now, and the next opening still leaves the customer enough time on the address or link | the action that exists, with `execute_after`; everything is checked again then | none seen; confirm at the start |
| **O4** | `.../after_event` | a confirmed outage of the same method is open | the new look after an outage, which exists | none seen; confirm at the start |
| **O5** | the other route | never at the same time as the first one; the first one is withdrawn and that is confirmed | address and link, which exist | to be designed |

**Start with O1 and O2.** They add no message, no wait, no route and no amount. O3 costs customers who leave before the
opening. O4 happens partly today, because an outage already makes a plan wait. O5 touches the rule "one way to pay", so it
comes last and needs Razorpay's behaviour first.

Do not use the action `offer_alternate_method` for O1. It is planned beside a link, nothing carries it out (T-24), and as an
action of its own it would be another message.

The list has four places. With a hint and O3 they are full, so O4 and O5 appear only where there is no hint
(`test_four_places_are_full_before_the_other_way_comes`). That is acceptable for now.

**What stays as it is:** the policy is asked first and again after the choice; waits, hours, permission, the limit of two
messages, amount, approval and truth. A hint says nothing about the bank's reason or about money that moved.

## 3. What the packet needs, so that a model can know more than the table

Two kinds of evidence, found by our own code and never as free text: `named_method` (`upi`, `card`, `netbanking`, `wallet`)
and `named_time` (`today`, `evening`, `later_day`). `adjudicate` then accepts `customer_named_method` or
`customer_named_time` only if evidence of that kind was cited. A named day stays a promise and holds contact (AR-14).

A rule can use `named_method` too. So the model is always compared **with that rule** and not only with today's product.
Otherwise it gets the credit for the rule.

## 4. EFF-03: how it could be measured

The gate stays word for word. The declaration would add:

- **Arms on the same purchases:** today's product; options by rule (O1, O2, then O3); the same list with the strategist.
- **The strategist's arm carries out the named option if the policy allows it, else the fixed rule.** It does not go through
  blocks b and c, because those ask for outcomes of a real shop. This must be said in the declaration and approved.
- **Customers who write.** No customer in the commercial simulation says anything today, so the strategist would be asked
  about nobody (session C).
- At least 10 new sets, the prices of the model inside the result, and the assumed effect of a hint halved and doubled. That
  effect is invented (35% change the method by themselves, 65% when advised).
- **Stop early, without a model:** if the best possible choice on the same list does not beat the arm "by rule" by the money
  rule, no model is asked and the rule stays.

At most, for 10 sets of 120 and one question for every purchase: 1,200 requests and about 3.4 million tokens. That is about
$2.10 with Groq and $20.20 with Gemini 3.6 Flash, at the unconfirmed prices of `draft-2.json`. Groq's free plan (100 requests a
day in our runs) would need 12 days or more. The real number is lower, because only eligible purchases are asked about.

## 5. Questions for the owner

1. **May a cause that is only favoured bring a hint?** `DEC-204` lets a hypothesis change a hint; the roadmap asks for a cause
   that evidence proves. Recommended: **no** for O1 and O2 as fixed rules. Later perhaps yes for the neutral sentence of O1 only.
2. **Where does the sentence stand first?** Recommended: on our pay page, because no contract with a shop changes. Only
   customers who open the address see it, so its effect is smaller than that of a letter.
3. **May O1 and O2 be built now, off by default?** Recommended: yes, as one batch of session A. T-184, which had to come first, is merged.

## 6. Tests that each step needs

They do not exist yet. Names are proposals; the files belong to session A unless marked.

| Step | Test | Must show |
| --- | --- | --- |
| O1, O2 | `test_a_hint_is_offered_only_for_a_known_cause` | each known cause gets the hint of the table; favoured, unclear, old and missing diagnoses get none |
| | `test_a_hint_needs_its_switch_and_the_original_order` | off, or with a link: exactly the two options of today |
| | `test_a_hint_changes_only_the_sentence` | same order, amount, end, permission, approval, number of messages and receipt, apart from the stored hint |
| | `test_a_hint_follows_new_facts` | a payment, stop, dispute or new diagnosis between plan and page: closed, or no sentence |
| | `test_the_page_never_names_the_reason` | fixed sentences only, no bank reason, no ID |
| | `test_a_refused_step_has_no_hint_either` | the policy refuses the fixed step: the list is empty |
| | migration up, down, up with data; `alembic check` | old addresses stay without a hint |
| O3 | `test_the_next_window_is_offered_only_while_it_helps` | not when the address or link would end first, or the customer named a day |
| | `test_a_later_step_is_judged_again_from_the_beginning` | payment, stop, amount, approval and hours at the later time |
| | `test_a_later_step_happens_once` | repeats, two workers and a restart: one action |
| O4 | `test_after_an_outage_needs_a_confirmed_one_of_the_same_method` | another method or a guess: not on the list |
| | `test_an_outage_that_never_ends_has_an_end_here` | a limit, then a person or today's step |
| O5 | `test_two_ways_to_pay_are_never_open_together` | also when the withdrawal is unclear: no second way |
| Packet | `test_a_named_method_is_a_closed_word` (B) | no free text, number or name can become evidence |
| | `test_a_reason_about_words_needs_that_evidence` (B) | replaces the test of block d |
| Mode | `test_the_strategist_can_be_switched_on_and_off_for_a_shop` | off is the start, every gate still holds, answers are noted |
| All | the whole way with a simulated Razorpay, hint on | one credit, one receipt, one delivery |
