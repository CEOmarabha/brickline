# 27 — Cross-industry relationships and the opportunity router

*v1, 2026-11-28 (Directive V2 §16–§18, workstream D). Builds on the opportunity map (`docs/20`, `engine/leads/lifecycles.py`, 17 lifecycles / 133 service slots) and the validated signal chains in `docs/13`. Rates are measured backtest results [S]; anything else is labeled [H].*

## 1. What already connects industries

**Lifecycles today:** property (new construction, investor rehab, code repair, vacant building, home sale, big commercial project, demolition cleanup, basement flood, pests), business (restaurant opening, restaurant closure, business move, grand opening) and events (block party, street festival, park wedding, fair/fundraiser, grand opening). "Possible jobs" already links leads, event-board events and deals to a lifecycle with dated stages.

**Validated transitions [S]:**

| From | To | Measured | Source |
| --- | --- | --- | --- |
| Zoning reclassification introduced | new-construction permit within 730 days | 17.1% (9.7× own earlier window) | H34 |
| Zoning | $1M+ permit | 11.8% (7.4×); 77.8% name a GC not on earlier permits | H35 |
| $1M+ permit | sign/elevator/electrical follow-on within 540 days | 62.1% (3.06×) | H29 |
| Build-out permit at an unlicensed commercial space | new business license within a year | 15.2% vs 1.5% (10.3×), median 157 days | H33 |
| Restaurant "out of business" inspection | new food license under another name | 32.3% vs 3.2% (10.2×) | H26 |
| Project permit | public-way dumpster permit | 9.6% (13.6×), top-10 haulers hold 83% | H40 |
| Pre-opening restaurant inspection | food license | median 14 days later | H41 |
| Block party held 3 of 3 seasons | held again | 77.8% | event board backtest |

**Join keys in the warehouse:** `pin10` (parcel), `address_key` (normalized address), `community_area`, `name_key` (normalized contractor/company name), business license account number, permit id, Overture place id, ward; app ids: lead id, event-board id, deal id, `deal.source_ref` (a lead or event id).

**Missing:** a business/organization entity across licenses, Overture, permits and event organizers; canonical events (`docs/25` §6); vendors linked to their public business records; deals linked to the property or business they concern; any notion that two leads are the same opportunity.

## 2. Connected lifecycle chains

| Chain | Steps and the data that sees each step | Gaps |
| --- | --- | --- |
| Real-estate purchase | sale / PTAX-203 → rehab permits and their contractors → dumpster permit → cleaning → resale or rental registration → property-management portfolio | no public "inspection" or "cleaning" signal; portfolio test (lab round 7) not run |
| Commercial development | zoning → construction permits → trade contractors (permit parties) → completion (no public signal) → business license at the address (H33) → sign permits → grand-opening event → recurring services (pest, cleaning, inspections) | completion date |
| Restaurant opening | build-out permit → trades → pre-opening inspection → food license → grand opening → pest findings and maintenance | lease signing |
| Event venue | development permits → equipment → opening event → recurring venue rentals (Park District shows rentals) → event vendor needs | private venues' calendars (`docs/25` §2) |
| Business relocation | license location change in license history → renovation permits → moving, IT, furniture → signage → opening event | moving and IT have no public signal |

## 3. Relationship model

**Nodes:** parcel, address, business (license account, Overture place, name key), organization (event organizer), project (permits clustered at an address), permit, event (canonical), vendor (partner), customer (deal buyer), service requirement, transaction (quote, deal), evidence item.

**Edges** carry `method` (exact key · reviewed fuzzy match · inferred from a validated transition), `confidence` (1.0 for exact keys; the backtested rate for inferred edges), evidence ids, first and last seen: located_at, owns (tax roll), permit_for, contractor_on, licensed_at, organizes, hosts, requires, quoted, booked, fulfilled, followed_by (lifecycle transition).

**Rules:**

1. Link on shared keys (`pin10`, `address_key`, license number, website domain) or on a fuzzy match a person reviewed. Never link on a similar name or a nearby location alone.
2. Private individuals are never a node. Their names stay attributes of the public-record row they came from and are never joined across sources into a profile (D-027, D-028).
3. Inferred edges show their probability and source test; they never become "confirmed" without new evidence.
4. One opportunity per (entity, service, time window): a closed-restaurant lead and a new-business lead at the same address are one property timeline, not two pitches.

**Storage:** `entity` and `entity_edge` tables in the DuckDB warehouse, built from existing tables at build time; NetworkX for analysis. A graph database only if multi-hop queries at scale demand it; `docs/16`'s "no graph database" default stands.

## 4. First relationship experiments

- **X21a — openings that become events.** For build-out leads that later received a business license (H33), how many show a grand-opening listing or event within 60 days? Joins on `address_key`; the answer sizes the grand-opening vertical in Event Radar.
- **X21b — duplicate opportunities.** Count addresses that appear in two or more lead lists or pilot lists at once; ship one timeline per address in the app.
- **X21c — sale → dumpster → cleaning.** Per address, the share of investor purchases followed by a dumpster permit and the median gap; sizes cross-sell to haulers and cleaners from data already in the warehouse.

## 5. Opportunity router

`docs/16` deferred a router until real outcomes exist; the directive agrees ("simple transparent decision rules" first). v0 is a rules table that records every decision with its inputs so outcomes can grade it later.

| Condition (first match wins) | Route |
| --- | --- |
| Outside the three regions, opted out, or a private person reachable only by a channel they did not use publicly | reject |
| Intent level 1–3 and a partner with an active per-result agreement covers the service (`docs/29`) | per-result introduction (RaaS): introduce, record the introduction, bill on the verified result |
| Intent level 1–2, event within 60 days, a partner covers every essential service | personal brokerage (1–2 services) or multi-service coordination (3+ services and est. value above the founder's threshold) |
| Intent level 1–3, no partner covers it | simple referral if a referral agreement exists, else human research to find a vendor |
| Intent level 3–5 with a reachable organizer and value above threshold | founder outreach (one message), then brokerage if they reply |
| Intent level 6–7 (indirect or predicted) | monitor; offer to vendors as a lead list or subscription when a buyer exists |
| Level 8 | history only |

Inputs per decision: intent level, confirmed requirements, days to event, estimated value range, partner coverage, expected founder minutes, risk flags. After ~30 decided deals, compare each route's conversion and profit per founder hour (B-BIZ) and adjust thresholds; learned routing only after that.

## 6. Brokerage-first validation

Measure before scaling: per event type and service mix, record founder minutes (new `quote.founder_minutes`), conversion from first contact to booked, fee collected and vendor issues. The first question to answer with data: which low-complexity transactions (single service, partner already vetted, date 2–8 weeks out) give the highest profit per founder hour.
