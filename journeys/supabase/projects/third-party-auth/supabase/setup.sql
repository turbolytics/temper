-- The third-party auth row's tables and policies, each from Supabase's guide for that provider (read 2026-12-14).
-- CLI 3.x revokes the Data API's default privileges, so each table is granted to authenticated explicitly.

-- Clerk: supabase/supabase examples/clerk/supabase/migrations/20250501155648_setup_database.sql @02aea98, verbatim.
create table secured_table(
    id uuid primary key default uuid_generate_v4(),
    created_at timestamp with time zone default now(),
    organization_id text not null
);

alter table secured_table
enable row level security;

create policy "Only organization admins can insert in table"
on secured_table
for insert
to authenticated
with check (
  (((select auth.jwt()->>'org_role') = 'org:admin') or ((select auth.jwt()->'o'->>'rol') = 'admin'))
    and
  (organization_id = (select coalesce(auth.jwt()->>'org_id', auth.jwt()->'o'->>'id')))
);

create policy "Users can select from their own organization"
on secured_table
for select
to authenticated
using (
  (organization_id = (select coalesce(auth.jwt()->>'org_id', auth.jwt()->'o'->>'id')))
);

create policy "Only users that have passed second factor verification can read from table"
on secured_table
as restrictive
for select
to authenticated
using (
  ((select auth.jwt()->'fva'->>1) != '-1')
);

grant select, insert on secured_table to authenticated;
insert into secured_table (organization_id) values ('org_alpha'), ('org_alpha'), ('org_beta');

-- Firebase: apps/docs/content/guides/auth/third-party/firebase-auth.mdx @caf7baa, "Write RLS policies for Firebase users".
create table firebase_notes (
  id bigint generated always as identity primary key,
  user_id text not null,
  body text not null
);
alter table firebase_notes enable row level security;
create policy "Users can read their own rows"
  on firebase_notes
  for select
  to authenticated
  using (user_id = (select auth.jwt()->>'sub'));
grant select on firebase_notes to authenticated;
insert into firebase_notes (user_id, body) values
  ('Xq8mNzX2dWQpL0pFhT6kYb9cUe12', 'first note'),
  ('Xq8mNzX2dWQpL0pFhT6kYb9cUe12', 'second note'),
  ('Rk3vB7nYs1MaZ4cQe8WdLx0Gt5Ju', 'another user''s note');

-- Cognito: apps/docs/content/guides/auth/third-party/aws-cognito.mdx @95cf9a7 states that the role claim decides the
-- Postgres role, and that without it "the anon role would be assigned". whoami() reports the role a request runs as.
create function whoami() returns text language sql stable as $$ select current_user::text $$;
grant execute on function whoami() to anon, authenticated;
