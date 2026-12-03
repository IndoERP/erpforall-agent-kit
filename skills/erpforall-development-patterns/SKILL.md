---
name: erpforall-development-patterns
description: Plan ERPForAll addon changes reuse-first. Read before designing a model, view, menu, action, dashboard, report or client component, and record why a new surface is needed.
---

# Reuse first, extend second, create last

1. State the user role, task, existing entry point and outcome. Pin the framework revision and identify the installed addon set when known.
2. Inventory what exists: use `erpforall-addon-graph context "<task>"`, `addon <name>`, and `model <name>` with the relevant addon paths. Follow the view, action, menu and dependency references into source. Search XML and report definitions directly too: a graph miss is not proof of absence. Record candidate external IDs and source paths.
3. Reuse if a filter, group-by, default context, existing action or report covers the task. Extend the existing surface when the audience and workflow are the same. Create only if a distinct workflow, audience, navigation or reporting grain cannot be served cleanly. If the target configuration is unknown, state what still needs verification.

## Choose the smallest pattern

| Need | Prefer | Existing pattern |
| --- | --- | --- |
| Add related fields or a shortcut on an existing form | Inherit the owning view and use a narrow XPath with stable selectors; declare the dependency | `purchase.product_template_form_purchase_warnings` adds a button and page to the existing product template form |
| Give users an operational queue | Reuse the list/search/action; use named filters and list dashboard counters when they lead to work users can act on | `purchase.purchase_overview_list` and `purchase.purchase_overview_action` |
| Show progress by team or similar entity | Reuse the existing overview; use a standard kanban dashboard card when the unit of navigation is the entity | `sale.crm_team_view_kanban_sale` and `sale.action_sale_teams_dashboard` |
| Compare totals by existing dimensions | Check existing search/grouping and pivot or graph before adding a separate dashboard | Sales analysis views in `sale_analysis_views.xml` |
| Deliver a structured report with agreed measures | Check existing report definitions first; reuse the reporting engine rather than building a bespoke screen | `account_reporting.report_partner_ledger` |
| Add business behavior | Extend the owning model and reuse its workflow. Keep validation and authorization server-side; put opt-in or vertical behavior in an addon rather than duplicating core | See `erpforall-extend-addon` and `erpforall-security` |

## Review the decision

- In the issue or PR, record **Reuse / Extend / New**, candidates checked, why the chosen option fits, and which users and companies are affected. If new, show why existing surfaces fail and how users reach the new one without a duplicate menu.
- Preserve existing external IDs, default actions and workflows where possible. Prefer standard layout, widgets and actions over custom markup or client code. Check empty states and permission boundaries; hiding a button does not authorize the underlying operation.
- For metrics, define source records, date range, states and company scope; make the figure traceable to supporting records and verify those records use the same filters and permissions. Avoid a second implementation of the same calculation.
- Verify fresh install versus upgrade as applicable, the changed workflow for allowed and denied roles, and regressions on the existing view or report. Use the specialist skills and `erpforall-review` for the implementation checklist.

## Sources

- addons/purchase/views/product_views.xml
- addons/purchase/views/purchase_views.xml
- addons/sale/views/sale_analysis_views.xml
- addons/account_reporting/data/partner_ledger.xml
- docs/addon-guide/views.md
- docs/addon-guide/dashboard-headers.md
- docs/addon-guide/dashboard-cards.md
- docs/addon-guide/security.md
