# RCA — Urbanclap `/data/wms/packer/scan/item` latency & failures

| Field | Value |
|-------|-------|
| **Date** | 2026-08-10 |
| **Tenant / Server** | `urbanclap` / dedicated (`urbanclap-uniware-api-0`, `urbanclap-uniware-api-1`) |
| **API** | `POST /data/wms/packer/scan/item` |
| **Code path** | `PackingController.scanAndAllocateItem` → `SortingServiceImpl.scanAndAllocateItem` |
| **Failure class** | `performance/timeout` + lock contention (distributed ZK locks + MySQL InnoDB) |
| **Sample size** | 47 slow `request_identifier`s from metrics export (`req_process_ms` ≈ 10s–82s) |
| **Evidence source** | Unitrail Loki `filename=urbanclap.log` (dedicated datasource) + metrics CSV |

---

## 1. Summary (executive)

Packer item-scan on Urbanclap was slow (10–82s) and intermittently failing on 2026-08-10.

Across **47** shared request IDs, wall time breaks into **three repeatable classes**:

| Class | Count | What happens | Typical wall |
|-------|------:|--------------|--------------|
| **A** MySQL lock-wait timeout | 4 | InnoDB wait → `SQL Error: 1205` → API FAILURE | ~60s |
| **B** Long DB transaction | 19 | Long `@Transactional` work (INV_LOCK + item swap + activity persist) while holding ITEM/PICKLIST ZK locks | 10–82s |
| **C** Outside-TX wait | 23 | TX finishes in **&lt;100ms**, but wall is 10–38s waiting **before** method body (lock queue / pre-`tryLock`) | 10–38s |

**Root cause (proven):** concurrent packer scans contend on:

1. **Facility-scoped distributed locks** (`@Locks` on `ITEM` + `PICKLIST`) around `scanAndAllocateItem`
2. **MySQL pessimistic locks** on `item_type_inventory` during allocate / item-swap

Long holders (Class B) create queues (Class C) and InnoDB waiters that hit `innodb_lock_wait_timeout` (Class A).

**Not a random slow endpoint** — same API, multi-facility, same lock points.

---

## 2. Environment & API

```
Tenant: urbanclap
Pods: urbanclap-uniware-api-0, urbanclap-uniware-api-1
API: /data/wms/packer/scan/item
Facilities seen: HH-WH-GGN, HH-WH-BLR2, HH-WH-BOMBAY, HH-WH-KOL, HH-WH-HYD2,
                 PB-UC-GGN, PB-UC-HYD, HH-PAINT-HYD
```

Code (lock + transaction boundary):

```java
// SortingServiceImpl.scanAndAllocateItem
@Locks({
    @Lock(ns = Namespace.ITEM, key = "#{#args[0].itemCode}", level = Level.FACILITY),
    @Lock(ns = Namespace.PICKLIST, key = "#{#args[0].picklistCode}", level = Level.FACILITY) })
@Transactional
@LogActivity
@RollbackOnFailure
public SuggestItemAllocationResponse scanAndAllocateItem(SuggestItemAllocationRequest request)
```

Nested allocation also takes `SALE_ORDER` locks and `INV_LOCK` (pessimistic) on ITI rows, then may run **item swapping**.

---

## 3. Classification of the 47 shared threads

### 3.1 Class A — MySQL `1205` lock wait timeout (FAILURE)

| request_identifier | wall_ms | txn_ms | facility |
|--------------------|--------:|-------:|----------|
| `0603032f-795f-43d1-be32-9b9f34e41692` | 61114 | 61102 | HH-WH-BOMBAY |
| `09d8436c-15d2-47a2-ac65-81e82f13ba19` | 60885 | 60871 | HH-WH-HYD2 |
| `43828709-c96a-4a31-9f54-656cc47abfb4` | 60245 | 60228 | HH-WH-GGN |
| `52f76101-26bd-4bb5-8dd1-3c32c47c6e74` | 60239 | 60218 | HH-WH-GGN |

Wall ≈ TX ≈ 60s → almost all time spent waiting on InnoDB row locks inside the transaction.

### 3.2 Class B — long DB TX (mostly SUCCESS; some FAILURE)

Examples:

| request_identifier | wall_ms | txn_ms | outside_ms | facility | notes |
|--------------------|--------:|-------:|-----------:|----------|-------|
| `42565fdb-…` | 82220 | 20404 | 61816 | HH-WH-GGN | large pre-TX wait + 20s TX |
| `534f0ceb-…` | 81811 | 30370 | 51441 | PB-UC-GGN | activity persist **10100 ms** |
| `28a8cbf6-…` | 80997 | 36381 | 44616 | HH-WH-BLR2 | swap 4s; persist **11799 ms** |
| `b251d02d-…` | 55086 | 55055 | 31 | HH-WH-GGN | **item swap 54847 ms** |
| `e0097ede-…` | 45807 | 45773 | 34 | HH-WH-GGN | FAILURE via `LockAcquisitionException` |

### 3.3 Class C — outside-TX wait (almost all FAILURE in sample)

TX **27–79 ms**, wall **10–38s** → **~99–100% of wall time is outside the DB transaction**.

Dominant facility: **HH-WH-BLR2 (14/23)**.

After finally entering the method, many fail fast with business validation, e.g. item already `ALLOCATED` (`WsError 10050`), not because the DB work was slow.

---

## 4. Supporting log lines (evidence)

### 4.1 Class B exemplar — `42565fdb` (wall 82,220 ms, SUCCESS, HH-WH-GGN)

**Timeline gaps (from log timestamps):**

| From → To | Gap | Meaning |
|-----------|----:|---------|
| Facility 12:36:55 → Trying ITEM lock 12:37:20 | **~25.3s** | Silent wait before DistributedLock `tryLock` |
| Locks acquired 12:37:21 → TX start 12:37:34 | **~13.3s** | Wait after ZK locks, before TX body |
| TX start → TX end | **20.4s** | Logged `took 20404 ms` |
| ITEM lock holdTime | **37513 ms** | Blocks other scanners of same item |

```
12:36:54,616 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][AccessControlFilter:140] - Proceeding to Packing Request URI: '/data/wms/packer/scan/item'
12:36:55,631 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-GGN
12:37:20,938 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][DistributedLock:97] - Trying to acquire lock via tryLock method on path: /unicommerce/urbanclap/53064/ITEM/HGN23687761, section:scanAndAllocateItem
12:37:21,116 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][DistributedLock:102] - Acquired lock on path: /unicommerce/urbanclap/53064/ITEM/HGN23687761, section:scanAndAllocateItem, in 178 ms
12:37:21,132 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][DistributedLock:102] - Acquired lock on path: /unicommerce/urbanclap/53064/PICKLIST/PK80409, section:scanAndAllocateItem, in 15 ms
12:37:34,418 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][TransactionTimerAspect:59] - Transaction with connectionId 29363 started for method scanAndAllocateItem
12:37:34,420 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][SortingServiceImpl:1078] - Scanning item code HGN23687761 in picklist PK80409
12:37:46,729 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][ItemTypeInventoryDaoImpl:623] - INV_LOCK Pessimistic lock taken at ItemTypeInventoryFetchRequest{...}
12:37:50,318 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][ItemTypeInventoryServiceImpl:1245] - Total time taken for Item Swapping in Picklist item scanning is 600 ms
12:37:54,822 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][TransactionTimerAspect:80] - Transaction with connectionId 29363 for method scanAndAllocateItem took 20404 ms
12:37:58,629 INFO  [42565fdb-91e5-4024-9b60-85b9865de925][HTTP-581:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/53064/ITEM/HGN23687761, section: scanAndAllocateItem holdTime:37513
```

### 4.2 Class B exemplar — `534f0ceb` (wall 81,811 ms, SUCCESS, PB-UC-GGN)

Shows **activity-log persist** as a major in-path cost while locks are still held:

```
12:36:54,716 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][AccessControlFilter:140] - Proceeding to Packing Request URI: '/data/wms/packer/scan/item'
12:36:55,820 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: PB-UC-GGN
12:37:16,617 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][DistributedLock:97] - Trying to acquire lock via tryLock method on path: /unicommerce/urbanclap/80143/ITEM/PGNU768486, section:scanAndAllocateItem
12:37:16,721 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][DistributedLock:102] - Acquired lock on path: /unicommerce/urbanclap/80143/ITEM/PGNU768486, section:scanAndAllocateItem, in 104 ms
12:37:18,347 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][TransactionTimerAspect:59] - Transaction with connectionId 29405 started for method scanAndAllocateItem
12:37:36,127 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][ItemTypeInventoryServiceImpl:1245] - Total time taken for Item Swapping in Picklist item scanning is 2499 ms
12:37:48,717 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][LogActivityAspect:67] - Persisted 3 logs in 10100 ms
12:37:48,717 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][TransactionTimerAspect:80] - Transaction with connectionId 29405 for method scanAndAllocateItem took 30370 ms
12:37:59,829 INFO  [534f0ceb-cb3a-49d3-8591-31094b6604a0][HTTP-320:...][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/80143/ITEM/PGNU768486, section: scanAndAllocateItem holdTime:43108
```

### 4.3 Class B extreme holder — `b251d02d` (wall 55,086 ms, SUCCESS, HH-WH-GGN)

Item swapping alone ~**54.8s** — holds ITEM/PICKLIST/SALE_ORDER and ITI locks for nearly the entire request:

```
16:22:21,900 INFO  [b251d02d-a181-4e18-9669-fec30870f06a][HTTP-839:urbanclap:holisolggnops1.ext@urbancompany.com:/data/wms/packer/scan/item][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-GGN
16:22:22,090 INFO  [b251d02d-a181-4e18-9669-fec30870f06a][HTTP-839:...][ItemTypeInventoryDaoImpl:623] - INV_LOCK Pessimistic lock taken at ItemTypeInventoryFetchRequest{...}
16:23:16,953 INFO  [b251d02d-a181-4e18-9669-fec30870f06a][HTTP-839:...][ItemTypeInventoryServiceImpl:1245] - Total time taken for Item Swapping in Picklist item scanning is 54847 ms
16:23:16,966 INFO  [b251d02d-a181-4e18-9669-fec30870f06a][HTTP-839:...][TransactionTimerAspect:80] - Transaction with connectionId 29343 for method scanAndAllocateItem took 55055 ms
16:23:16,982 INFO  [b251d02d-a181-4e18-9669-fec30870f06a][HTTP-839:...][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/53064/ITEM/HGN23753512, section: scanAndAllocateItem holdTime:55074
```

### 4.4 Class A — MySQL 1205 (`43828709`, HH-WH-GGN, FAILURE)

```
16:19:41,807 INFO  [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:urbanclap:holisolggnb2c3.ext@urbancompany.com:/data/wms/packer/scan/item][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-GGN
16:19:41,914 INFO  [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][ItemTypeInventoryDaoImpl:623] - INV_LOCK Pessimistic lock taken at ItemTypeInventoryFetchRequest{...}
16:20:42,038 WARN  [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][SqlExceptionHelper:137] - SQL Error: 1205, SQLState: 40001
16:20:42,039 ERROR [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][SqlExceptionHelper:142] - Lock wait timeout exceeded; try restarting transaction
16:20:42,041 ERROR [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][SortingServiceImpl:1082] - Exception occurred in scanAndAllocateItem method: could not execute statement; SQL [n/a]; nested exception is org.hibernate.PessimisticLockException: ...
16:20:42,043 INFO  [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][TransactionTimerAspect:80] - Transaction with connectionId 13 for method scanAndAllocateItem took 60228 ms
16:20:42,045 INFO  [43828709-c96a-4a31-9f54-656cc47abfb4][HTTP-2946841:...][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/53064/ITEM/HGN23799742, section: scanAndAllocateItem holdTime:60232
```

Same pattern for `0603032f` (HH-WH-BOMBAY):

```
16:22:15,569 INFO  [0603032f-795f-43d1-be32-9b9f34e41692][HTTP-1196625:...][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-BOMBAY
16:22:15,714 INFO  [0603032f-...][...][LogActivityAspect:52] - Start activity logging for allocateItemToSaleOrderItem, serviceCount 3
16:23:16,670 WARN  [0603032f-...][...][SqlExceptionHelper:137] - SQL Error: 1205, SQLState: 40001
16:23:16,671 ERROR [0603032f-...][...][SqlExceptionHelper:142] - Lock wait timeout exceeded; try restarting transaction
16:23:16,674 ERROR [0603032f-...][...][SortingServiceImpl:1082] - Exception occurred in scanAndAllocateItem method: could not execute statement; ... PessimisticLockException
16:23:16,677 INFO  [0603032f-...][...][TransactionTimerAspect:80] - Transaction with connectionId 31667 for method scanAndAllocateItem took 61102 ms
16:23:16,679 INFO  [0603032f-...][...][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/279342/ITEM/HBOMW1378539, section: scanAndAllocateItem holdTime:61107
```

### 4.5 Class C — outside-TX wait then fast fail (`16a38795`, HH-WH-GGN)

Facility at **16:11:50**, TX end at **16:12:29** (~38.5s wall) but TX only **27 ms**. Failure is business validation after the wait:

```
16:11:50,750 INFO  [16a38795-45c1-48b3-a4a6-aadd6fbbf5a9][HTTP-346:urbanclap:holisolggnb2b1.ext@urbancompany.com:/data/wms/packer/scan/item][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-GGN
16:12:29,339 INFO  [16a38795-45c1-48b3-a4a6-aadd6fbbf5a9][HTTP-346:...][TransactionTimerAspect:80] - Transaction with connectionId 29344 for method scanAndAllocateItem took 27 ms
16:12:29,339 ERROR [16a38795-45c1-48b3-a4a6-aadd6fbbf5a9][HTTP-346:...][ValidationContext:42] - Error added in validation context: WsError [code=10050, description=Item with code HGN23926378 is in state ALLOCATED. Only 'GOOD_INVENTORY' items are allowed., message=INVALID_ITEM_STATE]
```

Similar Class C failure (`81a68904`, HH-WH-BLR2):

```
11:57:03,817 INFO  [81a68904-15e0-4ec2-99d8-2457bccbd891][...][AllFacilityAccessControlFilter:54] - AccessControlFilter:  UserContext Facility: HH-WH-BLR2
11:57:30,927 INFO  [81a68904-...][...][TransactionTimerAspect:80] - Transaction with connectionId 26320 for method scanAndAllocateItem took 38 ms
11:57:30,927 ERROR [81a68904-...][...][ValidationContext:42] - Error added in validation context: WsError [code=10050, description=Item with code HBLR2W1284634 is in state ALLOCATED. Only 'GOOD_INVENTORY' items are allowed., message=INVALID_ITEM_STATE]
```

### 4.6 Class B also shows expensive activity persist (`28a8cbf6`, HH-WH-BLR2)

```
12:37:36,528 INFO  [28a8cbf6-631f-4c98-b134-a167a6aa73db][...][ItemTypeInventoryServiceImpl:1245] - Total time taken for Item Swapping in Picklist item scanning is 4002 ms
12:37:51,120 INFO  [28a8cbf6-...][...][LogActivityAspect:67] - Persisted 3 logs in 11799 ms
12:37:51,121 INFO  [28a8cbf6-...][...][TransactionTimerAspect:80] - Transaction with connectionId 29375 for method scanAndAllocateItem took 36381 ms
12:37:59,022 INFO  [28a8cbf6-...][...][DistributedLock:146] - Releasing lock on path: /unicommerce/urbanclap/225479/ITEM/HBLR2W2153752, section: scanAndAllocateItem holdTime:44488
```

---

## 5. Causal chain (how the three classes connect)

```text
High concurrent packer scans (multi-facility, multi-pod)
        │
        ▼
@Locks(ITEM + PICKLIST) taken for whole scanAndAllocateItem
        │
        ├─ Holder runs long TX: INV_LOCK + item swap (+ sometimes LogActivity persist 10s+)
        │     → Class B (long wall SUCCESS / some FAILURE)
        │     → ITEM holdTime 10–55s blocks other scanners
        │
        ├─ Waiters blocked before/at DistributedLock
        │     → Class C (TX <100ms after admission; often INVALID_ITEM_STATE)
        │
        └─ Waiters admitted into TX but blocked on ITI row locks
              → wait ~60s → SQL 1205 → Class A FAILURE
```

**Amplifiers (proven in logs):**

1. Item swapping inside the locked TX (up to **54.8s** on `b251d02d`)
2. Activity log persist inside/around the path (**10.1s**, **11.8s** examples)
3. Nested SALE_ORDER + PICKLIST re-locks during allocate
4. Multi-pod (`api-0` / `api-1`) + many facilities packing at once → shared ZK + shared DB

---

## 6. Proven vs likely

| Statement | Status |
|-----------|--------|
| Slow/failing API is `/data/wms/packer/scan/item` → `SortingServiceImpl.scanAndAllocateItem` | **Proven** |
| Class A failures are MySQL `1205` / `PessimisticLockException` after ~60s | **Proven** |
| Class B has multi-second–multi-ten-second TX with INV_LOCK + swap + sometimes slow activity persist | **Proven** |
| Class C wall time is almost entirely outside TX (`took` ≪ `req_process_ms`) | **Proven** |
| Many Class C FAILUREs are `INVALID_ITEM_STATE` (already ALLOCATED) after queueing | **Proven** (sampled) |
| Silent ~20–25s gaps before first `DistributedLock: Trying to acquire` are ZK/`getLock` queue / scheduling under contention | **Likely** (no logs in gap; acquire itself often &lt;200ms once `Trying` appears) |
| Specific ITI row blocker identity for each Class A request | **Not yet proven** (needs `information_schema` / performance_schema at incident time) |

---

## 7. Impact

- Packer UX: scans take 10–80s or fail after ~60s
- FAILURE modes:
  - `WsError 100222` — lock wait / lock acquisition
  - `WsError 10050` — `INVALID_ITEM_STATE` (often after long queue)
- Blast radius: multi-facility Urbanclap packing (GGN, BLR2, BOMBAY, KOL, HYD, PB-UC-*)
- Convoy effect: one long swap/persist holder stalls many concurrent scans

---

## 8. Client unblocking / workaround (ops)

**Immediate (ops / support):**

1. Ask packers to avoid hammering re-scan on the same item/picklist when UI is spinning (amplifies queue).
2. If a scan fails with `INVALID_ITEM_STATE` / already ALLOCATED — treat as data state issue for that item, not “retry harder”.
3. For 1205 failures — retry once after a pause; do not burst parallel retries on same picklist.
4. If a facility is hot (BLR2 / GGN), temporarily reduce concurrent packing stations on that facility if process allows.

**Do not** run DML via read-only tooling. Any DB “unstick” must be reviewed (risk of inventory inconsistency).

---

## 9. Permanent fix directions (engineering)

Priority order:

1. **Shorten lock hold time** on `scanAndAllocateItem`
   - Move cheap validation (item state GOOD_INVENTORY / already ALLOCATED) **before** `@Locks` where safe
   - Narrow what runs under ITEM+PICKLIST locks
2. **Investigate item-swap path** (`ItemTypeInventoryServiceImpl` “Swapping Items in Picklist Flow”) — can dominate TX (54s)
3. **Decouple / async activity logging** so `Persisted N logs in X ms` cannot extend TX/lock hold by 10s+
4. **Reduce INV_LOCK duration** / avoid holding pessimistic locks across swap+persist
5. Add metrics: lock wait time (ZK), TX time, swap time, persist time as separate series for this API

---

## 10. Suggested Jira Bug draft (fields)

- **Title:** Urbanclap packer scan item latency: ZK ITEM/PICKLIST convoy + MySQL 1205 during allocate/swap
- **Area (Jira label):** WMS
- **Priority:** High (client packing blocked / multi-second–minute scans)
- **Labels:** `performance`, `locking`, `packer`, `urbanclap`
- **Description must include:** this RCA path, sample request IDs, Class A/B/C table, log excerpts above

---

## 11. Appendix — request ID checklist (47)

**Class A (4):** `0603032f`, `09d8436c`, `43828709`, `52f76101`

**Class B (19):** includes `42565fdb`, `534f0ceb`, `28a8cbf6`, `988fd79b`, `d502dab5`, `b9176bc9`, `25839e59`, `59a32d04`, `94978130`, `969c7fb5`, `1203b150`, `e786849f`, `1cbd2b21`, `65748ed4`, `b251d02d`, `968a1ee2`, `e0097ede`, `6a68f8cd`, `21e615bb`

**Class C (23):** includes `16a38795`, `81a68904`, `2441d7fc`, `6e1e8286`, `fd8060cb`, `5d4ca9a7`, `faf4d9db`, `bd8d2096`, `231dc056`, `fc41c558`, `88272d4a`, `b370e574`, `8fe971f9`, `8d99a6d0`, `f1777f80`, `86ac9e43`, `596a8bba`, `348b0299`, `4829fd02`, `e549c85e`, `ffdb15f5`, `3d8e663c`, `214dbb3c`

---

*Prepared from Unitrail log analysis + metrics export for urbanclap on 2026-08-10.*
