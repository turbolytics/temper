// A Snowflake client for the driver parity matrix: snowflake-sdk (Node.js).
//
//   node client.js <actions.json> <results.json>
//   node client.js --version
//
// It does what a user's code does with the driver and nothing more: values are rendered from
// exactly what snowflake-sdk returns (numbers stay JavaScript numbers). The protocol is in
// docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. Credentials come from the
// environment and are never written anywhere.
'use strict';
const fs = require('fs');
const path = require('path');
const snowflake = require('snowflake-sdk');
const VERSION = `snowflake-sdk ${require('snowflake-sdk/package.json').version}`;

snowflake.configure({ logLevel: 'ERROR' });
const env = (n) => process.env[n] || '';
const options = () => ({
  account: env('SNOWFLAKE_ACCOUNT'), username: env('SNOWFLAKE_USER'), password: env('SNOWFLAKE_PASSWORD'),
  role: env('SNOWFLAKE_ROLE'), warehouse: env('SNOWFLAKE_WAREHOUSE'), database: env('SNOWFLAKE_DATABASE') || undefined,
  schema: 'PUBLIC',
});

// The zone's offset in minutes at an instant: snowflake-sdk gives TIMESTAMP_TZ's as a number of minutes
// and TIMESTAMP_LTZ's as the session's zone name.
function offsetMinutes(tz, ms) {
  if (typeof tz === 'number') return tz;
  if (!tz || tz === 'UTC') return 0;
  const name = new Intl.DateTimeFormat('en-US', { timeZone: tz, timeZoneName: 'longOffset' })
    .formatToParts(new Date(ms)).find((p) => p.type === 'timeZoneName').value; // "GMT-04:00" or "GMT"
  const m = /GMT([+-])(\d{2}):(\d{2})/.exec(name);
  return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0;
}

// snowflake-sdk's timestamps are Dates that also carry nanoseconds and the zone the driver applied
// (getNanoSeconds, getTimezone). toISOString() would keep only milliseconds in UTC, so render from those.
function timestamp(v, t) {
  const secs = Math.floor(v.getTime() / 1000); // floor: 1969-12-31T23:59:59.999999999 is second -1
  const nanos = v.getNanoSeconds();
  const frac = nanos ? '.' + String(nanos).padStart(9, '0') : '';
  if (t === 'timestamp_ntz') return new Date(secs * 1000).toISOString().slice(0, 19) + frac;
  const off = offsetMinutes(v.getTimezone(), secs * 1000);
  const local = new Date((secs + off * 60) * 1000).toISOString().slice(0, 19);
  const a = Math.abs(off);
  return local + frac + (off < 0 ? '-' : '+') + String(Math.floor(a / 60)).padStart(2, '0') + ':' + String(a % 60).padStart(2, '0');
}

// By the column's SQL type: snowflake-sdk returns DATE and every TIMESTAMP as a JavaScript Date, and
// parses VARIANT, OBJECT and ARRAY into JavaScript values.
function render(v, type) {
  if (v === null || v === undefined) return null;
  const t = String(type || '').toLowerCase();
  if (t === 'variant' || t === 'object' || t === 'array') return JSON.stringify(v);
  if (typeof v === 'boolean') return v ? 'true' : 'false';
  if (Buffer.isBuffer(v)) return v.toString('hex');
  if (v instanceof Date) {
    if (t === 'date') return v.toISOString().slice(0, 10);
    if (t.startsWith('timestamp') && typeof v.getNanoSeconds === 'function') return timestamp(v, t);
    if (t === 'timestamp_ntz') return v.toISOString().replace(/Z$/, '');
    return v.toISOString();
  }
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

function errorOf(e) {
  const code = e && e.code !== undefined ? String(e.code) : '';
  return { code, sqlstate: String((e && (e.sqlState || e.sqlstate)) || ''), message: String((e && e.message) || e).split('\n')[0].slice(0, 500) };
}

const connect = (opts) => new Promise((resolve, reject) => {
  const c = snowflake.createConnection(opts || options());
  c.connect((err, conn) => (err ? reject(err) : resolve(conn)));
});

const execute = (conn, sql, params) => new Promise((resolve, reject) => {
  conn.execute({
    sqlText: sql, binds: params || undefined,
    complete: (err, stmt, rows) => (err ? reject(err) : resolve({ stmt, rows: rows || [] })),
  });
});

function fetch({ stmt, rows }) {
  const cols = stmt.getColumns() || [];
  return {
    columns: cols.map((c) => c.getName()),
    types: cols.map((c) => c.getType()),
    rows: rows.map((r) => cols.map((c) => render(r[c.getName()], c.getType()))),
  };
}

const cancelled = (e) => /cancel/i.test(String(e && e.message)) || String(e && e.code) === '604' || String(e && e.code) === '000604';

async function run(conn, a) {
  const r = { id: a.id, status: 'ok', error: null };
  const t0 = Date.now();
  try {
    if (a.action === 'connect') {
      Object.assign(r, fetch(await execute(conn, 'SELECT CURRENT_VERSION()')));
    } else if (a.action === 'query') {
      Object.assign(r, fetch(await execute(conn, a.sql, a.params)));
    } else if (a.action === 'execute') {
      const { stmt } = await execute(conn, a.sql, a.params);
      const n = stmt.getNumUpdatedRows();
      r.rowcount = n === undefined || n === null ? null : n;
    } else if (a.action === 'cancel') {
      const outcome = await new Promise((resolve) => {
        const stmt = conn.execute({
          sqlText: a.sql, binds: a.params || undefined,
          complete: (err) => resolve(err ? { err } : { done: true }),
        });
        setTimeout(() => stmt.cancel(() => {}), (a.cancel_after_s || 2) * 1000);
      });
      if (outcome.done) r.status = 'ok';
      else if (cancelled(outcome.err)) r.status = 'cancelled';
      else { r.status = 'error'; r.error = errorOf(outcome.err); }
      r.after = fetch(await execute(conn, 'SELECT 1')).rows;
    } else if (a.action === 'concurrent') {
      const n = a.n || 1;
      const pool = snowflake.createPool(options(), { max: n, min: 0 });
      const outcomes = await Promise.all(Array.from({ length: n }, () =>
        pool.use(async (c) => fetch(await execute(c, a.sql, a.params)).rows).catch((e) => ({ failed: e }))));
      await pool.drain().then(() => pool.clear()).catch(() => {});
      const ok = outcomes.filter((o) => !(o && o.failed));
      r.succeeded = ok.length;
      r.distinct = new Set(ok.map((o) => JSON.stringify(o))).size;
      r.rows = ok.length ? ok[0] : [];
      if (!ok.length) { r.status = 'error'; r.error = errorOf(outcomes[0].failed); }
    } else {
      throw new Error(`unknown action ${a.action}`);
    }
  } catch (e) {
    r.status = 'error';
    r.error = errorOf(e);
  }
  r.elapsed_ms = Date.now() - t0;
  return r;
}

// The results file, replaced whole after each action: a temp file in the same folder, then a rename, so a
// reader never sees half a file and a crash leaves the results written so far.
function writeResults(resultsPath, driver, results) {
  const tmp = path.join(path.dirname(resultsPath), `.out-${process.pid}.json`);
  fs.writeFileSync(tmp, JSON.stringify({ driver, results }), { mode: 0o644 });
  fs.renameSync(tmp, resultsPath);
}

async function main(argv) {
  if (argv.includes('--version')) { console.log(VERSION); return 0; }
  const [actionsPath, resultsPath] = argv;
  const { actions } = JSON.parse(fs.readFileSync(actionsPath, 'utf8'));
  const results = [];
  let conn = null;
  for (const a of actions) {
    if (!conn && a.action !== 'concurrent') {
      try { conn = await connect(); } catch (e) {
        results.push({ id: a.id, status: 'error', error: errorOf(e), elapsed_ms: 0 });
        writeResults(resultsPath, VERSION, results);
        continue;
      }
    }
    results.push(await run(conn, a));
    writeResults(resultsPath, VERSION, results);
  }
  if (conn) await new Promise((res) => conn.destroy(() => res()));
  writeResults(resultsPath, VERSION, results);
  return 0;
}

main(process.argv.slice(2)).then((code) => process.exit(code), (e) => { console.error(e); process.exit(1); });
