// Pure graph helpers for the workflow canvas (imported by WorkflowCanvas.vue
// and exercised by web/tests/workflowGraph.test.mjs).
export function removeNodeAndIncidentEdges(nodes, edges, nodeId) {
  return {
    nodes: nodes.filter((node) => node.id !== nodeId),
    edges: edges.filter((edge) => edge.source !== nodeId && edge.target !== nodeId),
  }
}

export function selectedEdgeStillExists(edges, selectedEdgeId) {
  return Boolean(selectedEdgeId) && edges.some((edge) => edge.id === selectedEdgeId)
}
