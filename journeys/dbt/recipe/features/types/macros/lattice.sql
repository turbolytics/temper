{#- Where SQL has no portable spelling, each warehouse's own, as a dbt user writes it:
    adapter.dispatch picks the warehouse's macro, then default__. -#}

{% macro type_timestamptz() %}{{ return(adapter.dispatch('type_timestamptz', 'feature_types')()) }}{% endmacro %}
{% macro default__type_timestamptz() %}timestamp with time zone{% endmacro %}
{% macro clickhouse__type_timestamptz() %}DateTime64(6, 'UTC'){% endmacro %}
{% macro spark__type_timestamptz() %}timestamp{% endmacro %}
{% macro trino__type_timestamptz() %}timestamp(6) with time zone{% endmacro %}

{% macro tz_value(text) %}{{ return(adapter.dispatch('tz_value', 'feature_types')(text)) }}{% endmacro %}
{% macro default__tz_value(text) %}cast('{{ text }}' as {{ type_timestamptz() }}){% endmacro %}
{% macro clickhouse__tz_value(text) %}parseDateTime64BestEffort('{{ text }}', 6, 'UTC'){% endmacro %}
