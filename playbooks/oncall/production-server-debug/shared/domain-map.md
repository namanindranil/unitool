# Uniware domain map (on-call)

Use with `_generic` workflow and Phase 2 identification. Expand via new playbooks in `workflows/`.

| Module | Entry APIs / triggers | Key services | Key tables | Common failure modes |
|--------|----------------------|--------------|------------|----------------------|
| OMS / B2B | `POST /data/oms/b2b/sale-order/cancel`, create SO APIs | `SaleOrderServiceImpl`, `SaleOrderProcessingServiceImpl` | `sale_order`, `sale_order_item`, `shipping_package` | Stuck cancel; SOI limit; reconciliation flags |
| WMS / inventory | Putaway, pick, inventory sync jobs | `inventoryService`, sanity `itemSanityProcedure` | `item`, `item_type_inventory`, `item_type` | Qty mismatch; blocked vs alloc; NOT_FOUND |
| Picking / packing | Picklist APIs, pick batch | `picklistService`, `handlingUnitService` | `picklist`, `picklist_item`, `pick_batch` | ITIA state vs picklist; putback pending |
| Invoicing / GST | Invoice generation | Invoice handlers | `invoice`, `invoice_item` | Tax calc; partial commit |
| Returns | RVP / reverse pickup | Return services | `reverse_pickup` | State not advancing |
| Channel / courier | Channel scripts, shipment | Channel scrapers | `channel`, shipment tables | 3rd-party timeout; script failure |
| Async | ActiveMQ consumers, scheduled jobs | Job handlers, JMS listeners | job audit / queue tables (varies) | Message stuck; consumer down |
| Cache | N/A (cross-cutting) | Hazelcast maps | N/A | Stale inventory/channel view |

**Code layering:** Controller → Handler → Service → DAO service → DAO.

**Playbook candidates:** Repeated generic-path symptoms + Phase 5 SeaTable "Improvement Needed" comments → propose new `workflows/<id>/` entry.
