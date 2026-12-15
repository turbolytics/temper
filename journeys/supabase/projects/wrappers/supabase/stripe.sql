-- Supabase's Stripe wrapper docs (supabase/wrappers docs/catalog/stripe.md), with api_url pointing at
-- stripe-mock as Supabase's wrapper CI runs it. {{RUNNER}} is the runner's host, where the stand-in listens.
create extension if not exists wrappers with schema extensions;
create foreign data wrapper stripe_wrapper
  handler stripe_fdw_handler
  validator stripe_fdw_validator;
create server stripe_server
  foreign data wrapper stripe_wrapper
  options (
    api_key 'sk_test_123',
    api_url 'http://{{RUNNER}}:12111/v1/',
    api_version '2024-06-20'
  );
create schema if not exists stripe;
import foreign schema stripe
   limit to ("customers", "products")
   from server stripe_server into stripe;
