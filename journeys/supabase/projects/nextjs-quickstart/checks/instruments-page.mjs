// Open http://localhost:3000/instruments, as the quickstart's step 8 says, and read the rows the page lists.
import { observe } from "./observe.mjs";

const res = await fetch("http://127.0.0.1:3000/instruments", { signal: AbortSignal.timeout(180_000) });
const html = await res.text();
const pre = html.match(/<pre>([\s\S]*?)<\/pre>/);
const unescape = (s) => s.replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
if (pre) {
  observe("instruments-page", { status: res.status, rows: JSON.parse(unescape(pre[1])) });
} else {
  const error = html.match(/Error loading instruments:[^<]*/);
  observe("instruments-page", { status: res.status, error: error ? unescape(error[0]) : "no <pre> on the page" });
}
