"""Reports (R16): the § 37b list with the notification text for the guests, and the annual benefits report
for each host bank. All numbers come from the engine (eventcomp.reports)."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import reports, workflow  # noqa: E402
from eventcomp.excel_io import write_37b_list, write_bank_report  # noqa: E402
from eventcomp.models import EventStatus  # noqa: E402

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

st.set_page_config(page_title="Reports", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()

st.title("Reports")
st.caption(workflow.SHARE_CAPTION)  # both tabs show per-guest totals
state.show_flash()
years = workflow.data_years(ds)
if not years:
    st.info("There are no events yet.")
    st.stop()
year = st.selectbox("Calendar year", years, index=years.index(workflow.default_year(ds, state.today())),
                    key="report_year")

tab_37b, tab_bank = st.tabs(["§ 37b list", "Bank report"])

with tab_37b:
    settled = sorted((e for e in ds.events if e.date.year == year and e.status == EventStatus.SETTLED),
                     key=lambda e: (e.date, e.title))
    if not ds.settings.apply_37b:
        st.info("§ 37b is switched off in Settings.")
    elif not settled:
        st.info(f"No event of {year} is settled yet: the list is built from the invoiced costs.")
    else:
        events_by_id = {e.id: e for e in settled}
        choice = st.selectbox("Event", ["all", *events_by_id], key="r37b_event",
                              format_func=lambda i: f"All settled events in {year}" if i == "all" else
                              f"{events_by_id[i].title} · {events_by_id[i].date:%d %b %Y} · {events_by_id[i].purpose.label}")
        rows = reports.section_37b_year(ds, year) if choice == "all" else reports.section_37b_rows(ds, events_by_id[choice])
        orgs = {o.id: o.name for o in ds.organisations}
        st.dataframe(pd.DataFrame([{
            "Guest": r.guest.name, "Email": r.guest.email, "Bank": orgs[r.guest.organisation_id],
            "Event": r.event.title, "Date": r.event.date, "Side program €": round(r.side_program_eur, 2),
            "Travel and hotel €": round(r.individual_eur, 2), "Gift €": round(r.gift_eur, 2),
            "Base €": round(r.base_eur, 2), "Flat-rate tax estimate €": round(r.tax_estimate_eur, 2)} for r in rows]),
            hide_index=True, width="stretch")
        st.caption("The tax figure is an estimate: solidarity surcharge and church tax are not included.")
        st.caption("Prototype: check the notification text with the tax department before sending.")
        buffer = io.BytesIO()
        write_37b_list(rows, orgs, buffer)
        st.download_button("Download § 37b list (Excel)", buffer.getvalue(), file_name=f"section_37b_{year}.xlsx",
                           mime=XLSX, key="download_37b")

with tab_bank:
    banks = reports.banks_with_attendees(ds, year)
    if not banks:
        st.info(f"No guest attended an event in {year} yet.")
    else:
        banks_by_id = {o.id: o for o in banks}
        org_id = st.selectbox("Bank", list(banks_by_id), key="bank_report_org", format_func=lambda i: banks_by_id[i].name)
        st.caption(reports.BANK_REPORT_DISCLAIMER)
        rows = reports.bank_report(ds, org_id, year)
        st.subheader("Benefits")
        st.dataframe(pd.DataFrame([{
            "Guest": r.guest.name, "Tier": r.guest.tier.label, "Advisor": "Yes" if r.guest.is_securities_advisor else "No",
            "Event": r.event.title, "Purpose": r.event.purpose.label, "Date": r.event.date, "Basis": r.basis.value,
            "Venue and content €": round(r.venue_content_eur, 2), "Hospitality €": round(r.hospitality_eur, 2),
            "Side program €": round(r.side_program_eur, 2), "Travel and hotel €": round(r.individual_eur, 2),
            "Gift €": round(r.gift_eur, 2), "Total €": round(r.total_eur, 2),
            "Policy confirmed": {True: "Yes", False: "No", None: "Not confirmed"}[r.policy_confirmed]} for r in rows]),
            hide_index=True, width="stretch")
        st.subheader("Annual totals")
        st.dataframe(pd.DataFrame([{
            "Guest": g.name, "Tier": g.tier.label, "Advisor": "Yes" if g.is_securities_advisor else "No",
            "Total €": round(total, 2)} for g, total in reports.bank_report_annual_totals(rows)]),
            hide_index=True, width="stretch")
        buffer = io.BytesIO()
        write_bank_report(banks_by_id[org_id].name, year, rows, buffer)
        st.download_button("Download bank report (Excel)", buffer.getvalue(), file_name=f"bank_report_{year}.xlsx",
                           mime=XLSX, key="download_bank_report")
