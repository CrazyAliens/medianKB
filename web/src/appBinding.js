// Whether a studio app is bound to a knowledge base.
// An app's `settings.knowledge_ids` may hold several KB ids; the top-level
// `knowledge_id` only mirrors the first one, so checking it alone misses
// apps that bind additional knowledge bases.
export function isAppBoundToKnowledge(app, knowledgeId) {
  if (!app || !knowledgeId) return false
  if (app.knowledge_id === knowledgeId) return true
  const ids = app.settings?.knowledge_ids
  return Array.isArray(ids) && ids.includes(knowledgeId)
}
