"""The settings each app step gets, from the Supabase subject's connect block.

The hosts are the recorded Compose service names. The password and the pooler's tenant
are the Supabase CLI's local defaults (`postgres`, `pooler-dev`), as `supabase start`
prints them. The pooler serves session mode on 5432 and transaction mode on 6543.
"""
from typing import Dict

API_PORT = 8000
DB_PORT = 5432
SESSION_PORT = 5432
TRANSACTION_PORT = 6543
PASSWORD = "postgres"


def app_env(connect: dict) -> Dict[str, str]:
    hosts, keys, tenant = connect["hosts"], connect["keys"], connect["pooler_tenant"]
    api = f"http://{hosts['kong']}:{API_PORT}"
    pooled = f"postgres.{tenant}:{PASSWORD}@{hosts['pooler']}"
    return {
        "SUPABASE_URL": api, "NEXT_PUBLIC_SUPABASE_URL": api,
        "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY": keys["PUBLISHABLE_KEY"],
        "SUPABASE_ANON_KEY": keys["ANON_KEY"], "SUPABASE_SERVICE_ROLE_KEY": keys["SERVICE_ROLE_KEY"],
        "DATABASE_URL_DIRECT": f"postgresql://postgres:{PASSWORD}@{hosts['db']}:{DB_PORT}/postgres",
        "DATABASE_URL_SESSION": f"postgresql://{pooled}:{SESSION_PORT}/postgres",
        "DATABASE_URL_TRANSACTION": f"postgresql://{pooled}:{TRANSACTION_PORT}/postgres",
        "SUPABASE_DB_HOST": hosts["db"], "SUPABASE_POOLER_HOST": hosts["pooler"],
        "SUPABASE_POOLER_TENANT": tenant,
    }
