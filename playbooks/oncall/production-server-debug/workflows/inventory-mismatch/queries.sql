-- Inventory mismatch probes (read-only). Parameterize @FACILITY_ID, @ITEM_TYPE_ID, @SKU.
-- Logic aligns with itemSanityProcedure in latest build_*.sql (Glob build_*.sql → max N; pattern only).

-- 1) Resolve item_type_id from SKU
-- SELECT id, sku_code FROM item_type WHERE sku_code = @SKU AND tenant_id = @TENANT_ID LIMIT 5;

-- 2) Current ITI snapshot (GOOD_INVENTORY) per shelf
SELECT iti.item_type_id, iti.facility_id, iti.shelf_id, iti.ageing_start_date,
       iti.quantity AS current_good,
       iti.quantity_blocked AS current_blocked,
       iti.quantity_not_found AS current_nf,
       (iti.quantity + iti.quantity_blocked + iti.quantity_not_found) AS current_value
FROM item_type_inventory iti
WHERE iti.type = 'GOOD_INVENTORY'
  AND iti.facility_id = @FACILITY_ID
  AND iti.item_type_id = @ITEM_TYPE_ID
ORDER BY iti.shelf_id, iti.ageing_start_date
LIMIT 50;

-- 3) Physical GOOD_INVENTORY items (expected_good)
SELECT i.item_type_id, i.facility_id, i.shelf_id, i.ageing_start_date, COUNT(*) AS expected_good
FROM item i
WHERE i.status_code = 'GOOD_INVENTORY'
  AND i.facility_id = @FACILITY_ID
  AND i.item_type_id = @ITEM_TYPE_ID
GROUP BY i.item_type_id, i.facility_id, i.shelf_id, i.ageing_start_date
LIMIT 50;

-- 4) NOT_FOUND item codes (not_found_item_codes component)
SELECT i.item_type_id, i.facility_id, i.shelf_id, i.ageing_start_date, COUNT(*) AS not_found_item_codes
FROM item i
WHERE i.status_code = 'NOT_FOUND'
  AND i.inventory_type = 'GOOD_INVENTORY'
  AND i.facility_id = @FACILITY_ID
  AND i.item_type_id = @ITEM_TYPE_ID
GROUP BY i.item_type_id, i.facility_id, i.shelf_id, i.ageing_start_date
LIMIT 50;

-- 5) FULFILLABLE SOIs without SP (expected_alloc component)
SELECT soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date, COUNT(*) AS expected_alloc
FROM sale_order_item soi
JOIN item_type_inventory iti ON iti.id = soi.item_type_inventory_id
WHERE soi.shipping_package_id IS NULL
  AND soi.status_code = 'FULFILLABLE'
  AND soi.facility_id = @FACILITY_ID
  AND soi.item_type_id = @ITEM_TYPE_ID
GROUP BY soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date
LIMIT 50;

-- 6) FULFILLABLE SOIs on open SPs (expected_alloc)
SELECT soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date, COUNT(*) AS expected_alloc
FROM sale_order_item soi
JOIN item_type_inventory iti ON iti.id = soi.item_type_inventory_id
JOIN shipping_package sp ON sp.id = soi.shipping_package_id
WHERE sp.status_code IN ('CREATED','PICKING','PICKED','LOCATION_NOT_SERVICEABLE','PENDING_CUSTOMIZATION','CUSTOMIZATION_COMPLETE')
  AND soi.facility_id = @FACILITY_ID
  AND soi.item_type_id = @ITEM_TYPE_ID
GROUP BY soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date
LIMIT 50;

-- 7) good_blocked: unallocated SOIs blocking inventory (simplified)
SELECT soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date, COUNT(*) AS good_blocked
FROM sale_order_item soi
JOIN item_type_inventory iti ON iti.id = soi.item_type_inventory_id
LEFT JOIN shipping_package sp ON sp.id = soi.shipping_package_id
WHERE soi.item_id IS NULL
  AND soi.facility_id = @FACILITY_ID
  AND soi.item_type_id = @ITEM_TYPE_ID
  AND soi.status_code IN ('FULFILLABLE','PICKING_FOR_STAGING','PICKING_FOR_INVOICING','STAGED')
  AND (sp.id IS NULL OR sp.status_code IN ('CREATED','PICKING','PICKED','LOCATION_NOT_SERVICEABLE','PENDING_CUSTOMIZATION','CUSTOMIZATION_COMPLETE'))
GROUP BY soi.item_type_id, soi.facility_id, iti.shelf_id, iti.ageing_start_date
LIMIT 50;

-- 8) Resolve item_type_inventory_snapshot (itis) for facility x SKU
SELECT itis.id AS itis_id, itis.inventory, itis.inventory_blocked, itis.updated
FROM item_type_inventory_snapshot itis
WHERE itis.facility_id = @FACILITY_ID
  AND itis.item_type_id = @ITEM_TYPE_ID
LIMIT 5;

-- 9) Snapshot transaction audit (run only after user confirms @START_DT, @END_DT via AskQuestion)
-- Schema drift: if activity/old_inventory/old_inventory_blocked/shelf_id missing (pre-build_24),
--   fall back to: id, itis_updated, entry_date, thread_id, inventory, inventory_blocked
-- If itis_updated filter returns nothing, retry with entry_date BETWEEN DATE(@START_DT) AND DATE(@END_DT)
-- Retention: old rows may be purged daily — widen window if zero rows
SELECT st.id, st.itis_updated, st.entry_date, st.activity, st.thread_id,
       st.old_inventory, st.inventory, st.old_inventory_blocked, st.inventory_blocked,
       st.shelf_id
FROM snapshot_transaction st
WHERE st.itis_id = @ITIS_ID
  AND st.itis_updated >= @START_DT
  AND st.itis_updated < @END_DT
ORDER BY st.itis_updated DESC
LIMIT 100;
