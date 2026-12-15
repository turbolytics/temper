"""A minimal Django project on Supabase's Postgres. DATABASE_URL picks the connection path.

POOLER_SETTINGS=on applies the transaction-pooler settings the docs give:
- Supabase's "Disabling prepared statements": for Psycopg, set prepare_threshold to None
  (https://supabase.com/docs/guides/troubleshooting/disabling-prepared-statements-qL8lEL), passed through
  OPTIONS, which Django hands to the driver's connect();
- Django's "Transaction pooling and server-side cursors": DISABLE_SERVER_SIDE_CURSORS = True
  (https://docs.djangoproject.com/en/6.1/ref/databases/#transaction-pooling-server-side-cursors).
"""
import os
from urllib.parse import unquote, urlsplit

url = urlsplit(os.environ["DATABASE_URL"])
database = {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": url.path.lstrip("/"),
    "USER": unquote(url.username),
    "PASSWORD": unquote(url.password),
    "HOST": url.hostname,
    "PORT": str(url.port),
}
if os.environ.get("POOLER_SETTINGS") == "on":
    database["OPTIONS"] = {"prepare_threshold": None}
    database["DISABLE_SERVER_SIDE_CURSORS"] = True

SECRET_KEY = "temper-test-only"
DEBUG = False
USE_TZ = True
INSTALLED_APPS = ["notes"]
DATABASES = {"default": database}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
