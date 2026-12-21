import assert from 'node:assert/strict'
import test from 'node:test'

import { formatLocalDateTime } from '../src/time.js'

test('formats a local timestamp as YYYY-MM-DD HH:mm:ss', () => {
  assert.equal(formatLocalDateTime('2026-12-18T14:37:24'), '2026-12-18 14:37:24')
  assert.equal(formatLocalDateTime(new Date(2026, 0, 2, 3, 4, 5)), '2026-01-02 03:04:05')
})

test('formats an ISO UTC timestamp into local time without the T/Z suffix', () => {
  const output = formatLocalDateTime('2026-12-18T06:37:24.551Z')
  assert.match(output, /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
  assert.equal(output.includes('T'), false)
  assert.equal(output.endsWith('Z'), false)
})

test('handles empty and invalid values safely', () => {
  assert.equal(formatLocalDateTime(''), '—')
  assert.equal(formatLocalDateTime(null), '—')
  assert.equal(formatLocalDateTime('not-a-date'), 'not-a-date')
})
