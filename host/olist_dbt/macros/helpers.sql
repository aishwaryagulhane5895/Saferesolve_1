{# Use the layer name as the schema (STAGING, CORE, ...) instead of dbt's default <target>_<layer>. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ (custom_schema_name or target.schema) | trim }}
{%- endmacro %}

{# The unknown member's surrogate key; facts point here when a lookup fails. #}
{% macro unknown_key() -%}
    md5('-1')
{%- endmacro %}

{# YYYYMMDD integer for dim_date; -1 (the unknown date) when the timestamp is missing. #}
{% macro to_date_key(expr) -%}
    coalesce(year({{ expr }}) * 10000 + month({{ expr }}) * 100 + day({{ expr }}), -1)
{%- endmacro %}

{# Snowflake MERGE; DuckDB uses delete+insert, which gives the same result for a unique_key. #}
{% macro fact_incremental_strategy() -%}
    {{ return('merge' if target.type == 'snowflake' else 'delete+insert') }}
{%- endmacro %}

{# Incremental filter: re-process rows that changed within the lookback window. #}
{% macro changed_since_last_run(column='last_change_at') -%}
    {% if is_incremental() %}
    where {{ column }} >= (
        select {{ dbt.dateadd('day', -1 * var('lookback_days'), 'max(' ~ column ~ ')') }} from {{ this }}
    )
    {% endif %}
{%- endmacro %}

{# One row per calendar day between two dates (inclusive), plus the ISO day of week.
   bounds_cte must have columns start_date and end_date. #}
{% macro date_spine(bounds_cte) -%}
    {{ return(adapter.dispatch('date_spine')(bounds_cte)) }}
{%- endmacro %}

{% macro default__date_spine(bounds_cte) -%}
    select
        dateadd(day, n, b.start_date) as date_day,
        dayofweekiso(dateadd(day, n, b.start_date)) as iso_day_of_week
    from (
        select row_number() over (order by seq4()) - 1 as n
        from table(generator(rowcount => 20000))
    ) g
    cross join {{ bounds_cte }} b
    where dateadd(day, n, b.start_date) <= b.end_date
{%- endmacro %}

{% macro duckdb__date_spine(bounds_cte) -%}
    select date_day, isodow(date_day) as iso_day_of_week
    from (
        select cast(unnest(generate_series(cast(start_date as timestamp), cast(end_date as timestamp),
                                           interval 1 day)) as date) as date_day
        from {{ bounds_cte }}
    ) s
{%- endmacro %}
