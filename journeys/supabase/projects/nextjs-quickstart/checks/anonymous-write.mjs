// The quickstart grants the anon role read access only, so an anonymous insert is refused.
import { createClient } from "@supabase/supabase-js";
import { observe } from "./observe.mjs";

const supabase = createClient(process.env.NEXT_PUBLIC_SUPABASE_URL, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  { auth: { persistSession: false } });
const { error } = await supabase.from("instruments").insert({ name: "piano" });
observe("anonymous-write-refused", { error_code: error ? error.code : null });
