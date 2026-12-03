---
name: erpforall-functional-implementation
description: Plan and validate an ERPForAll rollout from business discovery through fit-gap, configuration, UAT, go-live and hypercare. Use for functional implementation and handoff to development, migration and deployment.
---

# Implement a business process

1. **Baseline:** record target revision, active addons, companies, sites, roles, approval limits, local accounting requirements and process owners. Walk through the happy path and exceptions with users. Capture the business outcome, control points and current reports.
2. **Fit-gap:** classify each requirement as standard, configuration, integration, extension or unverified gap. Use the manual as a starting point, then trace existing menus, actions, views and server methods in the target source; verify in staging as the intended role. Use `erpforall-development-patterns` before proposing new views or dashboards. Do not present an XML button as proof that the configured workflow works.
3. **Configure:** record prerequisites, setup owner, settings and role/company visibility. Use reproducible configuration records without credentials. Specify integrations as source of truth, identifiers, failure handling, replay behavior and reconciliation. Give engineering the source evidence and acceptance scenarios, not just a screen sketch.
4. **UAT:** for each scenario record role, company, test setup, actions, expected records/states, expected accounting or inventory impact if applicable, and observed evidence. Include a denied role, another company, partial processing and correction where relevant. Get process-owner sign-off; log exceptions and separate defects from configuration or training gaps.
5. **Cutover:** hand validated data scope to `erpforall-data-migration` and release revision, configuration, smoke checks and restore plan to `erpforall-deploy`. Rehearse together. Agree freeze/delta window, cutover order, owners, rollback trigger and deadline, and the policy for transactions entered after go-live. Healthy services alone are not a go-live sign-off. Do not operate production without authorization.
6. **Hypercare:** monitor blocked transactions, integration rejects and reconciliation differences; record owner and escalation path. Close after the agreed business checks pass and ownership is handed over.

## Worked pattern: purchase to pay

Start at the existing purchase order form. Verify the approval setup, then trace the actual receipt, vendor bill and payment/reconciliation routes for the installed addons. In UAT, use one order with a partial receipt and check quantities remaining, whether the configured billing policy allows the intended bill, and (where applicable) resulting stock valuation, journals and payable balance. Have Finance sign off the expected postings instead of assuming a single journal recipe applies to every installation.

## Handoff record

Process / role / company | standard setup or gap | evidence at target revision | UAT result | owner | linked migration and deployment gates.

## Sources

- addons/purchase/views/purchase_views.xml
- addons/stock/views/stock_picking_views.xml
- addons/account/views/account_invoice_views.xml
- addons/account/views/account_bank_statement_views.xml
- addons/stock_account/src/valuation_02_journal.rs
