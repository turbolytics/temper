// The template's sign-up form (components/sign-up-form.tsx): supabase.auth.signUp with an email and password.
import { createClient } from "@supabase/supabase-js";
import { observe, EMAIL, PASSWORD } from "./observe.mjs";

const supabase = createClient(process.env.NEXT_PUBLIC_SUPABASE_URL, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  { auth: { persistSession: false } });
const { error } = await supabase.auth.signUp({
  email: EMAIL, password: PASSWORD, options: { emailRedirectTo: "http://localhost:3000/protected" },
});
observe("sign-up", { error: error ? error.message : null });
