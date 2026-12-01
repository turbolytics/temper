"""The captured test applications: their display names and what each
capture is. Every report, page and the method page names them from here."""

NAMES = {
    "django": "Django",
    "psycopg": "psycopg",
    "pgdump": "pg_dump",
    "hibernate": "Hibernate ORM",
    "prisma": "Prisma",
}

WHAT = {
    "django": "Django's ORM test suites",
    "psycopg": "psycopg's test suite",
    "pgdump": "A pg_dump and pg_restore round trip of a sample schema",
    "hibernate": "Hibernate ORM's PostgreSQL test suites, through pgjdbc",
    "prisma": "Prisma's PostgreSQL test suites",
}


def phrase(names: list) -> str:
    """"Django, psycopg and pg_dump"."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"
