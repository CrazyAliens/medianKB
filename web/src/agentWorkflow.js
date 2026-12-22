// Advanced-agent workflow: node metadata + creation templates.
// The canvas is an authored plan (same as workflow knowledge bases); the
// execution engine is not part of the runtime yet.

export const AGENT_NODE_TYPES = {
  base: { label: '基本信息', icon: 'clipboard', color: '#f2a53a', outputs: [] },
  start: {
    label: '开始',
    icon: 'play',
    color: '#7c5cff',
    outputs: [{ key: 'question', label: '用户输入 {question}' }],
  },
  llm: {
    label: 'AI 对话',
    icon: 'bot',
    color: '#7c5cff',
    outputs: [{ key: 'answer', label: '回答 {answer}' }],
  },
  intent: {
    label: '意图识别',
    icon: 'help-circle',
    color: '#7c5cff',
    outputs: [{ key: 'intent', label: '识别意图 {intent}' }],
  },
  tts: {
    label: '文本转语音',
    icon: 'volume',
    color: '#f59e0b',
    outputs: [{ key: 'audio', label: '音频 {audio}' }],
  },
  stt: {
    label: '语音转文本',
    icon: 'mic',
    color: '#f59e0b',
    outputs: [{ key: 'text', label: '文本 {text}' }],
  },
  image_gen: {
    label: '图片生成',
    icon: 'palette',
    color: '#0aa6c7',
    outputs: [{ key: 'image', label: '图片 {image}' }],
  },
  image_understand: {
    label: '图片理解',
    icon: 'eye',
    color: '#0aa6c7',
    outputs: [{ key: 'text', label: '文本 {text}' }],
  },
  video_gen: {
    label: '文生视频',
    icon: 'film',
    color: '#2f7bff',
    outputs: [{ key: 'video', label: '视频 {video}' }],
  },
  image_to_video: {
    label: '图生视频',
    icon: 'clapper',
    color: '#2f7bff',
    outputs: [{ key: 'video', label: '视频 {video}' }],
  },
  video_understand: {
    label: '视频理解',
    icon: 'play',
    color: '#2f7bff',
    outputs: [{ key: 'text', label: '文本 {text}' }],
  },
  question_optimize: {
    label: '问题优化',
    icon: 'sparkle',
    color: '#1fb85a',
    outputs: [{ key: 'question', label: '优化后问题 {question}' }],
  },
  kb_search: {
    label: '知识库检索',
    icon: 'search',
    color: '#2f7bff',
    outputs: [{ key: 'hits', label: '命中结果 {hits}' }],
  },
  doc_tag_search: {
    label: '文档标签检索',
    icon: 'tag',
    color: '#2f7bff',
    outputs: [{ key: 'hits', label: '命中结果 {hits}' }],
  },
  multi_recall: {
    label: '多路召回',
    icon: 'route',
    color: '#2f7bff',
    outputs: [{ key: 'hits', label: '命中结果 {hits}' }],
  },
  doc_extract: {
    label: '文档内容提取',
    icon: 'file-text',
    color: '#2f7bff',
    outputs: [{ key: 'content', label: '文档内容 {content}' }],
  },
  condition: {
    label: '判断器',
    icon: 'route',
    color: '#0aa6c7',
    outputs: [
      { key: 'true', label: '满足条件' },
      { key: 'false', label: '不满足条件' },
    ],
  },
  reply: { label: '指定回复', icon: 'message', color: '#f59e0b', outputs: [] },
  form_collect: {
    label: '表单收集',
    icon: 'form',
    color: '#1fb85a',
    outputs: [{ key: 'form', label: '表单数据 {form}' }],
  },
  loop: {
    label: '循环节点',
    icon: 'refresh',
    color: '#1fb85a',
    outputs: [{ key: 'result', label: '循环结果 {result}' }],
  },
  variable_assign: {
    label: '变量赋值',
    icon: 'braces',
    color: '#2f7bff',
    outputs: [{ key: 'result', label: '变量结果 {result}' }],
  },
  variable_aggregate: {
    label: '变量聚合',
    icon: 'merge',
    color: '#2f7bff',
    outputs: [{ key: 'result', label: '聚合结果 {result}' }],
  },
  variable_split: {
    label: '变量拆分',
    icon: 'scissors',
    color: '#2f7bff',
    outputs: [{ key: 'items', label: '拆分结果 {items}' }],
  },
  param_extract: {
    label: '参数提取',
    icon: 'filter',
    color: '#2f7bff',
    outputs: [{ key: 'params', label: '提取参数 {params}' }],
  },
  mcp_call: {
    label: 'MCP 调用',
    icon: 'puzzle',
    color: '#2f7bff',
    outputs: [{ key: 'result', label: '调用结果 {result}' }],
  },
  custom_tool: {
    label: '自定义工具',
    icon: 'wrench',
    color: '#1fb85a',
    outputs: [{ key: 'result', label: '工具结果 {result}' }],
  },
  tool: {
    label: '工具',
    icon: 'toolbox',
    color: '#1fb85a',
    outputs: [{ key: 'result', label: '工具结果 {result}' }],
  },
  agent: {
    label: '智能体',
    icon: 'bot',
    color: '#7c5cff',
    outputs: [{ key: 'answer', label: '回答 {answer}' }],
  },
}

// 「添加组件」面板：基础组件标签下的分组（顺序与 MaxKB 一致）
export const AGENT_COMPONENT_GROUPS = [
  {
    title: 'AI 能力',
    items: [
      'llm',
      'intent',
      'tts',
      'stt',
      'image_gen',
      'image_understand',
      'video_gen',
      'image_to_video',
      'video_understand',
      'question_optimize',
    ],
  },
  {
    title: '知识库',
    items: ['kb_search', 'doc_tag_search', 'multi_recall', 'doc_extract'],
  },
  {
    title: '业务逻辑',
    items: ['condition', 'form_collect', 'reply', 'loop'],
  },
  {
    title: '数据处理',
    items: ['variable_assign', 'variable_aggregate', 'variable_split', 'param_extract'],
  },
  { title: '其他', items: ['mcp_call', 'custom_tool'] },
]

export const AGENT_ADDABLE = AGENT_COMPONENT_GROUPS.flatMap((g) => g.items)

// Types that let the author pick an LLM configuration in the node form.
export const AGENT_LLM_NODE_TYPES = ['llm', 'intent', 'question_optimize']

export const AGENT_SEARCH_MODES = {
  blend: '混合 RRF',
  keywords: '关键词 BM25',
  embedding: '语义向量',
}

export const AGENT_CONDITION_OPS = {
  not_empty: '不为空',
  is_empty: '为空',
  contains: '包含',
  equals: '等于',
}

// 「默认模型设置」面板：能力类型 → 模型配置类别，同 MaxKB 的 8 个模型槽位。
export const AGENT_DEFAULT_MODEL_FIELDS = [
  { key: 'llm', label: 'AI 模型', placeholder: '请选择 AI 模型' },
  { key: 'tts', label: '语音合成模型', placeholder: '请选择语音合成模型' },
  { key: 'asr', label: '语音识别模型', placeholder: '请选择语音识别模型' },
  { key: 'vision', label: '视觉模型', placeholder: '请选择视觉模型' },
  { key: 'image_generation', label: '图片生成模型', placeholder: '请选择图片生成模型' },
  { key: 'text_to_video', label: '文生视频模型', placeholder: '请选择文生视频模型' },
  { key: 'image_to_video', label: '图生视频模型', placeholder: '请选择图生视频模型' },
  { key: 'rerank', label: '重排模型', placeholder: '请选择重排模型' },
]

// 节点能力 → 默认模型槽位；「应用到所有节点」按此把模型配置 ID 写入节点的 model。
export const AGENT_NODE_MODEL_CATEGORY = {
  llm: 'llm',
  intent: 'llm',
  question_optimize: 'llm',
  tts: 'tts',
  stt: 'asr',
  image_gen: 'image_generation',
  image_understand: 'vision',
  video_gen: 'text_to_video',
  image_to_video: 'image_to_video',
  video_understand: 'vision',
}

export function agentNodeTitle(node) {
  return AGENT_NODE_TYPES[node.type]?.label || node.type
}

export function defaultAgentNodeData(type) {
  if (type === 'kb_search') return { knowledge_ids: [], mode: 'blend', top_k: 5 }
  if (type === 'condition') {
    return {
      branches: [
        { id: 'branch-1', label: '满足条件', field: '', operator: 'not_empty', value: '' },
      ],
    }
  }
  if (type === 'llm') {
    return {
      model: '',
      system_prompt: '',
      user_prompt: '已知信息：{data}\n用户问题：{question}',
      history_count: 0,
    }
  }
  if (type === 'intent' || type === 'question_optimize') return { model: '', prompt: '' }
  if (type === 'reply') return { content: '' }
  if (type === 'start') {
    return { params: [{ key: 'question', label: '用户问题', required: true }] }
  }
  if (type === 'tool') return { tool_id: '', tool_name: '' }
  if (type === 'agent') return { agent_id: '', agent_name: '' }
  return {}
}

function node(id, type, x, y, data) {
  return { id, type, position: { x, y }, data, collapsed: false }
}

function startParams() {
  return [{ key: 'question', label: '用户问题', required: true }]
}

export function blankAgentWorkflow(name = '', description = '') {
  return {
    nodes: [
      node('base-1', 'base', 70, 60, { name, description, opening_remarks: '' }),
      node('start', 'start', 70, 360, { params: startParams() }),
    ],
    edges: [],
    viewport: { x: 20, y: 20, zoom: 1 },
  }
}

export function kbQaAgentWorkflow(name = '', description = '', knowledgeIds = []) {
  return {
    nodes: [
      node('base-1', 'base', 70, 40, { name, description, opening_remarks: '' }),
      node('start', 'start', 60, 430, { params: startParams() }),
      node('kb-search-1', 'kb_search', 360, 330, {
        knowledge_ids: [...knowledgeIds],
        mode: 'blend',
        top_k: 5,
      }),
      node('condition-1', 'condition', 660, 360, {
        branches: [
          {
            id: 'branch-1',
            label: '命中知识库',
            field: 'kb-search-1:hits',
            operator: 'not_empty',
            value: '',
          },
          {
            id: 'branch-2',
            label: '未命中',
            field: 'kb-search-1:hits',
            operator: 'is_empty',
            value: '',
          },
        ],
      }),
      node('reply-1', 'reply', 1010, 50, { content: '未在知识库中找到相关内容，请换个问题试试。' }),
      node('llm-1', 'llm', 1010, 330, {
        model: '',
        system_prompt: '',
        user_prompt: '已知信息：{data}\n用户问题：{question}',
        history_count: 0,
      }),
      node('reply-2', 'reply', 1010, 760, { content: '{llm-1:answer}' }),
    ],
    edges: [
      { id: 'edge-start-search', source: 'start', target: 'kb-search-1' },
      { id: 'edge-search-condition', source: 'kb-search-1', target: 'condition-1' },
      // 条件分支按 branches 顺序匹配，第 i 个分支对应本节点的第 i 条出线。
      { id: 'edge-condition-hit', source: 'condition-1', target: 'llm-1' },
      { id: 'edge-condition-miss', source: 'condition-1', target: 'reply-1' },
      { id: 'edge-llm-reply', source: 'llm-1', target: 'reply-2' },
    ],
    viewport: { x: 10, y: 10, zoom: 0.72 },
  }
}

export const AGENT_TEMPLATES = {
  blank: { label: '空白创建', description: '从基本信息与开始节点开始，自由编排' },
  kb_qa: {
    label: '知识库问答助手',
    description: '基于用户问题，检索知识库相关内容作为 AI 模型的参考内容',
  },
}

export function buildAgentWorkflow(template, { name = '', description = '', knowledgeIds = [] } = {}) {
  if (template === 'kb_qa') return kbQaAgentWorkflow(name, description, knowledgeIds)
  return blankAgentWorkflow(name, description)
}
