"""Settings: limits, tolerance, light thresholds, allocation method, attendance rates, the hard block,
counted cost categories, thresholds, § 37b, bank limits and presets. Nothing is saved until
`validate_settings` finds no problem."""
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for `import state`

import streamlit as st  # noqa: E402

import state  # noqa: E402
from eventcomp import store  # noqa: E402
from eventcomp.models import CostCategory, OrgType, Tier, TierPolicy  # noqa: E402
from eventcomp.settings import (PRESET_LABELS, PRESETS, BankLimit, apply_preset, matching_preset,  # noqa: E402
                                validate_settings)

ALLOCATION_LABELS = {"attendees": "Actual attendees (more conservative)", "registered": "Registered guests"}

st.set_page_config(page_title="Settings", page_icon="🎟️", layout="wide")
state.current_user()
ds = state.get_dataset()
conn = state.get_conn()
s = ds.settings

st.title("Settings")
st.caption("Changes apply to every page at once, including events already checked: lights and post-event "
           "shares are always computed from the current settings.")
state.show_flash()


def load_preset() -> None:
    """Put the chosen preset's limits into the form fields; nothing is stored until Save."""
    loaded = apply_preset(s, st.session_state["preset"])
    for tier, policy in loaded.tier_policies.items():
        st.session_state[f"limit-{tier.value}"] = float(policy.annual_limit_eur)


st.subheader("Presets")
st.selectbox("Preset", [name for name in PRESET_LABELS if name != "custom"], key="preset",
             format_func=PRESET_LABELS.get)
st.button("Load preset into the form", key="load_preset", on_click=load_preset,
          help="Fills the tier limits below. Nothing is stored until you save.")
st.caption(PRESET_LABELS[matching_preset(s)])

with st.form("settings"):
    st.subheader("Annual limit per tier")
    policies = {}
    for tier in Tier:
        p = s.tier_policies[tier]
        left, right = st.columns(2)
        limit = left.number_input(f"{tier.label}: limit €", value=float(p.annual_limit_eur), step=50.0,
                                  key=f"limit-{tier.value}")
        tolerance = right.number_input(f"{tier.label}: tolerance %", value=round(p.tolerance_pct * 100, 2), step=1.0,
                                       key=f"tolerance-{tier.value}",
                                       help="Orange up to the limit plus this tolerance; red above it.")
        policies[tier] = (limit, tolerance)

    st.subheader("Lights and costs")
    left, right = st.columns(2)
    yellow = left.number_input("Yellow from (% of the limit)", value=round(s.yellow_from * 100, 2), step=5.0,
                               key="yellow_from")
    allocation = right.radio("After the event, split fixed costs among", list(ALLOCATION_LABELS),
                             index=list(ALLOCATION_LABELS).index(s.allocation_method), key="allocation_method",
                             format_func=ALLOCATION_LABELS.get)
    rate_large = left.number_input("Expected attendance, large events %", value=round(s.attendance_rate_large * 100, 2),
                                   step=5.0, key="rate_large")
    rate_small = right.number_input("Expected attendance, small events %", value=round(s.attendance_rate_small * 100, 2),
                                    step=5.0, key="rate_small")
    threshold = left.number_input("Small event: fewer planned invites than", value=int(s.small_event_threshold), step=1,
                                  key="small_threshold")
    individual = right.checkbox("Count travel and hotel toward the limit", value=s.count_individual_costs,
                                key="count_individual")
    hard_block = st.toggle("Hard block: orange and red guests cannot be invited at all", value=s.hard_block,
                           key="hard_block", help="Off: orange and red guests need an approval (decision D1).")

    st.subheader("Cost categories and thresholds")
    categories = st.multiselect("Cost categories counted toward the limit", list(CostCategory),
                                default=list(s.counted_categories), key="counted_categories",
                                format_func=lambda c: CostCategory(c).label,
                                help="Excluding venue and content reflects the view that the professional part is "
                                     "not a personal benefit. The default counts the whole per-head budget, as the "
                                     "team described its practice.")
    left, right = st.columns(2)
    gift_threshold = left.number_input("Gift tax threshold €", value=float(s.gift_tax_threshold_eur), step=5.0,
                                       key="gift_threshold")
    hospitality_cap = right.number_input("Hospitality cap per person and event €",
                                         value=float(s.hospitality_cap_per_person_eur), step=5.0,
                                         key="hospitality_cap")
    apply_37b = left.toggle("§ 37b flat-rate tax list", value=s.apply_37b, key="apply_37b")
    flat_tax = right.number_input("Flat-rate tax %", value=round(s.flat_tax_rate * 100, 2), step=1.0,
                                  key="flat_tax_rate")
    submitted = st.form_submit_button("Save", type="primary", key="save")

if submitted:
    new = dataclasses.replace(
        s, tier_policies={tier: TierPolicy(tier, float(limit), float(tolerance) / 100)
                          for tier, (limit, tolerance) in policies.items()},
        yellow_from=float(yellow) / 100, allocation_method=allocation, attendance_rate_large=float(rate_large) / 100,
        attendance_rate_small=float(rate_small) / 100, small_event_threshold=int(threshold),
        count_individual_costs=bool(individual), hard_block=bool(hard_block),
        counted_categories=tuple(c for c in CostCategory if c in categories),
        gift_tax_threshold_eur=float(gift_threshold), hospitality_cap_per_person_eur=float(hospitality_cap),
        apply_37b=bool(apply_37b), flat_tax_rate=float(flat_tax) / 100)
    errors = validate_settings(new)
    for message in errors:
        st.error(message)
    if errors:
        st.caption("Nothing was saved.")
    else:
        store.save_settings(conn, new)
        state.flash("Settings saved.")
        st.rerun()


# --- bank acceptance limits: saved at once, outside the form ---------------------------------------
def save_bank_limits(limits: tuple[BankLimit, ...], message: str) -> None:
    new = dataclasses.replace(s, bank_limits=limits)
    errors = validate_settings(new)
    for error in errors:
        st.error(error)
    if not errors:
        store.save_settings(conn, new)
        state.flash(message)
        st.rerun()


st.subheader("Bank acceptance limits")
st.caption("Limits set by a partner bank for its own staff, applied on top of the tier limits. Muster Invest "
           "share only. A limit for one tier beats a limit for all tiers.")
banks = {o.id: o for o in ds.organisations if o.type == OrgType.BANK}
if s.bank_limits:
    for n, b in enumerate(s.bank_limits):
        name, tier, amount, remove = st.columns([4, 3, 2, 1])
        name.write(banks[b.organisation_id].name if b.organisation_id in banks else b.organisation_id)
        tier.write(b.tier.label if b.tier else "All tiers")
        amount.write(state.eur(b.annual_limit_eur))
        if remove.button("Remove", key=f"remove-bank-limit-{n}"):
            save_bank_limits(tuple(x for k, x in enumerate(s.bank_limits) if k != n), "Bank limit removed.")
else:
    st.caption("No bank limits are set.")
with st.form("add_bank_limit_form", clear_on_submit=False):
    left, middle, right = st.columns(3)
    org_id = left.selectbox("Bank", list(banks), key="bank_limit_org", format_func=lambda i: banks[i].name)
    limit_tier = middle.selectbox("Tier", [None, *Tier], key="bank_limit_tier",
                                  format_func=lambda t: "All tiers" if t is None else Tier(t).label)
    limit_amount = right.number_input("Limit €", value=100.0, step=10.0, key="bank_limit_amount")
    added = st.form_submit_button("Add", key="add_bank_limit")
if added and org_id is not None:
    save_bank_limits((*s.bank_limits, BankLimit(org_id, limit_tier, float(limit_amount))), "Bank limit added.")
