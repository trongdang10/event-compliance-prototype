# Demo script (at most 20 minutes)

A click-by-click walk through the prototype for someone seeing it for the first time. Every number below
is what a freshly generated database (seed 42) shows, recorded by walking through these steps;
`tests/test_end_to_end.py` pins the engine numbers of the Hannover and Hamburg flows (150.71, 100.00,
340.00, 328.00, 353.00, the 20 breaches, the § 37b base 35.00 and tax 10.50, the bank report totals,
192.86 and 55.00); the dashboard tiles, the Compliance queue counts and the names are from the recorded
walk-through only. All people and banks are
fictional. The prototype shows Muster Invest's share only and is not legal advice: every limit
is an assumption (see the How it works page).

## Before the demo (checklist)

- Stop the app before `git checkout` and before any `--fresh` run.
- Run `pip install -e ".[dev]"`, then `pytest tests/test_end_to_end.py`.
- In a real browser, check step 3.6 (re-tick **No gift for this guest** if the box is cleared) and which
  Approvals tab shows after approving the Hamburg review.

## Before the demo

```bash
source .venv/bin/activate   # the project's virtual environment (see README)
python -m eventcomp.generator --db data/demo.sqlite --demo-dir demo --seed 42 --fresh
streamlit run app/Dashboard.py
```

- After pulling the branch, run `pip install -e ".[dev]"` again: Faker is pinned (`faker==40.69.0`), and
  every person named below comes from Faker. Run `pytest tests/test_end_to_end.py` before the demo; it
  pins "Dörte Hettner", so another Faker version would fail it and the names here would be wrong.
- **Stop the app before running the generator with `--fresh`, or restart it afterwards.** A running
  app keeps its cached connection to the deleted file, shows old data and fails on its first write.
- Start from a fresh database every time: approvals and event reviews are append-only, so a database
  from an earlier run still has its invitations and records.
- The synthetic data is for **2026**. The dashboard opens on the latest year with data.
- Keep these files at hand: `demo/guest_list_hannover.xlsx`, `demo/checkin_hannover.xlsx`,
  `demo/invoice_hannover.xlsx` and `demo/guest_list_hamburg.xlsx`.
- The sidebar shows the demo user: **Anna Organiser**, role **Organiser**. Three people play the
  approvals: Anna Organiser (Organiser, creator of both events), **Tom Teamlead** (Team Lead) and
  **Cora Compliance** (Compliance). To change person, type the name and pick the role in the sidebar.

| Min | Step |
| :- | :- |
| 0-2 | 1 Dashboard |
| 2-8 | 2 Hannover list, two approvals |
| 8-13 | 3 Hamburg list: public office, bank warning, gift, event review |
| 13-17 | 4 After the event |
| 17-19 | 5 Reports |
| 19-20 | 6 How it works |

## 1. Status quo: Dashboard (2 min)

- The tiles show **252 yellow, 60 orange and 461 red guests** this year, and two tiles for the new
  rules: **Event reviews pending 1** (the Hamburg evening, see step 3) and **Gift > €50 (tax) 320**
  (guests whose gifts this year add up to more than 50 €). **Compliance queue 92** is everything
  Compliance has to look at: the pending review plus 80 retroactive breaches and 11 events with
  hospitality above the cap from the history. The tile *Retroactive breaches* shows **0**: it counts
  only invitations that this tool checked, and the generated history has none. The 80 in the queue are
  every guest whom a held event of this year pushed over the limit, including events whose lists this
  tool never saw (the Approvals page says so under the table).
- Under *Status quo vs. system*, for Employees: Gini **0.60 → 0.09**, the top 10% of guests got
  **45% → 12%** of the invitations, and **404 → 0** guests over their limit. In the status quo some
  employees were invited up to 17 times this year, with the fair ranking nobody more than 3 times.
- The caption says *Limits: Assumed Muster Invest policy (200 / 300 / 500 / 800 €)* and *Totals
  are Muster Invest's share only*.

Message: the budget and the fairness problems are one data problem, a missing ledger per guest. The
limits are assumptions, not Muster Invest's real numbers.

## 2. Hannover: check the list, two approvals (6 min)

1. **Events**: the table lists **Digitalisation Forum Hannover**, 10 Dec 2026, purpose *Mixed
   (professional part + side program)*, 100 planned invites, and **Wine Evening Hamburg** (step 3).
   The host is Regionalbank Elbe-Nord eG, a fictional bank in Hamburg.
2. **Check Guest List**: pick **Digitalisation Forum Hannover · 10 Dec 2026** and upload
   `demo/guest_list_hannover.xlsx`. The summary reads **97 green · 0 yellow · 2 orange · 1 red:
   100 matched, 1 unmatched, 1 duplicate**. The planned cost is **€150.71** per guest: 6000 /
   (100 × 70% expected attendance) + 40 per head + 25 gift.
   - Unmatched: *Jana Nichtgefunden* (row 101) is not a known guest.
   - Duplicate: row 16 repeats an earlier guest and is counted once.
3. Under **Guests over their limit** (orange and red both need Team Lead and Compliance):
   - 🟠 **Heinz-Jürgen Heintze** (advisor): used €57.29 + this event €150.71 of €200.00 (104%).
   - 🟠 **Dieter Schäfer**: used €63.29 + €150.71 (107%).
   - 🔴 **Alwine Schleich** (advisor): used €109.29 + €150.71 (130%), needs a written justification.
4. Dieter Schäfer: tick **Use replacement** (suggested: *Adem Conradi*, green, no invitation in the
   last 12 months). Alwine Schleich: tick **Use replacement** (*Adriane Schmiedecke*).
5. Heinz-Jürgen Heintze stays: reason `Keynote speaker on digital banking`, **Request approval**.
   The card says *Approval requested by Anna Organiser · 0 of 2 approvals · waiting for Team Lead
   and Compliance*.
6. **Create invitations**: *Created 99 invitation(s)* (97 green and the 2 replacements) and
   *Waiting for approval (1): Heinz-Jürgen Heintze*.
7. **Approvals** (the sidebar user changes the buttons you can use):
   1. As Anna (role Team Lead), **Approve**: *The requester cannot decide their own request
      (four-eyes principle).*
   2. As **Tom Teamlead**, role **Team Lead**, **Approve**: *Approved: Heinz-Jürgen Heintze (Regionalbank Elbe-Nord eG).*
      That is one of two approvals.
   3. As Tom with role **Compliance**, **Approve**: *The same person cannot give both approvals.*
   4. As **Cora Compliance**, role **Compliance**, **Approve**. The History table shows both
      decisions with approver, role and time.
8. **Check Guest List**: pick the event and upload the list again. Heinz-Jürgen's card says
   *Approved by Team Lead (Tom Teamlead) and Compliance (Cora Compliance)*. **Create invitations**:
   *Created 1 invitation(s)*, *Already invited (97)*, *Already replaced (2): Dieter Schäfer, Alwine
   Schleich*. The event has **100 invitations**.
9. **Events → Simulate registrations**, event Digitalisation Forum Hannover: *100 invitation(s)
   set to registered*. This stands in for the registration tool: from now on each guest's cost is
   reserved, and every tenth guest has not confirmed their bank's policy.

## 3. Hamburg: public office, bank warning, gift, event review (5 min)

Wine Evening Hamburg: 17 Dec 2026, purpose **Leisure**, 30 planned invites, fixed €900 (of which €600
side program), €75 hospitality per head, gift €25. Planned cost per guest: 900 / (30 × 70%) + 75 + 25
= **€142.86**.

1. **Check Guest List**: pick **Wine Evening Hamburg · 17 Dec 2026** and upload
   `demo/guest_list_hamburg.xlsx`. A warning says *Compliance must approve this event before
   invitations can be created: Leisure event; Hospitality €75.00 per person is above the €60.00 cap*,
   and **Create invitations** is disabled. The summary reads **11 green · 0 yellow · 0 orange · 1
   red: 12 matched**.
2. The red guest is **Peter Lang**, a public office holder (*Public office holder: Compliance approval
   required*): red regardless of the amounts (his usage is 71%).
3. **Jonas Albers** (Team or Department Lead, advisor) is green (used €50.00 + €142.86 of €300.00,
   64%), but under *Gift and bank-limit notes*: *Over the acceptance limit of Regionalbank Elbe-Nord eG:
   €192.86 of €150.00 (Muster Invest share only)*. The bank limit is information only: the light
   and the approvals follow Muster Invest's limit. The planner decides.
4. **Carla Weber** (Board Member) is green (used €80.00 + €142.86 of €800.00), but *Gift > €50.00/year:
   tax deduction lost for all gifts to this person (gifts this year: €55.00)*. Tick **No gift for this
   guest**: her cost for this event drops to **€117.86** and the note disappears.
5. **Approvals → Event reviews**. As Anna (role Compliance), write any reason and **Approve**: *The
   person who created the event cannot review it.* As **Cora Compliance**, role **Compliance**, reason
   `Wine tasting for existing clients; hospitality accepted once.`, **Approve**: *Approved: Wine
   Evening Hamburg.* The Dashboard tile *Event reviews pending* is now 0. Reject on an event review is
   final in this prototype; to undo it, regenerate with `--fresh`.
6. **Check Guest List**, upload the Hamburg list again, tick **No gift for this guest** for Carla
   Weber again if the box is cleared, **Create invitations**: *Created 11 invitation(s)*, *Waiting for approval (1): Peter Lang*.
7. Optional, if time allows: Peter Lang needs a written justification of at least 20 characters (a
   short text gives *Red cases need a written business justification of at least 20 characters.*),
   then Tom and Cora approve as in step 2, and *Created 1 invitation(s)* gives **12 invitations**.

## 4. After the event: Hannover (4 min)

1. **Post-Event**: type `Hannover` into the event box (the list has about 500 events, oldest first),
   then pick event Digitalisation Forum Hannover: upload `demo/checkin_hannover.xlsx`, **Import
   check-in**. Result: **20 attended · 80 no-show**. *Hospitality per attendee* shows **€40.00**.
   *Attended without a policy confirmation (2)*: Birte Hein and Jovan Rogner.
2. **Retroactive breaches (20)**: each attendee went 🟢 → 🔴, used **€150.71 → €365.00**. Only 20 people
   now share the €6,000 fixed costs: 6000 / 20 + 40 per head + 25 gift. The first row is the advisor
   **Dörte Hettner** (Regionalbank Elbe-Nord eG, limit €200.00): €150.71 before the event, €365.00 after
   it, because of the no-shows. The Dashboard tile *Retroactive breaches* shows **20**: the Hannover
   attendees, whose invitations this tool checked. *Compliance queue* is **111**: the tab *Compliance
   queue* on Approvals lists **100** retroactive breaches (80 from the history, which this tool never
   checked, plus the 20 from Hannover) and the 11 events above the hospitality cap.
3. Optional (decision D2): **Settings**, *After the event, split fixed costs among* **Registered
   guests**, **Save**. On **Post-Event** the share is **€100.00** (6000 / 100 + 40) and there are no
   retroactive breaches. Switch back to **Actual attendees (more conservative)** and **Save**.
4. Upload `demo/invoice_hannover.xlsx`, **Import invoice**. The invoice has category rows (*Venue and
   content* 4800, *Side program* 1000, *Hospitality per head* 38). The event is **settled**, the
   ledger shows a share of **€328.00** per attendee (5800 / 20 + 38) and the €25 gift, basis
   *settled*. *Hospitality per attendee* is now **€38.00**, below the €60 cap.
5. **Guest Profile**, search `doerte.hettner`: *Used in 2026* **€353.00** (328 + 25), *Gifts in 2026*
   **€25.00**, light red. *Cost breakdown*: venue and content €240.00, hospitality €38.00, side
   program €50.00, gift €25.00.

## 5. Reports (2 min)

1. **Reports**, tab *§ 37b list*: pick **Digitalisation Forum Hannover**. **20 rows**, each with side
   program **€10.00** (1000 / 100 booked seats), travel and hotel €0.00, gift **€25.00**, base
   **€35.00** and a flat-rate tax estimate of **€10.50** (30%). Hospitality and venue are not in the
   base. The Excel download has a second sheet with the German notification text for each guest. The
   screen says the tax figure is an estimate.
2. Tab *Bank report*, bank **Regionalbank Elbe-Nord eG**: the disclaimer says *Contains only benefits
   provided by Muster Invest*. *Annual totals* include **Dörte Hettner €353.00** (advisor),
   **Jonas Albers €50.00** and **Carla Weber €80.00**. In the *Benefits* table the two Autumn Reception
   Hamburg rows (Jonas and Carla) say *Not confirmed* under *Policy confirmed*; Dörte's Hannover row
   says *Yes*.

## 6. How it works (1 min)

The **How it works** page: the legal map (rule, source, what the prototype does), the two-sided
compliance table (Muster Invest limits what it gives, each bank limits what its staff may accept),
*What the prototype cannot see* and *Not legal advice*. Close with the open questions at the end of
`docs/assumptions-and-decisions.md`.

## Only if asked: Settings

- **Settings**, preset *What-if: EU Retail Investment Strategy (100 € per year)*, **Load preset into
  the form**, **Save**. The Dashboard caption says *Limits: What-if: EU Retail Investment Strategy
  (100 € per year)* and the tiles become **476 yellow, 157 orange and 1220 red** guests when
  this is shown after steps 2 to 4 (on a fresh database before step 2: 476 / 157 / **1200**). The
  applicability of the proposal is not confirmed (assumption A26). Load the preset *Assumed Union
  Investment policy* and **Save** to go back: 252 / 60 / **481** after steps 2 to 4, 252 / 60 / **461**
  on a fresh database.
- Also on the page: counted cost categories, the 50 € gift threshold, the 60 € hospitality cap,
  § 37b on or off with the flat-rate tax rate, and the bank limits table (the demo has one: Regionalbank
  Elbe-Nord eG, Team or Department Lead, €150.00).

## If something goes wrong

Stop the app, run the generator with `--fresh` (command above) and restart the app.
