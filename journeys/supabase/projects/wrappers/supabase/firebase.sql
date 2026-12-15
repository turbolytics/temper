-- Supabase's Firebase wrapper docs (supabase/wrappers docs/catalog/firebase.md), with the options Supabase's
-- wrapper tests use against the Firebase emulator: access_token 'owner' and each table's base_url.
create extension if not exists wrappers with schema extensions;
create foreign data wrapper firebase_wrapper
  handler firebase_fdw_handler
  validator firebase_fdw_validator;
create server firebase_server
  foreign data wrapper firebase_wrapper
  options (
    project_id 'supa',
    access_token 'owner'
  );
create schema if not exists firebase;
create foreign table firebase.users (
  uid text,
  email text,
  created_at timestamp,
  attrs jsonb
)
  server firebase_server
  options (
    object 'auth/users',
    base_url 'http://{{RUNNER}}:9099/identitytoolkit.googleapis.com/v1/projects'
  );
create foreign table firebase.docs (
  name text,
  created_at timestamp,
  updated_at timestamp,
  attrs jsonb
)
  server firebase_server
  options (
    object 'firestore/user-profiles',
    base_url 'http://{{RUNNER}}:8080/v1/projects'
  );
