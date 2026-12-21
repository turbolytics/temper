// A Trino client for the Starburst drivers matrix: trino-client (Node.js).
//
//   node trino.js <actions.json> <results.json>
//   node trino.js --version
//
// It does what a user's code does with the driver and nothing more: values are rendered from exactly
// what trino-client returns (Trino's JSON: numbers stay JavaScript numbers, temporal values and decimals
// stay the strings Trino sends). It connects with TRINO_HOST, TRINO_PORT, TRINO_USER, TRINO_CATALOG and
// TRINO_SCHEMA over plain HTTP, as the runner sets them. The protocol is in
// docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md.
'use strict';
const fs = require('fs');
const path = require('path');
const { Trino, BasicAuth } = require('trino-client');
const { zoned } = require('./zoned');

function version() {
  let dir = path.dirname(require.resolve('trino-client'));
  while (!fs.existsSync(path.join(dir, 'package.json'))) dir = path.dirname(dir);
  return `trino-client ${JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8')).version}`;
}

const env = (n) => process.env[n] || '';
const connect = () => Trino.create({
  server: `http://${env('TRINO_HOST')}:${env('TRINO_PORT')}`, catalog: env('TRINO_CATALOG'), schema: env('TRINO_SCHEMA'),
  auth: new BasicAuth(env('TRINO_USER')),
});

function render(v) {
  if (v === null || v === undefined) return null;
  if (typeof v === 'boolean') return v ? 'true' : 'false';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

function errorOf(e) {
  return { code: e && e.errorCode !== undefined ? String(e.errorCode) : '', sqlstate: String((e && e.errorName) || ''),
    message: String((e && e.message) || e).split('\n')[0].slice(0, 500) };
}

class QueryError extends Error {
  constructor(err) { super(err.message); Object.assign(this, err); }
}

// trino-client sends SQL text only: it has no bound parameters, so a step with params can't run as written.
function noBinds(a) {
  if (a.params && a.params.length) throw new QueryError({ message: 'trino-client has no bound parameters' });
}

// Every page of a query: its columns and its rows. onId gets the query's id from the first page the
// iterator yields, the only place trino-client's public API names it. The iterator yields only pages
// with rows, so a query that returns nothing until it finishes can't be cancelled while it runs: the
// cancel step reports that, as a user would meet it.
async function query(trino, sql, onId) {
  const iter = await trino.query(sql);
  let columns = null;
  const rows = [];
  for await (const qr of iter) {
    if (qr.id && onId) { onId(qr.id); onId = null; }
    if (qr.error) throw new QueryError(qr.error);
    if (qr.columns && !columns) columns = qr.columns;
    if (qr.data) rows.push(...qr.data);
  }
  return { columns: columns || [], rows };
}

// trino-client hands varbinary over as the server's base64 text: the protocol's bytes are lowercase hex.
// A zoned timestamp's zone name becomes its offset (zoned.js).
const cell = (v, type) => (type === 'varbinary' && typeof v === 'string' ? Buffer.from(v, 'base64').toString('hex')
  : render(zoned(v, type)));

const fetch = ({ columns, rows }) => ({
  columns: columns.map((c) => c.name), types: columns.map((c) => c.type),
  rows: rows.map((r) => r.map((v, i) => cell(v, columns[i] && columns[i].type))),
});

const cancelled = (e) => /cancel/i.test(String(e && (e.message || e.errorName)));

async function run(trino, a) {
  const r = { id: a.id, status: 'ok', error: null };
  const t0 = Date.now();
  try {
    if (a.action === 'connect') {
      Object.assign(r, fetch(await query(trino, 'SELECT version()')));
    } else if (a.action === 'query') {
      noBinds(a);
      Object.assign(r, fetch(await query(trino, a.sql)));
    } else if (a.action === 'begin' || a.action === 'rollback') {
      throw new QueryError({ message: 'trino-client has no transactions' });
    } else if (a.action === 'execute') {
      noBinds(a);
      await query(trino, a.sql);
      r.rowcount = null;
    } else if (a.action === 'cancel') {
      let id = null;
      const running = query(trino, a.sql, (qid) => { id = qid; }).then(() => ({ done: true }), (err) => ({ err }));
      await new Promise((res) => setTimeout(res, (a.cancel_after_s || 2) * 1000));
      if (id) await trino.cancel(id);
      const outcome = await Promise.race([running,
        new Promise((res) => setTimeout(() => res({ stuck: true }), 60000))]);
      if (outcome.stuck) throw new QueryError({ message: id ? 'still running after cancel' : 'no query id to cancel' });
      if (outcome.done) r.status = 'ok';
      else if (cancelled(outcome.err)) r.status = 'cancelled';
      else { r.status = 'error'; r.error = errorOf(outcome.err); }
      r.after = fetch(await query(trino, 'SELECT 1')).rows;
    } else if (a.action === 'concurrent') {
      const n = a.n || 1;
      const outcomes = await Promise.all(Array.from({ length: n }, () =>
        query(connect(), a.sql).then((q) => fetch(q).rows, (e) => ({ failed: e }))));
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
  if (argv.includes('--version')) { console.log(version()); return 0; }
  const [actionsPath, resultsPath] = argv.filter((x, i) => x !== '--driver' && argv[i - 1] !== '--driver');
  const { actions } = JSON.parse(fs.readFileSync(actionsPath, 'utf8'));
  const trino = connect();
  const results = [];
  writeResults(resultsPath, version(), results);
  for (const a of actions) {
    results.push(await run(trino, a));
    writeResults(resultsPath, version(), results);
  }
  return 0;
}

main(process.argv.slice(2)).then((code) => process.exit(code), (e) => { console.error(e); process.exit(1); });
