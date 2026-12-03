"""Parse 990, 990-EZ and 990-PF XML with an allow-list of elements.

Only the elements named in this module are ever read. Officer, director, key
employee and compensation sections (990 Part VII, Schedules J and L) and any
grant to an individual are never touched, so no person's name can enter the
outputs from this source.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


@dataclass
class Filing:
    object_id: str
    ein: str
    name: str
    return_type: str
    tax_year: int | None
    tax_period_end: str | None
    city: str | None
    state: str | None
    zip: str | None
    revenue: int | None
    expenses: int | None
    assets: int | None
    grants_paid: int | None
    gov_grants_received: int | None
    website: str | None
    mission: str | None


@dataclass
class Grant:
    """A grant to an organization (990 Schedule I Part II or 990-PF grants paid)."""

    object_id: str
    grantor_ein: str
    tax_year: int | None
    form: str
    recipient_name: str
    recipient_ein: str | None
    city: str | None
    state: str | None
    zip: str | None
    cash: int
    noncash: int
    purpose: str | None


@dataclass
class Related:
    """A related organization from 990 Schedule R."""

    object_id: str
    filer_ein: str
    tax_year: int | None
    part: str
    related_name: str
    related_ein: str | None
    state: str | None
    activity: str | None


@dataclass
class Parsed:
    filing: Filing
    grants: list[Grant] = field(default_factory=list)
    related: list[Related] = field(default_factory=list)


def _strip_ns(root: ET.Element) -> ET.Element:
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(el: ET.Element | None, path: str) -> str | None:
    if el is None:
        return None
    found = el.find(path)
    if found is None or found.text is None:
        return None
    value = " ".join(found.text.split())
    return value or None


def _int(el: ET.Element | None, *paths: str) -> int | None:
    for path in paths:
        raw = _text(el, path)
        if raw is not None:
            try:
                return int(float(raw))
            except ValueError:
                continue
    return None


def _name(el: ET.Element, container: str) -> str | None:
    one = _text(el, f"{container}/BusinessNameLine1Txt")
    two = _text(el, f"{container}/BusinessNameLine2Txt")
    if one and two:
        return f"{one} {two}"
    return one


def _address(el: ET.Element, *containers: str) -> tuple[str | None, str | None, str | None]:
    for c in containers:
        node = el.find(c)
        if node is not None:
            zip_code = _text(node, "ZIPCd")
            return _text(node, "CityNm"), _text(node, "StateAbbreviationCd"), (zip_code or "")[:5] or None
    return None, None, None


def parse(xml: bytes, object_id: str) -> Parsed:
    root = _strip_ns(ET.fromstring(xml))
    header = root.find("ReturnHeader")
    data = root.find("ReturnData")
    if header is None or data is None:
        raise ValueError(f"{object_id}: not a 990-series return")
    return_type = _text(header, "ReturnTypeCd") or ""
    ein = (_text(header, "Filer/EIN") or "").zfill(9)
    tax_year_raw = _text(header, "TaxYr")
    tax_year = int(tax_year_raw) if tax_year_raw and tax_year_raw.isdigit() else None
    city, state, zip_code = _address(header, "Filer/USAddress")

    revenue = expenses = assets = grants_paid = gov = None
    website = mission = None
    if return_type == "990":
        f = data.find("IRS990")
        revenue = _int(f, "CYTotalRevenueAmt")
        expenses = _int(f, "CYTotalExpensesAmt")
        assets = _int(f, "TotalAssetsEOYAmt")
        grants_paid = _int(f, "CYGrantsAndSimilarPaidAmt")
        gov = _int(f, "GovernmentGrantsAmt")
        website = _text(f, "WebsiteAddressTxt")
        mission = _text(f, "ActivityOrMissionDesc") or _text(f, "MissionDesc")
    elif return_type == "990EZ":
        f = data.find("IRS990EZ")
        revenue = _int(f, "TotalRevenueAmt")
        expenses = _int(f, "TotalExpensesAmt")
        assets = _int(f, "Form990TotalAssetsGrp/EOYAmt")
        grants_paid = _int(f, "GrantsAndSimilarAmountsPaidAmt")
        website = _text(f, "WebsiteAddressTxt")
        mission = _text(f, "PrimaryExemptPurposeTxt")
    elif return_type == "990PF":
        f = data.find("IRS990PF")
        revenue = _int(f, "AnalysisOfRevenueAndExpenses/TotalRevAndExpnssAmt")
        expenses = _int(f, "AnalysisOfRevenueAndExpenses/TotalExpensesRevAndExpnssAmt")
        assets = _int(f, "FMVAssetsEOYAmt", "Form990PFBalanceSheetsGrp/TotalAssetsEOYAmt")
        grants_paid = _int(f, "AnalysisOfRevenueAndExpenses/ContriPaidRevAndExpnssAmt")
    name = _name(header, "Filer/BusinessName") or ""

    parsed = Parsed(
        Filing(object_id, ein, name, return_type, tax_year, _text(header, "TaxPeriodEndDt"),
               city, state, zip_code, revenue, expenses, assets, grants_paid, gov,
               website, (mission or "")[:400] or None)
    )

    sched_i = data.find("IRS990ScheduleI")
    if sched_i is not None:
        for row in sched_i.findall("RecipientTable"):
            if row.find("RecipientPersonNm") is not None:
                continue
            rname = _name(row, "RecipientBusinessName")
            if not rname:
                continue
            rcity, rstate, rzip = _address(row, "USAddress", "AddressUS")
            parsed.grants.append(
                Grant(object_id, ein, tax_year, "990-I", rname,
                      (_text(row, "RecipientEIN") or "").zfill(9) if _text(row, "RecipientEIN") else None,
                      rcity, rstate, rzip,
                      _int(row, "CashGrantAmt") or 0, _int(row, "NonCashAssistanceAmt") or 0,
                      _text(row, "PurposeOfGrantTxt"))
            )

    pf = data.find("IRS990PF/SupplementaryInformationGrp")
    if pf is not None:
        for row in pf.findall("GrantOrContributionPdDurYrGrp"):
            if row.find("RecipientPersonNm") is not None:
                continue
            rname = _name(row, "RecipientBusinessName")
            if not rname:
                continue
            rcity, rstate, rzip = _address(row, "RecipientUSAddress")
            parsed.grants.append(
                Grant(object_id, ein, tax_year, "990PF", rname, None, rcity, rstate, rzip,
                      _int(row, "Amt") or 0, 0, _text(row, "GrantOrContributionPurposeTxt"))
            )

    sched_r = data.find("IRS990ScheduleR")
    if sched_r is not None:
        parts = {
            "IdRelatedTaxExemptOrgGrp": "DisregardedEntityName",
            "IdRelatedOrgTxblPartnershipGrp": "RelatedOrganizationName",
            "IdRelatedOrgTxblCorpTrGrp": "RelatedOrganizationName",
        }
        for tag, name_tag in parts.items():
            for row in sched_r.findall(tag):
                rname = _name(row, name_tag)
                rein = _text(row, "EIN")
                if not rname or not rein:
                    continue  # unnamed or EIN-less rows are usually split-interest trusts
                rein = rein.zfill(9)
                if rein == ein:
                    continue
                parsed.related.append(
                    Related(object_id, ein, tax_year, tag, rname, rein,
                            _text(row, "LegalDomicileStateCd"), _text(row, "PrimaryActivitiesTxt"))
                )
    return parsed
