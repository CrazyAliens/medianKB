import assert from 'node:assert/strict'
import test from 'node:test'

import { removeNodeAndIncidentEdges, selectedEdgeStillExists } from '../src/workflowGraph.js'

test('removing a node also removes its incident edges and clears a stale edge selection', () => {
  const nodes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]
  const edges = [
    { id: 'ab', source: 'a', target: 'b' },
    { id: 'bc', source: 'b', target: 'c' },
  ]
  const next = removeNodeAndIncidentEdges(nodes, edges, 'b')
  assert.deepEqual(next.nodes.map((node) => node.id), ['a', 'c'])
  assert.deepEqual(next.edges, [])
  // WorkflowCanvas must clear selectedEdge once its edge no longer exists;
  // otherwise its edge-delete button computes edgeMid(undefined) and crashes.
  assert.equal(selectedEdgeStillExists(next.edges, 'ab'), false)
  assert.equal(selectedEdgeStillExists(next.edges, 'bc'), false)
})

test('removing an unrelated node keeps surviving edges selectable', () => {
  const nodes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]
  const edges = [{ id: 'ac', source: 'a', target: 'c' }]
  const next = removeNodeAndIncidentEdges(nodes, edges, 'b')
  assert.deepEqual(next.edges, edges)
  assert.equal(selectedEdgeStillExists(next.edges, 'ac'), true)
  assert.equal(selectedEdgeStillExists(next.edges, ''), false)
})
