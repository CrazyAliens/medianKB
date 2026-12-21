/**
 * Turn a technical embedder id into a short label for the console.
 *
 *   openai-compatible:qwen3.7-text-embedding@https://host/compatible-mode/v1 → qwen3.7-text-embedding
 *   openai-multimodal:qwen-vl-embedding@https://host/...                      → qwen-vl-embedding
 *   gemini:models/text-embedding-004                                           → models/text-embedding-004
 *   median-hash-128@v1                                                         → median-hash-128
 *   BAAI/bge-m3                                                                → BAAI/bge-m3
 *
 * The full id stays available in the `title` tooltips for debugging.
 */
export function embedderLabel(value) {
  const raw = String(value ?? '').trim()
  if (!raw) return ''
  const at = raw.indexOf('@')
  const head = at >= 0 ? raw.slice(0, at) : raw
  const short = head.replace(/^(openai-compatible|openai-multimodal|gemini):/i, '')
  return short || raw
}
