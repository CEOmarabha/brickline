# 25 — Event Radar: sources, architecture, purchasing intent, event lifecycles

*v1, 2026-11-28 (Directive V2 §9–§11, workstream B). Builds on the daily scanner (`docs/21`, D-029, D-030), the event board and recurring predictions (`engine/leads/event_board.py`), and signal-lab round 6 (`docs/13`). Labels as in `docs/22`: [M] measured 2026-11-28, [S] from source or earlier findings, [H] hypothesis, [verify] a platform fact to confirm before relying on it.*

## 1. What exists and what it finds today

**Built:** Park District permits (tentative/pending plus wedding and social rentals, no requestor names), DCASE special events, CDOT street events (from the warehouse), tourism RSS for Chicago, Milwaukee and NW Indiana, Eventbrite city pages, optional listing providers, authenticated Facebook/Instagram/TikTok on a local Mac, rule extraction with optional LLM, geo-fence, fuzzy dedup, score, incremental store with review status, digest. Event board: 92 upcoming events and 2,919 predicted block parties with backtested repeat rates [M]. Lifecycles for 5 event types (block party, street festival, park wedding/party, fair/fundraiser, grand opening) [M].

**Coverage of one public run (2026-11-28, 287 kept items)** [M]:

| Dimension | Result |
| --- | --- |
| Sources | Park District 101, Eventbrite 121, Visit Milwaukee 30, South Shore CVA 28, Choose Chicago 7; DCASE 0; CDOT not run (no warehouse) |
| Regions | Chicagoland 151, Milwaukee 85, NW Indiana 51 |
| Lead time | 0–6 days: 80; 7–13 days: 30; 2–8 weeks: 56; 9–17 weeks: 0; no date: 121 (every Eventbrite item) |
| Organizer known | 0 of 287 |
| Rule "intent" flag | 67 of 287, and the flagged items are announcements, not requests: holiday tree lightings tagged as a *lighting* need, Park District "Venue Rental" text tagged as a *venue* need |
| Store hygiene | 72 past-dated and 80 not-seen items still shipped (`docs/22` §4.2) |
| Privacy | wedding and social rental titles often contain the couple's or family's names, and they ship in the public `web/data/event-leads.json` |

**What round 6 already proved and still constrains the design** [S]: Park District events are first listed a median 3 days *after* they start; CDOT shows big events ~31 days ahead; festivals have a median 59 days' notice and 43% name an organization; recurring series predict next year (53.4% vs 18.5% base) but organizers are named on 0.6% of them. Permits alone cannot find new private events months ahead. Early discovery has to come from listings, organizer and venue calendars, social posts and partnerships, and the permit data is best used to confirm events and predict recurring ones.

## 2. Sources and permissions

Permission column: what the source allows for automated, commercial collection. **Allowed** means terms/robots permit it for our use, or it is public open data. **Conditional** means an official API or licence with terms to satisfy. **Restricted** means terms prohibit automated collection without permission. Facts marked [verify] were not re-checked in this session.

| Source class | Access route | Permission | Coverage value | Status | Recommendation |
| --- | --- | --- | --- | --- | --- |
| Government permits (Chicago Park District, DCASE, CDOT) | Socrata API | Allowed (open data; requestor names excluded by design) | confirmation + recurring prediction, short lead time | in use | keep; add organization field where the dataset has it |
| Other municipalities (NW Indiana cities, Milwaukee) | open data where it exists; Wisconsin records requests | Allowed / by request | Milwaukee permits have no open dataset [S] | documented | file the records request; add any city with an open feed |
| Tourism calendars | RSS | Allowed (robots checked 2026-11-25) [S] | public events, 0–13 days mostly | in use | keep |
| Eventbrite | public city pages (direct HTTPS) | **Restricted**: robots allows the city pages, but Terms of Service §13 says "you agree not to, scrape, crawl, or employ any automated means to extract data from the Sites" (checked 2026-11-29); the old search API is retired [S] | 2026-11-29 live run (measured): 111 items, 95 dated (85.6%); before X10, 118 items, 0 dated | in use, pending Omar | X10 reads the JSON-LD already on the city pages for date, venue and organizer; Omar decides whether to keep it (risk accepted), drop it, or seek permission or a licensed feed |
| Venue, organizer, chamber, school, park-district, university, sports-league and religious-institution calendars | schema.org `Event` JSON-LD, iCal, Squarespace event lists, RSS, plain HTML | Allowed when robots and terms permit; checked per site in `engine/collect/calendars.py` (D-032) | the main path to events 1–6 months out [H]; 2026-11-29 (measured): 330 in-window events shipped, all dated, 94.5% with venue, 40.3% with organizer | seed list in use (X10) | 16 fetched seeds; each listed site carries its permission, basis and audit reference; grow the list from the lead audit |
| Vendor-application platforms (Eventeny, Markets for Makers, happeningnext, Hometown Vendor Market, CrowdFame) | public listing pages | Mixed: happeningnext has no robots.txt and no terms page found (fetched, [verify] with AllEvents); Eventeny restricted by its Acceptable Use Policy; Markets for Makers blocked by robots.txt (403); Hometown Vendor Market and CrowdFame have no structured data (manual) | booth-market and craft-fair leads the audit missed | happeningnext in use (X10); others listed, not fetched | the vendor-side question is Q17 (X11) |
| Registration platforms (race, tournament, ticketing) | official APIs where offered [verify] | Conditional | tournaments, races, galas | not built | evaluate one platform's public API |
| Meetup, Luma, AllEvents | iCal/feeds; Luma and AllEvents had no usable public feed in testing [S] | Allowed via feeds | small | partial | keep iCal; drop the AllEvents probes (4 failed requests a day) |
| YouTube | Data API with a key [verify quota and commercial terms] | Conditional | event promos, venue channels | not built | low priority |
| Reddit | official OAuth API (robots disallows anonymous crawling) [S] | Conditional [verify commercial tier] | requests for recommendations | built, needs keys | enable with app credentials if the terms fit |
| X | paid API, or search providers [S] | Conditional | thin for local events | built, needs keys | low priority |
| Facebook, Instagram (public pages, events, groups) | official APIs cover only assets you manage [verify]; logged-in automated collection is implemented (D-029) | **Restricted**: Meta's terms bar automated collection "regardless of whether … logged-in" without permission [S, `docs/18`] | high: groups, local events, requests for vendors | implemented, local only | **kept, risk accepted by the founder on 2026-11-29** (D-032): team accounts, throttled, local only; switch to a licensed provider if one covers the same data |
| TikTok | research API is not for commercial lead generation [S] | Restricted for this use | promos | implemented, local only | same as Meta |
| Commercial social-listening providers | contract | Conditional (licensed) | broad social coverage with terms | not evaluated | request quotes from two providers; compare price per in-region event lead |
| Vendor and venue partnerships | direct feeds, shared calendars, referrals | Allowed by agreement | bookings already in motion | hand source | add a partner-submitted event form |
| Customer submissions | intake form, inbound calls | Allowed (customer provided) | confirmed needs | `/deals` manual entry | the intake workflow in `docs/26` |

## 3. Purchasing-intent classification

### 3.1 Levels

| Level | Name | Definition | Evidence required | Example (paraphrased) |
| --- | --- | --- | --- | --- |
| 1 | Explicit purchasing request | Someone asks to buy or book a service for a known event | a request for quotes, prices or a provider, with service and event | "Need a DJ and tent for a quinceañera June 14 in Cicero, 150 guests, quotes please" |
| 2 | Urgent unmet requirement | A required service fell through or is missing close to the date | cancellation or "last minute" plus date ≤ 21 days | "Our caterer cancelled, party is next Saturday" |
| 3 | Active vendor comparison | Asking for recommendations or comparing named providers | recommendation request tied to an event type | "Who do you recommend for wedding photography in Naperville?" |
| 4 | Confirmed upcoming activity | An event is scheduled (permit, listing, ticketing) with no stated need | date + place from an authoritative or first-party source | Park District rental "Venue Rental – Wedding" next month |
| 5 | Early planning announcement | Engagement, "save the date", venue just booked, planning started | planning language without vendor request | "We're engaged! Planning for next fall" |
| 6 | Indirect indicator | Activity that usually creates purchases | grand-opening permit, new business license, organization anniversary | build-out permit at a commercial space (H33) |
| 7 | Predicted recurring opportunity | Expected from history, not yet announced | series history with repeat probability | block party held 3 of 3 seasons (77.8% repeat) |
| 8 | Historical activity | Past event, kept for learning and prediction | past date | last year's festival |

### 3.2 Output per item

```json
{
  "intent_level": 1,
  "services": ["dj", "tent"],
  "evidence_quote": "short substring copied from the source",
  "inferred": false,
  "scores": {
    "existence": 0.95, "intent": 0.9, "timing": 0.8, "evidence_quality": 0.7,
    "reachability": 0.6, "unbooked_likelihood": 0.7,
    "est_value_usd": [1200, 2500], "founder_effort_minutes": [45, 90], "brokerage_profit_usd": [150, 400]
  },
  "classifier": "rules|local|cheap|frontier|human", "confidence": 0.82
}
```

Score definitions (initial deterministic formulas, tuned only on B-INT dev data and later on outcomes): **existence**: authoritative source (permit, organizer page) 0.9+, a single social post 0.5–0.7. **Intent**: by level, 1 → 0.9, 2 → 0.9, 3 → 0.7, 4 → 0.3, 5 → 0.25, 6 → 0.2, 7 → the repeat probability × 0.3, 8 → 0. **Timing**: peak inside the event type's booking window (§4), falls off outside it. **Evidence quality**: first-party and dated > second-hand > undated. **Reachability**: a public business/organizer channel or a direct reply path > none (private persons are reached only through the channel they used publicly, one message at a time). **Unbooked likelihood**: higher for levels 1–3 and with time left in the window. **Value, effort, profit**: ranges from the lifecycle service catalog and vendor price data (`docs/26`); shown as ranges with their basis, never as single confident numbers until outcomes exist.

### 3.3 Classifier ladder

1. Rules (current `INTENT_RE` + `VENDOR_HINTS`) as the champion and as a fast filter; fix the measured false positives first (a "Venue Rental" permit is level 4, not a venue need; "Tree Lighting" is an event name).
2. A local or low-cost model on items the rules cannot settle, with the level definitions above in the prompt and JSON output.
3. A frontier model only for levels 1–3 candidates and disagreements.
4. The founder reviews the queue of levels 1–3 and every disagreement; the review becomes B-INT labels.

**Rule fixes and lead type (X11, 2026-11-29).** `intent` now means a request that names a service ("need a DJ", "who do you recommend for photography", "photo booth … need quotes"); it no longer turns true because a service word appears. Tree and holiday lightings and the Park District "Venue Rental" permit type are removed before needs are matched. A vendor-call signal (`vendor_call`: "vendors wanted", "call for vendors", "vendor application", "apply for a booth", "if you are a vendor …") feeds a separate `lead_type`: `booth_recruitment` (an organizer selling booths, not buying services), `service_request`, or `event`. A vendor call wins over service words. Each scan re-runs the rules on stored rows, and `counts.byLeadType` reports the split. Measured on 2026-11-29: the 181 shipped leads went from 70 flagged as intent to 0 (all 70 were the false positives above), and none of them, nor any of the 266 items a fresh public run collected, is booth recruitment, because permits, tourism RSS and title-only Eventbrite items carry no vendor calls. On the public pages of the founder's Nov 29 list (23 fetched; LinkedIn skipped, 2 disallowed by robots.txt), 22 classify as booth recruitment and the 23rd is a market whose vendor lineup is full. How to earn from booth-recruiting markets is open (`docs/28` Q17).

Accept a step only if B-INT macro-F1 stays within 1 point and level 1–3 recall does not drop more than 3 points (`docs/23`).

## 4. Event lifecycle intelligence

Extend `engine/leads/lifecycles.py` (which already models stages, services, rule-of-thumb dates and vendor counts) with event types. Lead times are **hypotheses** until booked deals measure them; record the measured distribution per type as deals accumulate.

| Event type | In lifecycles today | Main booking window before the date [H] | Core services | Signals |
| --- | --- | --- | --- | --- |
| Wedding | park weddings only | 6–12 months venue/photo; 2–4 months rentals, florist, DJ | venue, catering, photo/video, DJ, florist, rentals, transport | permits, venue calendars, engagement posts |
| Quinceañera | no | 3–9 months | venue/hall, catering, DJ, decor, dress, photo, cake | social posts, hall calendars |
| Corporate event / banquet | no | 1–4 months | venue, catering, AV, staffing | chambers, company pages, hotels |
| Festival / street fair / parade | yes | 2–6 months (median notice 59 days in city data [S]) | tents, staging, sanitation, security, generators | DCASE/CDOT/Park permits |
| Boxing / MMA / combat sports | no | 1–3 months | venue, staging/ring, security, AV, ticketing | promoter pages, state athletic commission notices [verify] |
| Concert | no | 1–4 months | staging, AV, security, staffing | venue calendars, ticketing |
| Trade show | no | 3–12 months | booths, AV, signage, transport | venue calendars (McCormick not scrapable [S]) |
| Graduation party | no | 1–2 months, May–June peak | tents, tables/chairs, catering | school calendars, permits |
| Birthday party | no | 2–6 weeks | rentals, entertainment, cake | social posts, venue bookings |
| Fundraiser / gala | partly (fairs) | 2–6 months | venue, catering, AV, auction | nonprofit calendars, one-day liquor licenses [S] |
| Community market | no | recurring, season start | tents, sanitation, permits | city and chamber calendars |
| Sporting tournament | no | 1–4 months | fields, staffing, medical, food | league sites, park permits |
| Religious celebration | no | 1–3 months | hall, catering, decor | institution calendars |
| Grand opening | yes | 2–6 weeks before opening | signage, balloons/decor, DJ, catering | build-out permits (H33), new licenses |
| Block party | yes | 2–6 weeks | bounce house, grill/catering, tables, DJ | CDOT permits (30-day median notice [S]) |

Stages for every type: early planning → major bookings → detailed planning → logistics → final preparation → event day → cleanup → equipment returns → recurring (next year). Each service opportunity is tracked on its own with status **predicted → explicit request → confirmed unmet → quoted → booked → completed** (or lost), linked to the event and the deal, so measured timing replaces the rule-of-thumb offsets.

## 5. Architecture

```mermaid
flowchart LR
  D[Discover: source registry + search] --> F[Fetch waterfall]
  F --> X[Extract]
  X --> N[Normalize: date/time TZ, place, region]
  N --> I[Identify: canonical event]
  I --> C[Classify intent + needs]
  C --> S[Score dimensions]
  S --> R[Route: docs/27]
  R --> H[Founder review]
  H --> O[Outcomes: deals] --> S
```

**Fetch waterfall:** official API → feed (iCal/RSS) → structured metadata (JSON-LD, microdata) → deterministic HTML parse → Playwright (public pages) → AI computer-use research worker (rare, budgeted) → human. Each step records request metrics (`record_request`) and the permission basis.

**Extraction waterfall:** captions/alt text/JSON-LD → OCR for flyers and PDFs (Docling/PaddleOCR, B-MM) → small model → vision or frontier model only when OCR confidence or field agreement is low.

**Storage (additive, after X12 proves the merge):** `event_entity` (canonical event: title key, date, place key, organizer key, series key, status), `event_evidence` (one row per source item: URL, fetched_at, content hash, permission basis, extracted fields, extractor, confidence), `event_need` (one row per service opportunity with the status ladder above), `event_signal` (intent level, quote, scores). Until then the scanner's JSON keeps evidence per item.

## 6. Canonical event identity and deduplication

- **Keys:** title tokens with years, ordinals and boilerplate removed; event date (day, America/Chicago); place key (geocode when available, otherwise normalized venue + city); organizer key (normalized name or domain); series key = organizer + title key + place key without the date.
- **Blocking:** same region and date within ±1 day (or same series key for recurring).
- **Match:** auto-merge when title similarity ≥ 0.9 and place and date agree; review band 0.75–0.9; never merge on a similar name alone (also a `docs/27` rule).
- **Rescheduled:** same series key with a changed date → link and keep both dates.
- **Cancelled:** cancellation words in a fresh fetch, or gone from its source within 7 days of the date → flag, do not delete.
- **Past:** last day (end date, otherwise start date) before today → drop from the shipped list and digest, keep in history (X9). Items unseen by any scan for more than 7 days are held back the same way.
- **Recurring:** series with two or more past occurrences get a predicted next date and a repeat probability from the backtested method.

## 7. First source experiment

**X10: structured metadata from public pages.** Parse schema.org `Event` JSON-LD on Eventbrite city pages (already fetched, 3.06 MB a day) for `startDate`, `location` and `organizer`, then apply the same parser to a seed list of ~25 Chicagoland venue, chamber and organizer calendars.

- *Why first:* deterministic, permitted public pages, near-zero added cost, and it fixes the largest measured gap (121 of 121 Eventbrite items undated, 0 of 287 items with an organizer).
- *Success:* ≥ 90% of Eventbrite items gain a date and venue; ≥ 98% date accuracy on a 50-item manual check; ≥ 25% gain an organizer; scan time +≤ 3 s; B-COL bytes per new dated item down.
- *Then:* X12 canonical identity across sources, and the purchasing-intent seed set (X11) labeled from the merged output.
- *Result 2026-11-29 (measured, `research/findings/bench-x10-structured-metadata-2026-11-29.json`):* Eventbrite 111 items with 95 dated (85.6%) live; 104 of 122 dated (85.2%) and 94 with venue (77.0%) on saved pages; 0 with an organizer (Eventbrite's JSON-LD lists none), so the 90% Eventbrite target is **not met**. Seed calendars: 330 in-window events shipped, 330 dated, 312 with venue (94.5%), 133 with organizer (40.3%). Scan time: 14.27 s and 15.76 s against baselines of 13.79 s and 16.08 s, with seed calendars running in parallel, so the +3 s budget is met. Date accuracy on 50 hand-checked items: unknown (not run). Eventbrite is now marked Restricted (§2); the keep-or-drop decision is Omar's.
