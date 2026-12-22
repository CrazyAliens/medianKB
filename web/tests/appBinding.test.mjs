import test from 'node:test'
import assert from 'node:assert/strict'
import { isAppBoundToKnowledge } from '../src/appBinding.js'

test('matches the primary knowledge_id', () => {
  assert.equal(isAppBoundToKnowledge({ knowledge_id: 'kb-1' }, 'kb-1'), true)
  assert.equal(isAppBoundToKnowledge({ knowledge_id: 'kb-1' }, 'kb-2'), false)
})

test('matches any id in settings.knowledge_ids (multi-KB apps)', () => {
  const app = { knowledge_id: 'kb-1', settings: { knowledge_ids: ['kb-1', 'kb-2'] } }
  assert.equal(isAppBoundToKnowledge(app, 'kb-2'), true)
  assert.equal(isAppBoundToKnowledge(app, 'kb-3'), false)
})

test('handles missing/legacy shapes safely', () => {
  assert.equal(isAppBoundToKnowledge(null, 'kb-1'), false)
  assert.equal(isAppBoundToKnowledge({ knowledge_id: null }, ''), false)
  assert.equal(isAppBoundToKnowledge({ knowledge_id: null, settings: {} }, 'kb-1'), false)
  assert.equal(isAppBoundToKnowledge({ knowledge_id: null, settings: { knowledge_ids: 'kb-1' } }, 'kb-1'), false)
})
