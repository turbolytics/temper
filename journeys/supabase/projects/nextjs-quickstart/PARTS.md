# Next.js quickstart: parts

The project is Vercel's `with-supabase` example at vercel/next.js
`182cefc601a78d812dc4f3dcaf43f1883c7fbdf4`, with the quickstart's two files on
top: `lib/supabase/proxy.ts` (step 6's edit) and `app/instruments/page.tsx`
(step 7).

| Part | Step | Source |
|---|---|---|
| `instruments-table` | Run `supabase/quickstart.sql` as postgres | [Quickstart step 2](https://supabase.com/docs/guides/getting-started/quickstarts/nextjs#set-up-your-database) |
| `dev-server` | `npm run dev` answers on port 3000 | [Quickstart step 8](https://supabase.com/docs/guides/getting-started/quickstarts/nextjs#start-the-app) |
| `instruments-page` | `/instruments` lists the three rows | [Quickstart step 8](https://supabase.com/docs/guides/getting-started/quickstarts/nextjs#start-the-app) |
| `sign-up` | `supabase.auth.signUp` with an email and password | [sign-up-form.tsx](https://github.com/vercel/next.js/blob/182cefc601a78d812dc4f3dcaf43f1883c7fbdf4/examples/with-supabase/components/sign-up-form.tsx#L43) |
| `sign-in` | `supabase.auth.signInWithPassword` | [login-form.tsx](https://github.com/vercel/next.js/blob/182cefc601a78d812dc4f3dcaf43f1883c7fbdf4/examples/with-supabase/components/login-form.tsx#L36) |
| `anonymous-write-refused` | An anonymous insert returns error 42501 | [Quickstart step 2](https://supabase.com/docs/guides/getting-started/quickstarts/nextjs#set-up-your-database) |
