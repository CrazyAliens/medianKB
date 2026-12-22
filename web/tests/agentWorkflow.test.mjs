import test from 'node:test'
import assert from 'node:assert/strict'
import {
  AGENT_NODE_TYPES,
  AGENT_COMPONENT_GROUPS,
  AGENT_LLM_NODE_TYPES,
  AGENT_DEFAULT_MODEL_FIELDS,
  AGENT_NODE_MODEL_CATEGORY,
  blankAgentWorkflow,
  kbQaAgentWorkflow,
  buildAgentWorkflow,
  defaultAgentNodeData,
} from '../src/agentWorkflow.js'

test('blank template starts with 基本信息 and 开始 nodes', () => {
  const def = blankAgentWorkflow('助手', '描述')
  assert.deepEqual(def.nodes.map((n) => n.type), ['base', 'start'])
  assert.equal(def.nodes[0].data.name, '助手')
  assert.deepEqual(def.edges, [])
})

test('kb_qa template has a connected workflow and uses known node types', () => {
  const def = kbQaAgentWorkflow('问答', '', ['kb-1'])
  assert.ok(def.nodes.length >= 5)
  const ids = new Set(def.nodes.map((n) => n.id))
  for (const n of def.nodes) {
    assert.ok(n.type in AGENT_NODE_TYPES, `unknown node type ${n.type}`)
    assert.ok(Number.isFinite(n.position.x) && Number.isFinite(n.position.y))
  }
  const edgeIds = new Set()
  for (const e of def.edges) {
    assert.ok(ids.has(e.source) && ids.has(e.target), `bad edge ${e.id}`)
    assert.notEqual(e.source, e.target)
    assert.ok(!edgeIds.has(e.id))
    edgeIds.add(e.id)
  }
  const search = def.nodes.find((n) => n.type === 'kb_search')
  assert.deepEqual(search.data.knowledge_ids, ['kb-1'])
  assert.ok(def.nodes.some((n) => n.type === 'condition'))
  assert.ok(def.nodes.some((n) => n.type === 'llm'))
  assert.ok(def.nodes.some((n) => n.type === 'reply'))
})

test('buildAgentWorkflow selects template and defaults to blank', () => {
  assert.ok(buildAgentWorkflow('kb_qa').nodes.some((n) => n.type === 'llm'))
  assert.deepEqual(buildAgentWorkflow('blank').nodes.map((n) => n.type), ['base', 'start'])
  assert.deepEqual(buildAgentWorkflow('unknown').nodes.map((n) => n.type), ['base', 'start'])
})

test('default node data carries usable shapes', () => {
  assert.ok(Array.isArray(defaultAgentNodeData('condition').branches))
  assert.equal(defaultAgentNodeData('llm').history_count, 0)
  assert.deepEqual(defaultAgentNodeData('kb_search').knowledge_ids, [])
})

test('component picker groups cover the MaxKB style catalog', () => {
  const groups = Object.fromEntries(AGENT_COMPONENT_GROUPS.map((g) => [g.title, g.items]))
  const titles = ['AI 能力', '知识库', '业务逻辑', '数据处理', '其他']
  for (const title of titles) {
    assert.ok(groups[title], title)
    for (const type of groups[title]) {
      assert.ok(type in AGENT_NODE_TYPES, `missing metadata for ${type}`)
      assert.ok(AGENT_NODE_TYPES[type].label && AGENT_NODE_TYPES[type].icon)
    }
  }
  for (const label of ['AI 对话', '意图识别', '文本转语音', '语音转文本', '图片生成', '图片理解', '文生视频', '图生视频', '视频理解', '问题优化']) {
    assert.ok(groups['AI 能力'].some((t) => AGENT_NODE_TYPES[t].label === label), label)
  }
  for (const label of ['知识库检索', '文档标签检索', '多路召回', '文档内容提取']) {
    assert.ok(groups['知识库'].some((t) => AGENT_NODE_TYPES[t].label === label), label)
  }
  for (const label of ['判断器', '表单收集', '指定回复', '循环节点']) {
    assert.ok(groups['业务逻辑'].some((t) => AGENT_NODE_TYPES[t].label === label), label)
  }
  for (const label of ['变量赋值', '变量聚合', '变量拆分', '参数提取']) {
    assert.ok(groups['数据处理'].some((t) => AGENT_NODE_TYPES[t].label === label), label)
  }
  for (const label of ['MCP 调用', '自定义工具']) {
    assert.ok(groups['其他'].some((t) => AGENT_NODE_TYPES[t].label === label), label)
  }
  for (const type of AGENT_LLM_NODE_TYPES) assert.ok(type in AGENT_NODE_TYPES)
})

test('default model settings expose the 8 capability slots', () => {
  const labels = AGENT_DEFAULT_MODEL_FIELDS.map((f) => f.label)
  assert.deepEqual(labels, ['AI 模型', '语音合成模型', '语音识别模型', '视觉模型', '图片生成模型', '文生视频模型', '图生视频模型', '重排模型'])
  const keys = new Set(AGENT_DEFAULT_MODEL_FIELDS.map((f) => f.key))
  for (const category of Object.values(AGENT_NODE_MODEL_CATEGORY)) {
    assert.ok(keys.has(category), `node model category ${category} has no slot`)
  }
  for (const type of ['llm', 'intent', 'tts', 'stt', 'image_gen', 'image_understand', 'video_gen', 'image_to_video', 'video_understand', 'question_optimize']) {
    assert.ok(type in AGENT_NODE_MODEL_CATEGORY, type)
  }
})
