# 26 — Vendor intelligence, customer intake and three-package pricing

*v1, 2026-11-28 (Directive V2 §12–§15, workstream C); 2026-11-29: 10% + 10% event fees (D-034). A specification, not yet built. Everything here is additive to the existing deal pipeline (`web/migrations/006_deals.sql`, `web/src/lib/deals.ts`, `deal-actions.ts`) and keeps its owner scoping, statuses and history. Quantities and timings marked [H] are starting defaults to confirm with vendors, not facts.*

## 1. What exists

| Table | Holds | Gaps for pricing |
| --- | --- | --- |
| `partner` | name, free-text `services`, `area`, contact, free-text `fee_terms`, `agreement_signed`, notes | no service catalog, no offerings, units, prices, minimums, fees, tax, deposits, capacity, availability, insurance, verification dates |
| `deal` | source, buyer, channel, event date, guests/size, location, free-text `needs`, `budget_usd`, status ladder, `partner_ids[]`, `quote_usd`, `fee_usd`, `fee_model` (planning / referral / markup / none), `fee_collected`, follow-up | requirements are free text; one quote number with no lines, versions or price sources; no founder time |
| `deal_event` | status history | — |

D-022 and `docs/16` set the commercial frame: the customer contracts and pays vendors directly; no reselling rentals or contracting in Brickline's own name. D-034 sets the event fees (Omar, 2026-11-29): the client pays Brickline a **10% coordination and service fee** on the vendor services booked, and each introduced vendor pays Brickline **10% of its booking**. Both fees are disclosed to the client (`docs/29` §5.1). The existing `fee_model = 'markup'` conflicts with that rule; the pricing engine does not offer it (Q6 in `docs/28`). The deal's single `fee_usd` cannot hold both fees; the client fee and each vendor's fee are recorded separately (on the quote and in `result_event`, `docs/29` §6).

## 2. Data model (additive tables, owner-scoped, Postgres only)

All rows carry `owner_id` like `deal` and `partner`. This is class S2 data (`docs/24` §2.3): never in git, never sent to free or experimental model pools.

| Table | Key columns |
| --- | --- |
| `service_category` | `key` (dj, tent, chairs, tables, linens, catering, photo, …, seeded from the lifecycle catalog's 133 service slots), `label`, `default_unit` |
| `vendor_profile` | `partner_id` (1:1 with `partner`), service area (ZIP list or base address + radius), insurance carrier and verified-until date, license number and verified date, measured response time, backup-for (partner ids) |
| `vendor_offering` | `partner_id`, `category_key`, name, unit (each / per guest / per hour / per day / flat), capacity per event, minimum quantity, inventory on hand, what is included, lead time in days, active |
| `price_point` | `offering_id`, **`price_type`**: advertised · direct · negotiated · estimated · historical_actual · event_quote; unit price, minimum charge, delivery, setup, breakdown, labor rate and hours rule, tax rate, deposit %, cancellation policy text, `valid_from`, `valid_until`, **`verified_at`, `verified_by`, `source_ref`** (URL, document, call note), confidence |
| `vendor_availability` | offering or partner, date, status (available · tentative · booked · unknown), `checked_at`, source |
| `vendor_agreement` | `partner_id`, type (referral · coordination · per-result · none), fee basis (% · flat · per appointment · per introduction + success), value, billable result and attribution window for per-result terms (`docs/29`), signed date, document reference (structured replacement for `fee_terms`, which stays). Default for event vendors: type per-result, fee basis %, value 10% per booking, billable result "booking from a Brickline introduction with the customer's deposit paid", window the event plus repeat bookings for 12 months |
| `fulfillment` | `deal_id`, `partner_id`, service, outcome (done · late · issue · no-show), customer and founder rating, response minutes |
| `customer_requirement` | `deal_id`, `version`, event type, date, start/end time, address/ZIP, guests, budget and whether it is a hard cap, services `[{category, essential|optional, quantity override, preferences}]`, flexibility, captured_at |
| `quote` | `deal_id`, `version`, tier (essential · signature · premium), status (draft · sent · accepted · expired · superseded), `valid_until`, **`pricing_snapshot`** (every price row used, frozen), lines, vendor subtotal, **coordination fee line** (10% of the vendor subtotal, paid by the client to Brickline), vendor fees (10% of each vendor booking, paid by the vendor, shown to the customer), tax, total, deposit, per-line confirmed/estimated, customer text, founder notes, founder minutes |

A sent quote is immutable: any change creates a new version, so a vendor's new price never silently changes an offer a customer already has.

## 3. Price verification rules

- A price row is usable only with `price_type`, `verified_at` and `source_ref`.
- Default validity: advertised 90 days, direct or negotiated 180 days or the vendor's stated term, event quote its own expiry.
- A line is **confirmed** only when the vendor confirmed price *and* availability for that date in writing, recorded on the quote line; everything else is **estimated** and shown as a range.
- Expired rows stay for history but drop out of generation and flag "needs re-confirmation".
- Historical actuals come only from completed deals; they calibrate estimates and are never shown as a vendor's current price.

## 4. Founder intake (phone call, one screen)

1. **Event type** (template preloads the lifecycle's services as essential/optional).
2. **Date, start and end time**, flexibility.
3. **Location** (address or ZIP → region and service-area checks).
4. **Guests** or quantities.
5. **Budget** and whether it is a hard cap.
6. **Services**: tick essential vs optional; free-text preferences.
7. **Unknowns checklist**: indoor/outdoor, power, permits, setup window, accessibility, dietary needs.

Free-text notes may go through a model to suggest structured fields (S2: approved pool only); the founder confirms before saving. Output: a `customer_requirement` version.

## 5. Deterministic estimate and three packages (v0)

**Quantities** from configurable rules, each with its basis [H]: chairs = guests (+5% spare); 60-inch round tables = ⌈guests / 8⌉; linens = tables; tent area for seated dinner ≈ 10–12 sq ft per guest plus dance floor and buffet; portable toilets ≈ 1 per 50–100 guests per 4 hours; security ≈ 1 per 100 guests where required; DJ hours = event duration. A vendor's own sizing overrides the rule.

**Line price** = max(minimum charge, quantity × unit price) + delivery + setup + breakdown + labor; tax per vendor; integer-cent arithmetic, round half up per line. **Coordination fee** = 10% of the vendor subtotal, integer cents, round half up. **Package total** = vendor lines + coordination fee. Each vendor's 10% booking fee is paid by the vendor, so it changes Brickline's economics but not the customer's total; the quote still states it. **Brickline revenue** per package = coordination fee + Σ vendor fees (each 10% of that vendor's lines, rounded per vendor). On $5,000 of vendor lines: customer total $5,500, Brickline $1,000 (`docs/29` §5.1). **Deposit** = vendor deposits + coordination-fee deposit (amount and timing to confirm with Omar, `docs/29` §5.1). B-PRICE fixtures cover the 10% rounding to the cent.

**Eligibility filters:** category match, service area covers the ZIP, capacity ≥ quantity, minimum order met, not booked on the date, lead time respected, insurance when required.

**Tiers:**

| Tier | Services | Offering choice |
| --- | --- | --- |
| Essential | essential services only | cheapest eligible offering above the quality floor |
| Signature (recommended) | essential + the most common optional services for the event type | best value: (quality × reliability) per dollar |
| Premium | essential + optional + upgrades | highest quality tier |

Tie-breakers: fewer separate vendors, then a backup vendor available, then shorter delivery distance. With a hard budget, drop any package over it; if none fits, return the closest option and the specific trade-off ("remove photo booth or choose vendor B for tables to fit $4,000"). Never invent availability or prices: missing data becomes an estimated range with its basis, or a "needs vendor quote" line.

## 6. When to add mathematical optimization

Start with enumeration over the top 3 offerings per service; it is exact and fast while vendor counts are small. Move to a mixed-integer model (OR-Tools CP-SAT or HiGHS) when a request has more than ~10⁵ combinations or multi-service vendors make bundle discounts matter:

- variables: pick offering *o* for service *s* (binary), vendor used (binary);
- constraints: each essential service covered once, capacity, availability, service area, budget (hard or soft with penalty), minimum orders;
- objective: weighted quality + reliability − cost − λ·(vendors used) − delivery cost, weights tuned on accepted quotes.

B-PKG checks the solver against exhaustive search on small instances; B-PRICE property tests keep the money math exact.

## 7. Founder view vs customer view

| Founder sees | Customer sees |
| --- | --- |
| every vendor option, acquisition cost, negotiated vs advertised price, price confidence and age, margin and fee, coordination minutes, reliability, delivery dependencies, pending confirmations, backups, risk notes | package price, included services and quantities, quality differences that matter, optional upgrades, exclusions, **estimated vs confirmed** per line, payment and deposit schedule, cancellation terms, that vendors contract and bill directly, the 10% coordination and service fee as its own line, and that each vendor pays Brickline 10% of its booking |

The customer estimate hides internal comparisons, not obligations: every fee, deposit, uncertainty and cancellation condition is shown.

## 8. Build order

1. Migration with `service_category`, `vendor_offering`, `price_point`, `customer_requirement`, `quote` (additive, owner-scoped); seed categories from the lifecycle catalog.
2. Partner page: add offerings and prices with source and date.
3. Intake form on a deal; requirement versions.
4. Package generator v0 (pure TypeScript, unit-tested to the cent; B-PRICE/B-PKG fixtures).
5. Quote view: founder and customer renderings; immutable sent versions.
6. Fulfillment records after each event → reliability and historical actuals.

Success: three packages for a typical 100-guest party with ≥ 6 services in < 200 ms; every number traceable to a price row; zero silent changes to sent quotes.
