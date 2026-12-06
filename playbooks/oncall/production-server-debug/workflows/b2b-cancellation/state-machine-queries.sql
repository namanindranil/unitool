-- B2B cancellation state snapshot. Parameterize @SALE_ORDER_CODE, @SO_CODE (optional).

-- 1) Sale order header
SELECT so.id, so.code, so.status_code, so.reconciliation_pending, so.reassess_inventory,
       c.code AS channel_code, c.source_code
FROM sale_order so
JOIN channel c ON c.id = so.channel_id
WHERE so.code = @SALE_ORDER_CODE
LIMIT 1;

-- 2) Sale order items (parent + children) with SP
SELECT soi.id, soi.code, soi.parent_id, soi.status_code, soi.quantity, soi.cancellation_time,
       soi.shipping_package_id, sp.code AS sp_code, sp.status_code AS sp_status,
       soi.item_id, soi.facility_id
FROM sale_order_item soi
LEFT JOIN shipping_package sp ON sp.id = soi.shipping_package_id
WHERE soi.sale_order_id = (SELECT id FROM sale_order WHERE code = @SALE_ORDER_CODE LIMIT 1)
ORDER BY soi.parent_id IS NULL DESC, soi.id
LIMIT 200;

-- 3) ITIAs for cancellable SOIs
SELECT itia.id, itia.sale_order_item_id, soi.code AS soi_code, itia.status_code, itia.quantity,
       itia.item_type_inventory_id
FROM item_type_inventory_allocation itia
JOIN sale_order_item soi ON soi.id = itia.sale_order_item_id
WHERE soi.sale_order_id = (SELECT id FROM sale_order WHERE code = @SALE_ORDER_CODE LIMIT 1)
  AND itia.status_code IN ('ALLOCATED','ADDED_IN_PICKLIST','PICKLIST_SCAN_COMPLETE','DEALLOCATED','CANCELLED_IN_PICKLIST')
ORDER BY soi.code, itia.id
LIMIT 200;

-- 4) Source cancellation allowed (if column exists; else skip with schema note)
-- SELECT s.code, s.sale_order_cancellation_allowed FROM source s JOIN channel c ...
