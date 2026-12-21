// node --test zoned.test.js — run by Dockerfile.trino, so an image can't build without it passing.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { zoned } = require('./zoned');

const TZ = 'timestamp(3) with time zone';

test('a zone name becomes its offset, as the answer key writes it', () => {
  assert.strictEqual(zoned('2024-07-01 08:00:00.000 America/New_York', TZ), '2024-07-01T08:00:00.000-04:00');
  assert.strictEqual(zoned('2024-01-15 08:00:00.000 America/New_York', TZ), '2024-01-15T08:00:00.000-05:00');
  assert.strictEqual(zoned('2024-07-01 12:00:00.000 UTC', TZ), '2024-07-01T12:00:00.000+00:00');
  assert.strictEqual(zoned('2024-07-01 17:30:00 Asia/Kolkata', 'timestamp(0) with time zone'), '2024-07-01T17:30:00+05:30');
});

test('the fraction is kept digit for digit, past milliseconds', () => {
  assert.strictEqual(zoned('2024-07-01 08:00:00.123456789012 Europe/Berlin', 'timestamp(12) with time zone'),
    '2024-07-01T08:00:00.123456789012+02:00');
});

test('a fixed offset passes through', () => {
  assert.strictEqual(zoned('2024-07-01 08:00:00.000 +05:30', TZ), '2024-07-01T08:00:00.000+05:30');
});

test('an ambiguous wall time takes the first occurrence, as the answer key does', () => {
  assert.strictEqual(zoned('2024-11-03 01:30:00.000 America/New_York', TZ), '2024-11-03T01:30:00.000-04:00');
});

test('anything else is left as it is', () => {
  assert.strictEqual(zoned('2024-07-01 08:00:00.000 Not/AZone', TZ), '2024-07-01 08:00:00.000 Not/AZone');
  assert.strictEqual(zoned('2024-07-01 08:00:00.000', 'timestamp(3)'), '2024-07-01 08:00:00.000');
  assert.strictEqual(zoned('08:00:00.000-04:00', 'time(3) with time zone'), '08:00:00.000-04:00');
  assert.strictEqual(zoned(null, TZ), null);
});
