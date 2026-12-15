# Django and SQLAlchemy: parts

Supabase has no guide for Django or SQLAlchemy, so the row follows Supabase's
connection docs and each project's own documentation:

- Supabase's [connection docs](https://supabase.com/docs/guides/database/connecting-to-postgres#choose-a-connection-method):
  migrations over the direct connection.
- Supabase's [Disabling prepared statements](https://supabase.com/docs/guides/troubleshooting/disabling-prepared-statements-qL8lEL):
  for Psycopg, `prepare_threshold` set to `None`, in transaction mode.
- Django's [Transaction pooling and server-side cursors](https://docs.djangoproject.com/en/6.1/ref/databases/#transaction-pooling-server-side-cursors):
  `DISABLE_SERVER_SIDE_CURSORS`.

Django 6.1.4, SQLAlchemy 2.1.10 and Psycopg 3.3.10 (`requirements.txt`). With
`POOLER_SETTINGS=on`, Django gets both settings and SQLAlchemy gets
`prepare_threshold` through `connect_args`. Each check repeats one query eight
times (Psycopg prepares a statement after five), and Django's also iterates
with `.iterator()` (a server-side cursor). Expected results come from
`record/expected_from_postgres.sh django-sqlalchemy`: the same steps on plain
PostgreSQL 17.12.

| Part | Connection | Settings |
|---|---|---|
| `django-migrate` | direct | none |
| `django-crud-direct` | direct | on |
| `django-crud-session` | session pooler, port 5432 | on |
| `django-crud-transaction` | transaction pooler, port 6543 | on |
| `django-crud-transaction-defaults` | transaction pooler, port 6543 | Django's and Psycopg's defaults |
| `sqlalchemy-create` | direct | none (`create_all`) |
| `sqlalchemy-crud-direct` | direct | on |
| `sqlalchemy-crud-session` | session pooler, port 5432 | on |
| `sqlalchemy-crud-transaction` | transaction pooler, port 6543 | on |
| `sqlalchemy-crud-transaction-defaults` | transaction pooler, port 6543 | Psycopg's defaults |
