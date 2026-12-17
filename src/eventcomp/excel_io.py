"""Excel import and export.

File formats (row 1 is the header; header names ignore case, surrounding whitespace, spaces and
hyphens, so " E-Mail " is the same as "Email"):

- Guest list: first sheet. Required columns `Name`, `Email`, `Organisation`. Optional `Gift`
  (`yes`/`no`, empty = yes) and `Travel cost EUR` (number, empty = 0).
- Check-in list: first sheet. Required column `Email`.
- Invoice: sheet `Costs` with columns `Item`, `Amount EUR` and either the total rows `Fixed costs`
  and `Variable per head` (both required) or category rows: `Venue and content`, `Hospitality`,
  `Side program` (fixed amounts) and `Hospitality per head`, `Side program per head` (missing
  rows count as 0, at least one is needed). Mixing both kinds is refused. Optional sheet `Individual` with columns `Email`, `Amount EUR` (travel and
  hotel per guest). Without the `Individual` sheet the invoice carries no individual-cost data
  (`individual_by_email is None`), and existing travel and hotel amounts are kept.

Emails are compared after `strip().lower()`. Blank rows are skipped. Row numbers are Excel row
numbers (the first data row is row 2).
"""
from __future__ import annotations

import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

from .categories import Parts, parts_total
from .models import CostCategory, Guest, Light, Organisation, OrgType
from .reports import BANK_REPORT_DISCLAIMER, BankReportRow, Section37bRow, bank_report_annual_totals, notification_text

Source = str | Path | BinaryIO


class ImportFormatError(ValueError):
    """The file does not have the expected layout; the message says what is missing or wrong."""


@dataclass(frozen=True)
class MatchedRow:
    row_number: int
    guest: Guest
    receives_gift: bool
    travel_cost_eur: float


@dataclass(frozen=True)
class UnmatchedRow:
    row_number: int
    name: str
    email: str
    organisation: str
    reason: str


@dataclass(frozen=True)
class GuestListImport:
    matched: list[MatchedRow]
    unmatched: list[UnmatchedRow]
    duplicate_rows: list[int]


@dataclass(frozen=True)
class InvoiceData:
    fixed_eur: float
    variable_eur: float
    individual_by_email: dict[str, float] | None
    fixed_by_category: Parts | None = None      # None for total rows
    per_head_by_category: Parts | None = None


@dataclass(frozen=True)
class CheckedRow:
    name: str
    email: str
    organisation: str
    tier: str
    this_event_eur: float
    light: Light
    note: str


# --- helpers -------------------------------------------------------------------------------------
# Header spellings that mean the same column (review minor 7).
_ALIASES = {"organization": "organisation"}


def _key(text: object) -> str:
    """Compare headers and labels without case, whitespace (including non-breaking spaces), hyphens
    or underscores: " E-Mail ", "EMAIL", "E_Mail" are all "email"."""
    key = re.sub(r"[\s\-_]+", "", str(text).casefold())
    return _ALIASES.get(key, key)


def _norm_email(text: str) -> str:
    return text.strip().lower()


def _cell(value: object) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value).strip()


def _rewind(source: Source) -> None:
    if hasattr(source, "seek"):
        source.seek(0)


UNREADABLE = ("The file could not be read as an Excel workbook (.xlsx). Is it password-protected, empty, "
              "or saved in another format?")


def _read_excel(source: Source, sheet: int | str | None) -> pd.DataFrame | dict[str, pd.DataFrame]:
    """pandas/openpyxl raise many kinds of errors for a file that is not a readable .xlsx (a renamed CSV,
    an empty file, a password-protected workbook): turn all of them into one clear ImportFormatError."""
    _rewind(source)
    try:
        return pd.read_excel(source, sheet_name=sheet, dtype=object, engine="openpyxl")
    except (zipfile.BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as err:
        raise ImportFormatError(UNREADABLE) from err


def _read_sheet(source: Source, sheet: int | str = 0) -> pd.DataFrame:
    return _read_excel(source, sheet)


def _columns(df: pd.DataFrame, required: list[str], optional: list[str] = (), what: str = "file"
             ) -> dict[str, object]:
    """Map wanted column names to the actual header labels; raise if required ones are missing."""
    actual = {_key(c): c for c in df.columns}
    missing = [name for name in required if _key(name) not in actual]
    if missing:
        raise ImportFormatError(f"The {what} is missing the column(s): {', '.join(missing)}.")
    return {name: actual[_key(name)] for name in [*required, *optional] if _key(name) in actual}


def _rows(df: pd.DataFrame, cols: dict[str, object]):
    """Yield (excel_row_number, {wanted name: raw value}) for every non-blank row."""
    for index, record in df.iterrows():
        values = {name: record[label] for name, label in cols.items()}
        if all(_cell(v) == "" for v in values.values()):
            continue
        yield int(index) + 2, values


def _amount(value: object, where: str, default: float | None = None) -> float:
    if _cell(value) == "" and default is not None:
        return default
    try:
        amount = float(str(value).strip().replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        raise ImportFormatError(f"{where}: '{_cell(value)}' is not a number.") from None
    if math.isnan(amount):
        raise ImportFormatError(f"{where}: the amount is missing.")
    if amount < 0:
        raise ImportFormatError(f"{where}: the amount must not be negative.")
    return amount


_YES = {"yes", "y", "true", "1", "x"}
_NO = {"no", "n", "false", "0"}


def _gift(value: object, where: str) -> bool:
    text = _cell(value).lower()
    if text == "" or text in _YES:
        return True
    if text in _NO:
        return False
    raise ImportFormatError(f"{where}: Gift must be 'yes' or 'no', not '{_cell(value)}'.")


# --- import --------------------------------------------------------------------------------------
def match_guest(name: str, email: str, organisation: str, guests: list[Guest],
                orgs: list[Organisation]) -> Guest | None:
    """Exact email first; otherwise exact case-insensitive name plus organisation name."""
    wanted = _norm_email(email)
    if wanted:
        for g in guests:
            if _norm_email(g.email) == wanted:
                return g
    org_ids = {o.id for o in orgs if o.name.strip().lower() == organisation.strip().lower()}
    if name.strip() and org_ids:
        for g in guests:
            if g.organisation_id in org_ids and g.name.strip().lower() == name.strip().lower():
                return g
    return None


OUT_OF_SCOPE_REASON = "Not employed by a partner bank: out of scope for this prototype."


def read_guest_list(source: Source, guests: list[Guest], orgs: list[Organisation]) -> GuestListImport:
    df = _read_sheet(source)
    cols = _columns(df, ["Name", "Email", "Organisation"], ["Gift", "Travel cost EUR"], "guest list")
    matched: list[MatchedRow] = []
    unmatched: list[UnmatchedRow] = []
    duplicates: list[int] = []
    seen: set[str] = set()
    org_type_of = {o.id: o.type for o in orgs}
    for row_number, v in _rows(df, cols):
        where = f"Guest list row {row_number}"
        gift = _gift(v.get("Gift"), where)
        travel = _amount(v.get("Travel cost EUR"), where, default=0.0)
        name, email, org = _cell(v["Name"]), _cell(v["Email"]), _cell(v["Organisation"])
        guest = match_guest(name, email, org, guests, orgs)
        if guest is None:
            unmatched.append(UnmatchedRow(row_number, name, email, org,
                                          "No known guest with this email, or with this name at this organisation."))
        elif org_type_of.get(guest.organisation_id) != OrgType.BANK:
            unmatched.append(UnmatchedRow(row_number, name, email, org, OUT_OF_SCOPE_REASON))
        elif guest.id in seen:
            duplicates.append(row_number)
        else:
            seen.add(guest.id)
            matched.append(MatchedRow(row_number, guest, gift, travel))
    return GuestListImport(matched, unmatched, duplicates)


def read_checkin(source: Source, guests: list[Guest]) -> tuple[set[str], list[str]]:
    """Return (ids of known guests who checked in, emails that match no guest)."""
    df = _read_sheet(source)
    cols = _columns(df, ["Email"], what="check-in list")
    by_email = {_norm_email(g.email): g.id for g in guests}
    ids: set[str] = set()
    unmatched: list[str] = []
    for _, v in _rows(df, cols):
        email = _norm_email(_cell(v["Email"]))
        if email in by_email:
            ids.add(by_email[email])
        elif email not in unmatched:
            unmatched.append(email)
    return ids, unmatched


_TOTAL_ROWS = ("Fixed costs", "Variable per head")
_FIXED_CATEGORY_ROWS = {CostCategory.VENUE_CONTENT: "Venue and content", CostCategory.HOSPITALITY: "Hospitality",
                        CostCategory.SIDE_PROGRAM: "Side program"}
# Per head there is no venue and content: those costs are fixed.
_PER_HEAD_CATEGORY_ROWS = {CostCategory.HOSPITALITY: "Hospitality per head",
                           CostCategory.SIDE_PROGRAM: "Side program per head"}
_CATEGORY_ROWS = (*_FIXED_CATEGORY_ROWS.values(), *_PER_HEAD_CATEGORY_ROWS.values())
_COST_ROWS = {_key(label): label for label in (*_TOTAL_ROWS, *_CATEGORY_ROWS)}


def read_invoice(source: Source) -> InvoiceData:
    sheets = _read_excel(source, None)
    by_key = {_key(name): df for name, df in sheets.items()}
    if "costs" not in by_key:
        raise ImportFormatError("The invoice is missing the sheet: Costs.")
    costs = by_key["costs"]
    cols = _columns(costs, ["Item", "Amount EUR"], what="invoice sheet 'Costs'")
    # Repeated rows (e.g. venue and catering both as "Fixed costs") add up; an unknown item is refused,
    # so no amount is dropped silently (review 2026-12-01).
    totals: dict[str, float] = {}
    unknown: list[str] = []
    for n, v in _rows(costs, cols):
        item = _cell(v["Item"])
        if _key(item) not in _COST_ROWS:
            unknown.append(f"'{item}' (row {n})")
            continue
        label = _COST_ROWS[_key(item)]
        totals[label] = totals.get(label, 0.0) + _amount(v["Amount EUR"], f"Invoice 'Costs' row {n}")
    if unknown:
        raise ImportFormatError("The invoice sheet 'Costs' has items the prototype does not know: "
                                f"{', '.join(unknown)}. Use the rows {', '.join(_TOTAL_ROWS)}, or the category rows "
                                f"{', '.join(_CATEGORY_ROWS)}.")
    fixed_by_category = per_head_by_category = None
    if any(label in totals for label in _TOTAL_ROWS):
        if any(label in totals for label in _CATEGORY_ROWS):
            raise ImportFormatError("The invoice sheet 'Costs' mixes total rows (Fixed costs, Variable per head) "
                                    "with category rows. Use one or the other.")
        missing = [label for label in _TOTAL_ROWS if label not in totals]
        if missing:
            raise ImportFormatError(f"The invoice sheet 'Costs' is missing the row(s): {', '.join(missing)}.")
        fixed_eur, variable_eur = totals["Fixed costs"], totals["Variable per head"]
    elif totals:
        fixed_by_category = {c: totals.get(label, 0.0) for c, label in _FIXED_CATEGORY_ROWS.items()}
        per_head_by_category = {c: totals.get(_PER_HEAD_CATEGORY_ROWS[c], 0.0) if c in _PER_HEAD_CATEGORY_ROWS else 0.0
                                for c in CostCategory}
        fixed_eur, variable_eur = parts_total(fixed_by_category), parts_total(per_head_by_category)
    else:
        raise ImportFormatError("The invoice sheet 'Costs' is missing the row(s): Fixed costs, Variable per head "
                                "(or at least one category row).")

    individual: dict[str, float] | None = None
    if "individual" in by_key:
        sheet = by_key["individual"]
        cols = _columns(sheet, ["Email", "Amount EUR"], what="invoice sheet 'Individual'")
        individual = {}
        for n, v in _rows(sheet, cols):
            email = _norm_email(_cell(v["Email"]))
            individual[email] = individual.get(email, 0.0) + _amount(v["Amount EUR"], f"Invoice 'Individual' row {n}")
    return InvoiceData(fixed_eur, variable_eur, individual, fixed_by_category, per_head_by_category)


# --- export --------------------------------------------------------------------------------------
LIGHT_FILLS = {Light.GREEN: "C6EFCE", Light.YELLOW: "FFEB9C", Light.ORANGE: "F8CBAD", Light.RED: "FFC7CE"}
# Sent to the host bank: no budget used or limit, those stay with Event Management (review 2026-12-01).
EXPORT_HEADER = ["Name", "Email", "Organisation", "Tier", "This event EUR", "Light", "Note"]


def write_checked_list(rows: list[CheckedRow], target: str | Path | BinaryIO) -> None:
    """One row per guest; the Light cell is coloured; money is rounded to cents."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Checked guest list"
    ws.append(EXPORT_HEADER)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    light_col = EXPORT_HEADER.index("Light") + 1
    for r in rows:
        ws.append([r.name, r.email, r.organisation, r.tier, round(r.this_event_eur, 2),
                   r.light.value.capitalize(), r.note])
        colour = LIGHT_FILLS[r.light]
        ws.cell(row=ws.max_row, column=light_col).fill = PatternFill("solid", start_color=colour, end_color=colour)
    for column, width in zip("ABCDEFG", (26, 30, 32, 12, 15, 9, 48)):
        ws.column_dimensions[column].width = width
    wb.save(target)


SECTION_37B_HEADER = ["Guest", "Email", "Bank", "Event", "Date", "Side program EUR", "Travel and hotel EUR", "Gift EUR",
                      "Base EUR", "Flat-rate tax estimate EUR"]


def write_37b_list(rows: list[Section37bRow], org_names: dict[str, str], target: str | Path | BinaryIO) -> None:
    """Sheet "Section 37b": one row per guest and event; sheet "Notifications": the letter per guest.
    Money is rounded to cents."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Section 37b"
    ws.append(SECTION_37B_HEADER)
    notes = wb.create_sheet("Notifications")
    notes.append(["Email", "Text"])
    for r in rows:
        ws.append([r.guest.name, r.guest.email, org_names.get(r.guest.organisation_id, r.guest.organisation_id),
                   r.event.title, f"{r.event.date:%d.%m.%Y}", round(r.side_program_eur, 2), round(r.individual_eur, 2),
                   round(r.gift_eur, 2), round(r.base_eur, 2), round(r.tax_estimate_eur, 2)])
        notes.append([r.guest.email, notification_text(r)])
    for sheet in (ws, notes):
        for cell in sheet[1]:
            cell.font = Font(bold=True)
    for column, width in zip("ABCDEFGHIJ", (26, 30, 32, 30, 12, 17, 20, 10, 11, 25)):
        ws.column_dimensions[column].width = width
    notes.column_dimensions["A"].width = 30
    notes.column_dimensions["B"].width = 100
    wb.save(target)


BANK_REPORT_HEADER = ["Guest", "Tier", "Advisor", "Event", "Purpose", "Date", "Basis", "Venue and content EUR",
                      "Hospitality EUR", "Side program EUR", "Travel and hotel EUR", "Gift EUR", "Total EUR",
                      "Policy confirmed"]
_CONFIRMED = {True: "Yes", False: "No", None: "Not confirmed"}


def write_bank_report(org_name: str, year: int, rows: list[BankReportRow], target: str | Path | BinaryIO) -> None:
    """Sheet "Benefits" (title, disclaimer, header in row 4, one row per guest and event) and sheet
    "Annual totals" (one row per guest). Money is rounded to cents."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Benefits"
    ws.append([f"Benefits provided by Muster Invest to employees of {org_name} in {year}"])
    ws.append([BANK_REPORT_DISCLAIMER])
    ws.append([])
    ws.append(BANK_REPORT_HEADER)
    ws["A1"].font = Font(bold=True, size=13)
    for cell in ws[4]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append([r.guest.name, r.guest.tier.label, "Yes" if r.guest.is_securities_advisor else "No", r.event.title,
                   r.event.purpose.label, f"{r.event.date:%d.%m.%Y}", r.basis.value, round(r.venue_content_eur, 2),
                   round(r.hospitality_eur, 2), round(r.side_program_eur, 2), round(r.individual_eur, 2),
                   round(r.gift_eur, 2), round(r.total_eur, 2), _CONFIRMED[r.policy_confirmed]])
    totals = wb.create_sheet("Annual totals")
    totals.append(["Guest", "Tier", "Advisor", "Total EUR"])
    for cell in totals[1]:
        cell.font = Font(bold=True)
    for guest, total in bank_report_annual_totals(rows):
        totals.append([guest.name, guest.tier.label, "Yes" if guest.is_securities_advisor else "No", round(total, 2)])
    for column, width in zip("ABCDEFGHIJKLMN", (26, 24, 9, 30, 38, 12, 12, 20, 16, 16, 20, 10, 11, 16)):
        ws.column_dimensions[column].width = width
    for column, width in zip("ABCD", (26, 24, 9, 12)):
        totals.column_dimensions[column].width = width
    wb.save(target)
