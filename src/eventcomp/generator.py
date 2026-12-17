"""Seeded synthetic dataset and demo files (spec section 8).

All organisation and person names are fictional. Bank names are built from invented place
names ("Regionalbank Erlenbrück-Moorstedt eG"), so they cannot match a real bank. Emails use the
reserved `.example` domain.

The invitation history is deliberately skewed: about 10% of guests in each tier are "regulars"
who are invited far more often, as in today's manual process. The status-quo comparison
(simulation.py) replays the same events with fair suggestions.

CLI:  python -m eventcomp.generator --db data/demo.sqlite --demo-dir demo --seed 42
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import random
import re
from collections import defaultdict
from pathlib import Path

from faker import Faker
from openpyxl import Workbook

from .costs import planned_cost
from .models import (Dataset, Decision, Event, EventFormat, EventPurpose, EventReview, EventStatus, Guest,
                     Invitation, InvitationSource, InvitationStatus as St, Organisation, OrgType, Role, Tier)
from .regions import MACRO_REGIONS, macro_region_of
from .review import review_triggers
from .settings import BankLimit, default_settings, limit_for
from .store import SchemaOutdatedError, connect, load_dataset, save_dataset

TODAY = datetime.date(2026, 11, 30)
# Settled history is stamped with the default split (D17), like an invoice imported with it.
STAMP = default_settings()
DEMO_EVENT_ID = "demo-hannover"
DEMO_PRIOR_EVENT_ID = "demo-prior-spend"
DEMO_LEISURE_EVENT_ID = "demo-hamburg-evening"
DEMO_PRIOR_RECEPTION_ID = "demo-prior-reception"
DEMO_HAMBURG_GUESTS = 9  # Employees of the host bank on the Hamburg list, besides the three personas
DEMO_HOST_NAME = "Regionalbank Elbe-Nord eG"
DEMO_CHECKIN_SIZE = 20
DEMO_CLEAN_GUESTS = 97
# Ratio of (used + demo event cost) / limit for the three demo guests: two ORANGE, one RED,
# each well inside its band.
DEMO_TARGET_RATIOS = (1.04, 1.07, 1.30)

TOPICS = {"digital": "Digitalisation", "esg": "Sustainability", "markets": "Capital Markets",
          "real_estate": "Real Estate", "retirement": "Retirement Planning", "regulation": "Regulation"}
REGIONAL_FORMATS = ("Forum", "Workshop", "Evening", "Day")

CITIES = {
    "Hamburg": ("Hamburg",), "Schleswig-Holstein": ("Kiel", "Lübeck", "Flensburg"),
    "Bremen": ("Bremen", "Bremerhaven"),
    "Lower Saxony": ("Hannover", "Braunschweig", "Oldenburg", "Osnabrück", "Göttingen", "Lüneburg"),
    "Mecklenburg-Western Pomerania": ("Rostock", "Schwerin", "Greifswald"),
    "Berlin": ("Berlin",), "Brandenburg": ("Potsdam", "Cottbus"), "Saxony": ("Dresden", "Leipzig", "Chemnitz"),
    "Saxony-Anhalt": ("Magdeburg", "Halle"), "Thuringia": ("Erfurt", "Jena", "Weimar"),
    "North Rhine-Westphalia": ("Cologne", "Düsseldorf", "Dortmund", "Essen", "Münster", "Bielefeld", "Bonn"),
    "Hesse": ("Frankfurt", "Wiesbaden", "Kassel", "Darmstadt"),
    "Rhineland-Palatinate": ("Mainz", "Koblenz", "Trier"), "Saarland": ("Saarbrücken",),
    "Bavaria": ("Munich", "Nuremberg", "Augsburg", "Regensburg", "Würzburg"),
    "Baden-Württemberg": ("Stuttgart", "Karlsruhe", "Mannheim", "Freiburg", "Ulm"),
}
# Rough share of banks per state (relative weights).
STATE_WEIGHTS = {
    "Baden-Württemberg": 17, "Bavaria": 20, "North Rhine-Westphalia": 15, "Lower Saxony": 10, "Hesse": 8,
    "Rhineland-Palatinate": 6, "Schleswig-Holstein": 3, "Hamburg": 1, "Bremen": 1,
    "Mecklenburg-Western Pomerania": 2, "Berlin": 1, "Brandenburg": 2, "Saxony": 4, "Saxony-Anhalt": 2,
    "Thuringia": 3, "Saarland": 2,
}
# Invented place-name parts; two of them joined with a hyphen make a bank's place name.
PLACE_STEMS = ("Erlen", "Birken", "Linden", "Eschen", "Ahorn", "Buchen", "Tannen", "Eichen", "Weiden", "Ulmen",
               "Holler", "Falken", "Kranich", "Reiher", "Lerchen", "Finken", "Otter", "Biber", "Kiefern", "Hasel")
PLACE_ENDINGS = ("brück", "stedt", "feld", "hagen", "heide", "moor", "grund", "horst", "winkel", "rode", "born",
                 "wiesen", "mark")

TIER_WEIGHTS = {Tier.EMPLOYEE: 70, Tier.TEAM_LEAD: 20, Tier.MANAGER: 8, Tier.BOARD: 2}
REGULAR_SHARE = 0.10
REGULAR_WEIGHT = 7.0
HOST_BANK_GUESTS = 30
MIN_NORTH_EMPLOYEES = 130
LOW_ATTENDANCE_EVENTS = 6


# --- organisations and guests --------------------------------------------------------------------
def _ascii(text: str) -> str:
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _organisations(rng: random.Random, scale: float) -> list[Organisation]:
    orgs = [Organisation("bank-000", DEMO_HOST_NAME, OrgType.BANK, "Hamburg", "Hamburg", "North")]
    states = sorted(STATE_WEIGHTS)
    n_banks = max(len(states), round(600 * scale))
    words = [s + e for s in PLACE_STEMS for e in PLACE_ENDINGS]
    used: set[str] = {DEMO_HOST_NAME}
    for n in range(1, n_banks):
        # every state gets at least one bank, the rest follow the weights
        state = states[n - 1] if n <= len(states) else rng.choices(states, [STATE_WEIGHTS[s] for s in states])[0]
        while True:
            a, b = rng.sample(words, 2)
            name = f"{rng.choice(('Regionalbank', 'Partnerbank'))} {a}-{b} eG"
            if name not in used:
                used.add(name)
                break
        orgs.append(Organisation(f"bank-{n:03d}", name, OrgType.BANK, rng.choice(CITIES[state]), state,
                                 macro_region_of(state)))
    orgs.append(Organisation("ui", "Muster Invest", OrgType.HOST_COMPANY, "Frankfurt", "Hesse", "Central"))
    return orgs


class _GuestFactory:
    def __init__(self, rng: random.Random, fake: Faker):
        self.rng, self.fake = rng, fake
        self.guests: list[Guest] = []
        self.emails: set[str] = set()

    def add(self, org: Organisation, tier: Tier | None = None) -> Guest:
        rng = self.rng
        tier = tier or rng.choices(list(TIER_WEIGHTS), list(TIER_WEIGHTS.values()))[0]
        first, last = self.fake.first_name(), self.fake.last_name()
        local = f"{_ascii(first)}.{_ascii(last)}".replace("-", ".")
        email, n = f"{local}@{org.id}.example", 1
        while email in self.emails:
            n += 1
            email = f"{local}{n}@{org.id}.example"
        self.emails.add(email)
        interests = tuple(sorted(rng.sample(sorted(TOPICS), rng.randint(1, 3))))
        override = None
        if tier in (Tier.MANAGER, Tier.BOARD) and rng.random() < 0.02:
            override = {Tier.MANAGER: 750.0, Tier.BOARD: 1200.0}[tier]
        guest = Guest(f"g{len(self.guests) + 1:05d}", f"{first} {last}", email, org.id, tier, org.macro_region,
                      interests, override)
        self.guests.append(guest)
        return guest


def _guests(rng: random.Random, fake: Faker, orgs: list[Organisation], scale: float) -> list[Guest]:
    factory = _GuestFactory(rng, fake)
    host = orgs[0]
    banks = [o for o in orgs if o.type == OrgType.BANK and o.id != host.id]
    for _ in range(HOST_BANK_GUESTS):
        factory.add(host)
    for _ in range(max(0, round(4000 * scale) - HOST_BANK_GUESTS)):
        factory.add(rng.choice(banks))
    # The demo needs 100 Employees in the North; small test datasets are topped up.
    north_banks = [o for o in banks if o.macro_region == "North"]
    north_employees = sum(g.tier == Tier.EMPLOYEE and g.macro_region == "North" for g in factory.guests)
    for _ in range(max(0, MIN_NORTH_EMPLOYEES - north_employees)):
        factory.add(rng.choice(north_banks), Tier.EMPLOYEE)
    return factory.guests


ADVISOR_SHARE = {Tier.EMPLOYEE: 0.6, Tier.TEAM_LEAD: 0.4}  # other tiers are never securities advisors


def _with_advisor_flags(seed: int, guests: list[Guest]) -> list[Guest]:
    """Flag securities advisors with their own random stream, so the rest of the data does not depend on it."""
    rng = random.Random(f"advisor-{seed}")
    return [dataclasses.replace(g, is_securities_advisor=rng.random() < ADVISOR_SHARE.get(g.tier, 0.0))
            for g in guests]


PERSONA_EMAILS = tuple(f"{n}@bank-000.example" for n in ("jonas.albers", "carla.weber", "peter.lang"))


def _personas(guests: list[Guest]) -> list[Guest]:
    """Jonas Albers, Carla Weber and Peter Lang, found by their host-bank email (a generated guest at another
    bank may share a name with a persona, never the email)."""
    by_email = {g.email: g for g in guests}
    return [by_email[e] for e in PERSONA_EMAILS]


def _with_personas(guests: list[Guest], host: Organisation) -> list[Guest]:
    """The three named guests of the Hamburg demo, added after the generated ones so that no random stream
    is touched and the guests have no history except the Autumn Reception."""
    taken = {g.email for g in guests}
    personas = [("Jonas", "Albers", Tier.TEAM_LEAD, {"is_securities_advisor": True}),
                ("Carla", "Weber", Tier.BOARD, {}),
                ("Peter", "Lang", Tier.EMPLOYEE, {"holds_public_office": True})]
    added = []
    for n, (first, last, tier, flags) in enumerate(personas, start=1):
        email = f"{first.lower()}.{last.lower()}@{host.id}.example"
        if email in taken:
            raise ValueError(f"The generated guests already use {email}.")
        added.append(Guest(f"g{len(guests) + n:05d}", f"{first} {last}", email, host.id, tier, host.macro_region,
                           ("markets",), None, **flags))
    return guests + added


def _regular_weights(rng: random.Random, guests: list[Guest]) -> dict[str, float]:
    weights = {g.id: 1.0 for g in guests}
    for tier in Tier:
        ids = [g.id for g in guests if g.tier == tier]
        for gid in rng.sample(ids, max(1, round(len(ids) * REGULAR_SHARE))):
            weights[gid] = REGULAR_WEIGHT
    return weights


def _hamburg_guests(guests: list[Guest], host_id: str, trio_ids: set[str]) -> list[Guest]:
    """The Employees of the host bank for the Hamburg list: the first ones by id that are not in the trio."""
    pool = sorted((g for g in guests if g.organisation_id == host_id and g.tier == Tier.EMPLOYEE
                   and g.id not in trio_ids), key=lambda g: g.id)
    if len(pool) < DEMO_HAMBURG_GUESTS:
        raise ValueError("The host bank does not have enough Employees for the Hamburg demo list.")
    return pool[:DEMO_HAMBURG_GUESTS]


def _protected_demo_guests(rng: random.Random, guests: list[Guest], host: Organisation
                           ) -> tuple[list[Guest], list[Guest], list[Guest]]:
    """Three demo guests at the host bank, nine more host-bank Employees for the Hamburg list (no random
    choice) and Employees in the North, all kept free of spend this year."""
    host_employees = [g for g in guests if g.organisation_id == host.id and g.tier == Tier.EMPLOYEE]
    trio = rng.sample(host_employees, 3)
    hamburg = _hamburg_guests(guests, host.id, {g.id for g in trio})
    others = [g for g in guests if g.tier == Tier.EMPLOYEE and g.macro_region == "North" and g not in trio
              and g not in hamburg]
    clean = rng.sample(others, DEMO_CLEAN_GUESTS)
    return trio, clean, hamburg


# --- events and invitations ----------------------------------------------------------------------
def _weighted_sample(rng: random.Random, pool: list[Guest], weights: dict[str, float], k: int) -> list[Guest]:
    """Weighted sampling without replacement (Efraimidis-Spirakis)."""
    keyed = sorted(pool, key=lambda g: rng.random() ** (1.0 / weights[g.id]), reverse=True)
    return keyed[:min(k, len(pool))]


def _random_date(rng: random.Random, year: int) -> datetime.date:
    start = datetime.date(year, 1, 1)
    days = (datetime.date(year + 1, 1, 1) - start).days
    return start + datetime.timedelta(days=rng.randrange(days))


def _event_plan(rng: random.Random, year: int, count: int) -> list[tuple[datetime.date, bool]]:
    plan = [(_random_date(rng, year), rng.random() < 0.10) for _ in range(count)]
    return sorted(plan, key=lambda p: p[0])


def _history(rng: random.Random, orgs: list[Organisation], guests: list[Guest], weights: dict[str, float],
             protected: set[str], today: datetime.date, scale: float) -> tuple[list[Event], list[Invitation]]:
    banks = [o for o in orgs if o.type == OrgType.BANK]
    ui = next(o for o in orgs if o.type == OrgType.HOST_COMPANY)
    by_org: dict[str, list[Guest]] = defaultdict(list)
    by_region: dict[str, list[Guest]] = defaultdict(list)
    for g in guests:
        by_org[g.organisation_id].append(g)
        by_region[g.macro_region].append(g)
    senior = [g for g in guests if g.tier in (Tier.MANAGER, Tier.BOARD)]

    events: list[Event] = []
    invitations: list[Invitation] = []
    pending_low: list[int] = []  # indices of past regional events that may get very low attendance
    drafts: list[tuple[Event, list[Guest], dict[str, float]]] = []  # (event, invitees, travel)
    for year, count in ((today.year - 1, round(450 * scale)), (today.year, round(500 * scale))):
        excluded = protected if year == today.year else set()
        for n, (date, national) in enumerate(_event_plan(rng, year, count), start=1):
            topic = rng.choice(sorted(TOPICS))
            if national:
                state = rng.choice(sorted(CITIES))
                city = rng.choice(CITIES[state])
                k = rng.randint(5, 7)
                pool = [g for g in senior if g.id not in excluded]
                chosen = _weighted_sample(rng, pool, weights, k)
                while len({g.macro_region for g in chosen}) < 2:
                    chosen = _weighted_sample(rng, pool, weights, k)
                event = Event(f"ev-{year}-{n:03d}", f"{TOPICS[topic]} Roundtable {city}", date, city,
                              macro_region_of(state), ui.id, topic, EventFormat.NATIONAL, k,
                              float(rng.randint(30, 90) * 10), float(rng.randint(40, 70)), rng.choice((25.0, 40.0)))
                travel = {g.id: round(rng.uniform(80, 250), 2) for g in chosen}
            else:
                host = rng.choice(banks)
                states = MACRO_REGIONS[host.macro_region]
                state = host.federal_state if rng.random() < 0.6 else rng.choice(states)
                city = rng.choice(CITIES[state])
                k = rng.randint(10, 22)
                seen: set[str] = set()
                pool = []
                for g in by_org[host.id] + by_region[host.macro_region]:
                    if g.id not in seen and g.id not in excluded:
                        seen.add(g.id)
                        pool.append(g)
                chosen = _weighted_sample(rng, pool, weights, k)
                event = Event(f"ev-{year}-{n:03d}", f"{TOPICS[topic]} {rng.choice(REGIONAL_FORMATS)} {city}", date,
                              city, host.macro_region, host.id, topic, EventFormat.REGIONAL, k,
                              float(round(k * rng.uniform(20, 45), -1)), float(rng.randint(15, 35)),
                              rng.choice((0.0, 10.0, 15.0, 25.0)))
                travel = {}
                if date < today and year == today.year:
                    pending_low.append(len(drafts))
            drafts.append((event, chosen, travel))

    low = set(rng.sample(pending_low, min(LOW_ATTENDANCE_EVENTS, len(pending_low))))
    for index, (event, chosen, travel) in enumerate(drafts):
        created = datetime.datetime.combine(event.date - datetime.timedelta(days=rng.randint(21, 60)),
                                            datetime.time(9, 0))
        if event.date < today:
            rate = rng.uniform(0.15, 0.35) if index in low else min(0.95, max(0.30, rng.gauss(0.68, 0.12)))
            order = list(chosen)
            rng.shuffle(order)
            n_attended = round(rate * len(order))
            statuses = {g.id: St.ATTENDED for g in order[:n_attended]}
            for g in order[n_attended:]:
                statuses[g.id] = rng.choices((St.DECLINED, St.NO_SHOW, St.INVITED), (60, 25, 15))[0]
            event = dataclasses.replace(
                event, status=EventStatus.SETTLED,
                actual_fixed_costs_eur=round(event.fixed_costs_eur * rng.uniform(0.9, 1.12), 2),
                actual_per_head_variable_eur=round(event.per_head_variable_eur * rng.uniform(0.92, 1.1), 2),
                settled_allocation_method=STAMP.allocation_method,
                settled_count_individual_costs=STAMP.count_individual_costs)
        else:
            statuses = {g.id: rng.choices((St.INVITED, St.REGISTERED, St.DECLINED), (50, 35, 15))[0] for g in chosen}
        events.append(event)
        for g in chosen:
            status = statuses[g.id]
            planned_travel = travel.get(g.id, 0.0)
            actual_travel = None
            if planned_travel and status == St.ATTENDED:
                actual_travel = round(planned_travel * rng.uniform(0.85, 1.15), 2)
            invitations.append(Invitation(
                f"inv-{event.id}-{g.id}", event.id, g.id, status, receives_gift=True,
                planned_individual_eur=planned_travel, actual_individual_eur=actual_travel,
                source=InvitationSource.IMPORT, created_at=created,
                was_registered=status in (St.ATTENDED, St.NO_SHOW, St.REGISTERED)))
    return events, invitations


# --- demo scenario -------------------------------------------------------------------------------
def demo_event(host: Organisation) -> Event:
    return Event(DEMO_EVENT_ID, "Digitalisation Forum Hannover", datetime.date(2026, 12, 10), "Hannover", "North",
                 host.id, "digital", EventFormat.REGIONAL, 100, 6000.0, 40.0, 25.0,
                 purpose=EventPurpose.MIXED, created_by="Anna Organiser", fixed_side_program_eur=1000.0)


def demo_leisure_event(host: Organisation) -> Event:
    """The second demo event: a leisure event whose hospitality is above the cap, so it needs a review."""
    return Event(DEMO_LEISURE_EVENT_ID, "Wine Evening Hamburg", datetime.date(2026, 12, 17), "Hamburg", "North",
                 host.id, "markets", EventFormat.REGIONAL, 30, 900.0, 75.0, 25.0,
                 purpose=EventPurpose.LEISURE, created_by="Anna Organiser", fixed_side_program_eur=600.0)


def _demo_prior_reception(host: Organisation, jonas: Guest, carla: Guest) -> tuple[Event, list[Invitation]]:
    """A settled event this year: each of the two guests got a 50 EUR share, Carla also a gift."""
    event = Event(DEMO_PRIOR_RECEPTION_ID, "Autumn Reception Hamburg", datetime.date(2026, 10, 8), "Hamburg",
                  "North", host.id, "markets", EventFormat.REGIONAL, 2, 60.0, 20.0, 30.0, EventStatus.SETTLED,
                  None, 60.0, 20.0, STAMP.allocation_method, STAMP.count_individual_costs,
                  purpose=EventPurpose.MIXED)
    invs = [Invitation(f"inv-{event.id}-{g.id}", event.id, g.id, St.ATTENDED, receives_gift=gift,
                       source=InvitationSource.IMPORT, created_at=datetime.datetime(2026, 9, 20, 9, 0),
                       was_registered=True)
            for g, gift in ((jonas, False), (carla, True))]
    return event, invs


def _with_policy_confirmation(invitations: list[Invitation]) -> list[Invitation]:
    """Registered history guests have confirmed the bank's policy (R17), except every tenth one per event
    (by guest id), as simulate_registrations does. No random numbers are drawn."""
    by_event: dict[str, list[Invitation]] = defaultdict(list)
    for i in invitations:
        if i.status in (St.REGISTERED, St.ATTENDED, St.NO_SHOW):
            by_event[i.event_id].append(i)
    confirmed: dict[str, bool | None] = {}
    for invs in by_event.values():
        for n, i in enumerate(sorted(invs, key=lambda i: i.guest_id)):
            confirmed[i.id] = None if n % 10 == 9 else True
    return [dataclasses.replace(i, policy_confirmed=confirmed[i.id]) if i.id in confirmed else i
            for i in invitations]


def _reviewed(events: list[Event], today: datetime.date) -> list[EventReview]:
    """Planned events that need a Compliance review were reviewed in the regular meeting (the demo
    events are not in the list). Built directly, with a fixed id, so the same seed gives the same data."""
    settings = default_settings()
    return [EventReview(f"rev-{e.id}-generated", e.id, "Cora Compliance", Role.COMPLIANCE, Decision.APPROVED,
                        "Reviewed in the regular Compliance meeting.", datetime.datetime.combine(today, datetime.time(9, 0)))
            for e in events if e.status == EventStatus.PLANNED and review_triggers(e, settings)]


def _demo_prior_spend(trio: list[Guest], demo: Event, host: Organisation) -> tuple[Event, list[Invitation]]:
    """A small settled event this year whose individual costs give the three demo guests exactly the
    prior spend that puts them at DEMO_TARGET_RATIOS when invited to the demo event."""
    s = default_settings()
    fixed, variable = 45.0, 25.0
    share = fixed / len(trio) + variable
    event = Event(DEMO_PRIOR_EVENT_ID, "Breakfast Briefing Hamburg", datetime.date(demo.date.year, 5, 12),
                  "Hamburg", "North", host.id, "markets", EventFormat.REGIONAL, len(trio), fixed, variable, 0.0,
                  EventStatus.SETTLED, None, fixed, variable, STAMP.allocation_method, STAMP.count_individual_costs)
    invs = []
    for guest, ratio in zip(trio, DEMO_TARGET_RATIOS):
        this_event = planned_cost(demo, Invitation("x", demo.id, guest.id, St.INVITED, receives_gift=True), s)
        prior = ratio * limit_for(guest, s) - this_event
        invs.append(Invitation(f"inv-{event.id}-{guest.id}", event.id, guest.id, St.ATTENDED,
                               planned_individual_eur=round(prior - share, 2),
                               actual_individual_eur=round(prior - share, 2), source=InvitationSource.IMPORT,
                               created_at=datetime.datetime(demo.date.year, 4, 20, 9, 0), was_registered=True))
    return event, invs


def generate(seed: int = 42, today: datetime.date = TODAY, scale: float = 1.0) -> Dataset:
    """Build the synthetic dataset. The same seed, date and scale always give the same dataset."""
    rng = random.Random(seed)
    fake = Faker("de_DE")
    fake.seed_instance(seed)
    orgs = _organisations(rng, scale)
    host = orgs[0]
    guests = _with_advisor_flags(seed, _guests(rng, fake, orgs, scale))
    weights = _regular_weights(rng, guests)
    trio, clean, hamburg = _protected_demo_guests(rng, guests, host)
    events, invitations = _history(rng, orgs, guests, weights, {g.id for g in trio + clean + hamburg}, today, scale)
    invitations = _with_policy_confirmation(invitations)
    reviews = _reviewed(events, today)
    guests = _with_personas(guests, host)
    demo = demo_event(host)
    prior_event, prior_invs = _demo_prior_spend(trio, demo, host)
    jonas, carla, _ = _personas(guests)
    reception, reception_invs = _demo_prior_reception(host, jonas, carla)
    events = (sorted(events + [prior_event, reception], key=lambda e: (e.date, e.id))
              + [demo, demo_leisure_event(host)])
    settings = dataclasses.replace(default_settings(), bank_limits=(BankLimit(host.id, Tier.TEAM_LEAD, 150.0),))
    return Dataset(orgs, guests, events, invitations + prior_invs + reception_invs, [], [], settings, reviews)


def _demo_guests(ds: Dataset) -> tuple[list[Guest], list[Guest]]:
    """(the three demo guests, the 97 Employees in the North with no invitation this year)."""
    demo = ds.event(DEMO_EVENT_ID)
    trio_ids = {i.guest_id for i in ds.invitations if i.event_id == DEMO_PRIOR_EVENT_ID}
    year_events = {e.id for e in ds.events if e.date.year == demo.date.year}
    busy = {i.guest_id for i in ds.invitations if i.event_id in year_events}
    trio = [g for g in ds.guests if g.id in trio_ids]
    reserved = {g.id for g in _hamburg_guests(ds.guests, demo.host_organisation_id, trio_ids)}
    reserved |= {g.id for g in _personas(ds.guests)}  # the Hamburg personas
    candidates = [g for g in ds.guests if g.tier == Tier.EMPLOYEE and g.limit_override is None
                  and (g.organisation_id == demo.host_organisation_id or g.macro_region == "North")
                  and g.id not in busy and g.id not in trio_ids and g.id not in reserved]
    candidates.sort(key=lambda g: (g.organisation_id != demo.host_organisation_id, g.id))
    if len(candidates) < DEMO_CLEAN_GUESTS:
        raise ValueError("The dataset does not have enough Employees in the North without spend this year.")
    return trio, candidates[:DEMO_CLEAN_GUESTS]


def _save_sheet(path: Path, title: str, rows: list[list]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    wb.save(path)


def write_demo_files(ds: Dataset, out_dir: Path) -> dict[str, Path]:
    """Write the demo guest list, check-in list and invoice for the Hannover event and the guest list for the
    Hamburg evening."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(DEMO_EVENT_ID)
    trio, clean = _demo_guests(ds)

    def row(g: Guest, email: str | None = None) -> list:
        return [g.name, email or g.email, ds.org(g.organisation_id).name, "yes", 0]

    people = trio + clean
    rng.shuffle(people)
    rows = [row(g) for g in people]
    original = rng.randrange(len(rows) // 2)
    rows.insert(rng.randrange(original + 1, len(rows) + 1), row(people[original], people[original].email.upper()))
    rows.insert(rng.randrange(len(rows) + 1), ["Jana Nichtgefunden", "jana.nichtgefunden@no-match.example",
                                               DEMO_HOST_NAME, "yes", 0])
    files = {"guest_list": out_dir / "guest_list_hannover.xlsx", "checkin": out_dir / "checkin_hannover.xlsx",
             "invoice": out_dir / "invoice_hannover.xlsx", "guest_list_hamburg": out_dir / "guest_list_hamburg.xlsx"}
    _save_sheet(files["guest_list"], "Guests", [["Name", "Email", "Organisation", "Gift", "Travel cost EUR"]] + rows)
    attendees = rng.sample(clean, DEMO_CHECKIN_SIZE)
    _save_sheet(files["checkin"], "Check-in", [["Email"]] + [[g.email] for g in attendees])
    _save_sheet(files["invoice"], "Costs", [["Item", "Amount EUR"], ["Venue and content", 4800],
                                            ["Side program", 1000], ["Hospitality per head", 38]])
    hamburg_rng = random.Random("demo-hamburg")
    host_id = ds.event(DEMO_LEISURE_EVENT_ID).host_organisation_id
    personas = _personas(ds.guests)
    hamburg_guests = personas + _hamburg_guests(ds.guests, host_id, {g.id for g in trio})
    hamburg_rng.shuffle(hamburg_guests)
    _save_sheet(files["guest_list_hamburg"], "Guests",
                [["Name", "Email", "Organisation", "Gift", "Travel cost EUR"]] + [row(g) for g in hamburg_guests])
    return files


# --- CLI -----------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate the synthetic dataset and the demo files.")
    parser.add_argument("--db", default="data/demo.sqlite", help="SQLite file to write")
    parser.add_argument("--demo-dir", default="demo", help="folder for the demo Excel files")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scale", type=float, default=1.0, help="volume factor (tests use 0.1)")
    parser.add_argument("--fresh", action="store_true",
                        help="delete the database file first, including its approval records")
    args = parser.parse_args(argv)

    if not args.fresh and Path(args.db).exists():
        try:
            connect(args.db).close()  # refuses a database from an older version before anything is generated
        except SchemaOutdatedError as err:
            raise SystemExit(str(err))
    ds = generate(args.seed, scale=args.scale)
    if args.fresh:
        Path(args.db).unlink(missing_ok=True)
        print(f"Started a fresh database at {args.db}.")
    conn = connect(args.db)
    try:
        save_dataset(conn, ds)
        stored = load_dataset(conn)
        # records the generator wrote itself (history reviews) are not "kept": only those from earlier runs
        kept = (len([r for r in stored.requests if r.id not in {x.id for x in ds.requests}]),
                len([d for d in stored.decisions if (d.request_id, d.approver_role) not in
                     {(x.request_id, x.approver_role) for x in ds.decisions}]),
                len([r for r in stored.event_reviews if r.id not in {x.id for x in ds.event_reviews}]))
    finally:
        conn.close()
    files = write_demo_files(ds, Path(args.demo_dir))
    print(f"Saved {len(ds.organisations)} organisations, {len(ds.guests)} guests, {len(ds.events)} events and "
          f"{len(ds.invitations)} invitations to {args.db}.")
    if any(kept):
        print(f"Kept {kept[0]} approval request(s), {kept[1]} decision(s) and {kept[2]} event review(s) "
              f"from the existing database. Use --fresh to start clean.")
    for path in files.values():
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
