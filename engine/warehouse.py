"""Local analytical warehouse of Chicago / Cook County public records.

    uv run python -m engine.warehouse sync     # download raw CSV pages (resumable)
    uv run python -m engine.warehouse build    # (re)build normalized tables in data/warehouse.duckdb
    uv run python -m engine.warehouse sync --only overture biz_licenses biz_owners   # free contact sources
    uv run python -m engine.warehouse sync --only clerk adu_preapprovals zoning_districts   # round 5 sources

Raw pages are kept under data/raw/<dataset>/ so tables can be rebuilt without re-downloading.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import duckdb

from engine.classify.trades import PERMIT_TRADES, VIOLATION_TRADES, sql_flags
from engine.collect import clerk, hmda, noaa, overture, ptax, swdi
from engine.collect.http import request_stats, reset_request_stats
from engine.collect.socrata import export_csv
from engine.db import DATA, RAW, WAREHOUSE
from engine.pipeline import (
    FileHashes,
    chicago_now,
    digest,
    file_stat,
    load_manifest,
    save_manifest,
    write_metrics,
)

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


def _dir_size(path: Path) -> dict:
    files = [p for p in path.rglob("*") if p.is_file()] if path.exists() else []
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def _http_totals() -> dict:
    hosts = request_stats().values()
    return {
        k: round(sum(h[k] for h in hosts), 3)
        for k in ("requests", "ok", "retries", "failed", "bytes", "seconds")
    }


def _sync_dataset(ds: Dataset, pages: list[dict]) -> None:
    if ds.split_on and ds.split_from:
        for year in range(ds.split_from, date.today().year + 1):
            col = ds.split_on
            span = f"{col} >= '{year}-01-01T00:00:00' AND {col} < '{year + 1}-01-01T00:00:00'"
            where = f"({ds.where}) AND {span}" if ds.where else span
            export_csv(
                ds.domain,
                ds.dataset_id,
                ds.select,
                where,
                RAW / ds.name,
                prefix=f"page-{year}-",
                page_log=pages,
            )
    else:
        export_csv(ds.domain, ds.dataset_id, ds.select, ds.where, RAW / ds.name, page_log=pages)


def sync(names: list[str] | None = None) -> Path:
    """Download raw pages, then write data/metrics/warehouse-sync-<time>.json: per source seconds, HTTP requests
    and bytes, files and bytes on disk, and per downloaded Socrata page its offset, rows, bytes and seconds."""
    unknown = sorted(set(names or []) - set(SOURCE_NAMES))
    if unknown:
        raise SystemExit(f"unknown source(s) {', '.join(unknown)}; choose from: {', '.join(SOURCE_NAMES)}")
    started = chicago_now()
    t_start = time.monotonic()
    reset_request_stats()
    jobs: list[tuple[str, str, object]] = [
        (ds.name, f"{ds.domain}/{ds.dataset_id}", ds) for ds in DATASETS if not names or ds.name in names
    ]
    others = {
        "clerk": ("City Clerk zoning reclassification ordinances", clerk.sync),
        "noaa": ("noaa storm events", noaa.sync),
        "hmda": ("hmda home-improvement loans", hmda.sync),
        "swdi": ("swdi hail detections", swdi.sync),
        "overture": ("overture places (Chicago metro)", overture.sync),
    }
    jobs += [(name, label, fn) for name, (label, fn) in others.items() if not names or name in names]
    sources: dict[str, dict] = {}
    failure: Exception | None = None
    for name, label, job in jobs:
        print(f"sync {name} ({label})" if isinstance(job, Dataset) else f"sync {label}")
        before, http0, t0 = _dir_size(RAW / name), _http_totals(), time.monotonic()
        pages: list[dict] = []
        try:
            if isinstance(job, Dataset):
                _sync_dataset(job, pages)
            else:
                job(RAW / name)
        except Exception as exc:
            failure = exc
        http1, after = _http_totals(), _dir_size(RAW / name)
        sources[name] = {
            "seconds": round(time.monotonic() - t0, 3),
            "http": {k: round(http1[k] - http0[k], 3) for k in http1},
            "files_before": before["files"],
            "files": after["files"],
            "bytes": after["bytes"],
        }
        if isinstance(job, Dataset):
            sources[name]["pages_downloaded"] = pages
        if failure is not None:
            sources[name]["error"] = type(failure).__name__
            break
    path = write_metrics(
        "warehouse-sync",
        {
            "started_at": started.isoformat(timespec="seconds"),
            "wall_seconds": round(time.monotonic() - t_start, 3),
            "only": names or None,
            "failed_source": next((n for n, s in sources.items() if "error" in s), None),
            "sources": sources,
            "http_totals": _http_totals(),
            "http_by_host": request_stats(),
        },
        now=started,
    )
    print(f"sync metrics {path}")
    if failure is not None:
        raise failure
    return path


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


@dataclass(frozen=True)
class BuildStep:
    """One warehouse table: the statements that create it from raw files under data/raw."""

    table: str
    sql: tuple[str, ...]

    def inputs(self) -> list[str]:
        """Raw file globs the statements read, taken from their read_csv/read_parquet/read_json calls."""
        return sorted({m for sql in self.sql for m in READ_PATH_RE.findall(sql)})


TABLE_REF_RE = re.compile(r"\b(?:FROM|JOIN)\s+(\w+)", re.IGNORECASE)
READ_PATH_RE = re.compile(r"read_(?:csv|parquet|json)\('([^']+)'")


def build_steps(zoning_json: Path | None = None) -> list[BuildStep]:
    """Every warehouse table as one step, in build order. Building SQL text only; nothing runs here."""
    steps: list[BuildStep] = []

    def add(table: str, *sql: str) -> None:
        steps.append(BuildStep(table, sql))

    add(
        "permits",
        f"""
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
    """,
        "UPDATE permits SET pin10 = left(pin10, 10)",
    )

    add(
        "permit_parties",
        f"CREATE TABLE permit_parties AS {permit_parties_sql(_csv('permits'))}",
        "UPDATE permit_parties SET name_key = trim(regexp_replace(name_key, '\\s+', ' ', 'g'))",
    )

    add(
        "violations",
        f"""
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
    """,
    )

    add(
        "sales",
        f"""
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
    """,
    )

    add("ptax_transfers", ptax.build_sql(f"{RAW / 'ptax_transfers'}/page-*.csv"))

    add(
        "food_licenses",
        f"""
        CREATE TABLE food_licenses AS
        SELECT
            license_id, account_number, legal_name, doing_business_as_name AS dba,
            {address_key_sql("address")} AS address_key,
            try_cast(application_created_date AS TIMESTAMP)::DATE AS application_date,
            try_cast(date_issued AS TIMESTAMP)::DATE AS issue_date,
            try_cast(license_start_date AS TIMESTAMP)::DATE AS start_date
        FROM {_csv("food_licenses")}
    """,
    )

    # Address ranges keep their first number; home-based licenses carry a redacted address.
    lic_address_key = address_key_sql(r"regexp_replace(address, '^(\d+)-\d+', '\1')")
    add(
        "biz_license_history",
        f"""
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
    """,
    )

    # Address ranges ("5242-5244 W NORTH AVE") keep their first number so they parse like every other source.
    insp_address_key = address_key_sql(r"regexp_replace(address, '^(\d+)-\d+', '\1')")
    add(
        "food_inspections",
        f"""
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
    """,
    )

    add(
        "parcels",
        f"""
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
    """,
    )

    add(
        "community_areas",
        f"""
        CREATE TABLE community_areas AS
        SELECT try_cast(area_numbe AS INTEGER) AS community_area,
            array_to_string(list_transform(string_split(lower(community), ' '),
                lambda w: upper(w[1]) || w[2:]), ' ') AS name,
            the_geom AS geom_wkt
        FROM {_csv("community_areas")}
    """,
    )

    add(
        "sr311",
        f"""
        CREATE TABLE sr311 AS
        SELECT sr_number, sr_type, status,
            try_cast(created_date AS TIMESTAMP)::DATE AS created_date,
            try_cast(closed_date AS TIMESTAMP)::DATE AS closed_date,
            {address_key_sql("street_address")} AS address_key,
            zip_code, try_cast(community_area AS INTEGER) AS community_area,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon,
            coalesce(duplicate, 'false') = 'true' AS duplicate
        FROM {_csv("sr311")}
    """,
    )

    add(
        "benchmarking",
        f"""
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
    """,
    )

    add(
        "res_chars",
        f"""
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
    """,
    )

    add(
        "storms",
        f"""
        CREATE TABLE storms AS
        SELECT event_id, strptime(begin_date_time, '%d-%b-%y %H:%M:%S')::DATE AS event_date, event_type,
            try_cast(magnitude AS DOUBLE) AS magnitude, try_cast(lat AS DOUBLE) AS lat,
            try_cast(lon AS DOUBLE) AS lon, location, damage_property
        FROM read_csv('{RAW / "noaa"}/storms-*.csv', header=true, all_varchar=true, union_by_name=true)
    """,
    )

    add(
        "tracts",
        f"""
        CREATE TABLE tracts AS
        SELECT 2010 AS vintage, geoid10 AS geoid, try_cast(commarea AS INTEGER) AS community_area,
            the_geom AS geom_wkt FROM {_csv("tracts_2010")}
        UNION ALL
        SELECT 2020, tract_fips || tract_ce, try_cast(commarea AS INTEGER), the_geom
        FROM {_csv("tracts_2020")}
    """,
    )

    add(
        "hmda_home_improvement",
        f"""
        CREATE TABLE hmda_home_improvement AS
        SELECT try_cast(activity_year AS INTEGER) AS year, census_tract AS tract,
            try_cast(loan_amount AS DOUBLE) AS loan_amount, occupancy_type, total_units,
            "open-end_line_of_credit" AS open_end, business_or_commercial_purpose AS business_purpose,
            lien_status, try_cast(income AS DOUBLE) AS income_k, derived_dwelling_category AS dwelling
        FROM read_csv('{RAW / "hmda"}/hmda-*.csv', header=true, all_varchar=true, union_by_name=true)
        WHERE census_tract IS NOT NULL AND census_tract <> 'NA'
    """,
    )

    add(
        "hail_cells",
        f"""
        CREATE TABLE hail_cells AS
        SELECT strptime(ztime, '%Y-%m-%dT%H:%M:%SZ') AS ts,
            (strptime(ztime, '%Y-%m-%dT%H:%M:%SZ') - INTERVAL 6 HOUR)::DATE AS local_date,
            wsr_id AS radar, cell_id,
            try_cast(prob AS INTEGER) AS prob, try_cast(sevprob AS INTEGER) AS sevprob,
            try_cast(maxsize AS DOUBLE) AS max_size_in,
            try_cast(lat AS DOUBLE) AS lat, try_cast(lon AS DOUBLE) AS lon
        FROM read_csv('{RAW / "swdi"}/nx3hail-*.csv', header=true, all_varchar=true, union_by_name=true)
    """,
    )

    chi_lat0, chi_lat1, chi_lon0, chi_lon1 = overture.CHICAGO_BBOX
    add(
        "places",
        f"""
        CREATE TABLE places AS
        SELECT id, name, category, categories, phones, websites, emails, socials, address, locality, postcode,
            region, confidence, status, lat, lon,
            lat BETWEEN {chi_lat0} AND {chi_lat1} AND lon BETWEEN {chi_lon0} AND {chi_lon1}
                AND (upper(locality) = 'CHICAGO' OR (locality IS NULL AND postcode LIKE '606%'))
                AS in_chicago,
            release
        FROM read_parquet('{RAW / "overture"}/places-*.parquet')
    """,
    )

    add(
        "biz_licenses",
        f"""
        CREATE TABLE biz_licenses AS
        SELECT license_id, account_number, try_cast(site_number AS INTEGER) AS site_number,
            legal_name, doing_business_as_name AS dba, address, {address_key_sql("address")} AS address_key,
            zip_code AS zip, try_cast(community_area AS INTEGER) AS community_area,
            license_description, business_activity, license_status,
            try_cast(expiration_date AS TIMESTAMP)::DATE AS expiration_date,
            try_cast(latitude AS DOUBLE) AS lat, try_cast(longitude AS DOUBLE) AS lon
        FROM {_csv("biz_licenses")}
    """,
    )

    add(
        "adu_preapprovals",
        f"""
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
    """,
    )

    add(
        "zoning_districts",
        f"""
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
    """,
    )

    if zoning_json:
        add(
            "zoning_changes",
            f"""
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
        """,
        )

    # Names of private requestors are never downloaded; descriptions can still contain a person's name
    # (birthday parties, photo shoots), so only the normalized key is kept, and only for the real-event tiers.
    add(
        "park_events",
        f"""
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
    """,
    )

    add(
        "dumpster_permits",
        f"""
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
    """,
    )

    # Until 2015-11 CDOT put the old permit number in the project name: digit-only names are no key.
    add(
        "street_events",
        f"""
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
    """,
    )

    add(
        "block_party_hosts",
        f"""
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
    """,
    )

    add(
        "ward_offices",
        f"""
        CREATE TABLE ward_offices AS
        SELECT try_cast(ward AS INTEGER) AS ward, alderman, address, zipcode, ward_phone AS phone,
            lower(email) AS email, website
        FROM {_csv("ward_offices")}
    """,
    )

    add(
        "biz_owners",
        f"""
        CREATE TABLE biz_owners AS
        SELECT account_number, doing_business_as_name AS dba,
            nullif(trim(owner_first_name), '') AS first_name,
            nullif(trim(owner_middle_initial), '') AS middle,
            nullif(trim(owner_last_name), '') AS last_name, nullif(trim(owner_name_suffix), '') AS suffix,
            nullif(trim(owner_name), '') AS entity_name, nullif(trim(owner_title), '') AS title
        FROM {_csv("biz_owners")}
    """,
    )

    add(
        "foreclosed_rentals",
        f"""
        CREATE TABLE foreclosed_rentals AS
        SELECT id AS registration_id, property_address, {address_key_sql("property_address")} AS address_key,
            try_cast(submission_date AS TIMESTAMP)::DATE AS submitted_date, owner_name,
            nullif(trim(owner_management_agent_name), '') AS manager_name,
            nullif(trim(owner_notices_agent_name), '') AS agent_name,
            nullif(trim(owner_notices_agent_phone), '') AS agent_phone,
            nullif(lower(trim(owner_notices_agent_email)), '') AS agent_email
        FROM {_csv("foreclosed_rentals")}
    """,
    )
    add(
        "contractor_registry",
        f"""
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
    """,
    )
    add(
        "scofflaws",
        f"""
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
    """,
    )

    return steps


def _step_inputs(step: BuildStep, hashes: FileHashes) -> tuple[list[list], int]:
    return hashes.files(p for pattern in step.inputs() for p in Path().glob(pattern))


def plan_build(steps: list[BuildStep], hashes: FileHashes) -> dict[str, dict]:
    """Per step: fingerprint (SQL text, input file md5s, DuckDB version, and the fingerprint of any earlier
    table its SQL reads), input file count and bytes."""
    plan: dict[str, dict] = {}
    for step in steps:
        files, nbytes = _step_inputs(step, hashes)
        reads = sorted({t for sql in step.sql for t in TABLE_REF_RE.findall(sql) if t in plan})
        upstream = [plan[t]["fingerprint"] for t in reads]
        plan[step.table] = {
            "fingerprint": digest(step.table, list(step.sql), files, upstream, duckdb.__version__),
            "input_files": len(files),
            "input_bytes": nbytes,
        }
    return plan


def build(*, force: bool = False) -> Path:
    """Rebuild data/warehouse.duckdb, reusing each table whose step fingerprint matches the last build.

    When every step matches and the warehouse on disk is the one the last build wrote, the file is left as is.
    `force` rebuilds every table from the raw pages. Writes data/metrics/warehouse-build-<time>.json.
    """
    missing = missing_raw()
    if missing:
        raise SystemExit(
            f"raw data missing for: {', '.join(missing)}; run `uv run python -m engine.warehouse sync` first"
        )
    started = chicago_now()
    t0 = time.monotonic()
    zoning_json = clerk.write_flat(RAW / "clerk") if (RAW / "clerk" / "list").exists() else None
    prep = {"clerk_write_flat": round(time.monotonic() - t0, 3)}
    return run_build(build_steps(zoning_json), force=force, started=started, prepare_seconds=prep)


def run_build(
    steps: list[BuildStep],
    *,
    force: bool = False,
    started: datetime | None = None,
    prepare_seconds: dict[str, float] | None = None,
) -> Path:
    """Plan `steps` against data/build-manifest.json, then skip, reuse or build them. Returns the metrics path."""
    DATA.mkdir(exist_ok=True)
    started = started or chicago_now()
    t_start = time.monotonic()
    manifest = load_manifest()
    hashes = FileHashes(manifest.get("file_hashes"))
    prep = dict(prepare_seconds or {})
    t0 = time.monotonic()
    plan = plan_build(steps, hashes)
    prep["fingerprint"] = round(time.monotonic() - t0, 3)
    fingerprint = digest({t: p["fingerprint"] for t, p in plan.items()})

    previous = manifest.get("warehouse") or {}
    on_disk = previous.get("file") is not None and previous.get("file") == file_stat(DB_PATH)
    reusable = (
        set()
        if force or not on_disk
        else {t for t, p in plan.items() if (previous.get("steps") or {}).get(t) == p["fingerprint"]}
    )
    results: dict[str, dict] = {}
    if not force and on_disk and previous.get("fingerprint") == fingerprint:
        print(f"warehouse unchanged: all {len(steps)} step inputs match the last build; {DB_PATH} left as is")
        status = "unchanged"
        rows = previous.get("rows") or {}
        results = {
            t: {"status": status, "seconds": 0.0, "rows": rows.get(t), **_sizes(p)} for t, p in plan.items()
        }
    else:
        status = "forced" if force else ("partial" if reusable else "full")
        results = _run_steps(steps, plan, reusable)
        manifest["warehouse"] = {
            "fingerprint": fingerprint,
            "file": file_stat(DB_PATH),
            "steps": {t: p["fingerprint"] for t, p in plan.items()},
            "rows": {t: r["rows"] for t, r in results.items()},
        }
    manifest["file_hashes"] = hashes.to_manifest()
    save_manifest(manifest)
    wall = time.monotonic() - t_start
    path = write_metrics(
        "warehouse-build",
        {
            "started_at": started.isoformat(timespec="seconds"),
            "wall_seconds": round(wall, 3),
            "status": status,
            "force": force,
            "prepare_seconds": prep,
            "fingerprints": hashes.stats(),
            "steps": results,
            "warehouse_bytes": (file_stat(DB_PATH) or {}).get("size"),
            "counts": {s: sum(1 for r in results.values() if r["status"] == s) for s in STEP_STATUSES},
        },
        now=started,
    )
    print(f"build {status} in {wall:.1f} s; metrics {path}")
    return path


STEP_STATUSES = ("built", "reused", "unchanged")


def _sizes(planned: dict) -> dict:
    return {"input_files": planned["input_files"], "input_bytes": planned["input_bytes"]}


def _run_steps(steps: list[BuildStep], plan: dict[str, dict], reusable: set[str]) -> dict[str, dict]:
    tmp = DB_PATH.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    # Reused tables keep the previous file's storage: copying them through a query (CREATE TABLE AS SELECT
    # from an attached warehouse) made later reads fail with an internal dictionary-cache error in DuckDB 2.0.0.
    if reusable:
        shutil.copyfile(DB_PATH, tmp)
    con = duckdb.connect(str(tmp))
    con.execute("SET preserve_insertion_order = false")
    for (table,) in con.execute("SELECT table_name FROM duckdb_tables()").fetchall():
        if table not in reusable:
            con.execute(f"DROP TABLE {table}")
    results = {}
    for step in steps:
        t0 = time.monotonic()
        if step.table in reusable:
            status = "reused"
        else:
            for sql in step.sql:
                con.execute(sql)
            status = "built"
        rows = con.execute(f"SELECT count(*) FROM {step.table}").fetchone()[0]
        seconds = time.monotonic() - t0
        print(f"  {step.table}: {rows:,} rows, {status} in {seconds:.1f} s")
        results[step.table] = {
            "status": status,
            "seconds": round(seconds, 3),
            "rows": rows,
            **_sizes(plan[step.table]),
        }
    con.execute("CHECKPOINT")
    con.close()
    shutil.move(tmp, DB_PATH)
    print(f"wrote {DB_PATH}")
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["sync", "build"])
    ap.add_argument("--only", nargs="*", help="sources to sync (default: all)")
    ap.add_argument(
        "--force", action="store_true", help="build: rebuild every table even if its inputs match"
    )
    args = ap.parse_args()
    if args.command == "sync":
        sync(args.only)
    else:
        build(force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
