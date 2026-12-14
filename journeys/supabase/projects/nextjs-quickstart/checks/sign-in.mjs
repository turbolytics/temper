// The template's login form (components/login-form.tsx): supabase.auth.signInWithPassword.
import { createClient } from "@supabase/supabase-js";
import { observe, EMAIL, PASSWORD } from "./observe.mjs";

const supabase = createClient(process.env.NEXT_PUBLIC_SUPABASE_URL, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  { auth: { persistSession: false } });
const { data, error } = await supabase.auth.signInWithPassword({ email: EMAIL, password: PASSWORD });
observe("sign-in", { error: error ? error.message : null, session: Boolean(data?.session),
  email: data?.user?.email ?? null });
