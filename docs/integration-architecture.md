# Integration architecture: from the prototype into Dynamics 365

The prototype runs on its own: a Python rules engine, a small SQLite database and a Streamlit app.
This document describes how the same rules would run inside common company tools,
assuming the CRM is Microsoft Dynamics 365 on Dataverse (assumptions A10 and A23). It is a design: nothing
here has been built or tested against a real Dynamics environment.

## The idea in one picture

```
 Host bank's Excel list ─┐                       ┌─> Power BI (dashboard, fairness report)
 Registration tool ──────┤                       │
 Invoice (Excel / ERP) ──┤                       │
                         v                       │
                Dataverse tables  <──────>  Power Automate flows
                (guests, events,                 │        ^
                 invitations,                    v        │
                 approvals)              Rules engine (Azure Function)
                                         the prototype's eventcomp package
```

The rules engine (`src/eventcomp/`) has no user interface code. Its functions take data in and
return results, which is what makes it reusable as a service.

## Which tool holds what (assumption A23)

- **Dynamics 365 Customer Insights – Journeys** holds the events, the registrations and the check-ins.
- **Excel** keeps the banks' guest lists and the cost files (invoices).
- **Matching** between the two uses the email address and the CRM contact id; rows that match neither
  are listed as unmatched, and rows of organisations that are not banks as out of scope.
- **Notifications** (for example the § 37b notice to recipients and the Compliance queue) would go out
  through Power Automate. This is documented only and not built; the prototype produces the German
  notification text and the Excel lists, nothing is sent.

## Where the data lives

| Prototype | Dataverse | Notes |
|---|---|---|
| Organisation | **Account** (standard table) | Type: Muster Invest, bank or partner; federal state and macro-region as columns |
| Guest | **Contact** (standard table) | New columns: tier, individual limit override, macro-region, topics of interest |
| Event | Custom table, or the event table of Dynamics 365 Customer Insights – Journeys if the team already plans events there | Planned invites, fixed costs, cost per head, gift value, expected attendance, status (planned / held / settled), actual costs |
| Invitation | Custom table, or the event registration table of the same module | Status (invited / registered / declined / attended / no-show), gift yes/no, travel and hotel, source, strategic flag and reason, light at invitation, replaced guest |
| Approval request and decision | Two custom tables | Append-only: no role gets update or delete rights on them, so the audit trail cannot be changed |
| Tier limits and settings | A configuration table, or environment variables | Limits, tolerance, light thresholds, allocation method, hard block |
| Ledger | Not stored | Computed by the engine from events and invitations, so it cannot drift from them. It can be written to a reporting table for Power BI |

## The rules engine as an Azure Function

The `eventcomp` package runs unchanged in an Azure Function (Python). Each endpoint wraps one use
case the prototype already has and tests:

| Endpoint | What it does | Prototype function |
|---|---|---|
| Check a guest list | Match rows to contacts, light and required action per guest, replacement suggestions | `check_guest_list`, `replacements` |
| Light for one invitation | Light and action when an invitation is created or changed | `light_for_invitation` |
| Post-event check | Apply the check-in list, re-split the costs, list retroactive breaches | `apply_checkin`, `post_event_breaches` |
| Settle an event | Apply the invoice and make the numbers final | `apply_invoice` |
| Suggest guests | Fair ranking for a tier and an event, with strategic picks | `selection_candidates`, `plan_selection` |

The function reads the data it needs from Dataverse (Web API) and returns results; Power Automate
writes them back. The engine never writes to the CRM itself.

## Power Automate flows

| Trigger | Flow |
|---|---|
| A guest list arrives (Excel in a SharePoint folder or an email attachment) | Call "check a guest list", write the checked list back as a coloured Excel for the host bank (light and status per guest, no budget figures, decision D12) |
| An invitation is created | Call "light for one invitation", store the light. For orange or red, start two approvals: the team lead and Compliance (D18); the requester cannot approve their own request |
| A guest registers in the registration tool | Set the invitation to registered: from now on the cost is reserved in the guest's budget (D8) |
| The check-in list is available after the event | Call "post-event check"; notify the team about retroactive breaches |
| The invoice arrives | Call "settle an event"; the event's numbers become final |
| Every night | Refresh the reporting data for Power BI |

## Check-in data from the registration tool

In the prototype the check-in list is an Excel file with one column of email addresses. In
production the same list comes from the event registration tool, either as an export the flow
picks up or through the tool's API. Either way, nobody ticks attendees by hand (D10).

## Reporting in Power BI

The dashboard tiles and the fairness comparison move to Power BI on top of Dataverse: guests per
light this year, retroactive breaches, pending approvals, strategic picks, and the distribution of
invitations per tier.

## Security and data protection

- Roles: organisers request exceptions; a team lead and Compliance both approve orange and red cases (D18). Nobody can approve their own request.
- Approval records are append-only.
- Files sent to host banks contain each guest's light and status, but no budget figures.
- The prototype uses only synthetic data. Real guest data stays in the existing Microsoft
  environment and its data-protection rules.

## A possible path

1. **Pilot:** keep the Excel lists, run the engine as a function, and let one flow check every
   incoming list and return the coloured file.
2. **Data:** add the columns and tables above to Dataverse and let flows keep invitations and
   approvals there.
3. **Automation:** connect the registration tool and the invoice process, and move reporting to
   Power BI.

## Extensions mentioned in the presentation

These are out of scope for the prototype:

- **Smart identity matching:** fuzzy name/email matching, duplicate detection across Excel files.
- **Tier changes mid-year:** apply the new limit from the change date, with a log entry.
- **Bank mergers:** merge organisations while keeping each guest's history.
- **Registration tool integration:** pull check-in lists automatically instead of importing files.
- **Extended "strategic" flag:** weighting by role, limits on how often the flag is used, Compliance
  reporting.

## Open questions

The questions for the real team are listed in `assumptions-and-decisions.md`. For the integration
the most important are: where attendee lists and invoices live today, how guest data is classified
in the CRM, and whether Compliance accepts exceptions or requires a hard block.
