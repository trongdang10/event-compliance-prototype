# How it works

This page maps every rule in the prototype to its source and says what the prototype does with it.
Rule numbers (R…) refer to the rules listed below; assumption numbers
(A…) and decision numbers (D…) refer to `assumptions-and-decisions.md`. Where a rule rests on a
reading of the law, it is an **assumption** to be confirmed by Muster Invest's Compliance and tax
department, not a fact.

## What the prototype checks

| Rule | Source | What the prototype does |
| :- | :- | :- |
| R0′ Guest scope | Decision of the project owner (A27) | Only employees of partner banks are guests; an imported row whose organisation is not a bank is listed as "out of scope" and never invited |
| R0″ Roles of bank staff | Assumption (A3, A12) | Four tiers with display labels Employee / Advisor, Team or Department Lead, Division Head, Board Member; default annual limits 200 / 300 / 500 / 800 €, tolerance 10 %; guests carry an advisor flag and a public-office flag |
| R1 Budget used | Muster Invest's internal gift policy ("Geschenkeregelung"), numbers assumed (A1, A12) | Per guest and calendar year, adds settled, provisional and reserved costs; guests who are only invited reserve nothing |
| R2 Planned cost | Assumption (A5, A9) | Shared costs ÷ (planned invites × expected attendance rate), plus per-head costs and the gift, so the lights do not jump when a list changes |
| R3 Traffic light | Assumption (A3, A4) | Green below 80 % of the limit, yellow up to 100 %, orange up to the tolerance, red beyond it; all thresholds are settings |
| R4 Post-event check | BFH VI R 31/18 as analogy for splitting by attendees (A6, A19) | Check-in list and invoice re-split the costs; guests who turn orange or red because of no-shows are listed as retroactive breaches |
| R5 Fair suggestions | Assumption (A8) | Ranks guests by fewest invitations in the last 12 months, then by remaining budget; strategic picks need a reason |
| R6′ Approval chain | Published conflict-of-interest policies; Portigon code (A15) | Orange and red guests need two approvals before the invitation, Team Lead and Compliance, by different people who are not the requester; red also needs a written justification of at least 20 characters; records are append-only |
| R7 Small events, other regions | Assumption (A9) | Small events use a higher attendance rate and show a warning; national events skip the region filter; travel and hotel are charged to the guest |
| R8 Cost categories | Assumption (A12, A17) | Shared costs are planned and invoiced as venue and content, hospitality and side program; all three count toward the limit by default and venue and content can be excluded; individual costs and the gift stay per guest |
| R9 Gift tax counter | § 4 Abs. 5 S. 1 Nr. 1 EStG, 50 € threshold (A14) | Sums the gifts per guest and calendar year, including the planned gift; above 50 € a badge appears and the planner can choose "no gift for this guest"; the light does not change |
| R10 Hospitality cap | Industry orientation of 50–60 € per person (A13) | Planned hospitality per person above 60 € sends the event to a Compliance review; actual hospitality per attendee above the cap appears in the Compliance queue |
| R11 Event purpose | Portigon code (A16) | Every event is training, product information, mixed or leisure; leisure events need a Compliance review |
| R12 Compliance event review | Portigon code (A16) | Invitations stay blocked until a Compliance user approves the event; the reviewer cannot be the creator; reviews are append-only |
| R13 Bank limits | Practice guidance to consider the recipient's policy; decision of the project owner (A20) | Optional limits per bank and tier; a guest over the bank's limit gets a warning badge, but the light and the approvals follow Muster Invest's limit only |
| R14 Public office holders | §§ 331 ff. StGB; BaFin internal guideline with 25 € (A25) | A guest holding public office is always red, with the reason "Public office holder: Compliance approval required" |
| R15 Compliance queue | Prototype design choice (no source) | One list of open red requests, pending event reviews, retroactive breaches and events over the hospitality cap |
| R16 § 37b list and bank report | § 37b EStG; BMF letter of 19 May 2015; BFH decision on VIP boxes; MaComp BT 10 (A17, A18, A21) | Per attendee: base = side program share by booked seats + travel and hotel + gift, hospitality and venue excluded; tax estimate = base × 30 %; German notification text; annual report per bank with the note that it holds Muster Invest's benefits only |
| R17 Policy confirmation | MaComp BT 10 registers are per bank and generic for minor benefits; GDPR (A21) | Registration can carry the guest's confirmation that taking part complies with their bank's policy; attendees without it are listed, nothing is blocked |
| R18 No sales data | § 299 StGB; § 37b treatment of sales contests; Ergo/Budapest case (A24) | The guest model and the fair suggestion take no sales or volume input; a test guards this |
| R19 EU RIS what-if | EU Commission proposal of 2023 (A26) | A settings preset fills all limits with 100 € per year; the user still has to save it; whether it applies after the final text is not confirmed |

## Two-sided compliance

The three legal layers are tax (the 50 € gift threshold and § 37b EStG), criminal law (§ 299 StGB, no
fixed threshold) and securities regulation (§ 70 WpHG with § 6 WpDVerOV; on the bank's side MaComp BT 10).
Muster Invest limits what it gives; each bank limits what its staff may accept.

| | Giver: Muster Invest | Receiver: the guest's bank |
| :- | :- | :- |
| Whose rule | Muster Invest's internal gift policy, numbers assumed | The bank's own policy and its register of benefits |
| What is limited | What Muster Invest gives per guest and year | What a bank employee may accept from all providers together |
| What the prototype does | Computes the light, asks for the two approvals, keeps the audit trail | Shows a warning badge if the bank's limit is entered and exceeded; asks the guest to confirm (R17) |
| Who decides | Muster Invest's team lead and Compliance | The bank and the guest |

The light and the approvals follow Muster Invest's own limit only. Muster Invest does not
approve anything on behalf of a bank, and its tolerance does not apply to a bank's limit. Every total
shown for a guest is labelled "Muster Invest share only".

## What the prototype cannot see

- **Benefits from other providers.** A guest may receive gifts and invitations from many companies; the
  prototype only sees Muster Invest's share, so no total on screen is the guest's full amount.
- **The real Geschenkeregelung numbers.** The limits, the hospitality cap and
  the other thresholds are assumptions with sources (A3, A12, A13) and can be changed in Settings.
- **Banks' own policies**, unless someone enters them as bank limits. They are optional and informational.
- **Whether a guest keeps within their bank's rules.** Only the guest's own confirmation, if given, is recorded.

## Not legal advice

This prototype is not legal advice. Every threshold and every reading of a law on this page is an
assumption, labelled as such in `assumptions-and-decisions.md` with its source. They are to be confirmed
by Muster Invest's Compliance and tax department before anyone relies on them; the settings exist
so that the real values can replace the assumed ones.
