# pgvector with Transformers.js: parts

The row follows Supabase's vector columns guide
(supabase/supabase `apps/docs/content/guides/ai/vector-columns.mdx` @ceae23e,
read 2026-12-14): its SQL as written (`supabase/setup.sql`), embeddings from
Transformers.js with `Supabase/gte-small` (baked into the image, so a cell
runs offline), storage with supabase-js, and search with `match_documents`
over `rpc()` with the guide's threshold (0.78) and count (10). The documents
and the question are in `checks/documents.mjs`. The guide gives no install
command; the packages are `@huggingface/transformers` and
`@supabase/supabase-js` as npm resolved them on 2026-12-14. The store and
search steps use the service role key, as a server-side script would.

| Part | Step | Expected |
|---|---|---|
| `schema` | `supabase/setup.sql` as postgres | it runs |
| `embedding` | one embedding | 384 dimensions, normalized (norm 1) |
| `store` | insert four documents with their embeddings | all four stored, no errors |
| `search` | `match_documents` for the question | the titles in the order the same embeddings rank by cosine similarity in JavaScript (`node checks/part.mjs search reference`) |
