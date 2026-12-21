// A zoned timestamp in the protocol's form. trino-client hands it over as the server's text,
// "2024-07-01 08:00:00.000 America/New_York"; the answer key writes "2024-07-01T08:00:00.000-04:00"
// (recipe/clients/python/render.py, server_text). The fraction is kept digit for digit. A wall time
// that daylight saving makes ambiguous takes its first occurrence, as Python's fold=0 does. A zone
// this runtime doesn't know is left as the server sent it.
'use strict';

const ZONED = /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(\.\d+)? (\S+)$/;
const OFFSET = /^[+-]\d{2}:\d{2}$/;

// Minutes east of UTC that zone is at the instant t (milliseconds).
function minutesAt(zone, t) {
  const name = new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' })
    .formatToParts(new Date(t)).find((p) => p.type === 'timeZoneName').value;  // "GMT-04:00", or "GMT"
  const m = /GMT([+-])(\d{2}):(\d{2})/.exec(name);
  return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0;
}

function offsetOf(day, clock, zone) {
  if (OFFSET.test(zone)) return zone;
  if (zone === 'UTC' || zone === 'Z') return '+00:00';
  const wall = Date.parse(`${day}T${clock}Z`);  // the wall time read as if it were UTC
  const minutes = minutesAt(zone, wall - minutesAt(zone, wall) * 60000);
  const a = Math.abs(minutes);
  return `${minutes < 0 ? '-' : '+'}${String(Math.floor(a / 60)).padStart(2, '0')}:${String(a % 60).padStart(2, '0')}`;
}

function zoned(value, type) {
  if (typeof value !== 'string' || !/^timestamp.*with time zone$/.test(type || '')) return value;
  const m = ZONED.exec(value);
  if (!m) return value;
  const [, day, clock, frac, zone] = m;
  try {
    return `${day}T${clock}${frac || ''}${offsetOf(day, clock, zone)}`;
  } catch (e) {
    if (e instanceof RangeError) return value;  // a zone Intl doesn't know
    throw e;
  }
}

module.exports = { zoned };
