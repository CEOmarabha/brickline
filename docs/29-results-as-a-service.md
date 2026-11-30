# 29 — Results as a Service (RaaS)

*v1, 2026-11-29 (founder prompt: "results as a service"); v1.1, 2026-11-29: Omar's event-brokerage pricing (10% + 10%, §3, §5, §9). Builds on D-021 (fee per won job as a pricing option), D-022 (brokered referrals with disclosed fees), D-031 (brokerage first) and `docs/26`–`28`. Labels: [M] measured, [S] from repo sources, [V] read from a public source on 2026-11-29 (links below), [H] hypothesis to test, [E] arithmetic on labeled inputs.*

## 1. The idea

Brickline sells **verified results**, not software seats or raw leads. The engine finds the opportunity, the founder makes the human contact and the introduction, and the payer is billed only when a result written into the agreement happens and is checked: a booked event, a won job, a new customer. RaaS is the commercial form of the brokerage-first plan; the SaaS product comes later, once results prove which lists and routes are worth selling.

## 2. Evidence

**Outcome pricing exists at scale [V].** Intercom's Fin AI agent is priced at $0.99 per *outcome* (a resolution, or a configured handoff), charged at most once per conversation, and a resolution is deducted if the customer comes back for more help; a qualified sales prospect is $9.99. Intercom moved its billing metric from resolutions to outcomes on 2026-03-12. The lesson for Brickline: a narrow, written definition of the billable result, one charge per unit, and an automatic credit when the result reverses.

**What vendors pay today without any result [V, third-party trackers, ranges].** Google Local Services Ads averaged $53 per lead across 888 contractors in February 2026; 43.9% of those leads booked, and spend divided by paying customers came to about $233 per customer. Angi leads are reported at $15–$85 and are often sent to 3–8 contractors; Thumbtack pros report $10 to over $100 per lead. A per-result offer removes the payer's risk on shared, unconverted leads; it has to beat these numbers on cost per *won* customer.

**Brickline can verify many results from public records [M].** The classic RaaS failure is leakage: the vendor wins the job and does not report it. For permitted work, Chicago building permits name the contractor. Of permits issued since 2024, the share naming a contractor other than the owner (`research/probes/raas_verification_probe.py`, `research/findings/raas-verification-2026-11-29.json`):

| Trade | Permits | Name any contractor | Name the trade's own role |
| --- | --- | --- | --- |
| Porch | 8,365 | 97.2% | 92.3% (general contractor) |
| Masonry | 10,846 | 99.4% | 69.7% |
| Roofing | 13,855 | 99.0% | 96.2% (general contractor) |
| Electrical | 19,423 | 99.9% | 93.7% |
| Plumbing | 9,492 | 99.7% | 93.2% |
| HVAC | 3,647 | 99.2% | 40.2% |
| Signs | 6,822 | 99.2% | 6.5% |
| Elevator | 3,733 | 100% | 87.1% |
| Fire alarm | 4,319 | 99.8% | 17.8% (general contractor) |
| Solar | 5,907 | 99.8% | 99.1% (general contractor) |

So verification should match the client's normalized name against **every** party on permits at the introduced address after the introduction date, not one role. It covers permitted work only: windows, HVAC swaps and small repairs often go unpermitted (HANDOFF "data facts"), so permits catch unreported wins, they do not prove the absence of one.

**The pieces already exist [S].** Deals with `fee_usd`, `fee_model` (planning / referral), `fee_collected` and a status ladder to `completed`; lead statuses with won job values; prospects with fee model "per won job"; a reference code on every letter and email draft; owner-scoped Postgres.

## 3. What is sold, to whom

| Payer | Billable result | Proof, strongest first | Price basis to test [H] | Attribution window [H] | Status |
| --- | --- | --- | --- | --- | --- |
| Event vendor (DJ, rentals, tents, catering, photo) | a booking from a Brickline introduction, counted when the customer pays the vendor's deposit | vendor's booking confirmation + customer confirmation; the deal record | **10% of each booking** from a Brickline introduction (decided 2026-11-29, Omar) | the event plus repeat bookings by the same customer for 12 months | decided; agreements not yet signed (X24, Q15) |
| Event host (client) | a coordinated event booked with Brickline-introduced vendors | accepted quote + vendor deposits paid; the deal record | **10% coordination and service fee** on the vendor services booked, charged only on booking (decided 2026-11-29, Omar) | — | decided; replaces the open-ended planning fee of D-022 for brokered events |
| Contractor (porch, masonry, roofing, plumbing, electrical) | a won job at an introduced address | **permit naming the contractor at that address after the introduction**; contractor report; customer confirmation | % of job value or a flat fee per won job; typical permitted jobs are $19,068 porch, $20,000 masonry, $23,000 roofing [M, snapshot] | 12 months (porch inspection request → permit takes a median 150 days [S, BT7]) | porch referral test exists (D-022) |
| B2B list buyer (sign shop, cleaning, elevator or fire-alarm contractor) | a new account at a list address | permit or license record naming the buyer at the address; buyer report | flat fee per new account | 12–18 months (build-out → new business license, median 157 days [S, H33]) | pilot lists exist |

**Both event fees are disclosed to the client.** The quote and the agreement state, in writing and before the client books, that the client pays Brickline a 10% coordination and service fee and that each introduced vendor pays Brickline 10% of its booking. Clients contract with and pay vendors directly; Brickline does not resell services or add a markup. Contractor and list-buyer prices stay open (Q13).

**Not sold as RaaS:** results tied to real-estate transactions (sales, leasing, property-management placement). In Illinois a licensee may not pay a referral fee to an unlicensed person who is not a party to the deal, and referring leads for compensation is licensed activity (225 ILCS 454/10-15(e); 68 Ill. Adm. Code 1450.780) [V]. Healthcare referral fees stay excluded (`docs/16`).

## 4. Defining, verifying and billing a result

1. **Written definition per agreement:** what counts (deposit paid, contract signed, permit issued), what does not (inquiry, quote, cancellation before deposit), one charge per customer per service per window, and a credit if the result reverses within an agreed period (Intercom's deduction rule).
2. **Verification ladder:** public record match (automatic, monthly) → customer confirmation (one question after the event or job) → vendor report → audit clause in the agreement.
3. **Leakage control:** a non-circumvention clause tied to the attribution window; the monthly permit match runs for every introduced address and every partner's name, so unreported wins surface as "possible result, please confirm".
4. **Billing:** invoice when the result is verified; record collection on the deal (`fee_collected`) and the invoice.

## 5. Unit economics (inputs to measure, not guesses)

- **Price ceiling:** what the result is worth to the payer. With the snapshot's 30% margin assumption [S], a $19,068 porch job leaves about $5,720 gross margin [E]; a 5% fee ($953) would take about 17% of it [E]. Whether contractors accept that is a test (X25), not a fact.
- **Market anchor:** about $233 per paying customer through Google Local Services Ads in the February 2026 sample [V], mostly smaller service calls; Brickline's results are larger, rarer jobs, so per-result fees can sit above that only if conversion holds.
- **Price floor:** Brickline's cost per result = (founder minutes per worked lead × value of a founder hour + data and AI cost per lead) ÷ share of worked leads that become results. Every term is [U] until deals and outcomes are recorded (`docs/28` Q4, Q5).
- **Cash timing:** jobs pay months after the introduction (median 150 days for porch). For event brokerage Omar chose no per-introduction fee (Q14): Brickline is paid only when a booking happens, so cash arrives with the vendor deposits or later. A hybrid stays a possible test for contractors only.
- **Where to start:** only where verification is strong and the result is quick: event bookings with deposits, and permitted trades.

### 5.1 Event brokerage fees: 10% + 10% (decided 2026-11-29)

The rates are Omar's decision; the $5,000 event is an illustration, not a measured deal [E]. Money is integer cents, each fee rounded half up per vendor booking.

| Line | Who pays whom | Amount |
| --- | --- | --- |
| Vendor services (for example DJ $1,500, tent $2,500, catering $1,000) | client → vendors, directly | $5,000.00 |
| Coordination and service fee, 10% of $5,000 | client → Brickline | $500.00 |
| **Client pays in total** | | **$5,500.00** |
| Vendor fees, 10% of each booking ($150 + $250 + $100) | vendors → Brickline | $500.00 |
| Vendors keep | | $4,500.00 |
| **Brickline earns** | | **$1,000.00** (20% of the vendor services) |

The client sees both fee lines on the quote (`docs/26` §5, §7). The vendor fee does not change the client's total. A booking that cancels before the deposit is not billable, and a refunded deposit credits the vendor fee (§4).

Details still to confirm with Omar before X15 quotes and X24 agreements use them:

- **Fee basis:** whether "booking" means the vendor's total before sales tax, and whether delivery, setup, labor and gratuity count. Until confirmed, quotes show the basis on the fee line.
- **Client fee timing and refunds:** due when the first vendor deposit is paid, at the event, or split; refundable if the event cancels.
- **Scope:** whether the client fee applies when Brickline only introduces a single vendor and does not coordinate the event.
- **Counsel (Q15):** taking a fee from both sides, the disclosure wording, and whether sales tax applies to the coordination fee.

## 6. What the product needs (additive, after the `docs/26` tables)

| Table | Purpose |
| --- | --- |
| `result_agreement` | payer (partner or prospect), result type, price basis (% / flat / per introduction + success), attribution window, verification methods, reversal terms, signed document reference |
| `result_event` | agreement, deal or lead id, type (introduced · accepted · booked · won · completed · reversed), amount, evidence (permit id, confirmation reference), verified by (public record · customer · vendor), verified at |
| `invoice` | result events, amount, status (draft · sent · paid · credited), due and paid dates |

Plus a monthly verification job in the warehouse: permits issued after each introduction at the introduced address (`address_key`), parties matched to the partner's `name_key`, written as candidate result events for the founder to confirm. The opportunity router (`docs/27` §5) gains a route "per-result agreement" when a partner with an active agreement covers the service. BricklineBench B-BIZ adds verification rate, unreported wins found, reversal rate, days from introduction to cash, and fee per founder hour.

## 7. Rules

- Bill only for defined, verified results; never for an introduction the payer did not accept.
- Customers contract with and pay vendors directly; both Brickline fees (the client's 10% coordination fee and the vendors' 10% per booking) are disclosed to the customer in writing before booking (D-022, D-034); no reselling services in Brickline's name, no markup (`docs/26` §1).
- No per-result fees on real-estate transactions without a license; none in healthcare.
- Outreach rules are unchanged: human, one to one, opt-outs honored.
- Agreements, results and invoices are S2 data: Postgres only, never git, never free model pools (`docs/24` §2.3).
- Counsel reviews the agreement template (definitions, attribution window, non-circumvention, disclosure) before the first signature.

## 8. Experiments

| Id | Test | Success | Depends |
| --- | --- | --- | --- |
| X24 | Per-booking agreements at 10% with 5 event vendors (DJ, rentals, catering) | ≥ 3 sign; ≥ 5 verified bookings; 0 disputed invoices; days to cash measured | partner list; counsel template (Q15) |
| X25 | Per-won-job fee in the porch referral test, verified by permits | ≥ 80% of won jobs found in permits within 12 months; unreported wins detected and settled | X8 build metrics, warehouse access |
| X26 | Per-new-account fee for sign shops or cleaning companies on the H33 list | ≥ 1 buyer signs; verified accounts within 6 months | pilot list, Q13 |
| X27 | Result ledger + monthly verification job | candidate results generated with < 10% false matches on a checked sample | X15 tables, X21 joins |

Rollback for all: the agreements fall back to today's flat planning or referral fee; the tables are additive.

## 9. Open questions

| # | Question |
| --- | --- |
| Q13 | Which fee to offer first: event vendors % of booking (for example 8–12%) or flat per booking; contractors % of job or flat per won job? **Answered for events (Omar, 2026-11-29):** vendors pay 10% of each booking from a Brickline introduction, and clients pay a 10% coordination and service fee; both disclosed (§5.1). Contractors and list buyers still open. |
| Q14 | Pure success fee, or a small fee per accepted introduction plus the success fee? **Answered for events (Omar, 2026-11-29):** no per-introduction fee; Brickline is paid only when a booking happens. When the client fee falls due is still open (§5.1). |
| Q15 | Who reviews the agreement template, and which legal entity signs with vendors? |
| Q16 | Which 5 event vendors and 2–3 contractors to approach first? |

## Sources [V, read 2026-11-29]

- Intercom, "Fin AI Agent outcomes" and pricing pages; "From resolutions to outcomes" (2026-03-12): https://www.intercom.com/help/en/articles/8205718-fin-ai-agent-outcomes, https://www.intercom.com/blog/from-resolutions-to-outcomes-evolving-how-fin-delivers-value
- ServicePro, "Home Service Marketing in 2026" (SearchLight Feb 2026 LSA sample; Angi ranges): https://servicepro.co/blog/home-services-marketing
- ServiceFront, "What contractor leads cost" (LSA by trade, Thumbtack ranges): https://servicefront.ai/blog/what-contractor-leads-cost
- 225 ILCS 454/10-15: https://www.ilga.gov/legislation/ilcs/fulltext.asp?DocName=022504540K10-15 ; 68 Ill. Adm. Code 1450.780: https://ilga.gov/commission/jcar/admincode/068/068014500G07800R.html
