# Demo video trace — NB-24224 dispute

This is one live run on the synthetic Northbound ledger on **30 November 2026**. The
unattended portion ended with four payment reminders in local Mailpit, **2 minutes
23 seconds** after the dispute arrived. Owner approval for the overdraft came later.
The [structured trace](demo-video-trace.json) contains all 17 tool calls, their
arguments, returned results and timestamps. Contact addresses and internal
message, case and provider call identifiers are redacted.

## Unattended run

| Time (UTC) | What happened |
| --- | --- |
| 15:52:26 | Mailpit received a message disputing **NB-24224** over damaged cartons. |
| 15:52:28 | The deterministic classifier for this exact demo template matched the invoice and verified the sender against the ledger. The dispute was stored as validated evidence and queued a forecast. |
| 15:52:30 | The Monte Carlo engine ran **5,000 paths over 91 days**. Baseline shortfall risk was **11.36%**, above the **10%** limit. The highest-risk day was **15 January 2027**, with **6.26%** risk on that day. |
| 15:52:30–15:54:46 | Python screened an early reminder bundle. DeepSeek then inspected cash drivers, receivables, bills, funding terms and payment history. It compared free actions, supplier alternatives and borrowing. The trace includes rejected options and an invalid gap lookup. |
| 15:54:47 | The analyst saved test **14**, a **CAD 2,273.18** overdraft pending owner approval. Its simulated risk was **10.00%**, with **CAD 0.49** in modeled draw interest. Facility fees still require lender confirmation for a real facility. |
| 15:54:48–15:54:49 | The worker sent four eligible, zero-cost reminders to Mailpit automatically. Each receipt below matched exactly one message in the local mailbox. |

| Action ID | Mailpit subject | Requested payment date |
| --- | --- | --- |
| 53 | Payment for invoice NB-24213 | 10 December 2026 |
| 54 | Payment for invoice NB-24214 | 10 December 2026 |
| 55 | Payment for invoice NB-24220 | 10 December 2026 |
| 56 | Payment for invoice NB-24221 | 10 December 2026 |

The reminder comparison kept risk at **11.36%** on the existing payment forecast.
If all four customers paid by the requested date, simulated risk was **8.52%**.
If all four stayed unpaid for the full 91 days, simulated risk was **99.62%**.
The last two numbers are stress scenarios. Mailpit received the reminders and
the forecast continued with the existing payment assumptions.

## Owner follow-up

At **15:56:20 UTC**, the owner approved the exact overdraft terms. The demo ledger
recorded **CAD 2,273.18** of simulated credit availability. At **15:56:27 UTC**, the
next forecast saved **10.00%** risk and returned to monitoring. That reforecast
used zero model tokens.

## Model usage

Adaption ran `deepseek-v4-flash` for **9 model turns**, with **113,968 input tokens**
and **18,646 output tokens**. At the rate recorded in the repo, that is about
**0.0077 Adaption credits** assuming uncached input. The provider's actual billed
amount was unavailable. The local full-dispute template used code-based
verification. Other supported email templates exercise model-based extraction.
