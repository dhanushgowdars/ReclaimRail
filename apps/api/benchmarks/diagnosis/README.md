# Frozen sets for the diagnosis of failed payments

Both sets were committed before anything was scored on them. The `.sha256` files hold their digests. A changed set
gets a new version; these files are never edited.

| File | What it is |
| --- | --- |
| `eff-01-v1.json` | 24 invented purchases with the expected answer, the rules of labelling and the gates of EFF-01 |
| `documented-reasons-v1.json` | the 110 published reasons with the causes that their text leaves open |

**How the expected answers were checked.** A second reader, an AI helper without access to the answers or to our
code, labelled all 24 cases from the published pages and the rules. In the first pass 22 of 24 were the same. The two
others (`vague-2`, `vague-3`), and `late-3`, where the reader had doubts, were unclear cases: a field in the input
allowed two readings. We changed the input of these three and completed rule 3 with the case that no try is known. The
reader then answered them, and `missing-order-1`, again. Now 24 of 24 are the same. No scoring code existed at that time.

**What this cannot show.** Cases, rules and product have the same author. A good result means that the product does
what the rules say. It says nothing about real purchases, and nothing about a model: that is scored apart.

## `stand-in-answers.jsonl`

One answer that we wrote by hand for one invented purchase, so that the path with
`RECLAIMRAIL_SHADOW_DIAGNOSIS_ENABLED=true` and `RECLAIMRAIL_PAYMENT_DIAGNOSIS_MODEL=recorded` can be tried. **No model wrote it, and it measures none.** It belongs to
no case of EFF-01. For every other purchase there is no answer, and the rules alone speak. Added on 27 December 2026.
