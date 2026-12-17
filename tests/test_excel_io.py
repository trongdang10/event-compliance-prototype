import io

import openpyxl
import pytest

from eventcomp.excel_io import (OUT_OF_SCOPE_REASON, read_checkin, read_guest_list, read_invoice,
                                CheckedRow, GuestListImport, ImportFormatError, InvoiceData, MatchedRow,
                                UnmatchedRow, match_guest, read_checkin, read_guest_list, read_invoice,
                                write_checked_list)
from eventcomp.models import CostCategory, Guest, Light, Organisation, OrgType, Tier

ORGS = [Organisation("o1", "Regionalbank Elbe-Nord eG", OrgType.BANK, "Hamburg", "Hamburg", "North"),
        Organisation("o2", "Partnerbank Isar-Süd eG", OrgType.BANK, "Munich", "Bavaria", "South")]
GUESTS = [Guest("g1", "Max Muster", "max@bank.de", "o1", Tier.EMPLOYEE, "North"),
          Guest("g2", "Erika Beispiel", "erika@bank.de", "o1", Tier.MANAGER, "North"),
          Guest("g3", "Max Muster", "max.muster@isar.de", "o2", Tier.EMPLOYEE, "South")]


def workbook(path, sheets: dict[str, list[list]]):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


def guest_list(tmp_path, rows, header=("Name", "Email", "Organisation")):
    return workbook(tmp_path / "list.xlsx", {"Guests": [list(header)] + rows})


# --- matching ------------------------------------------------------------------------------------
def test_match_by_email_first_then_by_name_and_organisation():
    assert match_guest("Someone Else", " MAX@Bank.de ", "", GUESTS, ORGS).id == "g1"
    assert match_guest("max muster", "", "partnerbank isar-süd eg", GUESTS, ORGS).id == "g3"
    assert match_guest("Max Muster", "unknown@x.de", "Regionalbank Elbe-Nord eG", GUESTS, ORGS).id == "g1"
    assert match_guest("Nobody", "nobody@x.de", "Regionalbank Elbe-Nord eG", GUESTS, ORGS) is None


# --- guest list ----------------------------------------------------------------------------------
def test_messy_headers_and_emails_still_match(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", " Max@Bank.DE ", "Regionalbank Elbe-Nord eG"]],
                      header=(" name ", "E-MAIL", "organisation"))
    result = read_guest_list(path, GUESTS, ORGS)
    assert isinstance(result, GuestListImport)
    assert result.matched == [MatchedRow(2, GUESTS[0], True, 0.0)]
    assert result.unmatched == [] and result.duplicate_rows == []


def test_missing_columns_raise_with_names(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "Regionalbank Elbe-Nord eG"]], header=("Name", "Organisation"))
    with pytest.raises(ImportFormatError, match="Email"):
        read_guest_list(path, GUESTS, ORGS)


def test_missing_columns_error_lists_every_missing_column(tmp_path):
    path = guest_list(tmp_path, [["x"]], header=("Name",))
    with pytest.raises(ImportFormatError, match="Email.*Organisation"):
        read_guest_list(path, GUESTS, ORGS)


def test_unmatched_row_reported_with_row_number(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG"],
                                 ["Nobody", "nobody@x.de", "Unknown Bank eG"]])
    result = read_guest_list(path, GUESTS, ORGS)
    (row,) = result.unmatched
    assert isinstance(row, UnmatchedRow)
    assert (row.row_number, row.name, row.email, row.organisation) == (3, "Nobody", "nobody@x.de", "Unknown Bank eG")
    assert row.reason


def test_guest_outside_a_bank_is_out_of_scope(tmp_path):
    orgs = [*ORGS, Organisation("ui", "Muster Invest", OrgType.HOST_COMPANY, "Frankfurt", "Hesse", "Central")]
    guests = [*GUESTS, Guest("g9", "Uwe Intern", "uwe@ui.example", "ui", Tier.EMPLOYEE, "Central")]
    path = guest_list(tmp_path, [["Uwe Intern", "uwe@ui.example", "Muster Invest"]])
    result = read_guest_list(path, guests, orgs)
    assert result.matched == []
    (row,) = result.unmatched
    assert (row.row_number, row.name, row.reason) == (2, "Uwe Intern", OUT_OF_SCOPE_REASON)


def test_duplicate_person_in_same_file_reported_once(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG"],
                                 ["Erika Beispiel", "erika@bank.de", "Regionalbank Elbe-Nord eG"],
                                 ["Nobody", "nobody@x.de", "Unknown Bank eG"],
                                 ["M. Muster", "MAX@bank.de", "Regionalbank Elbe-Nord eG"]])
    result = read_guest_list(path, GUESTS, ORGS)
    assert [m.guest.id for m in result.matched] == ["g1", "g2"]
    assert result.duplicate_rows == [5]


def test_blank_rows_are_skipped_and_row_numbers_stay_true(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG"],
                                 [None, None, None],
                                 ["Nobody", "nobody@x.de", "Unknown Bank eG"]])
    result = read_guest_list(path, GUESTS, ORGS)
    assert [m.row_number for m in result.matched] == [2]
    assert [u.row_number for u in result.unmatched] == [4]


def test_gift_and_travel_columns_parsed(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG", "no", 180.5],
                                 ["Erika Beispiel", "erika@bank.de", "Regionalbank Elbe-Nord eG", " YES ", None],
                                 ["Max Muster", "max.muster@isar.de", "Partnerbank Isar-Süd eG", None, "75"]],
                      header=("Name", "Email", "Organisation", "Gift", "Travel cost EUR"))
    result = read_guest_list(path, GUESTS, ORGS)
    assert [(m.guest.id, m.receives_gift, m.travel_cost_eur) for m in result.matched] == [
        ("g1", False, 180.5), ("g2", True, 0.0), ("g3", True, 75.0)]


@pytest.mark.parametrize("gift,travel", [("maybe", 0), ("yes", "abc"), ("yes", -5)])
def test_invalid_gift_or_travel_value_names_the_row(tmp_path, gift, travel):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG", gift, travel]],
                      header=("Name", "Email", "Organisation", "Gift", "Travel cost EUR"))
    with pytest.raises(ImportFormatError, match="row 2"):
        read_guest_list(path, GUESTS, ORGS)


def test_guest_list_can_be_read_from_bytes(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG"]])
    result = read_guest_list(io.BytesIO(path.read_bytes()), GUESTS, ORGS)
    assert [m.guest.id for m in result.matched] == ["g1"]


# --- check-in ------------------------------------------------------------------------------------
def test_checkin_read(tmp_path):
    path = workbook(tmp_path / "checkin.xlsx", {"Check-in": [[" E-Mail "], ["MAX@bank.de"], ["erika@bank.de "],
                                                             [None], ["ghost@x.de"]]})
    ids, unmatched = read_checkin(path, GUESTS)
    assert ids == {"g1", "g2"} and unmatched == ["ghost@x.de"]


def test_checkin_without_email_column_raises(tmp_path):
    path = workbook(tmp_path / "checkin.xlsx", {"Check-in": [["Name"], ["Max"]]})
    with pytest.raises(ImportFormatError, match="Email"):
        read_checkin(path, GUESTS)


# --- invoice -------------------------------------------------------------------------------------
COSTS = [["Item", "Amount EUR"], ["Fixed costs", 5800], ["Variable per head", 38.5]]


def test_invoice_read(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {
        "Costs": COSTS, "Individual": [["Email", "Amount EUR"], [" MAX@bank.de ", 180], ["erika@bank.de", 0]]})
    assert read_invoice(path) == InvoiceData(5800.0, 38.5, {"max@bank.de": 180.0, "erika@bank.de": 0.0})


def test_invoice_without_individual_sheet_has_no_individual_data(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {"Costs": COSTS})
    assert read_invoice(path) == InvoiceData(5800.0, 38.5, None)


def test_invoice_with_empty_individual_sheet_has_empty_data(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {"Costs": COSTS, "Individual": [["Email", "Amount EUR"]]})
    assert read_invoice(path).individual_by_email == {}


def test_invoice_header_and_item_matching_is_forgiving(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {
        "Costs": [[" ITEM ", "amount-eur"], [" fixed costs", 5800], ["Variable Per Head ", 38]]})
    assert read_invoice(path) == InvoiceData(5800.0, 38.0, None)


@pytest.mark.parametrize("sheets,missing", [
    ({"Other": COSTS}, "Costs"),
    ({"Costs": [["Item", "Amount EUR"], ["Fixed costs", 5800]]}, "Variable per head"),
    ({"Costs": COSTS, "Individual": [["Email"], ["max@bank.de"]]}, "Amount EUR")])
def test_invoice_format_errors_name_what_is_missing(tmp_path, sheets, missing):
    path = workbook(tmp_path / "invoice.xlsx", sheets)
    with pytest.raises(ImportFormatError, match=missing):
        read_invoice(path)


V, H, S = CostCategory.VENUE_CONTENT, CostCategory.HOSPITALITY, CostCategory.SIDE_PROGRAM


def invoice(tmp_path, rows):
    return workbook(tmp_path / "invoice.xlsx", {"Costs": [["Item", "Amount EUR"], *rows]})


def test_invoice_with_category_rows(tmp_path):
    data = read_invoice(invoice(tmp_path, [("Venue and content", 4800), ("Side program", 1000),
                                           ("Hospitality per head", 38)]))
    assert (data.fixed_eur, data.variable_eur) == (5800.0, 38.0)
    assert data.fixed_by_category == {V: 4800.0, H: 0.0, S: 1000.0}
    assert data.per_head_by_category == {V: 0.0, H: 38.0, S: 0.0}
    assert data.individual_by_email is None


def test_invoice_category_rows_add_up_and_ignore_case(tmp_path):
    data = read_invoice(invoice(tmp_path, [("hospitality", 100), ("Hospitality", 50), ("SIDE PROGRAM PER HEAD", 7)]))
    assert data.fixed_by_category == {V: 0.0, H: 150.0, S: 0.0}
    assert data.per_head_by_category == {V: 0.0, H: 0.0, S: 7.0}
    assert (data.fixed_eur, data.variable_eur) == (150.0, 7.0)


def test_invoice_mixing_totals_and_categories_is_refused(tmp_path):
    with pytest.raises(ImportFormatError, match="mixes total rows") as err:
        read_invoice(invoice(tmp_path, [("Fixed costs", 5800), ("Side program", 1000), ("Variable per head", 38)]))
    assert str(err.value) == ("The invoice sheet 'Costs' mixes total rows (Fixed costs, Variable per head) "
                              "with category rows. Use one or the other.")


def test_invoice_with_total_rows_has_no_category_data(tmp_path):
    data = read_invoice(invoice(tmp_path, [("Fixed costs", 5800), ("Variable per head", 38)]))
    assert data.fixed_by_category is None and data.per_head_by_category is None


def test_invoice_without_any_cost_row_is_refused(tmp_path):
    with pytest.raises(ImportFormatError, match="missing the row"):
        read_invoice(invoice(tmp_path, []))


def test_unknown_invoice_item_error_lists_both_kinds_of_rows(tmp_path):
    with pytest.raises(ImportFormatError) as err:
        read_invoice(invoice(tmp_path, [("Catering", 900)]))
    message = str(err.value)
    assert "Catering" in message and "Fixed costs" in message and "Side program per head" in message


# --- export --------------------------------------------------------------------------------------
def checked(light: Light) -> CheckedRow:
    return CheckedRow("Max Muster", "max@bank.de", "Regionalbank Elbe-Nord eG", "Employee", 125.714285, light, "note")


def test_export_colours_by_light(tmp_path):
    target = tmp_path / "checked.xlsx"
    write_checked_list([checked(Light.GREEN), checked(Light.YELLOW), checked(Light.ORANGE), checked(Light.RED)],
                       target)
    ws = openpyxl.load_workbook(target).active
    header = [c.value for c in ws[1]]
    light_col = header.index("Light") + 1
    fills = [ws.cell(row=r, column=light_col).fill.fgColor.rgb[-6:] for r in range(2, 6)]
    assert fills == ["C6EFCE", "FFEB9C", "F8CBAD", "FFC7CE"]
    assert ws.max_row == 5


def test_export_rounds_money_to_cents(tmp_path):
    buffer = io.BytesIO()
    write_checked_list([checked(Light.RED)], buffer)
    ws = openpyxl.load_workbook(io.BytesIO(buffer.getvalue())).active
    row = {h.value: c.value for h, c in zip(ws[1], ws[2])}
    assert row["This event EUR"] == 125.71
    assert (row["Name"], row["Tier"], row["Light"], row["Note"]) == ("Max Muster", "Employee", "Red", "note")


def test_export_for_the_host_bank_leaves_out_budget_used_and_limit(tmp_path):
    # review decision 2026-12-01: a guest's budget stays with Event Management
    buffer = io.BytesIO()
    write_checked_list([checked(Light.ORANGE)], buffer)
    header = [c.value for c in openpyxl.load_workbook(io.BytesIO(buffer.getvalue())).active[1]]
    assert header == ["Name", "Email", "Organisation", "Tier", "This event EUR", "Light", "Note"]


def test_invoice_adds_up_several_individual_rows_for_one_guest(tmp_path):
    # e.g. one row for travel and one for the hotel
    path = workbook(tmp_path / "invoice.xlsx", {
        "Costs": COSTS, "Individual": [["Email", "Amount EUR"], ["max@bank.de", 120], ["MAX@bank.de", 180]]})
    assert read_invoice(path).individual_by_email == {"max@bank.de": 300.0}


# --- review 2026-12-01 ---------------------------------------------------------------------------
@pytest.mark.parametrize("content", [b"", b"Name;Email\nMax;max@bank.de\n", b"\xd0\xcf\x11\xe0" + b"\x00" * 600],
                         ids=["empty", "renamed csv", "password-protected (OLE)"])
def test_unreadable_files_raise_import_format_error(tmp_path, content):
    path = tmp_path / "bad.xlsx"
    path.write_bytes(content)
    for read in (lambda: read_guest_list(path, GUESTS, ORGS), lambda: read_checkin(path, GUESTS),
                 lambda: read_invoice(path)):
        with pytest.raises(ImportFormatError, match="could not be read"):
            read()


def test_invoice_adds_up_repeated_cost_rows(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {"Costs": [["Item", "Amount EUR"], ["Fixed costs", 3000],
                                                          ["Fixed costs", 2800], ["Variable per head", 38]]})
    data = read_invoice(path)
    assert (data.fixed_eur, data.variable_eur) == (5800.0, 38.0)


def test_invoice_refuses_unknown_cost_rows(tmp_path):
    path = workbook(tmp_path / "invoice.xlsx", {"Costs": COSTS + [["Catering", 900]]})
    with pytest.raises(ImportFormatError, match="Catering"):
        read_invoice(path)



# --- review minor 7 ------------------------------------------------------------------------------
def test_headers_with_underscores_non_breaking_spaces_and_us_spelling_match(tmp_path):
    path = guest_list(tmp_path, [["Max Muster", " max@bank.de\xa0", "Regionalbank Elbe-Nord eG"]],
                      header=("NAME", "E_Mail\xa0", "Organization"))
    assert [m.guest.id for m in read_guest_list(path, GUESTS, ORGS).matched] == ["g1"]


def test_write_37b_list_has_two_sheets(tmp_path):
    from eventcomp.models import Event, EventFormat
    from eventcomp.reports import Section37bRow, notification_text
    from eventcomp.excel_io import write_37b_list
    import datetime
    event = Event("e1", "Forum Hannover", datetime.date(2026, 12, 10), "Hannover", "North", "o1", "digital",
                  EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0)
    guest = Guest("g1", "Max Muster", "max@bank.example", "o1", Tier.EMPLOYEE, "North")
    row = Section37bRow(guest, event, 10.004, 0.0, 25.0, 35.004, 10.5012)
    buffer = io.BytesIO()
    write_37b_list([row], {"o1": "Regionalbank Elbe-Nord eG"}, buffer)
    wb = openpyxl.load_workbook(io.BytesIO(buffer.getvalue()))
    assert wb.sheetnames == ["Section 37b", "Notifications"]
    rows = list(wb["Section 37b"].values)
    assert rows[0] == ("Guest", "Email", "Bank", "Event", "Date", "Side program EUR", "Travel and hotel EUR",
                       "Gift EUR", "Base EUR", "Flat-rate tax estimate EUR")
    assert rows[1] == ("Max Muster", "max@bank.example", "Regionalbank Elbe-Nord eG", "Forum Hannover", "10.12.2026",
                       10.0, 0.0, 25.0, 35.0, 10.5)
    assert list(wb["Notifications"].values) == [("Email", "Text"), ("max@bank.example", notification_text(row))]


def test_write_bank_report_header_and_disclaimer():
    import datetime
    from eventcomp.excel_io import write_bank_report
    from eventcomp.models import Basis, Event, EventFormat, EventPurpose
    from eventcomp.reports import BANK_REPORT_DISCLAIMER, BankReportRow
    event = Event("e1", "Forum Hannover", datetime.date(2026, 12, 10), "Hannover", "North", "o1", "digital",
                  EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0, purpose=EventPurpose.MIXED)
    adviser = Guest("g1", "Max Muster", "max@bank.example", "o1", Tier.TEAM_LEAD, "North", is_securities_advisor=True)
    rows = [BankReportRow(adviser, event, Basis.SETTLED, 48.004, 38.0, 10.0, 0.0, 25.0, 121.004, True),
            BankReportRow(GUESTS[1], event, Basis.PROVISIONAL, 48.0, 38.0, 10.0, 80.0, 25.0, 201.0, None)]
    buffer = io.BytesIO()
    write_bank_report("Regionalbank Elbe-Nord eG", 2026, rows, buffer)
    wb = openpyxl.load_workbook(io.BytesIO(buffer.getvalue()))
    assert wb.sheetnames == ["Benefits", "Annual totals"]
    sheet = list(wb["Benefits"].values)
    assert sheet[0][0] == "Benefits provided by Muster Invest to employees of Regionalbank Elbe-Nord eG in 2026"
    assert sheet[1][0] == BANK_REPORT_DISCLAIMER
    assert sheet[3] == ("Guest", "Tier", "Advisor", "Event", "Purpose", "Date", "Basis", "Venue and content EUR",
                        "Hospitality EUR", "Side program EUR", "Travel and hotel EUR", "Gift EUR", "Total EUR",
                        "Policy confirmed")
    assert sheet[4] == ("Max Muster", "Team or Department Lead", "Yes", "Forum Hannover", "Mixed (professional part + side program)",
                        "10.12.2026", "settled", 48.0, 38.0, 10.0, 0.0, 25.0, 121.0, "Yes")
    assert sheet[5][2] == "No" and sheet[5][13] == "Not confirmed"
    assert list(wb["Annual totals"].values) == [("Guest", "Tier", "Advisor", "Total EUR"),
                                                ("Erika Beispiel", "Division Head", "No", 201.0),
                                                ("Max Muster", "Team or Department Lead", "Yes", 121.0)]
