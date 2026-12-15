// The guide's code, step by step: generate each embedding with Transformers.js and Supabase/gte-small, store it
// with supabase-js, then search with match_documents over rpc() with the guide's threshold and count.
// `reference` ranks the same embeddings in JavaScript instead (cosine similarity), which is how the expected
// order was written.
//   node checks/part.mjs embedding|store|search [reference]
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pipeline } from "@huggingface/transformers";
import { createClient } from "@supabase/supabase-js";
import { DOCUMENTS, QUESTION } from "./documents.mjs";

const [part, mode] = process.argv.slice(2);
const observe = (v) => writeFileSync(join(process.env.TEMPER_OBSERVED, `${part}.json`), JSON.stringify(v, null, 1));
const generateEmbedding = await pipeline("feature-extraction", "Supabase/gte-small");
const embed = async (text) => Array.from((await generateEmbedding(text, { pooling: "mean", normalize: true })).data);
const round = (x) => Math.round(x * 1000) / 1000;

if (part === "embedding") {
  const e = await embed(DOCUMENTS[0].body);
  observe({ dimensions: e.length, norm: round(Math.sqrt(e.reduce((s, x) => s + x * x, 0))) });
} else if (mode === "reference") {
  const q = await embed(QUESTION);
  const ranked = [];
  for (const d of DOCUMENTS) {
    const e = await embed(d.body);
    const similarity = e.reduce((s, x, i) => s + x * q[i], 0); // both normalized: cosine similarity
    if (similarity > 0.78) ranked.push({ title: d.title, similarity });
  }
  observe({ titles: ranked.sort((a, b) => b.similarity - a.similarity).slice(0, 10).map((r) => r.title) });
} else {
  const supabase = createClient(process.env.SUPABASE_URL, process.env.SUPABASE_SERVICE_ROLE_KEY,
    { auth: { persistSession: false } });
  if (part === "store") {
    const errors = [];
    for (const { title, body } of DOCUMENTS) {
      const embedding = await embed(body);
      const { error } = await supabase.from("documents").insert({ title, body, embedding });
      if (error) errors.push(error.code);
    }
    observe({ stored: DOCUMENTS.length - errors.length, error_codes: errors });
  } else {
    const embedding = await embed(QUESTION);
    const { data, error } = await supabase.rpc("match_documents", {
      query_embedding: embedding, match_threshold: 0.78, match_count: 10,
    });
    observe(error ? { error_code: error.code } : { titles: data.map((d) => d.title) });
  }
}
