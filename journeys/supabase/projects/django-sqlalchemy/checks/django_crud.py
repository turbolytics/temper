"""Create, read, update and delete one note through Django's ORM, then repeat a query eight times (Psycopg
prepares a statement after five) and iterate with .iterator() (a server-side cursor in PostgreSQL).
Writes $TEMPER_OBSERVED/django-crud-<path>.json.
    python checks/django_crud.py <path>
"""
import json
import os
import sys

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "site_config.settings")
import django  # noqa: E402

django.setup()
from notes.models import Note  # noqa: E402

path = sys.argv[1]
seen = {}
try:
    note = Note.objects.create(title=f"Ada {path}", body="first")
    seen["create"] = {"title": note.title, "body": note.body}
    found = Note.objects.get(pk=note.pk)
    seen["read"] = {"title": found.title, "body": found.body}
    Note.objects.filter(pk=note.pk).update(body="second")
    seen["update"] = {"body": Note.objects.get(pk=note.pk).body}
    seen["repeated"] = [Note.objects.filter(pk=note.pk).count() for _ in range(8)]
    seen["iterator"] = [n.title for n in Note.objects.filter(pk=note.pk).iterator()]
    Note.objects.filter(pk=note.pk).delete()
    seen["after_delete"] = Note.objects.filter(pk=note.pk).count()
except Exception as e:  # noqa: BLE001 - the part's result is the error, recorded
    seen["error"] = f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
with open(os.path.join(os.environ["TEMPER_OBSERVED"], f"django-crud-{path}.json"), "w") as fh:
    json.dump(seen, fh, indent=1)
