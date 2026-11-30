"""Local analytical warehouse of Chicago / Cook County public records.

    uv run python -m engine.warehouse sync     # download raw CSV pages (resumable)
    uv run python -m engine.warehouse build    # (re)build normalized tables in data/warehouse.duckdb
    uv run python -m engine.warehouse sync --only overture biz_licenses biz_owners   # free contact sources
    uv run python -m engine.warehouse sync --only clerk adu_preapprovals zoning_districts   # round 5 sources

Raw pages are kept under data/raw/<dataset>/ so tables can be rebuilt without re-downloading.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from dataclasses import dataclass
from datetime import date

import duckdb

from engine.classify.trades import PERMIT_TRADES, VIOLATION_TRADES, sql_flags
from engine.collect import clerk, hmda, noaa, overture, ptax, swdi
from engine.collect.socrata import export_csv
from engine.db import DATA, RAW, WAREHOUSE

DB_PATH = WAREHOUSE

CHICAGO = "data.cityofchicago.org"
COOK = "datacatalog.cookcountyil.gov"
CHICAGO_TOWNSHIPS = ("70", "71", "72", "73", "74", "75", "76", "77")


@dataclass(frozen=True)
class Dataset:
    name: str
    domain: str
    dataset_id: str
    select: str
    where: str | None = None
    # Export one calendar year at a time on this date column, starting at `split_from`: Socrata answers deep
    # offsets very slowly on large filtered datasets (311 pages past row 800,000 took over ten minutes).
    split_on: str | None = None
    split_from: int | None = None


CONTACT_COLS = ",".join(f"contact_{i}_type,contact_{i}_name" for i in range(1, 16))

CDOT_COLS = (
    "uniquekey,applicationnumber,applicationtype,worktype,applicationstatus,currentmilestone,applicationstartdate,"
    "applicationenddate,applicationprocesseddate,applicationissueddate,applicationname,primarycontactlast,"
    "primarycontactfirst,primarycontactcity,primarycontactstate,streetnumberfrom,streetnumberto,direction,"
    "streetname,suffix,placement,streetclosure,ward,latitude,longitude,totalfees"
)
CDOT_DUMPSTER_WHERE = "applicationtype = 'DOT_DMPSTR' AND applicationstartdate >= '2016-01-01T00:00:00'"
CDOT_EVENT_TYPES = ("BlockParty", "Festival", "Parade", "Athletic", "Assembly", "SideSale")
CDOT_EVENT_WHERE = (
    "applicationtype = 'DOT_SE' AND applicationstartdate >= '2013-01-01T00:00:00' AND worktype in("
    + ",".join(f"'{t}'" for t in CDOT_EVENT_TYPES)
    + ")"
)

DATASETS = [
    Dataset(
        "permits",
        CHICAGO,
        "ydr8-5enu",
        "id,permit_,permit_status,permit_milestone,permit_type,review_type,application_start_date,issue_date,"
        "processing_time,street_number,street_direction,street_name,work_type,work_description,"
        f"reported_cost,pin_list,community_area,latitude,longitude,{CONTACT_COLS}",
    ),
    Dataset(
        "violations",
        CHICAGO,
        "22u3-xenr",
        "id,violation_date,violation_code,violation_status,violation_status_date,violation_description,"
        "inspection_status,inspection_category,department_bureau,address,property_group,latitude,longitude",
        "violation_date >= '2010-01-01T00:00:00'",
    ),
    Dataset(
        "sales",
        COOK,
        "wvhk-k5uv",
        "pin,year,township_code,class,sale_date,sale_price,doc_no,deed_type,seller_name,buyer_name,"
        "is_multisale,num_parcels_sale,sale_filter_same_sale_within_365,sale_filter_less_than_10k,"
        "sale_filter_deed_type",
        "year >= 2010 AND township_code in(" + ",".join(f"'{t}'" for t in CHICAGO_TOWNSHIPS) + ")",
    ),
    # State transfer declarations: sales weeks before the Assessor publishes them (engine/collect/ptax.py).
    Dataset("ptax_transfers", ptax.DOMAIN, ptax.DATASET_ID, ptax.SELECT, ptax.WHERE),
    Dataset(
        "food_licenses",
        CHICAGO,
        "r5kz-chrr",
        "license_id,account_number,legal_name,doing_business_as_name,address,license_description,"
        "application_type,application_created_date,date_issued,license_start_date,latitude,longitude",
        "license_description = 'Retail Food Establishment' AND application_type = 'ISSUE'",
    ),
    Dataset(
        "biz_license_history",
        CHICAGO,
        "r5kz-chrr",
        "id,license_id,account_number,site_number,legal_name,doing_business_as_name,address,zip_code,"
        "community_area,license_code,license_description,business_activity,application_type,"
        "application_created_date,license_start_date,expiration_date,date_issued,license_status,"
        "license_status_change_date,latitude,longitude",
        "date_issued >= '2014-01-01T00:00:00' OR license_start_date >= '2014-01-01T00:00:00'",
    ),
    Dataset(
        "food_inspections",
        CHICAGO,
        "4ijn-s7e5",
        "inspection_id,dba_name,license_,facility_type,risk,address,inspection_date,inspection_type,results,"
        "violations,latitude,longitude",
        "inspection_date >= '2016-01-01T00:00:00'",
    ),
    Dataset(
        "parcel_addresses",
        COOK,
        "3723-97qp",
        "pin,pin10,year,prop_address_full,prop_address_zipcode_1,owner_address_name,owner_address_full,"
        "owner_address_city_name,owner_address_state,owner_address_zipcode_1,mail_address_name,mail_address_full,"
        "mail_address_city_name,mail_address_state,mail_address_zipcode_1",
        "year = 2026 AND prop_address_city_name = 'CHICAGO'",
    ),
    Dataset(
        "biz_licenses",
        CHICAGO,
        "uupf-x98q",
        "license_id,account_number,site_number,legal_name,doing_business_as_name,address,zip_code,community_area,"
        "license_description,business_activity,license_status,expiration_date,latitude,longitude",
    ),
    Dataset(
        "biz_owners",
        CHICAGO,
        "ezma-pppn",
        "account_number,doing_business_as_name,owner_first_name,owner_middle_initial,owner_last_name,"
        "owner_name_suffix,owner_name,owner_title",
    ),
    # Applicant names and mailing addresses are deliberately not selected: only the property and the request.
    Dataset(
        "adu_preapprovals",
        CHICAGO,
        "j4h8-ug9m",
        "id,submission_date,status,action_date,address,street_number,street_direction,street_name,zip,ward,zoning,"
        "latitude,longitude,coach_house,conversion_unit,principal_building_built_year,dwelling_units_in_lot,"
        "max_number_of_adu_allowed,max_number_coach_house_units_allowed,adu_applying_for,"
        "number_affordable_units_required,property_owner_occupied",
    ),
    # Today's zoning map without geometry: zone_class per polygon plus the application number (`ordinance`),
    # passage date (`ordinance_1`) and Clerk record number (`clerk_docn`) of the change that created it.
    Dataset(
        "zoning_districts",
        CHICAGO,
        "dj47-wfun",
        "case_numbe,case_type,zoning_id,zone_type,zone_class,create_dat,edit_date,pd_prefix,pd_num,ordinance,"
        "ordinance_1,clerk_docn,zoning_rel,shape_area",
    ),
    # Round 6. Park District requestors are private individuals: `requestor_` is deliberately not selected.
    # `:created_at` is Socrata's row-creation time: when a reservation first appeared in the open feed (one
    # bulk reload, then weekly batches). The data has no application date, so it is the only timing hint.
    Dataset(
        "park_events",
        CHICAGO,
        "pk66-w54g",
        "organization,park_number,park_facility_name,reservation_start_date,reservation_end_date,event_type,"
        "event_description,permit_status,:created_at",
    ),
    # CDOT public-way permits (one row per location). Emergency contacts and applicant street addresses are
    # not selected; `primarycontactfirst` only tells a person (private) from a company (`primarycontactlast`).
    Dataset("cdot_dumpsters", CHICAGO, "pubx-yq2d", CDOT_COLS + ",comments", CDOT_DUMPSTER_WHERE),
    Dataset("cdot_events", CHICAGO, "pubx-yq2d", CDOT_COLS, CDOT_EVENT_WHERE),
    # Block-party hosts (D-027): the applicant's name and mailing address, for mail and door hangers. Private
    # persons, so the table feeds only data/private/ exports and never web/data or git.
    Dataset(
        "block_party_hosts",
        CHICAGO,
        "pubx-yq2d",
        "uniquekey,applicationnumber,applicationstatus,applicationstartdate,applicationenddate,"
        "applicationprocesseddate,applicationissueddate,applicationname,primarycontactfirst,primarycontactlast,"
        "primarycontactstreet,primarycontactstreet2,primarycontactcity,primarycontactstate,primarycontactzip,"
        "streetnumberfrom,streetnumberto,direction,streetname,suffix,ward,latitude,longitude",
        "applicationtype = 'DOT_SE' AND worktype = 'BlockParty' "
        "AND applicationstartdate >= '2021-01-01T00:00:00'",
    ),
    # Aldermen's ward offices: public office phone, email and website (block parties need the alderman's OK).
    Dataset("ward_offices", CHICAGO, "htai-wnw4", "ward,alderman,address,zipcode,ward_phone,email,website"),
    Dataset("community_areas", CHICAGO, "igwz-8jzy", "area_numbe,community,the_geom"),
    Dataset("tracts_2010", CHICAGO, "74p9-q2aq", "geoid10,commarea,the_geom"),
    Dataset("tracts_2020", CHICAGO, "7qjk-677h", "tract_fips,tract_ce,commarea,the_geom"),
    Dataset(
        "sr311",
        CHICAGO,
        "v6vf-nfxy",
        "sr_number,sr_type,status,created_date,closed_date,street_address,zip_code,community_area,latitude,longitude,"
        "duplicate",
        "created_date >= '2015-01-01T00:00:00' AND sr_type in("
        + ",".join(
            f"'{t}'"
            for t in (
                "Building Violation",
                "Water in Basement Complaint",
                "No Building Permit and Construction Violation",
                "Buildings - Plumbing Violation",
                "Vacant/Abandoned Building Complaint",
                "Water Lead Test Kit Request",
                "Sewer Cave-In Inspection Request",
                "Porch Inspection Request",
                "Tree Emergency",
                "Rodent Baiting/Rat Complaint",
            )
        )
        + ")",
        split_on="created_date",
        split_from=2015,
    ),
    Dataset(
        "benchmarking",
        CHICAGO,
        "xq83-jr8c",
        "data_year,id,property_name,address,community_area,primary_property_type,gross_floor_area_buildings_sq_ft,"
        "year_built,energy_star_score,site_eui_kbtu_sq_ft,chicago_energy_rating,latitude,longitude",
    ),
    Dataset(
        "res_chars",
        COOK,
        "x54s-btds",
        "pin,class,char_yrblt,char_bldg_sf,char_type_resd,char_ext_wall,char_roof_cnst,char_air,char_heat,char_bsmt,"
        "char_repair_cnd,char_porch,char_use,char_apts",
        "year = 2026 AND township_code in(" + ",".join(f"'{t}'" for t in CHICAGO_TOWNSHIPS) + ")",
    ),
]

# Contact registries (docs/17 §4.3) and the Building Code Scofflaw List (§4.4). Foreclosed-rental notice
# agents are often private individuals: their phones and emails stay in the warehouse and only company agents
# are shipped as suggestions (engine/enrich/contacts.py).
ILLINOIS = "illinois-edp.data.socrata.com"
DATASETS += [
    Dataset(
        "foreclosed_rentals",
        CHICAGO,
        "yhcw-iu53",
        "id,property_address,submission_date,owner_name,owner_management_agent_name,owner_notices_agent_name,"
        "owner_notices_agent_phone,owner_notices_agent_email",
    ),
    Dataset(
        "cdb_vendors",
        ILLINOIS,
        "3dh9-yktq",
        "vendor_id,vendor_name,expiration_date,city,state,zip_code,phone_number,trades",
    ),
    Dataset(
        "idph_lead_contractors",
        ILLINOIS,
        "vpwp-h7xr",
        "contractoridno,contractorname,city,state,phone,cepxiredate",
    ),
    Dataset(
        "idph_asbestos_contractors",
        ILLINOIS,
        "kt5u-9dcu",
        "contractor_id_numb,contractor_name,city,state,zip,phone,email,cert_expiration_date",
    ),
    Dataset(
        "scofflaws",
        CHICAGO,
        "crg5-4zyp",
        "record_id,defendant_owner,address,secondary_address,tertiary_address,circuit_court_case_number,"
        "building_list_date,owner_list_date,community_area_number",
    ),
]

# Flags on the free-text violations of a food inspection (upper-cased). RE2 syntax. Each cited item reads
# "<n>. <HEADING> - Comments: <inspector text>"; two generic headings are removed first because they name a
# topic the item is usually not about (rodent-proof garbage containers; hand-washing supplies).
FOOD_TEXT_NEUTRALIZE = (
    "OUTSIDE GARBAGE WASTE GREASE AND STORAGE AREA; CLEAN, RODENT PROOF, ALL CONTAINERS COVERED",
    "ADEQUATE HANDWASHING SINKS PROPERLY SUPPLIED AND ACCESSIBLE",
)
FOOD_VIOLATION_FLAGS: dict[str, str] = {
    "pest": r"RODENT|\bMICE\b|\bMOUSE\b|\bRATS?\b|ROACH|INSECT|\bPESTS?\b|DROPPINGS|\bFLIES\b|VERMIN",
    "plumbing": r"PLUMBING|LEAK|SEWAGE|\bDRAIN|HAND ?SINK|BACKFLOW|WASTE ?WATER",
    "plumbing_strict": r"PLUMBING|LEAK|SEWAGE|\bDRAIN|BACKFLOW|WASTE ?WATER",
    "ventilation": r"VENTILATION|\bHOODS?\b|EXHAUST|\bDUCTS?\b",
    "hood": r"\bHOODS?\b|EXHAUST|\bDUCTS?\b",
    "cleaning": r"SANITI[ZS]|CLEANED|CLEANING|\bUNCLEAN|\bDIRT|GREASE|FOOD-CONTACT SURFACES|\bCLEAN\b",
}


def food_text_sql(expr: str) -> str:
    out = expr
    for phrase in FOOD_TEXT_NEUTRALIZE:
        out = f"replace({out}, '{phrase}', '')"
    return out


# Address key: "<number> <dir> <street words up to and including the suffix>", unit/floor text dropped.
SUFFIXES = "AVE|AV|ST|BLVD|DR|RD|PL|CT|PKWY|TER|WAY|HWY|LN|SQ|PLZ|CIR|ROW|EXPY|PARK|CRES|PLAZA|SR|BL|TRL|WALK"
ADDRESS_RE = rf"^(\d+)\s+([NSEW])\s+(.*?\s(?:{SUFFIXES}))\b"
# Streets without a suffix (e.g. BROADWAY): number, direction, first street word.
ADDRESS_FALLBACK_RE = r"^(\d+ [NSEW] [A-Z0-9]+)"


def address_key_sql(expr: str) -> str:
    clean = f"regexp_replace(upper(trim({expr})), '\\s+', ' ', 'g')"
    return (
        f"coalesce(nullif(regexp_extract({clean}, '{ADDRESS_RE}', 1) || ' ' || "
        f"regexp_extract({clean}, '{ADDRESS_RE}', 2) || ' ' || "
        f"regexp_extract({clean}, '{ADDRESS_RE}', 3), '  '), "
        f"nullif(regexp_extract({clean}, '{ADDRESS_FALLBACK_RE}', 1), ''), {clean})"
    )


# Event names lose years, edition numbers and permit ids so the same event matches across years
# ("Suenos 2025", "15th Annual Suenos #868" -> "suenos"). Every expression is lower-cased first.
EDITION_WORDS = (
    "annual|edition|inaugural|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
    "thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth"
)


def event_key_sql(expr: str) -> str:
    out = f"lower(trim(coalesce({expr}, '')))"
    for pattern in (
        r"\(non-exclusive use\)",
        r"#\s*\d+",
        r"\b(19|20)\d{2}\b",
        r"\b\d+(st|nd|rd|th)\b",
        rf"\b({EDITION_WORDS})\b",
        r"\bdate option \d+\b",
    ):
        out = f"regexp_replace({out}, '{pattern}', ' ', 'g')"
    out = f"trim(regexp_replace(regexp_replace({out}, '[^a-z0-9]+', ' ', 'g'), ' +', ' ', 'g'))"
    return f"nullif({out}, '')"


def park_tier_sql(event_type: str = "event_type") -> str:
    """Normalized event tier of a Park District permit/reservation type."""
    t = event_type
    return f"""CASE
        WHEN {t} LIKE 'Permit - Event %' OR {t} LIKE 'Permit - Festival%' THEN 'event'
        WHEN {t} LIKE 'Permit - Corporate Event%' THEN 'corporate'
        WHEN {t} LIKE 'Permit - Promotions%' THEN 'promotions'
        WHEN {t} LIKE '%Commemorative%' THEN 'commemorative'
        WHEN {t} LIKE 'Permit - Picnic%' THEN 'picnic'
        WHEN {t} LIKE 'Permit - Athletic%' THEN 'athletic'
        WHEN {t} LIKE 'Permit - Media%' THEN 'media'
        WHEN {t} IN ('Venue Rental - Wedding', 'Venue Rental - Social') THEN 'venue_social'
        WHEN {t} LIKE 'Venue Rental - %' THEN 'venue_org'
        WHEN {t} LIKE 'Administrative Reservation%' THEN 'admin'
        ELSE 'other' END"""


def park_group_sql(event_type: str = "event_type") -> str:
    """Size group for the real-event tiers ('Event 1' ... 'Event 6 / Festival'); NULL for everything else."""
    t = event_type
    return f"""CASE
        WHEN {t} LIKE 'Permit - Festival%' OR {t} LIKE 'Permit - Event 6%' THEN 'Event 6 / Festival'
        WHEN {t} LIKE 'Permit - Event _ %' THEN 'Event ' || substr({t}, 16, 1)
        WHEN {t} LIKE 'Permit - Corporate Event%' THEN 'Corporate'
        WHEN {t} LIKE 'Permit - Promotions%' THEN 'Promotions'
        WHEN {t} LIKE 'Venue Rental - %' AND {t} NOT IN ('Venue Rental - Wedding', 'Venue Rental - Social')
            THEN 'Venue (civic/corporate/philanthropic)'
        END"""


def hauler_name_sql(expr: str) -> str:
    """Applicant company of a CDOT permit: asterisks (a registration mark) and extra spaces removed."""
    star_free = f"regexp_replace(upper({expr}), '[*]+', ' ', 'g')"
    return f"nullif(trim(regexp_replace({star_free}, ' +', ' ', 'g')), '')"


NON_SOCRATA_SOURCES = ("clerk", "noaa", "hmda", "swdi", "overture")
SOURCE_NAMES = (*(ds.name for ds in DATASETS), *NON_SOCRATA_SOURCES)


def sync(names: list[str] | None = None) -> None:
    unknown = sorted(set(names or []) - set(SOURCE_NAMES))
    if unknown:
        raise SystemExit(f"unknown source(s) {', '.join(unknown)}; choose from: {', '.join(SOURCE_NAMES)}")
    for ds in DATASETS:
        if names and ds.name not in names:
            continue
        print(f"sync {ds.name} ({ds.domain}/{ds.dataset_id})")
        if ds.split_on and ds.split_from:
            for year in range(ds.split_from, date.today().year + 1):
                col = ds.split_on
                span = f"{col} >= '{year}-01-01T00:00:00' AND {col} < '{year + 1}-01-01T00:00:00'"
                where = f"({ds.where}) AND {span}" if ds.where else span
                export_csv(ds.domain, ds.dataset_id, ds.select, where, RAW / ds.name, prefix=f"page-{year}-")
        else:
            export_csv(ds.domain, ds.dataset_id, ds.select, ds.where, RAW / ds.name)
    if not names or "clerk" in names:
        print("sync City Clerk zoning reclassification ordinances")
        clerk.sync(RAW / "clerk")
    if not names or "noaa" in names:
        print("sync noaa storm events")
        noaa.sync(RAW / "noaa")
    if not names or "hmda" in names:
        print("sync hmda home-improvement loans")
        hmda.sync(RAW / "hmda")
    if not names or "swdi" in names:
        print("sync swdi hail detections")
        swdi.sync(RAW / "swdi")
    if not names or "overture" in names:
        print("sync overture places (Chicago metro)")
        overture.sync(RAW / "overture")


def _csv(name: str) -> str:
    return f"read_csv('{RAW / name}/page-*.csv', header=true, all_varchar=true, union_by_name=true)"


def permit_parties_sql(source: str) -> str:
    """One row per named contact slot (1-15) on a permit, with a role and a normalized name key.

    The 15 slots are unnested in one pass over `source`. A UNION ALL of 15 SELECTs read the permit CSVs
    15 times: 5.9 s vs 1.5 s on 854,069 permits with identical rows (docs/22-engineering-baseline.md).
    """
    types = ", ".join(f"contact_{i}_type" for i in range(1, 16))
    names = ", ".join(f"contact_{i}_name" for i in range(1, 16))
    return f"""
        SELECT *,
            CASE
                WHEN role_raw LIKE '%OWNER AS GENERAL%' THEN 'owner_gc'
                WHEN role_raw LIKE '%GENERAL CONTRACTOR%' THEN 'gc'
                WHEN role_raw LIKE '%ELECTRIC%' THEN 'electrical'
                WHEN role_raw LIKE '%PLUMB%' THEN 'plumbing'
                WHEN role_raw LIKE '%VENTILATION%' OR role_raw LIKE '%REFRIGERATION%' THEN 'hvac'
                WHEN role_raw LIKE '%MASON%' THEN 'masonry'
                WHEN role_raw LIKE '%ARCHITECT%' OR role_raw LIKE '%DESIGN PROFESSIONAL%' THEN 'architect'
                WHEN role_raw LIKE '%ENGINEER%' THEN 'engineer'
                WHEN role_raw LIKE '%OWNER%' THEN 'owner'
                WHEN role_raw LIKE '%EXPEDITOR%' THEN 'expediter'
                WHEN role_raw LIKE '%SIGN%' THEN 'sign'
                WHEN role_raw LIKE '%ELEVATOR%' THEN 'elevator'
                WHEN role_raw LIKE '%WRECK%' OR role_raw LIKE '%DEMOLI%' THEN 'wrecking'
                ELSE 'other'
            END AS role,
            -- name key: strip punctuation and common legal suffixes so variants collapse
            trim(regexp_replace(regexp_replace(name_raw, '[^A-Z0-9 ]', ' ', 'g'),
                '\\b(INC|INCORPORATED|LLC|L L C|CO|CORP|CORPORATION|COMPANY|LTD|LP|L P|THE)\\b', ' ', 'g'))
                AS name_key
        FROM (
            SELECT id AS permit_id, CAST(i AS INTEGER) AS slot, upper(trim(types[i])) AS role_raw,
                upper(trim(names[i])) AS name_raw
            FROM (SELECT id, [{types}] AS types, [{names}] AS names FROM {source}) AS s, range(1, 16) AS r(i)
            WHERE names[i] IS NOT NULL AND trim(names[i]) <> ''
        )
    """


def missing_raw() -> list[str]:
    """Raw inputs `build` reads that `sync` has not downloaded yet."""
    wanted = {ds.name: "page-*.csv" for ds in DATASETS}
    wanted |= {
        "noaa": "storms-*.csv",
        "hmda": "hmda-*.csv",
        "swdi": "nx3hail-*.csv",
        "overture": "places-*.parquet",
    }
    return sorted(name for name, pattern in wanted.items() if not list((RAW / name).glob(pattern)))


def build() -> None:
    missing = missing_raw()
    if missing:
        raise SystemExit(
            f"raw data missing for: {', '.join(missing)}; run `uv run python -m engine.warehouse sync` first"
        )
    DATA.mkdir(exist_ok=True)
    tmp = DB_PATH.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    con = duckdb.connect(str(tmp))
    con.execute("SET preserve_insertion_order = false")

    print("build permits")
    con.execute(f"""
        CREATE TABLE permits AS
        WITH src AS (SELECT * FROM {_csv("permits")})
        SELECT
            id,
            permit_ AS permit_no,
            permit_status,
            permit_milestone,
            replace(permit_type, '–', '-') AS permit_type,
            work_type,
            try_cast(application_start_date AS TIMESTAMP)::DATE AS application_date,
            try_cast(issue_date AS TIMESTAMP)::DATE AS issue_date,
            try_cast(processing_time AS INTEGER) AS processing_days,
            try_cast(reported_cost AS DOUBLE) AS reported_cost,
            nullif(list_filter(
                list_transform(string_split(coalesce(pin_list, ''), '|'), lambda x: trim(x)),
                lambda x: length(x) >= 10 AND x NOT LIKE '0000000000%'
            )[1], '') AS pin10,
            {address_key_sql("street_number || ' ' || coalesce(street_direction, '') || ' ' || street_name")}
                AS address_key,
            try_cast(community_area AS INTEGER) AS community_area,
            try_cast(latitude AS DOUBLE) AS lat,
            try_cast(longitude AS DOUBLE) AS lon,
            upper(coalesce(work_description, '')) AS description,
            {
        sql_flags(
            "upper(coalesce(permit_type,'') || ' ' || coalesce(work_type,'') || ' ' || "
            "coalesce(work_description,''))",
            PERMIT_TRADES,
        )
    }
        FROM src
    """)
    con.execute("UPDATE permits SET pin10 = left(pin10, 10)")

    print("build permit_parties")
    con.execute(f"CREATE TABLE permit_parties AS {permit_parties_sql(_csv('permits'))}")
    con.execute("UPDATE permit_parties SET name_key = trim(regexp_replace(name_key, '\\s+', ' ', 'g'))")

    print("build violations")
    con.execute(f"""
        CREATE TABLE violations AS
        SELECT
            id,
            try_cast(violation_date AS TIMESTAMP)::DATE AS violation_date,
            violation_code,
            violation_status,
            try_cast(violation_status_date AS TIMESTAMP)::DATE AS status_date,
            upper(coalesce(violation_description, '')) AS description,
            inspection_category,
            department_bureau,
            {address_key_sql("address")} AS address_key,
            property_group,
            try_cast(latitude AS DOUBLE) AS lat,
            try_cast(longitude AS DOUBLE) AS lon,
            {sql_flags("upper(coalesce(violation_description,''))", VIOLATION_TRADES)}
        FROM {_csv("violations")}
    """)

    print("build sales")
    con.execute(f"""
        CREATE TABLE sales AS
        SELECT
            lpad(pin, 14, '0') AS pin,
            left(lpad(pin, 14, '0'), 10) AS pin10,
            try_cast(sale_date AS TIMESTAMP)::DATE AS sale_date,
            try_cast(sale_price AS DOUBLE) AS sale_price,
            class,
            left(class, 1) AS major_class,
            deed_type,
            nullif(trim(doc_no), '') AS doc_no,
            buyer_name,
            seller_name,
            is_multisale = 'true' AS is_multisale,
            (sale_filter_same_sale_within_365 = 'true' OR sale_filter_less_than_10k = 'true'
                OR sale_filter_deed_type = 'true') AS filtered_out
        FROM {_csv("sales")}
    """)

    print("build ptax_transfers")
    con.execute(ptax.build_sql(f"{RAW / 'ptax_transfers'}/page-*.csv"))

    print("build food_licenses")
    con.execute(f"""
        CREATE TABLE food_licenses AS
        SELECT
            license_id, account_number, legal_name, doing_business_as_name AS dba,
            {address_key_sql("address")} AS address_key,
            try_cast(application_created_date AS TIMESTAMP)::DATE AS application_date,
            try_cast(date_issued AS TIMESTAMP)::DATE AS issue_date,
            try_cast(license_start_date AS TIMESTAMP)::DATE AS start_date
        FROM {_csv("food_licenses")}
    """)

    print("build biz_license_history")
    # Address ranges keep their first number; home-based licenses carry a redacted address.
    lic_address_key = address_key_sql(r"regexp_replace(address, '^(\d+)-\d+', '\1')")
    con.execute(f"""
        CREATE TABLE biz_license_history AS
        SELECT try_cast(id AS VARCHAR) AS row_id, license_id, account_number,
            try_cast(site_number AS INTEGER) AS site_number,
            legal_name, doing_business_as_name AS dba, address,
            CASE WHEN address LIKE '%REDACTED%' THEN NULL ELSE {lic_address_key} END AS address_key,
            zip_code AS zip, try_cast(community_area AS INTEGER) AS community_area,
            try_cast(license_code AS INTEGER) AS license_code, license_description, business_activity,
            application_type,
            try_cast(application_created_date AS TIMESTAMP)::DATE AS application_date,
            try_cast(license_start_date AS TIMESTAMP)::DATE AS start_date,
            try_cast(expiration_date AS TIMESTAMP)::DATE AS expiration_date,
            try_cast(date_issued AS TIMESTAMP)::DATE AS issue_date,
            license_status,
            try_cast(license_status_change_date AS TIMESTAMP)::DATE AS status_change_date,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("biz_license_history")}
    """)

    print("build food_inspections")
    # Address ranges ("5242-5244 W NORTH AVE") keep their first number so they parse like every other source.
    insp_address_key = address_key_sql(r"regexp_replace(address, '^(\d+)-\d+', '\1')")
    con.execute(f"""
        CREATE TABLE food_inspections AS
        WITH src AS (
            SELECT inspection_id, dba_name, license_, facility_type, risk, address,
                try_cast(inspection_date AS TIMESTAMP)::DATE AS inspection_date,
                inspection_type, results, upper(coalesce(violations, '')) AS violations,
                try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
            FROM {_csv("food_inspections")}
        )
        SELECT
            try_cast(inspection_id AS BIGINT) AS inspection_id,
            dba_name AS dba,
            try_cast(license_ AS BIGINT) AS license_no,
            facility_type, risk,
            {insp_address_key} AS address_key,
            inspection_date, inspection_type, results, violations, lat, lon,
            {sql_flags(food_text_sql("violations"), FOOD_VIOLATION_FLAGS, prefix="f_")}
        FROM src
        WHERE inspection_date IS NOT NULL
        QUALIFY row_number() OVER (
            PARTITION BY inspection_id ORDER BY inspection_date, results, dba, violations) = 1
    """)

    print("build parcels")
    con.execute(f"""
        CREATE TABLE parcels AS
        SELECT pin10,
            arg_max(prop_address_full, pin) AS address,
            {address_key_sql("arg_max(prop_address_full, pin)")} AS address_key,
            arg_max(prop_address_zipcode_1, pin) AS zip,
            arg_max(owner_address_name, pin) AS owner_name,
            arg_max(owner_address_full || ', ' || coalesce(owner_address_city_name, '') || ' '
                    || coalesce(owner_address_state, '') || ' ' || coalesce(owner_address_zipcode_1, ''), pin)
                AS owner_mailing,
            -- Tax-bill name and address; often a manager or agent of the owner.
            arg_max(mail_address_name, pin) AS mail_name,
            arg_max(mail_address_full || ', ' || coalesce(mail_address_city_name, '') || ' '
                    || coalesce(mail_address_state, '') || ' ' || coalesce(mail_address_zipcode_1, ''), pin)
                AS mail_mailing,
            count(*) AS units
        FROM {_csv("parcel_addresses")}
        WHERE pin10 IS NOT NULL
        GROUP BY pin10
    """)

    print("build community_areas")
    con.execute(f"""
        CREATE TABLE community_areas AS
        SELECT try_cast(area_numbe AS INTEGER) AS community_area,
            array_to_string(list_transform(string_split(lower(community), ' '),
                lambda w: upper(w[1]) || w[2:]), ' ') AS name,
            the_geom AS geom_wkt
        FROM {_csv("community_areas")}
    """)

    print("build sr311")
    con.execute(f"""
        CREATE TABLE sr311 AS
        SELECT sr_number, sr_type, status,
            try_cast(created_date AS TIMESTAMP)::DATE AS created_date,
            try_cast(closed_date AS TIMESTAMP)::DATE AS closed_date,
            {address_key_sql("street_address")} AS address_key,
            zip_code, try_cast(community_area AS INTEGER) AS community_area,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon,
            coalesce(duplicate, 'false') = 'true' AS duplicate
        FROM {_csv("sr311")}
    """)

    print("build benchmarking")
    con.execute(f"""
        CREATE TABLE benchmarking AS
        SELECT try_cast(data_year AS INTEGER) AS data_year, id AS building_id, property_name,
            {address_key_sql("address")} AS address_key, address, community_area, primary_property_type,
            try_cast(gross_floor_area_buildings_sq_ft AS DOUBLE) AS floor_area,
            try_cast(year_built AS INTEGER) AS year_built,
            try_cast(energy_star_score AS DOUBLE) AS energy_star_score,
            try_cast(site_eui_kbtu_sq_ft AS DOUBLE) AS site_eui,
            try_cast(chicago_energy_rating AS DOUBLE) AS energy_rating,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("benchmarking")}
    """)

    print("build res_chars")
    con.execute(f"""
        CREATE TABLE res_chars AS
        SELECT left(lpad(pin, 14, '0'), 10) AS pin10,
            first(class ORDER BY pin, class NULLS LAST) AS class,
            min(try_cast(try_cast(char_yrblt AS DOUBLE) AS INTEGER)) AS year_built,
            sum(try_cast(char_bldg_sf AS DOUBLE)) AS bldg_sf,
            first(char_type_resd ORDER BY pin, char_type_resd NULLS LAST) AS type_resd,
            first(char_ext_wall ORDER BY pin, char_ext_wall NULLS LAST) AS ext_wall,
            first(char_roof_cnst ORDER BY pin, char_roof_cnst NULLS LAST) AS roof,
            first(char_air ORDER BY pin, char_air NULLS LAST) AS air,
            first(char_heat ORDER BY pin, char_heat NULLS LAST) AS heat,
            first(char_bsmt ORDER BY pin, char_bsmt NULLS LAST) AS basement,
            first(char_repair_cnd ORDER BY pin, char_repair_cnd NULLS LAST) AS repair_condition,
            first(char_porch ORDER BY pin, char_porch NULLS LAST) AS porch,
            first(char_use ORDER BY pin, char_use NULLS LAST) AS use,
            first(char_apts ORDER BY pin, char_apts NULLS LAST) AS apts
        FROM {_csv("res_chars")}
        GROUP BY 1
    """)

    print("build storms")
    con.execute(f"""
        CREATE TABLE storms AS
        SELECT event_id, strptime(begin_date_time, '%d-%b-%y %H:%M:%S')::DATE AS event_date, event_type,
            try_cast(magnitude AS DOUBLE) AS magnitude, try_cast(lat AS DOUBLE) AS lat,
            try_cast(lon AS DOUBLE) AS lon, location, damage_property
        FROM read_csv('{RAW / "noaa"}/storms-*.csv', header=true, all_varchar=true, union_by_name=true)
    """)

    print("build tracts")
    con.execute(f"""
        CREATE TABLE tracts AS
        SELECT 2010 AS vintage, geoid10 AS geoid, try_cast(commarea AS INTEGER) AS community_area,
            the_geom AS geom_wkt FROM {_csv("tracts_2010")}
        UNION ALL
        SELECT 2020, tract_fips || tract_ce, try_cast(commarea AS INTEGER), the_geom
        FROM {_csv("tracts_2020")}
    """)

    print("build hmda_home_improvement")
    con.execute(f"""
        CREATE TABLE hmda_home_improvement AS
        SELECT try_cast(activity_year AS INTEGER) AS year, census_tract AS tract,
            try_cast(loan_amount AS DOUBLE) AS loan_amount, occupancy_type, total_units,
            "open-end_line_of_credit" AS open_end, business_or_commercial_purpose AS business_purpose,
            lien_status, try_cast(income AS DOUBLE) AS income_k, derived_dwelling_category AS dwelling
        FROM read_csv('{RAW / "hmda"}/hmda-*.csv', header=true, all_varchar=true, union_by_name=true)
        WHERE census_tract IS NOT NULL AND census_tract <> 'NA'
    """)

    print("build hail_cells")
    con.execute(f"""
        CREATE TABLE hail_cells AS
        SELECT strptime(ztime, '%Y-%m-%dT%H:%M:%SZ') AS ts,
            (strptime(ztime, '%Y-%m-%dT%H:%M:%SZ') - INTERVAL 6 HOUR)::DATE AS local_date,
            wsr_id AS radar, cell_id,
            try_cast(prob AS INTEGER) AS prob, try_cast(sevprob AS INTEGER) AS sevprob,
            try_cast(maxsize AS DOUBLE) AS max_size_in,
            try_cast(lat AS DOUBLE) AS lat, try_cast(lon AS DOUBLE) AS lon
        FROM read_csv('{RAW / "swdi"}/nx3hail-*.csv', header=true, all_varchar=true, union_by_name=true)
    """)

    print("build places")
    chi_lat0, chi_lat1, chi_lon0, chi_lon1 = overture.CHICAGO_BBOX
    con.execute(f"""
        CREATE TABLE places AS
        SELECT id, name, category, categories, phones, websites, emails, socials, address, locality, postcode,
            region, confidence, status, lat, lon,
            lat BETWEEN {chi_lat0} AND {chi_lat1} AND lon BETWEEN {chi_lon0} AND {chi_lon1}
                AND (upper(locality) = 'CHICAGO' OR (locality IS NULL AND postcode LIKE '606%'))
                AS in_chicago,
            release
        FROM read_parquet('{RAW / "overture"}/places-*.parquet')
    """)

    print("build biz_licenses")
    con.execute(f"""
        CREATE TABLE biz_licenses AS
        SELECT license_id, account_number, try_cast(site_number AS INTEGER) AS site_number,
            legal_name, doing_business_as_name AS dba, address, {address_key_sql("address")} AS address_key,
            zip_code AS zip, try_cast(community_area AS INTEGER) AS community_area,
            license_description, business_activity, license_status,
            try_cast(expiration_date AS TIMESTAMP)::DATE AS expiration_date,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("biz_licenses")}
    """)

    print("build adu_preapprovals")
    con.execute(f"""
        CREATE TABLE adu_preapprovals AS
        SELECT id AS adu_id,
            try_cast(submission_date AS TIMESTAMP)::DATE AS submitted_date,
            try_cast(action_date AS TIMESTAMP)::DATE AS action_date,
            status,
            {address_key_sql("address")} AS address_key, address,
            try_cast(ward AS INTEGER) AS ward, zoning,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon,
            try_cast(coach_house AS BOOLEAN) AS coach_house,
            try_cast(conversion_unit AS BOOLEAN) AS conversion_unit,
            try_cast(principal_building_built_year AS INTEGER) AS year_built,
            try_cast(dwelling_units_in_lot AS INTEGER) AS units_on_lot,
            try_cast(max_number_of_adu_allowed AS INTEGER) AS max_adus,
            try_cast(adu_applying_for AS INTEGER) AS adus_applied
        FROM {_csv("adu_preapprovals")}
        WHERE try_cast(submission_date AS TIMESTAMP) IS NOT NULL
    """)

    print("build zoning_districts")
    con.execute(f"""
        CREATE TABLE zoning_districts AS
        SELECT try_cast(zoning_id AS INTEGER) AS zoning_id, zone_class,
            try_cast(zone_type AS INTEGER) AS zone_type,
            upper(nullif(trim(ordinance), '')) AS app_no,
            try_cast(try_cast(ordinance_1 AS TIMESTAMP) AS DATE) AS ordinance_date,
            nullif(trim(clerk_docn), '') AS clerk_docn,
            try_cast(try_cast(create_dat AS TIMESTAMP) AS DATE) AS created,
            try_cast(shape_area AS DOUBLE) AS area,
            try_cast(pd_num AS INTEGER) AS pd_num
        FROM {_csv("zoning_districts")}
    """)

    zoning_json = clerk.write_flat(RAW / "clerk") if (RAW / "clerk" / "list").exists() else None
    if zoning_json:
        print("build zoning_changes")
        con.execute(f"""
            CREATE TABLE zoning_changes AS
            SELECT matter_id, record_no, file_year, title,
                try_cast(intro_date AS DATE) AS intro_date,
                try_cast(final_action_date AS DATE) AS final_action_date,
                status, sub_status,
                sub_status IN ('Passed', 'Passed as Substitute') AS passed,
                CASE WHEN sub_status IN ('Passed', 'Passed as Substitute')
                     THEN try_cast(final_action_date AS DATE) END AS passed_date,
                sponsor, committee, map_no, app_no, type1, planned_development, from_district, to_district,
                addr_idx::INTEGER AS addr_idx, try_cast(addr_num AS INTEGER) AS addr_num,
                try_cast(addr_num_to AS INTEGER) AS addr_num_to, addr_dir, addr_street,
                CASE WHEN addr_text IS NULL THEN NULL ELSE {address_key_sql("addr_text")} END AS address_key
            FROM read_json('{zoning_json}', format='newline_delimited', sample_size=-1,
                columns={{matter_id: 'VARCHAR', record_no: 'VARCHAR', file_year: 'INTEGER', title: 'VARCHAR',
                    intro_date: 'VARCHAR', final_action_date: 'VARCHAR', status: 'VARCHAR',
                    sub_status: 'VARCHAR', legacy_status: 'VARCHAR', sponsor: 'VARCHAR',
                    committee: 'VARCHAR', map_no: 'VARCHAR', app_no: 'VARCHAR', type1: 'BOOLEAN',
                    planned_development: 'BOOLEAN', from_district: 'VARCHAR', to_district: 'VARCHAR',
                    addr_idx: 'INTEGER', addr_num: 'INTEGER', addr_num_to: 'INTEGER', addr_dir: 'VARCHAR',
                    addr_street: 'VARCHAR', addr_text: 'VARCHAR'}})
        """)

    print("build park_events")
    # Names of private requestors are never downloaded; descriptions can still contain a person's name
    # (birthday parties, photo shoots), so only the normalized key is kept, and only for the real-event tiers.
    con.execute(f"""
        CREATE TABLE park_events AS
        WITH src AS (
            SELECT nullif(nullif(trim(organization), '--'), '') AS organization,
                try_cast(try_cast(park_number AS DOUBLE) AS INTEGER) AS park_no,
                park_facility_name AS park_name,
                try_cast(reservation_start_date AS TIMESTAMP)::DATE AS start_date,
                try_cast(reservation_end_date AS TIMESTAMP)::DATE AS end_date,
                event_type, {park_tier_sql()} AS tier, {park_group_sql()} AS grp,
                event_description, permit_status AS status,
                try_cast(left(":created_at", 10) AS DATE) AS listed_date
            FROM {_csv("park_events")}
        )
        SELECT organization, park_no, park_name, start_date, end_date, event_type, tier, grp,
            grp IS NOT NULL AS is_real,
            CASE WHEN grp IS NOT NULL OR event_type IN ('Venue Rental - Wedding', 'Venue Rental - Social') THEN
                coalesce({event_key_sql("event_description")}, {event_key_sql("organization")},
                    {event_key_sql("park_name")})
            END AS event_key,
            status,
            status IN ('Approved', 'Completed', 'Issued') AS is_held,
            status IN ('Approved', 'Completed', 'Issued', 'Waiting Decision', 'Tentative', 'On Hold') AS is_open,
            listed_date
        FROM src
        WHERE start_date IS NOT NULL
    """)

    print("build dumpster_permits")
    con.execute(f"""
        CREATE TABLE dumpster_permits AS
        SELECT uniquekey AS row_id, applicationnumber AS permit_no, applicationstatus AS status,
            currentmilestone AS milestone,
            try_cast(applicationstartdate AS TIMESTAMP)::DATE AS start_date,
            try_cast(applicationenddate AS TIMESTAMP)::DATE AS end_date,
            try_cast(applicationprocesseddate AS TIMESTAMP)::DATE AS processed_date,
            try_cast(applicationissueddate AS TIMESTAMP)::DATE AS issue_date,
            {
        address_key_sql(
            "coalesce(streetnumberfrom, '') || ' ' || coalesce(direction, '') || ' ' || "
            "coalesce(streetname, '') || ' ' || coalesce(suffix, '')"
        )
    } AS address_key,
            placement, try_cast(ward AS INTEGER) AS ward,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon,
            try_cast(totalfees AS DOUBLE) AS fees,
            CASE WHEN nullif(trim(primarycontactfirst), '') IS NULL
                 THEN {hauler_name_sql("primarycontactlast")} END AS hauler,
            nullif(trim(primarycontactfirst), '') IS NOT NULL AS applicant_is_person,
            upper(coalesce(comments, '')) LIKE '%SWEEP%' AS purpose_sweep
        FROM {_csv("cdot_dumpsters")}
        WHERE try_cast(applicationstartdate AS TIMESTAMP) IS NOT NULL AND streetname IS NOT NULL
    """)

    print("build street_events")
    # Until 2015-11 CDOT put the old permit number in the project name: digit-only names are no key.
    con.execute(f"""
        CREATE TABLE street_events AS
        SELECT uniquekey AS row_id, applicationnumber AS permit_no, worktype, applicationstatus AS status,
            currentmilestone AS milestone,
            try_cast(applicationstartdate AS TIMESTAMP)::DATE AS start_date,
            try_cast(applicationenddate AS TIMESTAMP)::DATE AS end_date,
            try_cast(applicationprocesseddate AS TIMESTAMP)::DATE AS processed_date,
            try_cast(applicationissueddate AS TIMESTAMP)::DATE AS issue_date,
            nullif(regexp_replace({event_key_sql("applicationname")}, '^[0-9 ]+$', ''), '') AS event_key,
            CASE WHEN nullif(trim(primarycontactfirst), '') IS NULL
                 THEN {hauler_name_sql("primarycontactlast")} END AS applicant_org,
            nullif(trim(primarycontactfirst), '') IS NOT NULL AS applicant_is_person,
            {
        address_key_sql(
            "coalesce(streetnumberfrom, '') || ' ' || coalesce(direction, '') || ' ' || "
            "coalesce(streetname, '') || ' ' || coalesce(suffix, '')"
        )
    } AS address_key,
            streetclosure AS closure, try_cast(ward AS INTEGER) AS ward,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("cdot_events")}
        WHERE try_cast(applicationstartdate AS TIMESTAMP) IS NOT NULL
    """)

    print("build block_party_hosts")
    con.execute(f"""
        CREATE TABLE block_party_hosts AS
        SELECT applicationnumber AS permit_no, applicationstatus AS status,
            try_cast(applicationstartdate AS TIMESTAMP)::DATE AS start_date,
            try_cast(applicationenddate AS TIMESTAMP)::DATE AS end_date,
            try_cast(applicationprocesseddate AS TIMESTAMP)::DATE AS processed_date,
            try_cast(applicationissueddate AS TIMESTAMP)::DATE AS issue_date,
            applicationname AS event_name,
            nullif(trim(coalesce(primarycontactfirst, '') || ' ' || coalesce(primarycontactlast, '')), '')
                AS host_name,
            nullif(trim(coalesce(primarycontactstreet, '') || ' ' || coalesce(primarycontactstreet2, '')), '')
                AS host_street,
            primarycontactcity AS host_city, primarycontactstate AS host_state,
            left(primarycontactzip, 5) AS host_zip,
            {
        address_key_sql(
            "coalesce(streetnumberfrom, '') || ' ' || coalesce(direction, '') || ' ' || "
            "coalesce(streetname, '') || ' ' || coalesce(suffix, '')"
        )
    } AS block_key,
            trim(coalesce(streetnumberfrom, '') || '-' || coalesce(streetnumberto, '') || ' '
                || coalesce(direction, '') || ' ' || coalesce(streetname, '') || ' ' || coalesce(suffix, ''))
                AS block,
            try_cast(ward AS INTEGER) AS ward,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("block_party_hosts")}
        WHERE try_cast(applicationstartdate AS TIMESTAMP) IS NOT NULL
    """)

    print("build ward_offices")
    con.execute(f"""
        CREATE TABLE ward_offices AS
        SELECT try_cast(ward AS INTEGER) AS ward, alderman, address, zipcode, ward_phone AS phone,
            lower(email) AS email, website
        FROM {_csv("ward_offices")}
    """)

    print("build biz_owners")
    con.execute(f"""
        CREATE TABLE biz_owners AS
        SELECT account_number, doing_business_as_name AS dba,
            nullif(trim(owner_first_name), '') AS first_name,
            nullif(trim(owner_middle_initial), '') AS middle,
            nullif(trim(owner_last_name), '') AS last_name, nullif(trim(owner_name_suffix), '') AS suffix,
            nullif(trim(owner_name), '') AS entity_name, nullif(trim(owner_title), '') AS title
        FROM {_csv("biz_owners")}
    """)

    print("build contact registries and scofflaws")
    con.execute(f"""
        CREATE TABLE foreclosed_rentals AS
        SELECT id AS registration_id, property_address, {address_key_sql("property_address")} AS address_key,
            try_cast(submission_date AS TIMESTAMP)::DATE AS submitted_date, owner_name,
            nullif(trim(owner_management_agent_name), '') AS manager_name,
            nullif(trim(owner_notices_agent_name), '') AS agent_name,
            nullif(trim(owner_notices_agent_phone), '') AS agent_phone,
            nullif(lower(trim(owner_notices_agent_email)), '') AS agent_email
        FROM {_csv("foreclosed_rentals")}
    """)
    con.execute(f"""
        CREATE TABLE contractor_registry AS
        SELECT 'cdb_vendors' AS registry, vendor_id AS registry_id, vendor_name AS name, city, state,
            left(zip_code, 5) AS zip, nullif(trim(phone_number), '') AS phone, NULL AS email,
            try_cast(expiration_date AS TIMESTAMP)::DATE AS expires, trades AS detail
        FROM {_csv("cdb_vendors")}
        UNION ALL
        SELECT 'idph_lead_contractors', contractoridno, contractorname, city, state, NULL,
            nullif(trim(phone), ''), NULL, try_cast(cepxiredate AS TIMESTAMP)::DATE, NULL
        FROM {_csv("idph_lead_contractors")}
        UNION ALL
        SELECT 'idph_asbestos_contractors', contractor_id_numb, contractor_name, city, state, left(zip, 5),
            nullif(trim(phone), ''), nullif(lower(trim(email)), ''),
            try_cast(cert_expiration_date AS TIMESTAMP)::DATE, NULL
        FROM {_csv("idph_asbestos_contractors")}
    """)
    con.execute(f"""
        CREATE TABLE scofflaws AS
        WITH src AS (SELECT * FROM {_csv("scofflaws")})
        SELECT record_id, defendant_owner, case_no, building_listed, owner_listed, community_area,
            {address_key_sql("addr")} AS address_key, addr AS address
        FROM (
            SELECT record_id, defendant_owner, circuit_court_case_number AS case_no,
                try_cast(building_list_date AS TIMESTAMP)::DATE AS building_listed,
                try_cast(owner_list_date AS TIMESTAMP)::DATE AS owner_listed,
                try_cast(community_area_number AS INTEGER) AS community_area,
                unnest([address, secondary_address, tertiary_address]) AS addr
            FROM src
        ) WHERE nullif(trim(addr), '') IS NOT NULL
    """)

    for t in (
        "foreclosed_rentals",
        "contractor_registry",
        "scofflaws",
        "permits",
        "permit_parties",
        "violations",
        "sales",
        "ptax_transfers",
        "food_licenses",
        "biz_license_history",
        "food_inspections",
        "parcels",
        "community_areas",
        "sr311",
        "benchmarking",
        "res_chars",
        "storms",
        "tracts",
        "hmda_home_improvement",
        "hail_cells",
        "places",
        "biz_licenses",
        "biz_owners",
        "adu_preapprovals",
        "zoning_districts",
        "park_events",
        "dumpster_permits",
        "street_events",
        "block_party_hosts",
        "ward_offices",
        *(["zoning_changes"] if zoning_json else []),
    ):
        n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {n:,} rows")
    con.close()
    shutil.move(tmp, DB_PATH)
    print(f"wrote {DB_PATH}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["sync", "build"])
    ap.add_argument("--only", nargs="*", help="sources to sync (default: all)")
    args = ap.parse_args()
    if args.command == "sync":
        sync(args.only)
    else:
        build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
