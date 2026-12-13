{#- Insert one row into `contracted` that breaks one constraint. The run-operation fails
    when the warehouse refuses the row, which is what an enforced constraint does. -#}
{% macro insert_violation(constraint) %}
  {% set rows = {
    'not_null':    "3, 'c3', 1, 5, null",
    'unique':      "4, 'c1', 1, 5, 'dup code'",
    'primary_key': "1, 'c9', 1, 5, 'dup id'",
    'foreign_key': "5, 'c5', 99, 5, 'no parent'",
    'check':       "6, 'c6', 1, -1, 'negative qty'",
  } %}
  {% set rel = adapter.get_relation(database=target.database, schema=target.schema, identifier='contracted') %}
  {% if rel is none %}{{ exceptions.raise_compiler_error("contracted was not built") }}{% endif %}
  {% do run_query("insert into " ~ rel ~ " (id, code, parent_id, qty, name) values (" ~ rows[constraint] ~ ")") %}
{% endmacro %}
