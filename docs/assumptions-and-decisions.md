# Assumptions and decisions

The prototype rests on the assumptions below. Each one is a setting or a documented choice, so it can
change once the real rules are known. The decision log records what was chosen, what the
alternative was and why. The questions at the end are for the Event Management team and Compliance.

## Assumptions

| # | Assumption | Note |
|---|---|---|
| A1 | Limits apply per **calendar year**, per tier. Each person can have an individual override. | Configurable |
| A2 | Guests are employees of partner banks only (A27) | Muster Invest staff and other partners are out of scope. The tiers apply equally to all banks; bank-specific limits are optional and informational (A20) |
| A3 | Example limits: Employee €200, Team Lead €300, Manager €500, Board €800 | **Assumed values.** |
| A4 | Each tier has a tolerance (default 10%) | Configurable |
| A5 | Event cost = shared costs (venue, catering, programme) **split evenly** + gifts **charged only to the recipient** | |
| A6 | After the event, shared costs are split among **actual attendees** by default | The more conservative choice. German tax authorities treat company events (Betriebsveranstaltungen) this way (BFH VI R 31/18). Can be switched to "registered guests" |
| A7 | Registered guests who do not show up are not charged | |
| A8 | Fairness counts invitations to events dated within the last 12 months or later (invitations already sent for upcoming events count), compared within the same tier and the pool that fits the event | |
| A9 | Expected attendance rate: 70% by default (90% for small events, R7), configurable. In production it would come from the history of similar events (D16). Used to estimate per-head cost before the event | |
| A10 | The CRM is Microsoft Dynamics 365 (Dataverse) | Only affects the integration document |
| A12 | The annual limit per guest covers all event costs and gifts; defaults 200 / 300 / 500 / 800 €. | Gift-only caps in published policies are 75–100 € per year (Adler Group 75 €, emeis 100 € including invitations); an all-in cap must be higher; FINRA's gift cap is 300 USD per year since March 2026 |
| A13 | Hospitality cap 60 € gross per person per event | Medtech industry orientation 50–60 € including drinks (BVMed); Kroschke policy 60 € |
| A14 | Gift tax threshold 50 € gross per recipient and calendar year | § 4 Abs. 5 S. 1 Nr. 1 EStG |
| A15 | Above the limit: prior approval by the supervisor (team lead) and Compliance | Published conflict-of-interest policies; Portigon code |
| A16 | Leisure-only events need a Compliance review | Portigon code |
| A17 | Muster Invest applies § 37b uniformly for the year; business hospitality is excluded | § 37b EStG; BMF letter of 19 May 2015 |
| A18 | The § 37b base is allocated by booked seats (empty seats reduce it) | BFH decision on VIP boxes (summary by Forvis Mazars) |
| A19 | Compliance-budget allocation default: attendees (conservative), configurable | BFH VI R 31/18 (employee events) as analogy |
| A20 | Bank-specific limits are optional and information only: shown as a warning, never approved by Muster Invest | Practice guidance to consider the recipient company's policies; Project owner |
| A21 | The prototype sees only Muster Invest's share; guests confirm their own policy | MaComp BT 10 registers are per bank and generic for minor benefits; GDPR |
| A22 | Calendar year | Tax thresholds are per calendar year |
| A23 | CRM = Dynamics 365 Customer Insights – Journeys (events, registrations, check-ins); Excel for bank lists and costs | Microsoft Learn |
| A24 | Guest selection never uses sales data | § 299 StGB; § 37b treatment of sales contests; Ergo/Budapest case |
| A25 | Public office holders always need Compliance approval | §§ 331 ff. StGB; BaFin internal guideline (25 € threshold) |
| A26 | RIS what-if: 100 € per year | EU Commission proposal 2023; final applicability unconfirmed |
| A27 | Guests are partner-bank employees only | Project owner |

All of these are assumptions, not legal advice. They are to be confirmed by Muster Invest's
Compliance and tax department. The legal map is on the How it works page.

## Decision log

| # | Decision | Alternative considered | Why |
|---|---|---|---|
| D1 | Warn + exception with reason | **Hard block** on breach | Keeps the decision with the team lead while leaving an audit trail. A hard block is legally safer but rigid. It can be switched on if Compliance requires it |
| D2 | Split costs among actual attendees | Split among registered guests | More conservative, close to the tax authority's approach. Switchable |
| D3 | Count invitations (not attendance) for fairness | Count attendance | Invitations are what the team controls |
| D4 | Calendar year for budget, rolling 12 months for fairness | One time window for both | The budget rule is annual. Fairness needs a continuous view without a January reset |
| D5 | Python/Streamlit app + integration document | Native Power Platform; Excel + script | A reliable demo with testable logic. The rules engine can be reused as an Azure Function |
| D6 | Use an expected attendance rate when estimating cost | Assume 100% attendance | Fewer retroactive breaches |
| D7 | The main flow checks an imported list | The system picks guests | Lists usually come from the host bank. The team needs to check lists, not replace them |
| D8 | Reserve budget at registration | Reserve at invitation | Avoids false alarms, so the team does not learn to ignore warnings |
| D9 | Four eyes: team lead approves 🟠, Compliance approves 🔴 | Team lead approves everything | Organisers should not approve exceptions for their own events |
| D10 | Post-event data loaded from files | Ticking guests by hand | Automation must not create new manual work |
| D11 | Even distribution by default, "strategic" flag with reason | Prioritise by sales volume or influence | Transparency. Allocating invitations by sales volume may conflict with inducement (Zuwendungen) rules (hypothesis, to be confirmed by Compliance) |
| D12 | The checked list sent back to the host bank shows each guest's light and what happened to them, but no budget figures | Include budget used and limit | A guest's budget is managed by Event Management; the bank needs to know who is invited, not the amounts |
| D13 | The small-event warning includes the gift and shows the planned cost per guest that the lights use | Show the shared cost only | The gift counts toward the limit; two different "per head" numbers on one screen confused the review |
| D14 | A flagged guest is replaced at most once, and the link is stored | Remember the replacement only on the page | A leftover choice must never invite a second replacement, and the exported list can say who replaces whom |
| D15 | Approval requests and decisions need the person's name | Allow a blank name | The audit trail (R6) must say who asked and who decided |
| D16 | Fixed default attendance rates (70% / 90%) in the prototype | Rates computed from the history of similar events | Synthetic history would make the demo numbers arbitrary; the rates are settings, and history is a production step |
| D17 | A settled event keeps the cost split and the travel setting it was settled with | Recompute settled events with the current settings | Final numbers must not move when someone changes a setting; Compliance needs stable figures |
| D18 | Two approvals (Team Lead + Compliance) for orange and red; supersedes D9 | Team lead approves orange, Compliance approves red | The conflict-of-interest policy of April 2024 asks for approval by the supervisor and Compliance (A15). Both must be different people and not the requester |
| D19 | Bank limits are information only | Muster Invest approves on behalf of the bank | Muster Invest cannot see the other benefits a guest receives and does not decide for a bank (A20, A21). The warning shows, the planner decides |
| D20 | All cost categories count by default; venue/content can be excluded | Count only hospitality and side program | The team described its practice as counting the whole per-head budget. Content is arguably not a personal benefit, so it can be excluded in Settings (A12) |
| D21 | Hospitality cap and leisure events go to a Compliance event review | Block such events, or ignore the cap | Compliance decides case by case; the review is append-only and the creator cannot review (A13, A16) |
| D22 | § 37b base by booked seats, hospitality excluded | Base by attendees, hospitality included | Empty seats reduce the base and business hospitality is outside § 37b unless part of an overall package (A17, A18). This differs on purpose from the compliance allocation (A19) |
| D23 | partner-bank-only scope | Mixed guest population | Decision of the project owner (A27) |
| D24 | A database from before this update is refused with a regenerate message | Migrate old databases | The demo data is regenerated with `--fresh`; a migration would add code for no use |

## Questions to answer before real use

- What are the real limits per tier? Where is the rule defined?
- Who decides the guest list: Muster Invest, the host bank, or both? In what form does the list arrive (Excel, email, CRM)?
- Who approves exceptions: team lead, Compliance, or both depending on the threshold?
- Where do attendee lists and invoices live today, and how long after the event do they arrive?
- How is guest data classified in the CRM (region, bank, tier, topic)?
- Does Compliance accept exceptions or require a hard block?
- How are costs for no-shows booked?
- Do travel and hotel costs paid by Muster Invest count toward the limit?
- For small, targeted events, who picks the guests? Should the fairness rule apply there?
- What is the real Geschenkeregelung: which limit per person and year, which tiers, does it cover the whole event or the gift only?
- Does the limit count the whole per-head budget, or are venue and content excluded?
- Is a hospitality cap per person and event in force, and at what amount?
- Which events go to a Compliance review: leisure events only, or also events above the hospitality cap?
- Are the approvals Team Lead plus Compliance for orange and red cases, or only for red?
- Does Muster Invest apply § 37b EStG for event guests, and who prepares the notification?
- Do the banks tell Muster Invest their own limits, and may they be stored?
- Which CRM module holds events, registrations and check-ins today: Dynamics 365 Customer Insights – Journeys or something else?
- Is the guest's confirmation of their own bank's policy collected at registration today?
- How are invitations for partner-bank staff treated under § 70 WpHG?
- Do the bank lists arrive with the bank's own compliance clearance?
- Does a stricter rule of a bank bind the team, or only the guest?
- How is the same person recognised across Excel and the CRM?
- Which manual step today is the most error-prone?
- Who receives the warnings?
