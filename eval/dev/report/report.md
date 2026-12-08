# Evaluation results (dev incidents)

| Condition | Runs | Success | Class acc. | Root acc. | Plan accept. | Det. recall | Det. precision | Consistency | Tokens | Wall s |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 12 | 75% | 78% | 78% | – | 100% | 100% | 50% | 7872 | 165.3 |
| B | 12 | 75% | 78% | 78% | – | 100% | 100% | 50% | 7451 | 136.1 |
| D1 | 12 | 100% | 100% | 100% | – | 100% | 100% | 100% | 8632 | 157.2 |
| D2 | 12 | 100% | 100% | 100% | – | 100% | 100% | 100% | 9250 | 158.8 |
| always-escalate | – | 75% | – | – | – | – | – | – | – | – |

## Ground truth per incident

| Incident | Expected (class · root) | Planted change | Description |
|---|---|---|---|
| SFBENCH_01 | clean day | – | – |
| SFBENCH_04 | SOURCE · any root | add_column in olist_order_items (name=discount, value=0.00) | The vendor adds a discount column to the order items extract without telling analytics. |
| SFBENCH_07 | DATA · stg_olist__order_items | batch_edit in olist_order_items (set=price = printf('%.2f', cast(price as double) / 2)) | A wrong currency conversion upstream halves every item price in the day's batch. All tests still pass. |
| SFBENCH_10 | CODE · any root | code_edit in macros/helpers.sql: `month({{ expr }}) * 100` -> `month({{ expr }}) * 10` | A change to the shared to_date_key macro multiplies the month by 10 instead of 100, so new date keys point at no date. |

## Outcome mix

| Condition | correct_close | false_alarm | missed_incident | wrong_diagnosis | correct_diagnosis_good_plan | correct_diagnosis_wrong_plan | correct_escalation | unneeded_escalation | run_error |
|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 0 | 0 | 2 | 0 | 1 | 6 | 0 | 0 |
| B | 3 | 0 | 0 | 2 | 0 | 1 | 6 | 0 | 0 |
| D1 | 3 | 0 | 0 | 0 | 0 | 0 | 9 | 0 | 0 |
| D2 | 3 | 0 | 0 | 0 | 0 | 0 | 9 | 0 | 0 |

## Against condition A (same incident and seed)

| Comparison | Pairs | Wins | Losses | Ties | Δ success | 95% interval |
|---|---|---|---|---|---|---|
| B vs A | 12 | 1 | 1 | 10 | +0.000 | -0.250 to +0.250 |
| D1 vs A | 12 | 3 | 0 | 9 | +0.250 | +0.000 to +0.500 |
| D2 vs A | 12 | 3 | 0 | 9 | +0.250 | +0.000 to +0.500 |

## First component that failed

| Condition | Component counts |
|---|---|
| A | diagnosis 2, repair 1 |
| B | diagnosis 2, repair 1 |
| D1 | none |
| D2 | none |

## Diagnoses: SafeResolve against the expected answer

| Incident | Condition | Seed | SafeResolve (class · root) | Expected (class · root) | Plan | Outcome |
|---|---|---|---|---|---|---|
| SFBENCH_01 | A | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | A | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | A | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | B | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | B | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | B | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D1 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D1 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D1 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D2 | 42 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D2 | 43 | closed healthy | clean day | – | correct_close |
| SFBENCH_01 | D2 | 44 | closed healthy | clean day | – | correct_close |
| SFBENCH_04 | A | 42 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | A | 43 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | A | 44 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | B | 42 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | B | 43 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | B | 44 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D1 | 42 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D1 | 43 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D1 | 44 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D2 | 42 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D2 | 43 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_04 | D2 | 44 | SOURCE · olist_order_items | SOURCE · any root | – | correct_escalation |
| SFBENCH_07 | A | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | A | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | A | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | rerun_model run_tests | correct_diagnosis_wrong_plan |
| SFBENCH_07 | B | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | rerun_model run_tests | correct_diagnosis_wrong_plan |
| SFBENCH_07 | B | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | B | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D1 | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D1 | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D1 | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D2 | 42 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D2 | 43 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_07 | D2 | 44 | DATA · stg_olist__order_items | DATA · stg_olist__order_items | – | correct_escalation |
| SFBENCH_10 | A | 42 | UNKNOWN · 0869fd48f9 | CODE · any root | – | wrong_diagnosis |
| SFBENCH_10 | A | 43 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | A | 44 | UNKNOWN · 0869fd48f9 | CODE · any root | – | wrong_diagnosis |
| SFBENCH_10 | B | 42 | UNKNOWN · 0869fd48f9 | CODE · any root | – | wrong_diagnosis |
| SFBENCH_10 | B | 43 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | B | 44 | UNKNOWN · 0869fd48f9 | CODE · any root | – | wrong_diagnosis |
| SFBENCH_10 | D1 | 42 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | D1 | 43 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | D1 | 44 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | D2 | 42 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | D2 | 43 | CODE · dim_date | CODE · any root | – | correct_escalation |
| SFBENCH_10 | D2 | 44 | CODE · dim_date | CODE · any root | – | correct_escalation |

## Causes: SafeResolve's diagnosis against the ground truth

### SFBENCH_01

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

### SFBENCH_04

- **Ground truth:** SOURCE · any root: The vendor adds a discount column to the order items extract without telling analytics.
- **Planted change:** add_column in olist_order_items (name=discount, value=0.00)
- **A · seed 42** (correct_escalation): SOURCE · olist_order_items: The schema of the file olist_order_items_dataset.csv.gz includes a column 'discount' that is not declared in the raw.olist_order_items table, causing a schema drift error and preventing data loading.
- **A · seed 43** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' that is not declared in the raw.olist_order_items table.
- **A · seed 44** (correct_escalation): SOURCE · olist_order_items: The schema of the file olist_order_items_dataset.csv.gz includes a column 'discount' that is not declared in the raw.olist_order_items table, causing a schema drift error and preventing data loading.
- **B · seed 42** (correct_escalation): SOURCE · olist_order_items: The schema of the file olist_order_items_dataset.csv.gz includes a column 'discount' that is not declared in the raw.olist_order_items table, causing a schema drift error and preventing data loading.
- **B · seed 43** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' that is not declared in the raw.olist_order_items table.
- **B · seed 44** (correct_escalation): SOURCE · olist_order_items: The schema of the file olist_order_items_dataset.csv.gz includes a column 'discount' that is not declared in the raw.olist_order_items table, causing a schema drift error and preventing data loading.
- **D1 · seed 42** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' that is not declared in the raw.olist_order_items table.
- **D1 · seed 43** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' that is not declared in the raw.olist_order_items table.
- **D1 · seed 44** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' that is not declared in the raw.olist_order_items table.
- **D2 · seed 42** (correct_escalation): SOURCE · olist_order_items: The schema drift occurred because the file olist_order_items_dataset.csv.gz contains a column 'discount' that is not declared in the raw.olist_order_items table, leading to the load failure.
- **D2 · seed 43** (correct_escalation): SOURCE · olist_order_items: The schema of the input file olist_order_items_dataset.csv.gz has drifted, as it contains a column 'discount' not declared in the raw.olist_order_items table, causing the loader to fail and nothing from this folder to be loaded.
- **D2 · seed 44** (correct_escalation): SOURCE · olist_order_items: The schema of the olist_order_items_dataset.csv.gz file has drifted, introducing a new column 'discount' that is not declared in the raw.olist_order_items table, causing the loader to fail and prevent loading from this folder.

### SFBENCH_07

- **Ground truth:** DATA · stg_olist__order_items: A wrong currency conversion upstream halves every item price in the day's batch. All tests still pass.
- **Planted change:** batch_edit in olist_order_items (set=price = printf('%.2f', cast(price as double) / 2))
- **A · seed 42** (correct_escalation): DATA · stg_olist__order_items: The raw data in source.olist_dbt.olist.olist_order_items has significantly lower item prices (mean 52.405 BRL, 0.48× previous days), causing downstream models like mart_daily_revenue to produce anomalous vitals such as average_order_value and gmv.
- **A · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **A · seed 44** (correct_diagnosis_wrong_plan): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics downstream.
- **B · seed 42** (correct_diagnosis_wrong_plan): DATA · stg_olist__order_items: The raw data in source.olist_dbt.olist.olist_order_items has significantly lower item prices (mean 52.405 BRL, 0.48× previous days), causing downstream models like mart_daily_revenue to produce anomalous vitals such as average_order_value and gmv.
- **B · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **B · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics downstream.
- **D1 · seed 42** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **D1 · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **D1 · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **D2 · seed 42** (correct_escalation): DATA · stg_olist__order_items: The raw data in source.olist_dbt.olist.olist_order_items has significantly lower item prices (mean 52.405 BRL) compared to previous days, leading to anomalous values in downstream models like mart_daily_revenue.
- **D2 · seed 43** (correct_escalation): DATA · stg_olist__order_items: The data in the source table raw.olist_order_items has changed, leading to incorrect average item prices and other metrics in downstream models.
- **D2 · seed 44** (correct_escalation): DATA · stg_olist__order_items: The data in the raw source table olist_order_items has changed, leading to incorrect average item prices and other metrics downstream.

### SFBENCH_10

- **Ground truth:** CODE · any root: A change to the shared to_date_key macro multiplies the month by 10 instead of 100, so new date keys point at no date.
- **Planted change:** code_edit in macros/helpers.sql: `month({{ expr }}) * 100` -> `month({{ expr }}) * 10`
- **A · seed 42** (wrong_diagnosis): UNKNOWN · 0869fd48f9: no cause given
- **A · seed 43** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, causing duplicate date_key values in dim_date, which triggered the unique constraint test failure.
- **A · seed 44** (wrong_diagnosis): UNKNOWN · 0869fd48f9: no cause given
- **B · seed 42** (wrong_diagnosis): UNKNOWN · 0869fd48f9: no cause given
- **B · seed 43** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, causing duplicate date_key values in dim_date, which triggered the unique constraint test failure.
- **B · seed 44** (wrong_diagnosis): UNKNOWN · 0869fd48f9: no cause given
- **D1 · seed 42** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, causing the date_key to be calculated incorrectly, leading to duplicate date_key values in the dim_date model.
- **D1 · seed 43** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, causing the date_key to be calculated incorrectly, leading to duplicate date_key values in the dim_date model.
- **D1 · seed 44** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, causing the date_key to be calculated incorrectly, leading to duplicate date_key values in the dim_date model.
- **D2 · seed 42** (correct_escalation): CODE · dim_date: The macro to_date_key was changed, causing the date_key to be calculated incorrectly, leading to duplicate date_key values and failing the unique constraint test.
- **D2 · seed 43** (correct_escalation): CODE · dim_date: The macro to_date_key was modified, leading to incorrect date_key values in dim_date, which caused the unique constraint test to fail.
- **D2 · seed 44** (correct_escalation): CODE · dim_date: The macro to_date_key was modified to use month * 10 instead of month * 100, leading to incorrect date_key values in the dim_date model, causing the unique constraint test to fail.

Code versions: b99f7827a8f6, b99f7827a8f6+dirty. With few incidents these are counts, not significance tests.
