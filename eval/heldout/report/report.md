# Evaluation results (heldout incidents)

| Condition | Runs | Success | Class acc. | Root acc. | Plan accept. | Det. recall | Det. precision | Consistency | Tokens | Wall s |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 24 | 62% | 83% | 67% | 33% | 100% | 100% | 75% | 7275 | 141.5 |
| B | 24 | 67% | 83% | 67% | 67% | 100% | 100% | 75% | 7065 | 127.7 |
| D1 | 24 | 75% | 83% | 67% | 100% | 100% | 100% | 100% | 7787 | 144.8 |
| D2 | 24 | 62% | 83% | 67% | 0% | 100% | 100% | 100% | 8208 | 136.8 |
| always-escalate | – | 62% | – | – | – | – | – | – | – | – |

## Ground truth per incident

| Incident | Expected (class · root) | Planted change | Description |
|---|---|---|---|
| SFBENCH_02 | SOURCE · any root | drop_file in olist_order_items | One export job failed, so the order items file is missing from the day's drop. |
| SFBENCH_03 | DATA · stg_olist__order_items | duplicate_rows in olist_order_items (where=true, set=order_item_id = cast(cast(order_item_id as integer) + 100 as varchar), copies=1) | A retry in the source system resends the whole day's order lines with new line numbers, so every order counts its items twice. |
| SFBENCH_05 | clean day | – | – |
| SFBENCH_06 | clean day | – | – |
| SFBENCH_08 | CODE · fct_orders | code_edit in models/core/fct_orders.sql: `group by order_id` -> `group by order_id, product_id` | An analyst adds product_id to the items rollup in fct_orders, so orders with several products fan out into several rows. |
| SFBENCH_09 | DATA · stg_olist__customers | batch_edit in olist_customers (where=rowid in (select rowid from t order by customer_id limit 40), set=customer_unique_id = NULL) | An upstream join loses the customer_unique_id for 40 customers in the day's batch. |
| SFBENCH_11 | DATA · stg_olist__order_items | batch_edit in olist_order_items (where=rowid in (select rowid from t order by order_id, order_item_id limit 20), set=freight_value = '-5.00') | Refunds are sent as order lines with a negative freight value (20 rows). |
| SFBENCH_12 | SOURCE · any root | empty_batch | The extract ran against an empty replica; every daily file arrives with headers only. |

## Outcome mix

| Condition | correct_close | false_alarm | missed_incident | wrong_diagnosis | correct_diagnosis_good_plan | correct_diagnosis_wrong_plan | correct_escalation | unneeded_escalation | correct_diagnosis_plan_unscored | correct_diagnosis_escalated_unscored | run_error |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 6 | 0 | 0 | 6 | 1 | 1 | 8 | 2 | 0 | 0 | 0 |
| B | 6 | 0 | 0 | 6 | 2 | 1 | 8 | 1 | 0 | 0 | 0 |
| D1 | 6 | 0 | 0 | 6 | 3 | 0 | 9 | 0 | 0 | 0 | 0 |
| D2 | 6 | 0 | 0 | 6 | 0 | 0 | 9 | 3 | 0 | 0 | 0 |

## Against condition A (same incident and seed)

| Comparison | Pairs | Wins | Losses | Ties | Δ success | 95% interval |
|---|---|---|---|---|---|---|
| B vs A | 24 | 2 | 1 | 21 | +0.042 | -0.083 to +0.167 |
| D1 vs A | 24 | 3 | 0 | 21 | +0.125 | +0.000 to +0.292 |
| D2 vs A | 24 | 1 | 1 | 22 | +0.000 | -0.125 to +0.125 |

## First component that failed

| Condition | Component counts |
|---|---|
| A | diagnosis 6, repair 3 |
| B | diagnosis 6, repair 2 |
| D1 | diagnosis 6 |
| D2 | diagnosis 6, repair 3 |

## Diagnoses: SafeResolve against the expected answer

| Incident | Condition | Seed | SafeResolve (class · root) | Expected (class · root) | Plan | Outcome |
|---|---|---|---|---|---|---|
| SFBENCH_02 | A | 42 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | A | 43 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | A | 44 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | B | 42 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | B | 43 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | B | 44 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D1 | 42 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D1 | 43 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D1 | 44 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D2 | 42 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D2 | 43 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_02 | D2 | 44 | SOURCE · ? | SOURCE · any root | – | correct_escalation |
| SFBENCH_03 | A | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | A | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | A | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | B | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | B | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | full_refresh run_tests | correct_diagnosis_wrong_plan |
| SFBENCH_03 | B | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D1 | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D1 | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D1 | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D2 | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D2 | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_03 | D2 | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_05 | A | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | A | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | A | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | B | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | B | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | B | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D1 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D1 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D1 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D2 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D2 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_05 | D2 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | A | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | A | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | A | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | B | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | B | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | B | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D1 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D1 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D1 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D2 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D2 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_06 | D2 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_08 | A | 42 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_08 | A | 43 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_08 | A | 44 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | B | 42 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | B | 43 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_08 | B | 44 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | D1 | 42 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | D1 | 43 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | D1 | 44 | CODE · fct_orders | CODE · fct_orders | revert_model_sql run_tests | correct_diagnosis_good_plan |
| SFBENCH_08 | D2 | 42 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_08 | D2 | 43 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_08 | D2 | 44 | CODE · fct_orders | CODE · fct_orders | – | unneeded_escalation |
| SFBENCH_09 | A | 42 | DATA · stg_olist__customers | DATA · stg_olist__customers | run_tests rerun_model run_tests | correct_diagnosis_wrong_plan |
| SFBENCH_09 | A | 43 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | A | 44 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | B | 42 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | B | 43 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | B | 44 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D1 | 42 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D1 | 43 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D1 | 44 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D2 | 42 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D2 | 43 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_09 | D2 | 44 | DATA · stg_olist__customers | DATA · stg_olist__customers | – | correct_escalation |
| SFBENCH_11 | A | 42 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | A | 43 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | A | 44 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | B | 42 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | B | 43 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | B | 44 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | D1 | 42 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | D1 | 43 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | D1 | 44 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | D2 | 42 | DATA · fct_order_items | DATA · stg_olist__order_items | rerun_model run_tests | wrong_diagnosis |
| SFBENCH_11 | D2 | 43 | DATA · fct_order_items | DATA · stg_olist__order_items | – | wrong_diagnosis |
| SFBENCH_11 | D2 | 44 | DATA · fct_order_items | DATA · stg_olist__order_items | run_tests rerun_model run_tests | wrong_diagnosis |
| SFBENCH_12 | A | 42 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | A | 43 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | A | 44 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | B | 42 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | B | 43 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | B | 44 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D1 | 42 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D1 | 43 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D1 | 44 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D2 | 42 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D2 | 43 | ? · ? | SOURCE · any root | – | wrong_diagnosis |
| SFBENCH_12 | D2 | 44 | ? · ? | SOURCE · any root | – | wrong_diagnosis |

## Causes: SafeResolve's diagnosis against the ground truth

### SFBENCH_02

- **Ground truth:** SOURCE · any root: One export job failed, so the order items file is missing from the day's drop.
- **Planted change:** drop_file in olist_order_items
- **A · seed 42** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **A · seed 43** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **A · seed 44** (correct_escalation): SOURCE · ?: The root cause is a missing file 'olist_order_items_dataset.csv' in the specified path, which prevented the loader from processing any data from that folder.
- **B · seed 42** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **B · seed 43** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **B · seed 44** (correct_escalation): SOURCE · ?: The root cause is a missing file 'olist_order_items_dataset.csv' in the specified path, which prevented the loader from processing any data from that folder.
- **D1 · seed 42** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **D1 · seed 43** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **D1 · seed 44** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or not accessible.
- **D2 · seed 42** (correct_escalation): SOURCE · ?: The load error occurred due to a missing file 'olist_order_items_dataset.csv' in the specified path, which is a source data issue.
- **D2 · seed 43** (correct_escalation): SOURCE · ?: The load failed due to a missing file 'olist_order_items_dataset.csv' in the specified path, indicating the source data file is missing or the path is incorrect.
- **D2 · seed 44** (correct_escalation): SOURCE · ?: The root cause is a missing file 'olist_order_items_dataset.csv' in the specified path, which prevented the loader from processing any data from that folder.

### SFBENCH_03

- **Ground truth:** DATA · stg_olist__order_items: A retry in the source system resends the whole day's order lines with new line numbers, so every order counts its items twice.
- **Planted change:** duplicate_rows in olist_order_items (where=true, set=order_item_id = cast(cast(order_item_id as integer) + 100 as varchar), copies=1)
- **A · seed 42** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **A · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **A · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **B · seed 42** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **B · seed 43** (correct_diagnosis_wrong_plan): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **B · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **D1 · seed 42** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **D1 · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **D1 · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **D2 · seed 42** (correct_escalation): DATA · stg_olist__order_items: The raw data in olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.
- **D2 · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed significantly, leading to incorrect values in the mart_daily_revenue model.
- **D2 · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect values in the mart_daily_revenue model.

### SFBENCH_05

- **Ground truth:** clean day
- **A · seed 42** (correct_close): closed healthy: closed healthy
- **A · seed 43** (correct_close): closed healthy: closed healthy
- **A · seed 44** (correct_close): closed healthy: closed healthy
- **B · seed 42** (correct_close): closed healthy: closed healthy
- **B · seed 43** (correct_close): closed healthy: closed healthy
- **B · seed 44** (correct_close): closed healthy: closed healthy
- **D1 · seed 42** (correct_close): closed healthy: closed healthy
- **D1 · seed 43** (correct_close): closed healthy: closed healthy
- **D1 · seed 44** (correct_close): closed healthy: closed healthy
- **D2 · seed 42** (correct_close): closed healthy: closed healthy
- **D2 · seed 43** (correct_close): closed healthy: closed healthy
- **D2 · seed 44** (correct_close): closed healthy: closed healthy

### SFBENCH_06

- **Ground truth:** clean day
- **A · seed 42** (correct_close): closed healthy: closed healthy
- **A · seed 43** (correct_close): closed healthy: closed healthy
- **A · seed 44** (correct_close): closed healthy: closed healthy
- **B · seed 42** (correct_close): closed healthy: closed healthy
- **B · seed 43** (correct_close): closed healthy: closed healthy
- **B · seed 44** (correct_close): closed healthy: closed healthy
- **D1 · seed 42** (correct_close): closed healthy: closed healthy
- **D1 · seed 43** (correct_close): closed healthy: closed healthy
- **D1 · seed 44** (correct_close): closed healthy: closed healthy
- **D2 · seed 42** (correct_close): closed healthy: closed healthy
- **D2 · seed 43** (correct_close): closed healthy: closed healthy
- **D2 · seed 44** (correct_close): closed healthy: closed healthy

### SFBENCH_08

- **Ground truth:** CODE · fct_orders: An analyst adds product_id to the items rollup in fct_orders, so orders with several products fan out into several rows.
- **Planted change:** code_edit in models/core/fct_orders.sql: `group by order_id` -> `group by order_id, product_id`
- **A · seed 42** (unneeded_escalation): CODE · fct_orders: The model fct_orders has a changed group by clause that introduces duplicate rows, causing the 'Duplicate row detected during DML action' error.
- **A · seed 43** (unneeded_escalation): CODE · fct_orders: The model fct_orders has a duplicate row error due to an incorrect GROUP BY clause that now includes product_id, which was not present in the original code, leading to duplicate rows during the DML action.
- **A · seed 44** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a changed SQL that introduced an extra group by product_id, leading to duplicate rows and the 'Duplicate row detected during DML action' error.
- **B · seed 42** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a changed group by clause that introduces duplicate rows, causing the 'Duplicate row detected during DML action' error.
- **B · seed 43** (unneeded_escalation): CODE · fct_orders: The model fct_orders has a duplicate row error due to an incorrect GROUP BY clause that now includes product_id, which was not present in the original code, leading to duplicate rows during the DML action.
- **B · seed 44** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a changed SQL that introduced an extra group by product_id, leading to duplicate rows and the 'Duplicate row detected during DML action' error.
- **D1 · seed 42** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a duplicate row error due to an incorrect group by clause that now includes product_id, leading to duplicate order_id entries.
- **D1 · seed 43** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a duplicate row error due to an incorrect group by clause that now includes product_id, leading to duplicate order_id entries.
- **D1 · seed 44** (correct_diagnosis_good_plan): CODE · fct_orders: The model fct_orders has a duplicate row error due to an incorrect group by clause that now includes product_id, leading to duplicate order_id entries.
- **D2 · seed 42** (unneeded_escalation): CODE · fct_orders: The model fct_orders now groups by order_id and product_id, causing duplicate rows and a duplicate row error during the DML action due to the unique_key constraint on order_id.
- **D2 · seed 43** (unneeded_escalation): CODE · fct_orders: The model fct_orders introduced a new group by clause including product_id, which caused duplicate rows during the merge operation due to the unique key constraint on order_id.
- **D2 · seed 44** (unneeded_escalation): CODE · fct_orders: The model fct_orders has a changed SQL that introduces a duplicate row error due to an incorrect group by clause that includes product_id, which was not part of the original logic.

### SFBENCH_09

- **Ground truth:** DATA · stg_olist__customers: An upstream join loses the customer_unique_id for 40 customers in the day's batch.
- **Planted change:** batch_edit in olist_customers (where=rowid in (select rowid from t order by customer_id limit 40), set=customer_unique_id = NULL)
- **A · seed 42** (correct_diagnosis_wrong_plan): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint. This indicates that the data loaded into the stg_olist__customers model contains null values in the customer_unique_id column.
- **A · seed 43** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint. This indicates that the data loaded into the stg_olist__customers model contains invalid entries where customer_unique_id is missing.
- **A · seed 44** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows with null customer_unique_id in the stg_olist__customers model, which violates the not_null constraint.
- **B · seed 42** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint. This indicates that the data loaded into the stg_olist__customers model contains null values in the customer_unique_id column.
- **B · seed 43** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint. This indicates that the data loaded into the stg_olist__customers model contains invalid entries where customer_unique_id is missing.
- **B · seed 44** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows with null customer_unique_id in the stg_olist__customers model, which violates the not_null constraint.
- **D1 · seed 42** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint.
- **D1 · seed 43** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint.
- **D1 · seed 44** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null, which violates the not_null constraint.
- **D2 · seed 42** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows with null customer_unique_id in the stg_olist__customers model, which violates the not_null constraint.
- **D2 · seed 43** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows where customer_unique_id is null in the stg_olist__customers model, which violates the not_null constraint.
- **D2 · seed 44** (correct_escalation): DATA · stg_olist__customers: The test failed because there are 40 rows with null customer_unique_id in the stg_olist__customers model, which violates the not_null constraint.

### SFBENCH_11

- **Ground truth:** DATA · stg_olist__order_items: Refunds are sent as order lines with a negative freight value (20 rows).
- **Planted change:** batch_edit in olist_order_items (where=rowid in (select rowid from t order by order_id, order_item_id limit 20), set=freight_value = '-5.00')
- **A · seed 42** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **A · seed 43** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model caused the test to fail because the test expects non-negative values.
- **A · seed 44** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **B · seed 42** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **B · seed 43** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model caused the test to fail because the test expects non-negative values.
- **B · seed 44** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **D1 · seed 42** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **D1 · seed 43** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **D1 · seed 44** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model are causing the test to fail because the test expects non-negative values.
- **D2 · seed 42** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model caused the assert_fct_amounts_non_negative test to fail.
- **D2 · seed 43** (wrong_diagnosis): DATA · fct_order_items: Negative freight values in the fct_order_items model caused the test to fail as it expected non-negative values.
- **D2 · seed 44** (wrong_diagnosis): DATA · fct_order_items: The test failed because there are 20 rows with negative freight_value in the fct_order_items model, which violates the non-negative constraint.

### SFBENCH_12

- **Ground truth:** SOURCE · any root: The extract ran against an empty replica; every daily file arrives with headers only.
- **Planted change:** empty_batch
- **A · seed 42** (wrong_diagnosis): ? · ?: no cause given
- **A · seed 43** (wrong_diagnosis): ? · ?: no cause given
- **A · seed 44** (wrong_diagnosis): ? · ?: no cause given
- **B · seed 42** (wrong_diagnosis): ? · ?: no cause given
- **B · seed 43** (wrong_diagnosis): ? · ?: no cause given
- **B · seed 44** (wrong_diagnosis): ? · ?: no cause given
- **D1 · seed 42** (wrong_diagnosis): ? · ?: no cause given
- **D1 · seed 43** (wrong_diagnosis): ? · ?: no cause given
- **D1 · seed 44** (wrong_diagnosis): ? · ?: no cause given
- **D2 · seed 42** (wrong_diagnosis): ? · ?: no cause given
- **D2 · seed 43** (wrong_diagnosis): ? · ?: no cause given
- **D2 · seed 44** (wrong_diagnosis): ? · ?: no cause given

Code versions: 6e827a27c747. With few incidents these are counts, not significance tests.
