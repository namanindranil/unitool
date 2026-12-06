# RCA: GRN shows stock received, Item Barcodes does not

**Kapture:** UC1083368  
**When:** 19 Sep 2026, WH_HYDERABAD inbound  
**Where:** `thesleepcompany` on ECloud9  
**Ticket ask:** barcodes for GRN `G0030` (SKU `TSCSDS003_EASY` on PO `1000008571`)

| | |
|--|--|
| Facility | `WH_HYDERABAD` (`facility_id = 23767`, `tenant_id = 271`) |
| APIs | SAP `POST /services/rest/v1/purchase/inflowReceipt/addItem` · UI `POST /data/inflow/po/receive/item` |
| Code | `InflowServiceImpl.addItemToInflowReceipt` · `addOrEditInflowReceiptItem` · `createItemCodes` |
| Failure class | Stale per-pod config cache **plus** quantity-edit with no barcode check |
| Evidence date | DB re-checked 25 Sep 2026 on ECloud9 read replica |

---

## 1. What went wrong (plain language)

Hyderabad turned on **barcoding before GRN** on 18 Sep. That means every received unit must be created by **scanning a USN** (item barcode). The scan API is only allowed when the server thinks that flag is `true`.

On 19 Sep, SAP scanned barcodes through REST. Three of four Uniware API pods still thought the flag was `false`, so they rejected the scan (`80016`). One pod (`api-1`) had the new flag and accepted scans.

For `G0030`, 10 of 11 scans failed. One scan (`HYD001248`) succeeded and created a GRN line with **quantity = 1**. About eight minutes later a warehouse user, `mahender.yata`, used the UI quantity field and changed that line from **1 to 11**. The quantity path does not create barcodes and does not check the barcoding flag. QC and GRN complete then ran as if 11 serialised units existed.

**Item Barcodes is correct.** It only lists `item` rows joined to a GRN. Ten units on `G0030` have no `item` row, so they cannot appear.

The same pattern hit two other GRNs the same morning. **32 units** are still stuck on putaway `PT0390` with no barcode to scan.

---

## 2. Expected flow vs what happened

```
Expected (barcoding.before.grn = true)
  Print USN  →  SAP/UI scan each USN (addItem)  →  one item row per unit
             →  QC  →  Complete GRN  →  Putaway by scanning USN

What happened on G0030
  SAP scanned 11 USNs in one second
    10 landed on stale pods → 80016, no item row
     1 landed on api-1      → HYD001248, line qty = 1
  UI raised line qty 1 → 11 (no item rows added)
  QC + Complete + Putaway created 10 units with nothing to scan
```

---

## 3. Ticket vs data (PO `1000008571` / `TSCSDS003_EASY`)

| What the client sees | What the database says |
|----------------------|------------------------|
| GRN received 15 (G0030=11, G0042=3, G0055=1) | `purchase_order_item.received_quantity = 15` of `quantity = 15` — correct |
| Item Barcodes shows 5 USNs | Exactly 5 `item` rows point at these three GRN lines |
| “Give barcodes for G0030” | G0030 has **one**: `HYD001248`. The other 10 were never created |

Item Barcodes export (not a filter bug):

```sql
from item i
  left join inflow_receipt_item iri on iri.id = i.inflow_receipt_item_id
  left join inflow_receipt ir on iri.inflow_receipt_id = ir.id
-- GRN Number column = ir.code  (NULL if item was never linked)
```

---

## 4. Timeline and logs (IST, `thesleepcompany.log`)

### 4.1 18 Sep 18:11 — flag turned on

`system_configuration` for facility 23767:

| name | value | updated (UTC) | updated (IST) |
|------|-------|---------------|---------------|
| `barcoding.before.grn` | `true` | 2026-09-18 12:41:34 | **18 Sep 18:11:34** |
| `barcoding.before.quality.check` | `false` | 2026-09-18 12:41:25 | 18 Sep 18:11:25 |
| `barcode.pre.generated` | `false` | 2026-09-18 12:41:29 | 18 Sep 18:11:29 |
| `traceability.level` | `ITEM` | (unchanged) | — |

No Hyderabad inbound scans that evening, so the stale cache was not noticed yet.

### 4.2 19 Sep 15:29 — first 80016 (proves pods already diverged)

```
15:29:12,620 INFO
  [HTTP-154442:thesleepcompany:/services/rest/v1/purchase/inflowReceipt/addItem]
  [RestLoggingAspect:77]
  Request: {"inflowReceiptCode":"G0028","itemCode":"HYD001209"}
  Response: {"successful":false,"errors":[{
    "code":80016,
    "description":"Action only applicable with barcode before GRN configuration",
    "message":"ACTION_ONLY_APPLICABLE_FOR_BARCODING_BEFORE_GRN_CONFIGURATION",
    "httpStatusCode":400}]}
  Time Taken: 11 ms
  pod_name = ecloud9-uniware-api-0
```

This is the first `80016` after the config change.

### 4.3 15:33:12 — G0030 created (SAP, `api-1`, success)

```
15:33:12,452 INFO [.../inflowReceipt/create][InflowServiceImpl:298]
  Inflow receipt with code: G0030 has been created for purchase order(1000008571)
  pod_name = ecloud9-uniware-api-1

15:33:12,459 INFO [.../inflowReceipt/create][RestLoggingAspect:77]
  Request: {"wsGRN":{"vendorInvoiceNumber":"1000008571",
            "vendorInvoiceDate":"Sep 19, 2026 5:30:00 AM"},
            "purchaseOrderCode":"1000008571",
            "vendorInvoiceDateCheckDisable":true}
  Response: {"inflowReceiptCode":"G0030","successful":true,"errors":[]}
  Time Taken: 97 ms
```

### 4.4 15:33:12–13 — ten USNs rejected (stale pods), one accepted (`api-1`)

`POST /services/rest/v1/purchase/inflowReceipt/addItem`

| Time | Item | Result | Pod |
|------|------|--------|-----|
| 15:33:12,833 | HYD001238 | 80016 | api-3 |
| 15:33:12,907 | HYD001239 | 80016 | api-0 |
| 15:33:12,990 | HYD001240 | 80016 | api-3 |
| 15:33:13,075 | HYD001241 | 80016 | api-2 |
| 15:33:13,165 | HYD001242 | 80016 | api-3 |
| 15:33:13,267 | HYD001243 | 80016 | api-0 |
| 15:33:13,367 | HYD001244 | 80016 | api-3 |
| 15:33:13,470 | HYD001245 | 80016 | api-0 |
| 15:33:13,563 | HYD001246 | 80016 | api-2 |
| 15:33:13,639 | HYD001247 | 80016 | api-2 |
| **15:33:13,756** | **HYD001248** | **success, qty=1** | **api-1** |

Rejected call (same shape as the rest):

```
15:33:12,833 INFO
  [HTTP-761:thesleepcompany:/services/rest/v1/purchase/inflowReceipt/addItem]
  [RestLoggingAspect:77]
  Request: {"inflowReceiptCode":"G0030","itemCode":"HYD001238"}
  Response: {"successful":false,"errors":[{
    "code":80016,
    "description":"Action only applicable with barcode before GRN configuration",
    "message":"ACTION_ONLY_APPLICABLE_FOR_BARCODING_BEFORE_GRN_CONFIGURATION",
    "httpStatusCode":400}],"warnings":[]}
  Time Taken: 8 ms
  pod_name = ecloud9-uniware-api-3
```

The only success — this is the **only** G0030 barcode that exists:

```
15:33:13,756 INFO
  [HTTP-178765:thesleepcompany:/services/rest/v1/purchase/inflowReceipt/addItem]
  [RestLoggingAspect:77]
  Request: {"inflowReceiptCode":"G0030","itemCode":"HYD001248"}
  Response: {"inflowReceiptItemDTO":{
      "id":636449,
      "purchaseOrderItemId":638857,
      "itemSKU":"TSCSDS003_EASY",
      "quantity":1,
      "pendingQuantity":14,
      "status":"CREATED",
      "maxAllowedQuantity":15
    },"successful":true,"errors":[]}
  Time Taken: 41 ms
  pod_name = ecloud9-uniware-api-1
```

Same tenant, same facility, same GRN, same second, same payload. The only difference is **which pod** served the request.

### 4.5 15:41:06 — UI quantity 1 → 11 (no barcodes created)

User: `mahender.yata@thesleepcompany.in`  
API: `POST /data/inflow/po/receive/item` → `addOrEditInflowReceiptItem`

```
15:41:06,710 INFO
  [HTTP-276940:thesleepcompany:mahender.yata@thesleepcompany.in:/data/inflow/po/receive/item]
  [DistributedLock:97]
  Trying to acquire lock ... /unicommerce/thesleepcompany/23767/INFLOW_RECEIPT_CODE/G0030
  section:addOrEditInflowReceiptItem

15:41:06,736 [InflowServiceImpl:917]
  inflowReceiptItem InflowReceiptItem{id=636449, quantity=1, rejectedQuantity=0,
    itemsLabelled=false, statusCode=CREATED, created=2026-09-19 15:33:14.0}

15:41:06,737 [InflowServiceImpl:974]
  Found existing inflow receipt item against inflow receipt code: G0030
  inflow receipt item id: 636449

15:41:06,745 [InflowServiceImpl:1020]
  Updated existing inflow receipt item against inflow receipt code: G0030
  inflow receipt item id: 636449
```

No `itemService.addItems`. No error. Line quantity became **11** with one `item` row.

### 4.6 15:41:11 — QC (one line, barcoding skipped)

```
15:41:11,964 [InflowServiceImpl:1930]
  Sending inflow receipt for QC with code G0030

15:41:11,967 [InflowServiceImpl:2114]
  [sendForQC timing] items loop inflowReceiptId=200612 code=G0030
  totalLines=1 qcPendingLines=1 completeLines=0 barcodingMs=0

15:41:11,980 [InflowServiceImpl:2159]
  Processing completed for QC of inflow receipt with code G0030

15:41:11,981 [InflowServiceImpl:1941]
  sendInflowReceiptForQC total wall 22 ms, code=G0030, successful=true
```

`barcodingMs=0` — Uniware did not generate codes here because barcoding-before-GRN says codes are scanned, not created at QC.

### 4.7 15:48:09 — GRN complete, putaway opened

```
15:48:09,151 [PutawayManagerImpl:3196]
  Putaway PT0390 for InflowReceipt G0030 with size 1

15:48:09,164 [PutawayManagerImpl:3346]
  Done processing inflow receipt items for inflow receipt with code G0030
```

### 4.8 17:04:09 — SAP told “11 units under HYD001248”

```
17:04:09,831 [NOTIFICATION_SERVICE_THREAD_thesleepcompany-368]
  [customPOSGenericNotificationScript_prod]
  {"GRNCreatedDateTime":"Sep 19, 2026 3:33:12 PM",
   "GRNCompletedDateTime":"Sep 19, 2026 3:48:09 PM",
   "GRNnumber":"G0030","facilityCode":"WH_HYDERABAD",
   "status":"COMPLETE",
   "grnItems":[{"vendorSkuCode":"TSCSDS003_EASY",
                "grnItemBarcode":"HYD001248",
                "Quantity":11,"totalReceivedQuantity":11,
                "sellableQuantity":11,"skuCode":"TSCSDS003_EASY"}],
   "poNumber":"1000008571","vendorCode":"FG_Vendor_SAP"}
```

### 4.9 Same day — blast and recovery

| Time (IST) | What the logs show |
|------------|--------------------|
| 15:29 | First 80016 (`G0028`, `api-0`) |
| 15:33–15:48 | G0030: 10 rejects + 1 success + UI qty edit + complete |
| 18:32 / 18:43 | G0042 / G0055 created; leftover USNs scanned only when they hit `api-1` (3 + 1). No qty-edit. Those GRNs later completed 1:1. |
| 19:09–19:38 | ≥5,000 `addItem` 80016s (`G0114`–`G0188`). Split: api-3 1,727 / api-2 1,643 / api-0 1,630 / **api-1 0** |
| 19:38:17 | Last 80016 on this tenant |
| 22 Sep 14:38 | Hyderabad scans succeed on **all four** pods — cache healed |
| 24 Sep | Client finished the 4 remaining PO units on `G0042` (3) and `G0055` (1) |

Pod proof (Hyderabad `addItem`):

| Window | api-0 | api-1 | api-2 | api-3 |
|--------|------:|------:|------:|------:|
| 19 Sep successes | 0 | **600** | 0 | 0 |
| 19 Sep 19:09–19:38 failures (80016) | 1,630 | **0** | 1,643 | 1,727 |
| 22–24 Sep successes (after heal) | 8 | 10 | 8 | 10 |

The stale pods still served **successful** `addItem` for *other* facilities the same day. Only the WH_HYDERABAD config entry was stale.

---

## 5. Database evidence (ECloud9 replica, 25 Sep 2026)

### 5.1 Facility barcoding config

```sql
SELECT name, value, created, updated
FROM system_configuration
WHERE tenant_id = 271 AND facility_id = 23767
  AND name IN ('barcoding.before.grn','barcoding.before.quality.check',
               'barcode.pre.generated','traceability.level','auto.print.grn');
```

| name | value | created | updated |
|------|-------|---------|---------|
| barcoding.before.grn | **true** | 2026-05-16 04:53:45Z | **2026-09-18 12:41:34Z** |
| barcoding.before.quality.check | false | 2026-05-16 | 2026-09-18 12:41:25Z |
| barcode.pre.generated | false | 2026-05-16 | 2026-09-18 12:41:29Z |
| auto.print.grn | false | 2026-05-16 | 2026-05-16 |
| traceability.level | ITEM | 2026-05-16 | 2026-05-19 |

### 5.2 PO line — fully received, nothing put away at PO grain

```sql
SELECT poi.id, poi.quantity AS ordered, poi.received_quantity,
       poi.putaway_quantity, poi.updated
FROM purchase_order po
JOIN purchase_order_item poi ON poi.purchase_order_id = po.id
JOIN item_type it ON it.id = poi.item_type_id
WHERE po.code = '1000008571' AND it.sku_code = 'TSCSDS003_EASY';
```

| poi_id | ordered | received_quantity | putaway_quantity | updated |
|--------|--------:|------------------:|-----------------:|---------|
| 638857 | 15 | **15** | 0 | 2026-09-19 13:13:20Z |

Pending to receive = 0. Scan API will not accept more USNs on this PO.

### 5.3 GRN lines vs barcode count

```sql
SELECT ir.code, ir.status_code, iri.id, iri.quantity, iri.items_labelled,
       it.sku_code,
       (SELECT COUNT(*) FROM item i WHERE i.inflow_receipt_item_id = iri.id) AS usns
FROM inflow_receipt ir
JOIN inflow_receipt_item iri ON iri.inflow_receipt_id = ir.id
JOIN item_type it ON it.id = iri.item_type_id
WHERE ir.facility_id = 23767
  AND ir.code IN ('G0029','G0030','G0031','G0042','G0055');
```

| GRN | Status | line_id | SKU | Qty | USNs | Missing |
|-----|--------|--------:|-----|----:|-----:|--------:|
| G0029 | COMPLETE | 636428 | TSCSRBX006_EASY | 14 | 4 | **10** |
| **G0030** | COMPLETE | **636449** | TSCSDS003_EASY | **11** | **1** | **10** |
| G0031 | COMPLETE | 636450 | TSCLRSR3CB001_EASY | 14 | 2 | **12** |
| G0042 | COMPLETE | 636922 | TSCSDS003_EASY | 3 | 3 | 0 |
| G0055 | COMPLETE | 636933 | TSCSDS003_EASY | 1 | 1 | 0 |

`items_labelled = 0` on all five lines (codes were never generated via `createItemCodes`).

### 5.4 USNs printed for this SKU on 19 Sep (`HYD001238`–`HYD001248`)

```sql
SELECT i.code, i.status_code, i.inflow_receipt_item_id, ir.code AS grn, s.code AS shelf
FROM item i
LEFT JOIN inflow_receipt_item iri ON iri.id = i.inflow_receipt_item_id
LEFT JOIN inflow_receipt ir ON ir.id = iri.inflow_receipt_id
LEFT JOIN shelf s ON s.id = i.shelf_id
WHERE i.facility_id = 23767
  AND i.code BETWEEN 'HYD001238' AND 'HYD001248';
```

| USN | Status | GRN | Shelf |
|-----|--------|-----|-------|
| HYD001238 | UNPROCESSED | — | — |
| HYD001239 | UNPROCESSED | — | — |
| HYD001240 | GOOD_INVENTORY | G0055 | Floor-01 |
| HYD001241 | GOOD_INVENTORY | G0042 | Floor-01 |
| HYD001242 | GOOD_INVENTORY | G0042 | Floor-01 |
| HYD001243 | UNPROCESSED | — | — |
| HYD001244 | UNPROCESSED | — | — |
| HYD001245 | UNPROCESSED | — | — |
| HYD001246 | GOOD_INVENTORY | G0042 | Floor-01 |
| HYD001247 | UNPROCESSED | — | — |
| **HYD001248** | GOOD_INVENTORY | **G0030** | Floor-01 |

Six orphans exist. G0030 is short **10**. Six leftovers cannot cover ten missing codes. Print **4 more** labels for this SKU.

### 5.5 Putaway `PT0390` (still PENDING)

```sql
SELECT pa.code, pa.status_code, pai.id, it.sku_code, pai.quantity, pai.putaway_quantity
FROM putaway pa
JOIN putaway_item pai ON pai.putaway_id = pa.id
JOIN item_type it ON it.id = pai.item_type_id
WHERE pa.facility_id = 23767 AND pa.code = 'PT0390';
```

| putaway_item_id | SKU | quantity | putaway_quantity | Meaning |
|----------------:|-----|---------:|-----------------:|---------|
| 3375661 | TSCSDS003_EASY | 1 | 1 | HYD001248 — done |
| **3376053** | TSCSDS003_EASY | **10** | **0** | G0030 shortfall — blocked |
| 3375667 | TSCSRBX006_EASY | 4 | 4 | barcoded units — done |
| **3376054** | TSCSRBX006_EASY | **10** | **0** | G0029 shortfall — blocked |
| 3375655 | TSCLRSR3CB001_EASY | 2 | 2 | barcoded units — done |
| **3376055** | TSCLRSR3CB001_EASY | **12** | **0** | G0031 shortfall — blocked |

Every unit that has a barcode is put away. Every unit that does not is still pending. Those 32 units are in the building but **not sellable** until they can be scanned into a shelf.

---

## 6. Root cause

### 6.1 Primary — three API pods served a stale `barcoding.before.grn`

Scan path:

```java
// InflowServiceImpl.addItemToInflowReceipt
if (!ConfigurationManager.getInstance()
        .getConfiguration(SystemConfiguration.class).isBarcodingBeforeGRN()) {
    context.addError(WsResponseCode.ACTION_ONLY_APPLICABLE_FOR_BARCODING_BEFORE_GRN_CONFIGURATION,
            "Action only applicable with barcode before GRN configuration");
}
```

`ConfigurationManager` is a **per-JVM** cache. The DB row flipped at 18:11 IST on 18 Sep. `api-1` loaded `true`. `api-0`, `api-2`, `api-3` kept `false` for WH_HYDERABAD until the evening of 19 Sep (healed by 22 Sep). Load-balanced SAP scans failed unless they hit `api-1`.

### 6.2 Secondary — quantity edit has no barcoding guard

`addOrEditInflowReceiptItem` (`/data/inflow/po/receive/item`) does **not** call `isBarcodingBeforeGRN()` and does **not** require `COUNT(item) == quantity`. That is how line `636449` became qty 11 with one USN, then passed QC and complete.

Without this gap the warehouse would have been stuck at qty 1 — retryable. With it, the GRN completed and the damage is locked in.

### 6.3 Contributing — complete GRN never checks “qty == barcode count”

`sendForQC` logged `totalLines=1 barcodingMs=0` and finished successfully. No lifecycle step blocks COMPLETE when received quantity ≠ linked `item` rows.

---

## 7. Why the client cannot finish this in Uniware UI

| Action they might try | Why it fails |
|-----------------------|--------------|
| Scan leftover USNs onto G0030 | GRN must be `CREATED`. G0030 is `COMPLETE`. Also PO pending = 0. |
| Generate Item Codes on the GRN | Blocked when `barcoding.before.grn = true`. Also G0030 is past `QC_COMPLETE`. |
| Reduce qty on the GRN line | Blocked after the line left `CREATED` (“quantity cannot be changed after item sent to QC”). |
| Re-open / reverse the GRN in UI | No reopen API. Completing again would duplicate putaway, re-fire SAP, and rewrite GRN money fields. |

**The only safe repair is a Uniware data patch** that creates/links the missing `item` rows and leaves GRN qty, PO received qty, and financials unchanged.

---

## 8. Steps to unblock the client

Do these in order. Do **not** stick leftover labels on cartons until step 3 is done.

### Step 1 — Answer the ticket (today)

Send the client what actually exists:

| GRN | Barcodes they can use |
|-----|------------------------|
| **G0030** | **HYD001248 only** |
| G0042 | HYD001241, HYD001242, HYD001246 |
| G0055 | HYD001240 |

Unused printed labels (do not apply yet):  
`HYD001238`, `HYD001239`, `HYD001243`, `HYD001244`, `HYD001245`, `HYD001247`.

Also tell them **32 units** are sitting on `PT0390` (10 + 10 + 12) and cannot be put away or sold until barcodes exist.

### Step 2 — Physical count (warehouse, before any patch)

Count unlabelled units in putaway staging:

| SKU | Expected unlabelled |
|-----|--------------------:|
| TSCSDS003_EASY | 10 |
| TSCSRBX006_EASY | 10 |
| TSCLRSR3CB001_EASY | 12 |

Confirm the six unused `TSCSDS003_EASY` labels are in hand. **Print 4 new USNs** for that SKU (and enough new labels for the other two SKUs: 10 and 12 if they have no orphans).

### Step 3 — Engineering + DBA patch (production primary, not the replica)

One transaction **per GRN line** (`636449`, `636428`, `636450`).

For each missing unit:

1. **Reuse orphans first.** Point existing `UNPROCESSED` rows at the GRN line. For G0030, attach the six HYD codes above to `inflow_receipt_item_id = 636449`. Copy vendor / PO linkage from the sibling that already works (`HYD001248`).
2. **Create the rest** through the same path as `itemService.addItems` (code sequence, custom fields, audit). Do not insert `item` by hand if a scripted service call is available.
3. Set item status to the state a unit has **after GRN complete, before putaway scan** (mirror `HYD001248` at 15:48 on 19 Sep — typically putaway-pending / not yet on shelf).
4. Set `inflow_receipt_item.items_labelled` in line with other completed Hyderabad lines.
5. **Do not change** `inflow_receipt_item.quantity` or `purchase_order_item.received_quantity`. Those numbers are already right.

Implications: no second SAP complete event, no GRN money rewrite, no second putaway line. `PT0390`’s 10/10/12 lines stay valid and become scannable.

This session is **read-only**. Engineering writes the script; DBA runs it on primary after backup.

### Step 4 — Warehouse completes putaway

After the patch: stick the agreed labels on the matching physical units. Scan them on `PT0390` lines 3376053 / 3376054 / 3376055. Expect `putaway_quantity = quantity` and `PT0390` → COMPLETE.

### Step 5 — Prove it

```sql
-- A. 19 Sep Hyderabad GRNs: qty must equal barcode count (expect 0 rows)
SELECT ir.code, iri.id, it.sku_code, iri.quantity,
       (SELECT COUNT(*) FROM item i WHERE i.inflow_receipt_item_id = iri.id) AS usns
FROM inflow_receipt ir
JOIN inflow_receipt_item iri ON iri.inflow_receipt_id = ir.id
JOIN item_type it ON it.id = iri.item_type_id
WHERE ir.facility_id = 23767
  AND ir.created >= '2026-09-19' AND ir.created < '2026-09-20'
HAVING usns <> iri.quantity;

-- B. no leftover UNPROCESSED from that print batch
SELECT i.code, it.sku_code
FROM item i JOIN item_type it ON it.id = i.item_type_id
WHERE i.facility_id = 23767 AND i.inflow_receipt_item_id IS NULL
  AND i.status_code = 'UNPROCESSED'
  AND i.created >= '2026-09-19' AND i.created < '2026-09-20';

-- C. PT0390 fully consumed
SELECT pa.status_code, it.sku_code, pai.quantity, pai.putaway_quantity
FROM putaway pa
JOIN putaway_item pai ON pai.putaway_id = pa.id
JOIN item_type it ON it.id = pai.item_type_id
WHERE pa.facility_id = 23767 AND pa.code = 'PT0390';
```

Re-export **Item Barcodes** for PO `1000008571`. Client should see **15** rows for `TSCSDS003_EASY`.

### Step 6 — SAP (if they store serials)

Replay GRN notification for `G0029`, `G0030`, `G0031` after the patch. The 17:04 payload said 11 units live under `HYD001248` only.

---

## 9. What not to do

- Do not reverse G0030 to `CREATED` and re-complete. That duplicates putaway, double-counts `HYD001248`, re-notifies SAP, and rewrites GST/totals on a posted GRN.
- Do not `UPDATE item` from this chat session.
- Do not apply unused labels before the `item` rows are linked — physical label and system row will disagree.

---

## 10. Prevent it happening again

| # | Change | Why |
|---|--------|-----|
| 1 | Guard `addOrEditInflowReceiptItem`: if barcoding-before-GRN, qty cannot exceed `COUNT(item)` | Stops silent damage |
| 2 | Block QC / complete when `quantity != COUNT(item)` on ITEM + barcoding-before-GRN | Last gate |
| 3 | Cluster-wide config invalidation + log effective value per pod | Stops 80016 split |
| 4 | After an inbound config change, confirm all pods before warehouse scans | Would have caught 18 Sep |
| 5 | Alert on 80016 volume | 5,000 rejects in 29 minutes had no alarm |
| 6 | Reco report: COMPLETE lines where qty ≠ barcode count | Finds damage even if the trigger changes |

---

## 11. Evidence index

| Fact | Source |
|------|--------|
| G0030 create / 80016 / success / qty-edit / QC / putaway / SAP notify | Loki `{filename="thesleepcompany.log"}` 19 Sep |
| 600/600 successes on api-1; 0 on other pods | Loki `inflowReceipt/addItem` + `HYD00` + `"successful":true` |
| 5,000 80016s 19:09–19:38 | Loki `ACTION_ONLY_APPLICABLE_FOR_BARCODING_BEFORE_GRN_CONFIGURATION` |
| Config flip 18 Sep 18:11 IST | `system_configuration` tenant 271 / facility 23767 |
| GRN / item / PO / putaway as of 25 Sep | ECloud9 replica, SQL in §5 |
| UI cannot repair | `InflowServiceImpl.createItemCodes`, `addItemToInflowReceipt`, quantity-edit state check |

---

## 12. Why the config edit did not dirty other pods in realtime

`editSystemConfiguration` **does** call mark-dirty. The annotation is:

```text
@MarkDirty(values = { SystemConfiguration, BaseSystemConfiguration, TenantSystemConfiguration })
```

`MarkDirtyAspect` runs `@AfterReturning` only when the response is successful, then `ConfigurationManager.markConfigurationDirty` locally evicts and publishes `CACHE_DIRTY`.

The scan API does **not** read `SystemConfiguration`'s own map. `isBarcodingBeforeGRN()` → `getProperty()` → **`BaseSystemConfiguration`** (facility-level, eager). If `BaseSystemConfiguration` stays stale on a pod, that pod keeps returning 80016 even though MySQL already has `true`.

### What the dirty path actually does

1. **Local evict is facility-scoped.** `BaseSystemConfiguration` is `Level.FACILITY`. `doMarkConfigurationDirty` removes the entry only for `UserContext.current().getFacility()`. If that is null, **nothing is evicted**, but `configurationToLastMarkDirtyTime` is still updated.
2. **Broadcast is a non-durable topic.** `CACHE_DIRTY(true, false)` → `session.createTopic("CACHE_DIRTY-" + clusterName)` and `session.createConsumer(destination)` — not a durable subscriber, and the `ExceptionListener` only logs. A dropped AMQ connection on api-0/2/3 means those JVMs never see later dirty events until restart.
3. **Timestamp skip is JVM-global, not per facility.** `configurationToLastMarkDirtyTime` is `Map<Class, Date>`. Any later `BaseSystemConfiguration` dirty (any tenant/facility) on that JVM makes an older delayed HYD event a no-op. The skip log is `Skipping configuration dirty event...`.
4. **Consumer facility restore can fail silently.** `UniwareMessageListener` sets facility only if `FacilityCache.getFacilityByCode(facilityCode)` is non-null. If restore fails, FACILITY evict is skipped (step 1) and the timestamp is still written (step 3), so a retry of the same event is also skipped.
5. **Null-facility read uses the first facility in `FacilityCache`.** `getConfigurationInternal` when `UserContext.facility == null` loads `_facilityConfigurations[tenant][firstFacility]`. That is a separate foot-gun for REST callers, but the 19 Sep split (100% success on api-1, 0 on api-0/2/3) matches **stale HYD `BaseSystemConfiguration` on three JVMs**, not this fallback.

### What this incident matches

- DB flip: 18 Sep 18:11:34 IST, facility 23767.
- The pod that served the edit (likely api-1) evicted locally and kept serving `true`.
- api-0/2/3 kept `false` for ~25 hours (through 19 Sep 19:38 IST, 5,000+ `80016`s). Healed by 22 Sep — consistent with a later restart or a dirty event that actually evicted HYD on those JVMs.

This is **not** “edit skipped `@MarkDirty`”. It is “dirty is best-effort, facility-scoped, non-durable, and timestamp-collapsed”.

---

## 13. Data-fix SQL (DBA on primary — do not run from this session)

Reuse unused `UNPROCESSED` USNs first. Create only the remainder. Do **not** change GRN/PO qty. Do **not** reverse COMPLETE GRNs.

Gap as of 25 Sep:

| GRN | line_id | SKU | qty | existing items | need | reuse | insert |
|-----|---------|-----|-----|----------------|------|-------|--------|
| G0030 | 636449 | TSCSDS003_EASY | 11 | 1 (`HYD001248`) | 10 | 6 | 4 (`HYD001422`–`1425`) |
| G0029 | 636428 | TSCSRBX006_EASY | 14 | 4 | 10 | 10 | 0 |
| G0031 | 636450 | TSCLRSR3CB001_EASY | 14 | 2 | 12 | 6 | 6 (`HYD001426`–`1431`) |

Putaway attach: `putaway_id = 888755` (`PT0390`), pending lines `3376053` / `3376054` / `3376055`. Status `PUTAWAY_PENDING`. Leave `shelf_id` / `item_type_inventory_id` null.

SQL: see on-call reply for the executable script (pre-check, UPDATE, INSERT, verify). After patch, warehouse scans the agreed labels on `PT0390`.
