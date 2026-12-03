---
name: erpforall-data-migration
description: Plan legacy-to-ERPForAll data migrations and ETL or ELT. Map master data, stage transforms, load by dependency, rehearse repeatable imports, reconcile, and cut over. Not for addon schema upgrades.
---

# Migrate legacy business data

1. **Scope and extract:** agree what migrates (master, opening position, open transactions, history) and what stays in a read-only archive. Capture a consistent read-only source snapshot, cutoff and delta method. Record extracts, counts, control totals and checksums in a batch manifest. Keep raw data access-controlled, out of Git and chats; use masked data for development.
2. **Stage and map:** in ELT, load raw files into isolated staging, not ERP production tables; transform there to reviewed load files. Transform before staging if policy prohibits retaining raw records there. For each dataset record source key, target model/field/type, required values, mappings/defaults, relationship keys, duplicate policy and accountable owner. Normalize dates/time zones, currency precision, units, codes and company ownership. Quarantine ambiguous or orphan rows with reasons rather than guessing.
3. **Choose the write path:** verify the claimed importer or API at the target revision using a small fixture. ERPForAll's impex tests cover external IDs, relationship references and row-level errors; they are not proof that every field, document state or model is importable. Use stable namespaced external IDs where supported (or a reviewed durable key crosswalk), not legacy DB IDs or ambiguous names. Use supported workflow operations for state changes; do not write database tables directly or bypass validation/security.
4. **Load in dependency order:** use the mapping and the target registry to build the dependency graph. A starting sequence, not a universal recipe:
   - Company and reference setup: company scope, currencies, units, classifications; Finance verifies accounts, journals, taxes and terms, Operations verifies warehouses and locations.
   - Parties and products: deduplicate customers/vendors; load product categories and templates/variants as applicable; then dependent records, prices and mappings. Resolve cyclic links in a separately checked second pass.
   - Opening inventory, balances and open documents only after master-data and posting setup sign-off. Use supported flows proven in staging. Agree how inventory valuation and AR/AP open items feed opening GL so amounts are not posted twice. Do not replay historical transactions by default.
5. **Rehearse and reconcile:** dry-run first; load bounded batches, log keys, counts, rejects and restart checkpoints. Rerun the same batch in staging to verify create/update behavior and no duplicates. Reconcile source to target by company and relevant currency: counts and missing links, quantities by location/lot and value where applicable, trial balance and AR/AP aging. Define tolerances and have Finance/Operations approve differences. Test records through real user workflows.
6. **Cut over:** agree frozen source or captured delta (including corrections/deletes), verified restore point, go/no-go thresholds and rollback owner. Apply final deltas and reconcile before opening new transactions. On failure stop, preserve evidence, and follow the approved rollback plan; do not blindly delete or rerun records.

## Deliverables

Dataset inventory, mapping/crosswalk, batch manifest, reject log, reconciliation workbook and signed cutover checklist. Link to `erpforall-functional-implementation` for UAT, `erpforall-deploy` for release/restore, and `erpforall-migrations` only for versioned addon upgrades.

## Sources

- crates/erp-data/src/impex/load.rs
- crates/erp-data/src/impex/path.rs
- crates/erp-test-models/tests/impex.rs
- addons/product/views/product_template_views.xml
- addons/product/views/product_uom_views.xml
- addons/account/views/account_journal_views.xml
- addons/stock_account/src/valuation_02_journal.rs
