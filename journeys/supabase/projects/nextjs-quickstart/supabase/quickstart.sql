-- Supabase's Next.js quickstart, step 2, as its SQL editor snippet reads (supabase/supabase
-- apps/docs/content/_partials/quickstart_db_setup.mdx @80a8b3a, read 2026-12-14).
-- Create the table
create table instruments (
  id bigint primary key generated always as identity,
  name text not null
);

-- Insert sample data into the table
insert into instruments (name)
values
  ('violin'),
  ('viola'),
  ('cello');

-- Grant the privileges the role needs, which is read access
grant select on public.instruments to anon;

-- Enable row level security for the table
alter table instruments enable row level security;

-- Create a policy to allow the anon role to read from the instruments table
create policy "public can read instruments"
on public.instruments
for select to anon
using (true);
