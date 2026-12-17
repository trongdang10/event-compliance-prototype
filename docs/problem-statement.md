# Problem statement

## In one sentence

Event Management cannot see, per guest, how much value that person has already received this year
or how often they have been invited, so both the compliance limit and fair invitations depend on
manual cross-checking.

## What happens today

The team runs many events a year. The guests in scope are
**employees of partner banks** (assumption A27); Muster Invest staff and other
partners are out of scope. Every guest has an **annual value limit that depends on their tier**; the
prototype assumes about €200 a year for a regular employee. The limit covers
the guest's share of the event costs and any gift. This is a compliance rule, so a mistake is a real
risk, not just an inconvenience.

### The three legal layers

There is no statutory euro limit. The per-guest limit is Muster Invest's internal gift policy
("Geschenkeregelung"), which sits on three layers of law (our reading, not legal advice):

1. **Tax:** gifts above 50 € per person and year are not deductible (§ 4 Abs. 5 S. 1 Nr. 1 EStG), and
   Muster Invest can pay a flat-rate tax on benefits to third parties (§ 37b EStG).
2. **Criminal law:** granting advantages to employees of business partners can be bribery (§ 299 StGB);
   there is no fixed threshold.
3. **Securities regulation:** a bank may accept third-party benefits only if they improve the quality of
   its service, and hospitality only of reasonable minor value (§ 70 WpHG, § 6 WpDVerOV; MaComp BT 10).

### Two-sided compliance

Muster Invest limits what it **gives**; each bank limits what its staff may **accept**, from all
providers together. Muster Invest sees only its own share. The prototype therefore controls
Muster Invest's own giving, shows a warning when a bank's limit is entered and exceeded, and labels
every total "Muster Invest share only". It does not police the banks' employees.

Today the checks happen by hand in Excel and the CRM. For every guest list, someone looks up what
each person has already received this year across other events, adds the cost of the new event and
decides whether the person can still be invited. Guest lists are mostly put together by hand or
sent by the host bank.

## Two symptoms, one cause

It looks like two separate problems:

1. **The budget problem.** Is this guest still within their annual limit? Answering it means
   collecting costs from many events, some planned, some held, some already invoiced. After an
   event the cost per guest can still change: if only 20 of 100 registered guests come, each
   attendee's share of the venue and catering is five times higher than planned, and a guest who
   was fine before the event can be over the limit afterwards. Nobody sees this unless they
   recalculate.
2. **The fairness problem.** Some people are invited again and again, others almost never. Without
   a count of invitations per person this stays invisible, and a hand-picked list naturally repeats
   the same familiar names.

Both have the same cause: **there is no ledger per guest.** If every guest had one record of every
event, every cost (planned, provisional or final) and every invitation, then "can we still invite
this person?" and "who has not been invited for a while?" would be simple lookups instead of
manual research.

## Who is affected

- **The Event Management team**, who do the cross-checking for every list and every event.
- **The team lead and Compliance**, who carry the risk and need to explain each exception later.
- **Guests and partner banks**, who notice when invitations always go to the same people.

## The risks

- **Compliance breaches** that are found late or not at all, especially after events with low
  attendance.
- **No audit trail:** when an exception is made, it is hard to show later who decided it and why.
- **Manual effort that grows with every event.** Every manual check is repeated for each
  new event.
- **Warnings people learn to ignore.** A check that raises too many false alarms is soon skipped.

## What the prototype shows

1. The budget and the fairness questions are **one data problem**: a computed ledger per guest
   answers both, and every number on screen traces back to individual ledger entries.
2. **Most of the manual cross-checking can be automated:** an imported guest list is checked in
   seconds, and after the event the check-in list and the invoice update everyone's budget.
3. **There is a clear path into common company tools** (Dynamics 365, Power Automate,
   Power BI); see `integration-architecture.md`.

The system only **suggests and warns**. People decide: exceptions are possible with a reason and a
second person's approval.

## What the prototype is not

- It is not connected to Dynamics 365; that part is a design.
- It is not legal advice: the legal readings above are assumptions to be confirmed by Compliance and the tax department.
- All data is synthetic. All people, banks and partners are fictional.
- There is no real login and no email is sent.
- The cost-allocation rules are **adjustable settings, not legal statements.** The real rules must
  come from Compliance (see the open questions in `assumptions-and-decisions.md`).
