# Host architecture: the Olist pipeline on Snowflake

The host is the data pipeline SafeResolve looks after: the Olist e-commerce dbt project running on Snowflake, its daily loads, the archive every run is sealed into, and the snapshots and clones incidents are read from. It is described here; the SafeResolve architecture ([SafeResolve_architecture.md](SafeResolve_architecture.md)) links to it.

## 1. Pipeline, archive and access

- **Pipeline:** the Olist e-commerce dbt project (`host/olist_dbt/`: staging → intermediate → core → marts, with dbt
  tests), built on Snowflake in database `SR_PROD`, warehouse `SR_XS_WH`.
- **Daily loads:** each day's files land in `SR_PROD.RAW` as text, with `_SOURCE_FILE`, `_BATCH_DATE` and `_LOADED_AT`;
  `RAW.OLIST_LOAD_LOG` makes reloading the same file a no-op.
- **Every run is archived, pass or fail:** `host/archive_run.py` runs `dbt build --target dev` and seals that run's own
  files, write-once and read-only: `archive.json` (run id, times, status, failing nodes, file hashes),
  `run_results.json`, `manifest.json`, compiled SQL, `logs/dbt.log` and `vitals.json` (business metrics of the batch).
- **Archive name:** `<PIPELINE>__<UTC start>__<PASS|FAIL>`, e.g. `SFBENCH_53__20261206T163307.709Z__FAIL`.
- **Published to Snowflake:** files to `@SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/<archive>/`, one `ARTIFACT_INDEX` row per file
  with its SHA-256, one `RUN_LOG` row per run. Detect reads only this copy and re-checks every hash.
- **Incident snapshot:** after a failing run the state is frozen as a zero-copy clone `SR_BENCH_nn`, readable by
  `SR_READ_ROLE`, so later checks see the data exactly as it was at the incident.
- **Three Snowflake identities:**
  - `SR_HARNESS_USER` builds `SR_PROD` and writes the archive (demo builder only);
  - `SR_READ_USER` is read-only (Detect, schema lookups, gate prechecks);
  - `SR_SANDBOX_USER` can only create and drop `SR_SBX_*` clones through the `CREATE_SANDBOX` / `DROP_SANDBOX`
    procedures (investigation), tracked in `SANDBOX_REGISTRY`.

## 2. Snowflake objects

**Snowflake schema diagram** (databases → schemas → objects; from `host/infra/snowflake/*.sql` and the dbt project):

```mermaid
flowchart LR
    subgraph PROD["SR_PROD (production data)"]
        direction TB
        subgraph RAW["RAW: daily loads, all text + _SOURCE_FILE, _BATCH_DATE, _LOADED_AT"]
            R1["OLIST_ORDERS · OLIST_ORDER_ITEMS · OLIST_ORDER_PAYMENTS<br/>OLIST_ORDER_REVIEWS · OLIST_CUSTOMERS · OLIST_SELLERS<br/>OLIST_PRODUCTS · OLIST_CATEGORY_TRANSLATION"]
            R2["OLIST_LOAD_LOG (one row per file loaded)"]
        end
        subgraph STG["STAGING (dbt views)"]
            S1["stg_olist__orders · __order_items · __order_payments<br/>__order_reviews · __customers · __sellers<br/>__products · __category_translation"]
        end
        subgraph INT["INTERMEDIATE"]
            I1["int_order_payments · int_order_reviews<br/>int_orders_lifecycle"]
        end
        subgraph CORE["CORE (star schema)"]
            C1["fct_orders · fct_order_items · fct_payments<br/>dim_customer · dim_product · dim_seller · dim_date"]
        end
        subgraph MART["MARTS"]
            M1["mart_daily_revenue · mart_customer_ltv<br/>mart_seller_performance"]
        end
        AUD["AUDIT (dbt test failures)"]
        RAW --> STG --> INT --> CORE --> MART
        CORE -.-> AUD
    end

    subgraph ADMIN["SR_ADMIN (control plane)"]
        direction TB
        subgraph LAND["LANDING"]
            L1["@OLIST_STAGE (daily files)<br/>@FAULT_STAGE"]
        end
        subgraph OPS["OPS"]
            O1["RUN_LOG (archive, pipeline, status, times)"]
            O2["SANDBOX_REGISTRY (clone, source, incident, created / dropped)"]
            O3["HOST_STATE · HOST_CONFIG"]
            O4["procedures: CREATE_SANDBOX · DROP_SANDBOX<br/>LOAD_OLIST_BATCHES · ARCHIVE_RUN"]
        end
        subgraph ART["ARTIFACTS"]
            A1["@RUN_ARCHIVE/&lt;archive&gt;/ (sealed run files)"]
            A2["ARTIFACT_INDEX (archive, path, bytes, sha256)"]
        end
    end

    subgraph CLONES["Zero-copy clones of SR_PROD"]
        direction TB
        W["SR_BASELINE · SR_WARM<br/>(reset points for building incidents)"]
        B["SR_BENCH_nn<br/>(incident snapshot, read-only for SR_READ_ROLE)"]
        X["SR_SBX_&lt;incident&gt;_9<br/>(investigation clone, sandbox role only, dropped after)"]
    end

    L1 -->|"LOAD_OLIST_BATCHES"| RAW
    PROD -.->|"clone at incident"| B
    B -.->|"CREATE_SANDBOX"| X
    O4 -.-> O2
```

Write access: `SR_HARNESS_ROLE` (SR_PROD, archive). Read-only: `SR_READ_ROLE` (RUN_LOG, ARTIFACT_INDEX,
RUN_ARCHIVE, SR_BENCH_nn). `SR_SANDBOX_ROLE`: only its `SR_SBX_*` clones, through the two procedures.

## 3. Source schema (RAW)

**Host source schema** (`SR_PROD.RAW`, from `host/infra/snowflake/03_raw.sql`): the eight Olist files as loaded,
one table each, every column text. Every table also has `_SOURCE_FILE`, `_BATCH_DATE` and `_LOADED_AT` (left out
below). Keys are the source ids; nothing is enforced in RAW, the dbt tests check them in staging.

```mermaid
erDiagram
    OLIST_CUSTOMERS ||--o{ OLIST_ORDERS : "customer_id"
    OLIST_ORDERS ||--o{ OLIST_ORDER_ITEMS : "order_id"
    OLIST_ORDERS ||--o{ OLIST_ORDER_PAYMENTS : "order_id"
    OLIST_ORDERS ||--o{ OLIST_ORDER_REVIEWS : "order_id"
    OLIST_PRODUCTS ||--o{ OLIST_ORDER_ITEMS : "product_id"
    OLIST_SELLERS ||--o{ OLIST_ORDER_ITEMS : "seller_id"
    OLIST_CATEGORY_TRANSLATION ||--o{ OLIST_PRODUCTS : "product_category_name"

    OLIST_ORDERS {
        string order_id PK
        string customer_id FK
        string order_status
        string order_purchase_timestamp
        string order_approved_at
        string order_delivered_carrier_date
        string order_delivered_customer_date
        string order_estimated_delivery_date
    }
    OLIST_ORDER_ITEMS {
        string order_id PK,FK
        string order_item_id PK
        string product_id FK
        string seller_id FK
        string shipping_limit_date
        string price
        string freight_value
    }
    OLIST_ORDER_PAYMENTS {
        string order_id PK,FK
        string payment_sequential PK
        string payment_type
        string payment_installments
        string payment_value
    }
    OLIST_ORDER_REVIEWS {
        string review_id PK
        string order_id FK
        string review_score
        string review_comment_title
        string review_comment_message
        string review_creation_date
        string review_answer_timestamp
    }
    OLIST_CUSTOMERS {
        string customer_id PK "one per order"
        string customer_unique_id "the person"
        string customer_zip_code_prefix
        string customer_city
        string customer_state
    }
    OLIST_PRODUCTS {
        string product_id PK
        string product_category_name FK
        string product_name_lenght "source spelling"
        string product_description_lenght
        string product_photos_qty
        string product_weight_g
        string product_length_cm
        string product_height_cm
        string product_width_cm
    }
    OLIST_SELLERS {
        string seller_id PK
        string seller_zip_code_prefix
        string seller_city
        string seller_state
    }
    OLIST_CATEGORY_TRANSLATION {
        string product_category_name PK
        string product_category_name_english
    }
    OLIST_LOAD_LOG {
        date batch_date
        string table_name
        string file
        number row_count
        timestamp loaded_at
    }
```

`OLIST_LOAD_LOG` has one row per file loaded (batch day, table, row count); a file already in it is not loaded again.

## 4. Star schema (CORE)

**Star schema** (`SR_PROD.CORE`, from `host/olist_dbt/models/core/`): three incremental fact tables share four
dimensions. Keys are md5 surrogate keys (dates: `date_key`); every dimension has an `unknown` row (key -1), so a
missing match never drops a fact row.

*Relationships at a glance* (tables only; edge = join key, many facts to one dimension row):

```mermaid
flowchart LR
    DC["dim_customer<br/>customer_key"]
    DP["dim_product<br/>product_key"]
    DS["dim_seller<br/>seller_key"]
    DD["dim_date<br/>date_key"]

    subgraph FACTS["Facts (incremental)"]
        direction TB
        FO["fct_orders<br/>one row per order"]
        FI["fct_order_items<br/>one row per item"]
        FP["fct_payments<br/>one row per payment"]
    end

    DC -->|customer_key| FO
    DC -->|customer_key| FI
    DC -->|customer_key| FP
    DP -->|product_key| FI
    DS -->|seller_key| FI
    DD -->|"5 date keys"| FO
    DD -->|purchase_date_key| FI
    DD -->|purchase_date_key| FP
    FO -.->|order_id| FI
    FO -.->|order_id| FP

    FACTS --> MARTS["Marts<br/>daily revenue · customer LTV · seller performance"]
```

Columns and keys in full:

```mermaid
erDiagram
    DIM_CUSTOMER ||--o{ FCT_ORDERS : "customer_key"
    DIM_CUSTOMER ||--o{ FCT_ORDER_ITEMS : "customer_key"
    DIM_CUSTOMER ||--o{ FCT_PAYMENTS : "customer_key"
    DIM_PRODUCT ||--o{ FCT_ORDER_ITEMS : "product_key"
    DIM_SELLER ||--o{ FCT_ORDER_ITEMS : "seller_key"
    DIM_DATE ||--o{ FCT_ORDERS : "purchase_date_key (+4 more dates)"
    DIM_DATE ||--o{ FCT_ORDER_ITEMS : "purchase_date_key"
    DIM_DATE ||--o{ FCT_PAYMENTS : "purchase_date_key"
    FCT_ORDERS ||--o{ FCT_ORDER_ITEMS : "order_id"
    FCT_ORDERS ||--o{ FCT_PAYMENTS : "order_id"

    FCT_ORDERS {
        string order_id PK "incremental, unique_key"
        string customer_key FK
        string order_status
        boolean is_counted
        int item_count
        number items_value
        number freight_value
        number payment_total
        int payment_count
        string main_payment_type
        int delivery_days
        boolean is_late
        number review_score
        int purchase_date_key FK
        int approved_date_key FK
        int delivered_to_carrier_date_key FK
        int delivered_to_customer_date_key FK
        int estimated_delivery_date_key FK
        timestamp last_change_at
    }
    FCT_ORDER_ITEMS {
        string order_item_key PK "incremental, unique_key"
        string order_id FK
        int order_item_id
        string product_key FK
        string seller_key FK
        string customer_key FK
        int purchase_date_key FK
        number price
        number freight_value
        boolean is_counted_order
        boolean is_delivered_order
        timestamp last_change_at
    }
    FCT_PAYMENTS {
        string payment_key PK "md5(order_id, payment_sequential)"
        string order_id FK
        string customer_key FK
        int purchase_date_key FK
        int payment_sequential
        string payment_type
        boolean is_payment_type_defined
        int payment_installments
        number payment_value
        timestamp last_change_at
    }
    DIM_CUSTOMER {
        string customer_key PK "md5(customer_unique_id)"
        string customer_unique_id
        string zip_code_prefix
        string city
        string state
    }
    DIM_PRODUCT {
        string product_key PK "md5(product_id)"
        string product_id
        string category_name_pt
        string category_name_en
        number product_weight_g
        number product_volume_cm3
    }
    DIM_SELLER {
        string seller_key PK "md5(seller_id)"
        string seller_id
        string zip_code_prefix
        string city
        string state
    }
    DIM_DATE {
        int date_key PK
        date date_day
        int year
        int quarter
        int month
        int day_of_month
        int iso_day_of_week
        boolean is_weekend
    }
```

## 5. Mart star schema (MARTS)

**Mart star schema** (`SR_PROD.MARTS`, from `host/olist_dbt/models/marts/`): each mart is an aggregate fact at the
grain of one dimension, built from the core facts, and feeds one downstream consumer (dbt exposure).

| Mart | Grain (one row per) | Built from | Used by (exposure) |
| --- | --- | --- | --- |
| `mart_daily_revenue` | purchase date | `fct_orders` + `dim_date` | `finance_daily_revenue` dashboard (critical) |
| `mart_seller_performance` | seller | `fct_order_items` + `fct_orders` + `dim_seller` + `dim_date` | `seller_scorecard` dashboard |
| `mart_customer_ltv` | customer (person) | `fct_orders` + `dim_customer` + `dim_date` | `crm_customer_sync` application |

```mermaid
erDiagram
    DIM_DATE ||--o| MART_DAILY_REVENUE : "date_day = purchase_date"
    DIM_SELLER ||--o| MART_SELLER_PERFORMANCE : "seller_key"
    DIM_CUSTOMER ||--o| MART_CUSTOMER_LTV : "customer_key"
    FCT_ORDERS ||--o{ MART_DAILY_REVENUE : "aggregated by purchase date"
    FCT_ORDER_ITEMS ||--o{ MART_SELLER_PERFORMANCE : "aggregated by seller"
    FCT_ORDERS ||--o{ MART_SELLER_PERFORMANCE : "delivery, lateness, reviews"
    FCT_ORDERS ||--o{ MART_CUSTOMER_LTV : "aggregated by customer"

    MART_DAILY_REVENUE {
        date purchase_date PK "unique, not null"
        int counted_orders "not canceled or unavailable"
        int cancelled_orders
        number gmv "item price of counted orders, BRL"
        number freight
        number delivered_revenue
        number average_order_value "gmv / counted_orders"
    }
    MART_SELLER_PERFORMANCE {
        string seller_key PK "unique, not null"
        string seller_id
        string city
        string state
        int orders
        int items
        number gmv
        number avg_delivery_days
        number late_rate "late / delivered orders"
        number avg_review_score
        date first_sale_date
        date last_sale_date
    }
    MART_CUSTOMER_LTV {
        string customer_key PK "unique, not null"
        string customer_unique_id
        int orders
        number lifetime_value "GMV of counted orders"
        date first_order_date
        date last_order_date
        int days_since_last_order "to the latest purchase in the data"
        boolean is_repeat_customer
    }
    DIM_DATE {
        int date_key PK
        date date_day
    }
    DIM_SELLER {
        string seller_key PK
    }
    DIM_CUSTOMER {
        string customer_key PK
    }
    FCT_ORDERS {
        string order_id PK
    }
    FCT_ORDER_ITEMS {
        string order_item_key PK
    }
```

GMV counts only orders that are not canceled or unavailable (`is_counted` in `fct_orders`). Detect's vitals for
silent errors read `mart_daily_revenue` (`gmv`, `average_order_value`, `counted_orders`; `config/vitals.yml`), plus
`avg_item_price` from `RAW.OLIST_ORDER_ITEMS`.
