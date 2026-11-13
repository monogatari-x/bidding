<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
import MethodAsset from '../components/MethodAsset.vue'
import { apiFetch } from '../api/client'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const projectId = computed(() => {
  const direct = String(route.params.projectId || '')
  if (UUID_RE.test(direct)) return direct
  const pkg = String(route.params.packageId || '')
  if (UUID_RE.test(pkg)) return pkg
  return session.projectId || ''
})

const chapters = ref([])
const activeId = ref(String(route.params.chapterId || ''))
const revisions = ref([])
const revision = ref(null)
const evidence = ref({ sources: [], facts: [] })
// D19：公开资料（候选事实，仅用于区域背景；折叠区展示 + 人工确认）
const publicSources = ref({ items: [], research: null })
const publicBusy = ref('')
const standardsOpen = ref(false)
const standardsQuery = ref('')
const standardsBusy = ref(false)
const standardsResult = ref(null)
const standardClause = ref(null)
const standardsError = ref('')
let standardsEpoch = 0
async function searchStandards() {
  const epoch = ++standardsEpoch
  const pid = projectId.value
  standardsBusy.value = true
  standardsError.value = ''
  standardClause.value = null
  standardsResult.value = null
  try {
    const result = await apiFetch(`/api/v1/projects/${pid}/standards/search`, {
      method: 'POST', body: JSON.stringify({ query: standardsQuery.value.trim(), limit: 3 }),
    })
    if (epoch === standardsEpoch && pid === projectId.value) standardsResult.value = result
  } catch (e) { if (epoch === standardsEpoch) standardsError.value = e.message }
  finally { if (epoch === standardsEpoch) standardsBusy.value = false }
}
async function readStandard(fileId, segId) {
  const epoch = ++standardsEpoch
  const pid = projectId.value
  standardsBusy.value = true
  standardsError.value = ''
  standardClause.value = null
  try {
    const result = await apiFetch(`/api/v1/projects/${pid}/standards/files/${fileId}/clauses/${segId}`)
    if (epoch === standardsEpoch && pid === projectId.value) standardClause.value = result
  } catch (e) { if (epoch === standardsEpoch) standardsError.value = e.message }
  finally { if (epoch === standardsEpoch) standardsBusy.value = false }
}
watch(projectId, () => {
  standardsEpoch++
  standardsResult.value = null
  standardClause.value = null
  standardsBusy.value = false
  standardsError.value = ''
})
const loading = ref(false)
const generating = ref(false)
const genStage = ref('')
const stageIndex = ref(0)
const error = ref('')
const notice = ref('')
const warnings = ref([])
const editing = ref(false)
const editBlocks = ref([])
const saveBusy = ref(false)
const chapterInstruction = ref('')
const regenText = ref({})
const regenBusy = ref('')
const lastRegen = ref(null)
const batchRunning = ref(false)
const batchTotal = ref(0)
const batchIndex = ref(0)
const batchCurrent = ref('')
const batchResults = ref([])
const batchErrors = ref([])
const generationJob = ref(null)
const progressMessage = ref('')
const clockNow = ref(Date.now())
let pollTimer = null
let clockTimer = null
let mounted = true
let pollEpoch = 0
const stageLabels = {
  queued: '排队中', preparing: '整理本章输入', section_generation: '编写小节',
  model_call: '调用模型', model_wait: '等待模型回复', model_retry: '模型连接重试',
  model_rewrite: '修订模型输出', model_completed: '校验模型输出',
  evidence_repair: '修复证据引用', completed: '已完成', interrupted: '执行中断',
}
const generationStage = computed(() => {
  const p = generationJob.value?.progress || {}
  const label = p.stage === 'model_call' || p.stage === 'model_wait' || p.stage === 'model_completed'
    ? purposeLabel(p.purpose) : stageLabels[p.stage] || p.stage || ''
  return [label, p.section_title, p.block_ids?.length ? `${p.block_ids.length}个内容块` : ''].filter(Boolean).join(' · ')
})
function purposeLabel(purpose = '') {
  if (purpose.includes('repair')) return '修复证据或审读问题'
  if (purpose.includes('review') || purpose.includes('audit')) return '审读与证据校验'
  if (purpose.includes('outline')) return '编制本章提纲'
  if (purpose.startsWith('section-')) return '编写小节'
  return '生成与校验'
}
const generationElapsed = computed(() => {
  const start = generationJob.value?.progress?.chapter_started_at
  if (!start) return ''
  const end = batchRunning.value ? clockNow.value : Date.parse(generationJob.value.updated_at)
  const seconds = Math.max(0, Math.floor((end - Date.parse(start)) / 1000))
  return `${Math.floor(seconds / 60)}分${seconds % 60}秒`
})
const activeSkill = ref(null)
// D16：全篇蓝图 / 文风问题 / 一致性终审
const blueprintInfo = ref(null)
const consistencyReport = ref(null)
const consistencyBusy = ref(false)

const STAGES = ['① 准备输入（要求/事实/证据白名单）', '② 生成（模型调用）', '③ 校验（引用/事实/数值）']
const STATUS_LABEL = { draft: '草稿', needs_review: '待审查', approved: '已通过' }
const SOURCE_LABEL = {
  none: '无来源',
  has_sources: '有来源',
  needs_check: '待核对',
  checked: '已核对',
}
const COVERAGE_LABEL = { addressed: '已响应', partial: '部分响应', unaddressed: '未响应' }

const activeChapter = computed(
  () => chapters.value.find((c) => c.id === activeId.value) || chapters.value[0] || null,
)
const rootChapters = computed(() =>
  chapters.value.filter((c) => c.level === 1 && !c.parent_id).slice().sort((a, b) => a.order_no - b.order_no),
)
const orderedChapters = computed(() => {
  const out = []
  for (const root of rootChapters.value) {
    out.push(root)
    const children = chapters.value
      .filter((c) => c.parent_id === root.id)
      .slice()
      .sort((a, b) => a.order_no - b.order_no)
    out.push(...children)
  }
  const known = new Set(out.map((c) => c.id))
  out.push(...chapters.value.filter((c) => !known.has(c.id)))
  return out
})
const chapterNo = computed(() => {
  const map = {}
  let rootNo = 0
  for (const ch of orderedChapters.value) {
    if (ch.level === 1) {
      rootNo += 1
      map[ch.id] = String(rootNo)
    } else {
      const parent = chapters.value.find((x) => x.id === ch.parent_id)
      map[ch.id] = `${map[parent?.id] || rootNo}.${ch.order_no}`
    }
  }
  return map
})
const batchProgress = computed(() =>
  batchTotal.value ? Math.round((batchIndex.value / batchTotal.value) * 100) : 0,
)
const batchFailed = computed(() => batchResults.value.filter((r) => r.status === 'failed'))
const batchSucceeded = computed(() => batchResults.value.filter((r) => r.status === 'succeeded'))
const content = computed(() => revision.value?.content_json || { blocks: [], claims: [], requirement_responses: [] })
const blocks = computed(() => content.value.blocks || [])
const displayBlocks = computed(() => (editing.value ? editBlocks.value : blocks.value))
const claims = computed(() => content.value.claims || [])
const responses = computed(() => content.value.requirement_responses || [])
const ISSUE_STATUS_LABEL = {
  found: '已发现',
  suggested: '建议修改（未执行）',
  applied: '已执行',
  verified: '复核通过',
}
const issueStatusLabel = (it) => ISSUE_STATUS_LABEL[it?.status || 'found'] || (it?.status || '已发现')
const issues = computed(() => revision.value?.issues || [])
const styleIssues = computed(() => issues.value.filter((item) => String(item.code || '').startsWith('STYLE_')))
const otherIssues = computed(() => issues.value.filter((item) => !String(item.code || '').startsWith('STYLE_')))
const subOutline = computed(() => revision.value?.sub_outline || null)
const activeBlueprint = computed(() => blueprintInfo.value?.blueprint || null)
const blueprintLine = computed(() => {
  const bp = activeBlueprint.value
  if (!bp) return '未启用全篇蓝图'
  return `全篇蓝图 v${bp.version} · 术语 ${bp.terminology?.length || 0} 条`
})
const openQuestions = computed(() => revision.value?.open_questions || [])
const isLatest = computed(
  () => !!revision.value && revisions.value.length > 0 && revisions.value[0].id === revision.value.id,
)
const claimsByBlock = computed(() => {
  const map = {}
  for (const claim of claims.value) {
    ;(map[claim.block_id] ||= []).push(claim)
  }
  return map
})
const sourceMap = computed(() => Object.fromEntries((evidence.value.sources || []).map((s) => [s.id, s])))
const factMap = computed(() => Object.fromEntries((evidence.value.facts || []).map((f) => [f.id, f])))
const totalCitations = computed(() => {
  const ids = new Set()
  for (const c of claims.value) for (const id of c.source_ids || []) ids.add(id)
  return ids.size
})
const totalFactsUsed = computed(() => {
  const ids = new Set()
  for (const c of claims.value) for (const id of c.fact_refs || []) ids.add(id)
  return ids.size
})
const sourceStateText = computed(() => SOURCE_LABEL[revision.value?.source_state] || revision.value?.source_state || '—')
const skillStatusText = computed(() => (activeSkill.value?.status === 'draft' ? '草稿' : activeSkill.value?.status || '草稿'))
const usedSkillText = computed(() => {
  const versions = revision.value?.input_snapshot?.skill_versions || {}
  const entries = Object.entries(versions)
  if (entries.length) {
    const line = entries.map(([name, version]) => `${name} ${version}`).join('、')
    const historical =
      activeSkill.value && entries.some(([name, version]) => name === activeSkill.value.name && version !== activeSkill.value.version)
    return `本次使用专业包 ${line}（${skillStatusText.value}）${historical ? '· 历史版本' : ''}`
  }
  if (activeSkill.value) {
    return `专业包 ${activeSkill.value.name} ${activeSkill.value.version}（${skillStatusText.value}）· 本章未记录版本`
  }
  return '未加载专业包（按通用规则生成）'
})

async function loadProjectQuality() {
  if (!projectId.value) return
  try {
    const [bp, cs] = await Promise.all([
      apiFetch(`/api/v1/projects/${projectId.value}/blueprint`).catch(() => null),
      apiFetch(`/api/v1/projects/${projectId.value}/consistency`).catch(() => null),
    ])
    blueprintInfo.value = bp
    consistencyReport.value = cs?.report || null
  } catch (e) {
    // 蓝图/终审属于增强信息，失败不阻断正文页
    blueprintInfo.value = null
  }
}

async function runConsistency() {
  if (consistencyBusy.value || !projectId.value) return
  consistencyBusy.value = true
  try {
    consistencyReport.value = await apiFetch(
      `/api/v1/projects/${projectId.value}/consistency:review`,
      { method: 'POST', body: JSON.stringify({ use_llm: false }) },
    )
    const total = consistencyReport.value.summary?.issues_total || 0
    setNotice(`全篇终审完成：共 ${total} 个问题。`, total ? 'warn' : 'ok')
  } catch (e) {
    error.value = `全篇终审失败 ${e.code}：${e.message}`
  } finally {
    consistencyBusy.value = false
  }
}

async function loadSkills() {
  try {
    const list = await apiFetch('/api/v1/skills')
    activeSkill.value = (list || []).find((s) => s.name === 'water_design_v1') || (list || [])[0] || null
  } catch {
    activeSkill.value = null
  }
}

function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}
const noticeKind = ref('ok')

function sourceLabels(claim) {
  return (claim.source_ids || []).map((id) => sourceMap.value[id]).filter(Boolean)
}
function factLabels(claim) {
  return (claim.fact_refs || []).map((id) => factMap.value[id]).filter(Boolean)
}
function citationCount(blockId) {
  const ids = new Set()
  for (const c of claimsByBlock.value[blockId] || []) for (const id of c.source_ids || []) ids.add(id)
  return ids.size
}
function factCount(blockId) {
  const ids = new Set()
  for (const c of claimsByBlock.value[blockId] || []) for (const id of c.fact_refs || []) ids.add(id)
  return ids.size
}
function segments(text) {
  const marker = '【待核实】'
  const parts = []
  let idx = 0
  const value = String(text || '')
  while (idx < value.length) {
    const at = value.indexOf(marker, idx)
    if (at < 0) {
      parts.push({ text: value.slice(idx), mark: false })
      break
    }
    if (at > idx) parts.push({ text: value.slice(idx, at), mark: false })
    parts.push({ text: marker, mark: true })
    idx = at + marker.length
  }
  return parts
}
function factValue(f) {
  if (!f) return ''
  const value = f.value == null || f.value === '' ? '（未给出）' : f.value
  return f.unit ? `${value} ${f.unit}` : value
}
function statusLabel(s) {
  return STATUS_LABEL[s] || s
}
function sourceLabel(s) {
  return SOURCE_LABEL[s] || s || '—'
}
function listText(block) {
  return (block.items || []).join('\n')
}
function setListText(block, text) {
  block.items = text.split('\n').map((s) => s.trim()).filter(Boolean)
}
function rowText(row) {
  return (row || []).join(' ｜ ')
}
function blockText(block) {
  if (!block) return ''
  if (block.type === 'heading' || block.type === 'paragraph') return block.text || ''
  if (block.type === 'list') return (block.items || []).join('\n')
  if (block.type === 'table') {
    const parts = [block.caption || '', (block.headers || []).join(' ｜ ')]
    for (const row of block.rows || []) parts.push((row || []).join(' ｜ '))
    return parts.filter(Boolean).join('\n')
  }
  return ''
}

async function loadChapters() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    chapters.value = await apiFetch(`/api/v1/projects/${projectId.value}/chapters`)
    if (!chapters.value.length) {
      revisions.value = []
      revision.value = null
      evidence.value = { sources: [], facts: [] }
      return
    }
    if (!chapters.value.some((c) => c.id === activeId.value)) {
      activeId.value = chapters.value[0].id
      router.replace(`/projects/${projectId.value}/chapters/${activeId.value}`)
    }
    await loadRevisions()
  } catch (e) {
    error.value = `${e.code}：${e.message}`
  } finally {
    loading.value = false
  }
}

async function loadRevisions() {
  if (!activeChapter.value) return
  try {
    revisions.value = await apiFetch(`/api/v1/chapters/${activeChapter.value.id}/revisions`)
    if (revisions.value.length) await loadRevision(revisions.value[0].id)
    else {
      revision.value = null
      evidence.value = { sources: [], facts: [] }
    }
  } catch (e) {
    error.value = `${e.code}：${e.message}`
  }
}

async function loadPublicSources(id) {
  publicSources.value = { items: [], research: null }
  if (!id) return
  try {
    publicSources.value = await apiFetch(`/api/v1/chapter-revisions/${id}/public-sources`)
  } catch {
    publicSources.value = { items: [], research: null }
  }
}

async function decidePublicSource(source, action) {
  if (publicBusy.value) return
  publicBusy.value = source.id
  try {
    await apiFetch(`/api/v1/public-sources/${source.id}/${action}`, {
      method: 'POST',
      body: JSON.stringify({ reason: action === 'reject' ? '人工核对后驳回' : '人工已核对原页面' }),
    })
    if (revision.value) await loadPublicSources(revision.value.id)
    setNotice(action === 'confirm' ? '已确认该公开资料来源（引用仍限区域背景）。' : '已驳回该公开资料来源。')
  } catch (e) {
    error.value = `操作失败 ${e.code}：${e.message}`
  } finally {
    publicBusy.value = ''
  }
}

async function loadRevision(id) {
  editing.value = false
  error.value = ''
  try {
    revision.value = await apiFetch(`/api/v1/chapter-revisions/${id}`)
    await loadPublicSources(id)
    evidence.value = await apiFetch(`/api/v1/chapter-revisions/${id}/evidence`)
  } catch (e) {
    error.value = `${e.code}：${e.message}`
  }
}

async function selectChapter(id) {
  if (id === activeId.value) return
  activeId.value = id
  notice.value = ''
  warnings.value = []
  regenText.value = {}
  lastRegen.value = null
  chapterInstruction.value = ''
  router.replace(`/projects/${projectId.value}/chapters/${id}`)
  await loadRevisions()
}

async function generate() {
  if (!activeChapter.value || batchRunning.value || generating.value) return
  if (activeChapter.value.level !== 1) return generateLegacy()
  await runBatch([activeChapter.value.id], chapterInstruction.value.trim() || null)
}

async function generateLegacy() {
  if (!activeChapter.value || generating.value) return
  generating.value = true
  error.value = ''
  notice.value = ''
  warnings.value = []
  stageIndex.value = 0
  genStage.value = STAGES[0]
  try {
    await new Promise((r) => setTimeout(r, 120))
    stageIndex.value = 1
    genStage.value = STAGES[1]
    const instruction = chapterInstruction.value.trim()
    const r = await apiFetch(`/api/v1/chapters/${activeChapter.value.id}/generate`, {
      method: 'POST',
      body: JSON.stringify({ instruction: instruction || null }),
    })
    lastRegen.value = null
    stageIndex.value = 2
    genStage.value = STAGES[2]
    await new Promise((r2) => setTimeout(r2, 250))
    revision.value = r.revision
    editing.value = false
    warnings.value = r.warnings || []
    revisions.value = await apiFetch(`/api/v1/chapters/${activeChapter.value.id}/revisions`)
    evidence.value = await apiFetch(`/api/v1/chapter-revisions/${r.revision.id}/evidence`)
    chapters.value = await apiFetch(`/api/v1/projects/${projectId.value}/chapters`)
    const skillVersion = Object.entries(r.skill_versions || {})
      .map(([name, version]) => `${name} ${version}`)
      .join('、')
    setNotice(
      (instruction ? `已按意见重写本章（旧版本保留）。` : '') +
        `已生成 v${r.revision.revision}：${r.revision.word_count} 字，引用 ${r.revision.citation_count} 条，` +
        `事实 ${r.revision.fact_ref_count} 条，待确认问题 ${r.open_questions.length} 个，校验 issue ${r.issues.length} 个` +
        (skillVersion ? `；专业包 ${skillVersion}。` : '；未加载专业包。'),
      r.issues.length || r.open_questions.length ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value = `生成失败 ${e.code}：${e.message}`
  } finally {
    generating.value = false
    genStage.value = ''
    stageIndex.value = 0
  }
}

async function fetchChaptersOnly() {
  const pid = projectId.value
  const result = await apiFetch(`/api/v1/projects/${pid}/chapters`)
  if (projectId.value === pid) chapters.value = result
  return chapters.value
}

function stopPolling() {
  pollEpoch += 1
  clearTimeout(pollTimer)
  pollTimer = null
}

function applyJob(job) {
  generationJob.value = job
  batchRunning.value = ['queued', 'running'].includes(job.status)
  batchTotal.value = job.total
  batchIndex.value = job.progress?.completed || 0
  batchCurrent.value = batchRunning.value ? job.progress?.title || '' : ''
  batchResults.value = job.chapters || []
}

async function pollJob(pid, id, epoch) {
  if (!mounted || epoch !== pollEpoch || projectId.value !== pid) return
  try {
    const job = await apiFetch(`/api/v1/projects/${pid}/generation-jobs/${id}`, { signal: AbortSignal.timeout(15000) })
    if (!mounted || epoch !== pollEpoch || projectId.value !== pid) return
    const changed = (job.chapters || []).length !== batchResults.value.length
    applyJob(job)
    if (batchRunning.value) error.value = ''
    progressMessage.value = ''
    if (changed || !batchRunning.value) {
      await fetchChaptersOnly()
      if (mounted && epoch === pollEpoch) await loadRevisions()
    }
    if (!batchRunning.value) {
      if (job.status === 'interrupted') setNotice(job.progress?.message || '生成已中断，已保存版本保留。', 'warn')
      else setNotice(`本次生成完成：成功 ${batchSucceeded.value.length} 章，失败 ${batchFailed.value.length} 章，表单跳过 ${batchResults.value.filter(r => r.status === 'skipped').length} 章。生成内容为待校审草稿。`, batchFailed.value.length ? 'warn' : 'ok')
      return
    }
  } catch (e) {
    if (!mounted || epoch !== pollEpoch || projectId.value !== pid) return
    progressMessage.value = '暂时无法获取进度，正在重新连接；后台任务可能仍在执行，请勿重复提交。'
  }
  if (mounted && epoch === pollEpoch) pollTimer = setTimeout(() => pollJob(pid, id, epoch), 3000)
}

async function recoverJob() {
  const pid = projectId.value
  stopPolling()
  const epoch = pollEpoch
  try {
    const job = await apiFetch(`/api/v1/projects/${pid}/generation-jobs/latest`, { signal: AbortSignal.timeout(15000) })
    if (!mounted || epoch !== pollEpoch || projectId.value !== pid || !job) return
    applyJob(job)
    if (batchRunning.value) pollJob(pid, job.id, epoch)
  } catch (e) {
    if (epoch === pollEpoch) progressMessage.value = '暂时无法读取上次生成记录，请刷新后查看。'
  }
}

async function runBatch(ids, instruction = null) {
  if (!ids.length) return
  const pid = projectId.value
  stopPolling()
  const epoch = pollEpoch
  batchRunning.value = true
  batchTotal.value = ids.length
  batchIndex.value = 0
  batchCurrent.value = ''
  batchResults.value = []
  error.value = ''
  try {
    const job = await apiFetch(`/api/v1/projects/${pid}/generation-jobs`, {
      method: 'POST', signal: AbortSignal.timeout(15000),
      body: JSON.stringify({ chapter_ids: ids, instruction,
        request_key: globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}` }),
    })
    if (!mounted || epoch !== pollEpoch || projectId.value !== pid) return
    applyJob(job)
    await pollJob(pid, job.id, epoch)
  } catch (e) {
    if (epoch !== pollEpoch) return
    batchRunning.value = false
    error.value = `提交生成任务失败：${e.message}`
    // A lost submission response is not proof of generation failure. Reconcile
    // the persisted job instead of adding a false failed row or reposting.
    await recoverJob()
  }
}

async function generateAll() {
  if (batchRunning.value || generating.value || !projectId.value) return
  const roots = rootChapters.value
  if (!roots.length) {
    setNotice('还没有一级章节，请先去 P04 生成目录。', 'warn')
    return
  }
  if (
    roots.some((chapter) => chapter.latest_revision) &&
    !window.confirm('部分章节已有正文，本次会新增版本（旧版本保留）。继续？')
  ) {
    return
  }
  batchResults.value = []
  batchErrors.value = []
  await runBatch(roots.map((chapter) => chapter.id))
}

async function retryOne(item) {
  if (batchRunning.value) return
  batchResults.value = batchResults.value.filter((r) => r.chapter_id !== item.chapter_id)
  await runBatch([item.chapter_id])
}

async function retryFailed() {
  if (batchRunning.value) return
  const ids = batchFailed.value.map((item) => item.chapter_id)
  if (!ids.length) return
  batchResults.value = batchResults.value.filter((r) => r.status !== 'failed')
  await runBatch(ids)
}

function startEdit() {
  if (!isLatest.value) return
  editBlocks.value = JSON.parse(JSON.stringify(blocks.value))
  editing.value = true
  notice.value = ''
}
function cancelEdit() {
  editing.value = false
  editBlocks.value = []
}
async function saveEdit() {
  if (!revision.value || saveBusy.value) return
  saveBusy.value = true
  error.value = ''
  try {
    const saved = await apiFetch(`/api/v1/chapter-revisions/${revision.value.id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        content_json: { ...content.value, blocks: editBlocks.value },
        base_revision: revision.value.revision,
      }),
    })
    editing.value = false
    revision.value = saved
    revisions.value = await apiFetch(`/api/v1/chapters/${activeChapter.value.id}/revisions`)
    evidence.value = await apiFetch(`/api/v1/chapter-revisions/${saved.id}/evidence`)
    chapters.value = await apiFetch(`/api/v1/projects/${projectId.value}/chapters`)
    setNotice(`已保存为新版本 v${saved.revision}（旧版本保留）。`)
  } catch (e) {
    if (e.status === 409) {
      error.value = `版本冲突：${e.message}（当前最新 v${e.details?.current_revision ?? '?'}）；你的编辑仍保留在页面上。`
    } else {
      error.value = `保存失败 ${e.code}：${e.message}`
    }
  } finally {
    saveBusy.value = false
  }
}

async function regenerateBlock(block) {
  if (!revision.value || regenBusy.value) return
  const instruction = (regenText.value[block.id] || '').trim()
  if (!instruction) {
    setNotice('请先填写这一段的修改意见，再点“重写此段”。', 'warn')
    return
  }
  regenBusy.value = block.id
  error.value = ''
  try {
    const oldText = blockText(block)
    const r = await apiFetch(
      `/api/v1/chapter-revisions/${revision.value.id}/blocks/${encodeURIComponent(block.id)}/regenerate`,
      { method: 'POST', body: JSON.stringify({ instruction }) },
    )
    lastRegen.value = {
      blockId: block.id,
      oldText,
      newText: blockText(r.block),
      oldRevision: r.revision.base_revision,
      newRevision: r.revision.revision,
      instruction,
    }
    revision.value = r.revision
    editing.value = false
    warnings.value = r.warnings || []
    revisions.value = await apiFetch(`/api/v1/chapters/${activeChapter.value.id}/revisions`)
    evidence.value = await apiFetch(`/api/v1/chapter-revisions/${r.revision.id}/evidence`)
    chapters.value = await apiFetch(`/api/v1/projects/${projectId.value}/chapters`)
    regenText.value[block.id] = ''
    setNotice(
      `已重写「${block.id}」并生成 v${r.revision.revision}（旧版本 v${r.revision.base_revision} 保留）；` +
        `校验 issue ${r.issues.length} 个，待确认问题 ${r.open_questions.length} 个。`,
      r.issues.length || r.open_questions.length ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value =
      e.status === 409
        ? `版本冲突：${e.message}（当前最新 v${e.details?.current_revision ?? '?'}）`
        : `重写此段失败 ${e.code}：${e.message}`
  } finally {
    regenBusy.value = ''
  }
}

function onVersionChange(id) {
  if (id) loadRevision(id)
}

onMounted(() => {
  clockTimer = setInterval(() => { clockNow.value = Date.now() }, 1000)
  loadSkills()
  loadProjectQuality()
  loadChapters()
  recoverJob()
})
watch(projectId, () => {
  stopPolling()
  generationJob.value = null
  batchResults.value = []
  batchRunning.value = false
  batchCurrent.value = ''
  progressMessage.value = ''
  loadProjectQuality()
  loadChapters()
  recoverJob()
})
onUnmounted(() => { mounted = false; stopPolling(); clearInterval(clockTimer) })
watch(
  () => route.params.chapterId,
  (value) => {
    if (value && value !== activeId.value) {
      activeId.value = String(value)
      regenText.value = {}
      lastRegen.value = null
      chapterInstruction.value = ''
      loadRevisions()
    }
  },
)
</script>

<template>
  <PageShell
    code="P05"
    title="章节编写"
    :purpose="`项目 ${projectId || '（未选择）'}：左目录、中正文（块编辑）、右证据；生成后标注引用/事实与待确认问题。`"
    :help="[
      '这页用来写技术标正文：左边是章节，中间是这一章的正文，右边是正文用到的原文证据、项目事实和待确认问题。',
      '右上角“一键生成全部章节”会按目录顺序逐章生成（不并发），显示当前章节、进度和每章字数/引用/事实/issue/token；某章失败不影响其他章，可单独重试。',
      '二级小节包含在一级章节正文里，不需要单独生成；“一键生成”只生成一级章节，子项显示“未生成”不代表正文缺失。',
      '点“生成正文”，AI 会只根据 P03 确认过的要求和项目事实来写，不会凭空编数字；写完系统会自动核对每个数字有没有出处。',
      '正文里出现黄色“待核实”，说明这个数字在给定事实和原文里找不到依据，已经被系统拦下，需要你补来源或改写。',
      '可以点“编辑正文”手动修改段落，保存时会新增一个版本，旧版本不会被覆盖；如果两个人同时改，后保存的人会看到版本冲突提示。',
      '每一段（标题/段落/列表/表格）下面都有“修改意见 + 重写此段”：AI 只重写这一段，其他段落原样保留；新版本号 +1，旧版本保留，并显示新旧文本并排对比。',
      '整章也可以填“整章修改意见”后点“按意见重写本章”，会和之前的目录/要求一起作为新版本的输入；旧版本同样保留。',
      '如果 P04 里“按意见重做本章目录”改过目录，这里会提示“目录已改，正文需复核”，旧正文不会被删除。',
      '正文上方会显示本次使用的专业能力包版本（如 water_design_v1 1.0.0）；采纳新候选后，只影响下一次生成，历史版本保留原记录。',
      '右边“待确认问题”是 AI 自己承认拿不准的地方，不会假装知道，需要人工补充。',
    ]"
  >
    <template #actions>
      <button class="btn" @click="standardsOpen = !standardsOpen">查询规范</button>
      <select
        v-if="revisions.length"
        class="ver-select"
        :value="revision?.id || ''"
        @change="onVersionChange($event.target.value)"
      >
        <option v-for="r in revisions" :key="r.id" :value="r.id">
          v{{ r.revision }} · {{ statusLabel(r.status) }}{{ r.needs_recheck ? ' · 正文需复核' : '' }}{{ r.id === revisions[0]?.id ? '（最新）' : '' }}
        </option>
      </select>
      <button
        class="btn ok"
        :disabled="batchRunning || generating || !rootChapters.length"
        @click="generateAll"
      >
        {{ batchRunning ? `生成中 ${batchIndex}/${batchTotal}…` : '一键生成全部章节' }}
      </button>
      <button class="btn primary" :disabled="generating || batchRunning || !activeChapter" @click="generate">
        {{ generating ? '生成中…' : '生成正文' }}
      </button>
    </template>

    <section v-if="standardsOpen" class="standards-panel">
      <strong>院内规范原文检索</strong>
      <p>可查询规范编号、名称或条文关键词。检索结果的现行状态及工程适用性需核验。</p>
      <form @submit.prevent="searchStandards">
        <input v-model="standardsQuery" maxlength="200" placeholder="如：堤防工程设计、冲刷" aria-label="规范检索词" />
        <button class="btn" :disabled="standardsBusy || !standardsQuery.trim()">{{ standardsBusy ? '查询中…' : '检索' }}</button>
      </form>
      <p v-if="standardsError" role="alert">{{ standardsError }}</p>
      <p v-if="standardsResult && !standardsResult.files?.length">没有找到匹配条文，可调整检索词。</p>
      <div v-for="file in standardsResult?.files || []" :key="file.file_id" class="standards-match">
        <strong>{{ file.std_no }} {{ file.std_name || file.filename }}</strong>
        <button v-for="match in file.matches || []" :key="match.seg_id" class="btn tiny" :disabled="standardsBusy" @click="readStandard(file.file_id, match.seg_id)">
          查看{{ match.para_no || '命中段落' }}{{ match.seg_type === 'explanation' ? '（条文说明）' : '' }}
        </button>
      </div>
      <article v-if="standardClause" class="standards-clause">
        <strong>{{ standardClause.std_no }} · {{ standardClause.clause || '原文段落' }}</strong>
        <p class="standards-original">{{ standardClause.text }}</p>
        <small>文件 {{ standardClause.file_id }} · 段落 {{ standardClause.seg_id }} · 版本待核验；原件页码未提供。</small>
      </article>
    </section>
    <div v-if="generating" class="stage-bar">
      <span v-for="(s, i) in STAGES" :key="i" :class="{ active: stageIndex === i, done: stageIndex > i }">{{ s }}</span>
      <span class="stage-note">{{ genStage }}</span>
    </div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice" :class="noticeKind">{{ notice }}</div>
    <div v-if="warnings.length" class="warn-box">
      <b>生成提示</b>
      <ul><li v-for="(w, i) in warnings" :key="i">{{ w }}</li></ul>
    </div>

    <div class="quality-box">
      <div class="quality-head">
        <span class="quality-chip bp" :class="{ empty: !activeBlueprint }">{{ blueprintLine }}</span>
        <span class="quality-chip" :class="{ bad: consistencyReport?.summary?.issues_total }">
          全篇终审：{{ consistencyReport?.summary?.issues_total || 0 }} 个问题
        </span>
        <button class="btn tiny" :disabled="consistencyBusy || !chapters.length" @click="runConsistency">
          {{ consistencyBusy ? '终审中…' : '运行全篇终审' }}
        </button>
        <span v-if="activeBlueprint?.style_basis" class="quality-style">{{ activeBlueprint.style_basis }}</span>
      </div>
      <div v-if="consistencyReport?.issues?.length" class="quality-issues">
        <span v-for="(it, i) in consistencyReport.issues.slice(0, 6)" :key="i" class="quality-issue" :class="it.severity">
          {{ it.code }}
        </span>
        <span class="muted small">完整结果见 P04 顶部终审面板。</span>
      </div>
    </div>

    <div v-if="batchRunning || batchResults.length" class="batch-box">
      <div class="batch-head">
        <b>一键生成全部章节</b>
        <span class="batch-count">{{ batchIndex }} / {{ batchTotal }} 章</span>
        <span v-if="batchCurrent" class="batch-current">正在生成：{{ batchCurrent }}</span>
        <span v-if="batchRunning" class="batch-current">{{ generationStage }} · 本章已用时 {{ generationElapsed }}</span>
        <button
          v-if="batchFailed.length && !batchRunning"
          class="btn tiny"
          @click="retryFailed"
        >重试失败章节（{{ batchFailed.length }}）</button>
      </div>
      <div v-if="generationJob" class="muted small">运行时间：{{ new Date(generationJob.created_at).toLocaleString() }} · 专业包 {{ generationJob.skill?.version }} · {{ generationJob.id.slice(0, 8) }}</div>
      <div v-if="progressMessage" class="batch-hint">{{ progressMessage }}</div>
      <div class="batch-progress"><div class="batch-progress-fill" :style="{ width: `${batchProgress}%` }" /></div>
      <table v-if="batchResults.length" class="batch-table">
        <thead>
          <tr>
            <th>章节</th><th>结果</th><th>字数</th><th>引用</th><th>事实</th><th>issue</th><th>待确认</th><th>tokens</th><th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in batchResults" :key="item.chapter_id" :class="item.status">
            <td>{{ item.order_no }}. {{ item.title }}</td>
            <td>
              <span class="batch-status" :class="item.status">
                {{ item.status === 'succeeded' ? (item.acceptance === 'needs_materials' ? '待补材料' : item.acceptance === 'needs_review' ? `已生成，需修订 v${item.revision}` : `草稿已生成 v${item.revision}`) : item.status === 'skipped' ? '表单待填写' : '失败' }}
              </span>
              <div v-if="item.status === 'failed'" class="batch-error">{{ item.error_code }}：{{ item.error }}</div>
              <div v-else-if="item.acceptance === 'needs_materials'" class="batch-hint">补齐真实证明材料后再生成。</div>
              <div v-else-if="item.length_ok === false" class="batch-hint">字数超出本章建议范围 {{ item.length_bounds?.join('～') }}</div>
            </td>
            <td>{{ item.word_count ?? '—' }}</td>
            <td>{{ item.citation_count }}</td>
            <td>{{ item.fact_ref_count }}</td>
            <td>{{ item.issue_count }}</td>
            <td>{{ item.open_question_count }}</td>
            <td>{{ item.input_tokens }}/{{ item.output_tokens }}</td>
            <td>
              <button
                v-if="item.status === 'failed'"
                class="btn tiny"
                :disabled="batchRunning"
                @click="retryOne(item)"
              >重试本章</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="muted small batch-note">
        逐章顺序生成，不并发；每章新建草稿版本，旧版本保留；不会自动确认任何章节。
      </div>
    </div>

    <div v-if="loading" class="empty">加载章节中…</div>
    <div v-else-if="!chapters.length" class="empty">
      <p>还没有章节目录。</p>
      <router-link :to="`/projects/${projectId}/outline`">先去 P04 生成技术标目录 →</router-link>
    </div>

    <div v-else class="editor">
      <aside class="col chapter-col">
        <h3>章节目录</h3>
        <button
          v-for="ch in orderedChapters"
          :key="ch.id"
          class="chapter-item"
          :class="{ active: ch.id === activeChapter?.id, child: ch.level > 1 }"
          @click="selectChapter(ch.id)"
        >
          <span class="t">{{ chapterNo[ch.id] }}. {{ ch.title }}</span>
          <span class="meta">
            <span class="badge" :class="ch.status">{{ ch.status === 'confirmed' ? '已确认' : '草稿' }}</span>
            <template v-if="ch.latest_revision">
              v{{ ch.latest_revision.revision }} · {{ sourceLabel(ch.latest_revision.source_state) }}
              <span v-if="ch.latest_revision.needs_recheck" class="recheck-dot">· 需复核</span>
            </template>
            <template v-else>未生成</template>
          </span>
          <span v-if="ch.latest_revision?.issue_count" class="issue-dot">{{ ch.latest_revision.issue_count }} issue</span>
        </button>
        <p class="muted small tree-note">
          二级小节包含在一级章节正文里；“一键生成全部章节”只生成一级章节，子项显示“未生成”不代表正文缺失。
        </p>
        <router-link class="back-link" :to="`/projects/${projectId}/outline`">← 返回目录</router-link>
      </aside>

      <section class="col main-col">
        <div v-if="!revision" class="empty inner">
          <p>本章还没有正文。</p>
          <p class="muted">点击右上角“生成正文”，系统会装配本章要求、项目事实与原文证据后调用模型。</p>
        </div>
        <template v-else>
          <div class="doc-head">
            <div>
              <h2>{{ activeChapter?.title }}</h2>
              <div class="doc-meta">
                v{{ revision.revision }} · {{ revision.word_count }} 字 · 引用 {{ revision.citation_count }} 条 ·
                事实 {{ revision.fact_ref_count }} 条 · 模型 {{ revision.model }}
              </div>
              <div class="skill-meta" :class="{ historical: activeSkill && Object.entries(revision.input_snapshot?.skill_versions || {}).some(([n, v]) => n === activeSkill.name && v !== activeSkill.version) }">
                {{ usedSkillText }}
              </div>
            </div>
            <span class="state" :class="revision.source_state">{{ sourceStateText }}</span>
          </div>

          <div v-if="!isLatest" class="notice warn">正在查看历史版本 v{{ revision.revision }}（只读）；最新为 v{{ revisions[0].revision }}。</div>
          <div v-if="revision.source_state === 'none'" class="notice warn">
            本章没有引用任何原文来源或项目事实；具体数值不应出现，请人工补充依据。
          </div>
          <div v-else-if="revision.source_state === 'needs_check'" class="notice warn">
            本章有 {{ issues.length }} 个校验 issue、{{ openQuestions.length }} 个待确认问题，请逐项核对右侧面板。
          </div>
          <div v-if="revision.needs_recheck" class="notice warn">
            目录已按意见重做，本版正文需要复核；旧版本与正文原文均已保留，复核后可重新生成本章。
          </div>

          <div v-if="isLatest" class="chapter-regen">
            <label>
              <span>整章修改意见</span>
              <input
                v-model="chapterInstruction"
                placeholder="例如：写得更简洁，补充质量控制措施；或按新的目录重点重写本章"
              />
            </label>
            <button class="btn primary" :disabled="generating" @click="generate">
              {{ generating ? '重写中…' : '按意见重写本章' }}
            </button>
            <span class="muted small">会生成新版本，旧版本保留；右上方“生成正文”同样会带上这条意见。</span>
          </div>

          <div v-if="lastRegen" class="diff-box">
            <div class="diff-head">
              <b>段落 {{ lastRegen.blockId }} 已重写</b>
              <span>v{{ lastRegen.oldRevision }} → v{{ lastRegen.newRevision }}（旧版本保留）</span>
              <button class="btn link" @click="lastRegen = null">收起对比</button>
            </div>
            <div class="diff-cols">
              <div class="diff-col old">
                <b>旧文本</b>
                <p>{{ lastRegen.oldText }}</p>
              </div>
              <div class="diff-col new">
                <b>新文本</b>
                <p>{{ lastRegen.newText }}</p>
              </div>
            </div>
          </div>

          <div class="toolbar" v-if="isLatest">
            <template v-if="!editing">
              <button class="btn" @click="startEdit">编辑正文</button>
              <span class="muted small">编辑保存会新建版本，不覆盖 v{{ revision.revision }}。</span>
            </template>
            <template v-else>
              <button class="btn ok" :disabled="saveBusy" @click="saveEdit">{{ saveBusy ? '保存中…' : '保存为新版本' }}</button>
              <button class="btn" :disabled="saveBusy" @click="cancelEdit">取消</button>
              <span class="muted small">将保存为 v{{ revision.revision + 1 }}；表格暂不支持在此编辑。</span>
            </template>
          </div>

          <article class="doc-body">
            <template v-for="block in displayBlocks" :key="block.id">
              <h3 v-if="block.type === 'heading'" class="doc-h" :class="'lv' + block.level">
                {{ block.text }}
              </h3>
              <div v-if="block.type === 'heading' && isLatest && !editing" class="block-ops">
                <input v-model="regenText[block.id]" placeholder="修改这个标题的意见…" />
                <button class="btn tiny" :disabled="regenBusy === block.id" @click="regenerateBlock(block)">
                  {{ regenBusy === block.id ? '重写中…' : '重写此段' }}
                </button>
              </div>

              <div v-else-if="block.type === 'paragraph'" class="para">
                <textarea
                  v-if="editing"
                  v-model="block.text"
                  class="edit-area"
                  rows="4"
                />
                <p v-else>
                  <span v-for="(seg, i) in segments(block.text)" :key="i" :class="{ mark: seg.mark }">{{ seg.text }}</span>
                </p>
                <div v-if="!editing" class="refs">
                  <span v-if="citationCount(block.id)" class="ref cite">引用 {{ citationCount(block.id) }}</span>
                  <span v-if="factCount(block.id)" class="ref fact">事实 {{ factCount(block.id) }}</span>
                  <span v-if="!citationCount(block.id) && !factCount(block.id)" class="ref none">无引用</span>
                </div>
                <div v-if="isLatest && !editing" class="block-ops">
                  <input v-model="regenText[block.id]" placeholder="这一段的修改意见（如：更简洁、补充质量控制）…" />
                  <button class="btn tiny" :disabled="regenBusy === block.id" @click="regenerateBlock(block)">
                    {{ regenBusy === block.id ? '重写中…' : '重写此段' }}
                  </button>
                </div>
              </div>

              <div v-else-if="block.type === 'list'" class="para">
                <textarea
                  v-if="editing"
                  class="edit-area"
                  rows="4"
                  :value="listText(block)"
                  @input="setListText(block, $event.target.value)"
                />
                <ul v-else class="doc-list">
                  <li v-for="(item, i) in block.items" :key="i">
                    <span v-for="(seg, j) in segments(item)" :key="j" :class="{ mark: seg.mark }">{{ seg.text }}</span>
                  </li>
                </ul>
                <div v-if="!editing" class="refs">
                  <span v-if="citationCount(block.id)" class="ref cite">引用 {{ citationCount(block.id) }}</span>
                  <span v-if="factCount(block.id)" class="ref fact">事实 {{ factCount(block.id) }}</span>
                  <span v-if="!citationCount(block.id) && !factCount(block.id)" class="ref none">无引用</span>
                </div>
                <div v-if="isLatest && !editing" class="block-ops">
                  <input v-model="regenText[block.id]" placeholder="这个列表的修改意见…" />
                  <button class="btn tiny" :disabled="regenBusy === block.id" @click="regenerateBlock(block)">
                    {{ regenBusy === block.id ? '重写中…' : '重写此段' }}
                  </button>
                </div>
              </div>

              <MethodAsset v-else-if="block.type === 'equation' || block.type === 'diagram'" :block="block" :revision-id="revision.id" />
              <figure v-else-if="block.type === 'table'" class="table-wrap">
                <figcaption v-if="block.caption">{{ block.caption }}</figcaption>
                <table>
                  <thead><tr><th v-for="(h, i) in block.headers" :key="i">{{ h }}</th></tr></thead>
                  <tbody>
                    <tr v-for="(row, i) in block.rows" :key="i">
                      <td v-for="(cell, j) in row" :key="j">
                        <span v-for="(seg, k) in segments(cell)" :key="k" :class="{ mark: seg.mark }">{{ seg.text }}</span>
                      </td>
                    </tr>
                  </tbody>
                </table>
                <div class="refs">
                  <span v-if="citationCount(block.id)" class="ref cite">引用 {{ citationCount(block.id) }}</span>
                  <span v-if="factCount(block.id)" class="ref fact">事实 {{ factCount(block.id) }}</span>
                </div>
                <div v-if="isLatest && !editing" class="block-ops">
                  <input v-model="regenText[block.id]" placeholder="这个表格的修改意见…" />
                  <button class="btn tiny" :disabled="regenBusy === block.id" @click="regenerateBlock(block)">
                    {{ regenBusy === block.id ? '重写中…' : '重写此段' }}
                  </button>
                </div>
              </figure>
            </template>
          </article>
        </template>
      </section>

      <aside class="col evidence-col">
        <h3>证据面板</h3>

        <section v-if="subOutline?.sections?.length" class="panel-block">
          <h4>本章子大纲 <span>{{ subOutline.sections.length }} 节</span></h4>
          <div class="sub-outline-source muted small">来源：{{ subOutline.source }}</div>
          <ol class="sub-outline-list">
            <li v-for="(section, i) in subOutline.sections" :key="i">
              <b>{{ section.title }}</b>
              <div v-if="section.point" class="muted small">{{ section.point }}</div>
            </li>
          </ol>
        </section>

        <details v-if="(publicSources.items || []).length || publicSources.research" class="panel-block public-block" open>
          <summary>
            <b>公开资料</b>
            <span class="public-count">{{ (publicSources.items || []).length }} 条</span>
            <span v-if="publicSources.research?.triggered" class="muted small">
              {{ publicSources.research.cache_reused ? '复用近期已抓取的正文资料' : publicSources.research.ok ? `联网取证 ${publicSources.research.tool_calls} 次工具调用` : '未取得可用来源（已降级）' }}
            </span>
          </summary>
          <div class="muted small public-note">
            网上取得的资料一律为候选（candidate），仅用于区域背景；引用前请人工打开原 URL 核对后确认。
          </div>
          <div v-if="publicSources.research?.cutoff" class="muted small">编制资料截止日期：{{ publicSources.research.cutoff }}</div>
          <div v-if="publicSources.research?.coverage?.missing?.length" class="muted small">
            本轮公开网页尚缺：{{ publicSources.research.coverage.missing.join('、') }}。请结合本项目已有资料核对，来源入库不代表正文已完整。
          </div>
          <div v-if="!(publicSources.items || []).length" class="muted small">本版正文没有取到公开资料。</div>
          <div v-for="s in publicSources.items || []" :key="s.id" class="public-item" :class="s.status">
            <div class="public-head">
              <span class="public-status" :class="s.status">{{ s.status === 'confirmed' ? '已确认' : s.status === 'rejected' ? '已驳回' : '候选' }}</span>
              <span class="public-org">{{ s.org || '（未标注机构）' }}</span>
              <span class="muted small">统计年份 {{ s.stat_year || '未标注' }}</span>
              <span class="muted small">发布 {{ s.published_date || '未标注' }}</span>
              <span v-if="s.cited" class="public-cited">正文已引用</span>
              <span v-else class="muted small">正文未引用</span>
            </div>
            <div class="public-title">{{ s.title }}</div>
            <a class="public-url" :href="s.url" target="_blank" rel="noopener noreferrer">{{ s.url }}</a>
            <div v-if="s.excerpt" class="public-excerpt">{{ s.excerpt }}</div>
            <div v-if="s.content_changed" class="muted small">来源内容已变化或旧版缺少内容校验记录，请重新生成章节后核对；确认新网页不能替代核对本版引用。</div>
            <div v-if="s.status === 'candidate' && !s.content_changed" class="public-ops">
              <button class="btn tiny ok" :disabled="publicBusy === s.id" @click="decidePublicSource(s, 'confirm')">
                {{ publicBusy === s.id ? '处理中…' : '已核对，确认' }}
              </button>
              <button class="btn tiny" :disabled="publicBusy === s.id" @click="decidePublicSource(s, 'reject')">驳回</button>
            </div>
          </div>
        </details>

        <section class="panel-block">
          <h4>引用片段 <span>{{ totalCitations }}</span></h4>
          <div v-if="!claims.length" class="muted small">模型没有声明任何 claim。</div>
          <div v-for="claim in claims" :key="claim.id" class="claim">
            <div class="claim-quote">“{{ claim.quote }}”</div>
            <div class="claim-meta">{{ claim.claim_type }} · {{ claim.block_id }}</div>
            <div v-for="s in sourceLabels(claim)" :key="s.id" class="src-line">
              <b>p{{ s.page_no }}</b>
              <span>{{ s.document_title || '招标文件' }}</span>
              <div class="src-text">{{ s.text.slice(0, 120) }}…</div>
            </div>
            <div v-if="!(claim.source_ids || []).length" class="muted small">无有效引用</div>
          </div>
        </section>

        <section class="panel-block">
          <h4>项目事实 <span>{{ evidence.facts.length }}</span></h4>
          <div v-if="!evidence.facts.length" class="muted small">本次输入没有项目事实。</div>
          <div v-for="f in evidence.facts" :key="f.id" class="fact-line">
            <b>{{ f.object_label }}</b>
            <span class="fact-value">{{ factValue(f) }}</span>
            <span class="muted small">被引用 {{ claims.some((c) => (c.fact_refs || []).includes(f.id)) ? '是' : '否' }} · {{ f.status }}</span>
          </div>
          <div v-if="totalFactsUsed" class="muted small">正文实际引用 {{ totalFactsUsed }} 条事实。</div>
        </section>

        <section class="panel-block">
          <h4>要求响应 <span>{{ responses.length }}</span></h4>
          <div v-if="!responses.length" class="muted small">模型没有给出要求覆盖说明。</div>
          <div v-for="r in responses" :key="r.requirement_id" class="response-line">
            <div v-if="r.review_basis_stale" class="muted small">修改前记录，需按新正文复核</div>
            <span class="cov" :class="r.coverage">{{ COVERAGE_LABEL[r.coverage] || r.coverage }}</span>
            <span class="req-id">{{ r.requirement_id.slice(0, 8) }}…</span>
            <div v-if="r.note" class="muted small">{{ r.note }}</div>
          </div>
        </section>

        <section class="panel-block">
          <h4>待确认问题 <span>{{ openQuestions.length }}</span></h4>
          <div v-if="!openQuestions.length" class="muted small">没有待确认问题。</div>
          <ul class="q-list">
            <li v-for="(q, i) in openQuestions" :key="i">
              <span v-if="q.review_basis_stale" class="muted small">【修改前记录，需按新正文复核】</span>
              {{ q.question }}
              <div v-if="q.phase" class="muted small">{{ q.phase }} · 审阅意见，仍需实际核验</div>
              <div v-if="q.known_information" class="muted small">已提供的资料：{{ q.known_information }}</div>
              <span class="muted small">{{ q.category }}{{ q.block_id ? ` · ${q.block_id}` : '' }}</span>
            </li>
          </ul>
        </section>

        <section class="panel-block">
          <h4>文风问题 <span>{{ styleIssues.length }}</span></h4>
          <div v-if="!styleIssues.length" class="muted small">未发现元叙述、占位符入正文、清单罗列或超长句。</div>
          <ul class="issue-list style-list">
            <li v-for="(it, i) in styleIssues" :key="i">
              <div v-if="it.review_basis_stale" class="muted small">修改前记录，需按新正文复核</div>
              <b>{{ it.code }}</b>
              <span class="issue-status" :class="it.status || 'found'">{{ issueStatusLabel(it) }}</span>
              {{ it.message }}
              <span v-if="it.block_id" class="muted small">（{{ it.block_id }}）</span>
            </li>
          </ul>
        </section>

        <section class="panel-block">
          <h4>校验 issue <span>{{ otherIssues.length }}</span></h4>
          <div v-if="!otherIssues.length" class="muted small">没有其他校验问题。</div>
          <ul class="issue-list">
            <li v-for="(it, i) in otherIssues" :key="i">
              <div v-if="it.review_basis_stale" class="muted small">修改前记录，需按新正文复核</div>
              <b>{{ it.code }}</b>
              <span class="issue-status" :class="it.status || 'found'">{{ issueStatusLabel(it) }}</span>
              {{ it.message }}
              <span v-if="it.block_id" class="muted small">（{{ it.block_id }}）</span>
            </li>
          </ul>
        </section>
      </aside>
    </div>
  </PageShell>
</template>


/* D19：公开资料折叠区 */
.public-block summary { cursor: pointer; display: flex; gap: 8px; align-items: baseline; }
.public-count { color: #5b6b7c; font-weight: 600; }
.public-note { margin: 6px 0 8px; line-height: 1.5; }
.public-item { border: 1px solid #e3e8ee; border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; background: #fbfcfd; }
.public-item.confirmed { border-color: #b7dcc4; background: #f5fbf7; }
.public-item.rejected { opacity: .65; }
.public-head { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.public-status { font-size: 12px; padding: 1px 6px; border-radius: 999px; background: #eef2f6; color: #5b6b7c; }
.public-status.confirmed { background: #e2f4e8; color: #1f7a3d; }
.public-status.rejected { background: #f7e6e6; color: #a33; }
.public-org { font-weight: 600; font-size: 13px; }
.public-cited { font-size: 12px; color: #1f7a3d; }
.public-title { font-size: 13px; margin: 4px 0 2px; }
.public-url { font-size: 12px; color: #2a62a5; word-break: break-all; }
.public-excerpt { font-size: 12px; color: #55606b; margin-top: 4px; line-height: 1.5; }
.public-ops { margin-top: 6px; display: flex; gap: 6px; }

<style scoped>
.standards-panel { border: 1px solid #ddd; border-radius: 10px; padding: 12px; margin-bottom: 12px; font-size: 13px; }
.standards-panel p { margin: 6px 0; }
.standards-panel form { display: flex; gap: 8px; }
.standards-panel input { flex: 1; min-width: 0; padding: 7px; }
.standards-match { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }
.standards-clause { border-top: 1px solid #ddd; padding-top: 10px; margin-top: 10px; }
.standards-original { white-space: pre-wrap; line-height: 1.7; }
.btn { padding: 6px 14px; border: 0; border-radius: 8px; cursor: pointer; background: #5b6b7c; color: #fff; font-size: 13px; }
.btn.primary { background: #176b87; }
.btn.ok { background: #168b82; }
.btn[disabled] { background: #9aa5b1; cursor: not-allowed; }
.ver-select { border: 1px solid #c8d6dc; border-radius: 8px; padding: 7px 9px; font-size: 12px; color: #193448; background: #fff; }
.stage-bar { display: flex; align-items: center; gap: 10px; background: #eef4fb; border: 1px solid #d5e3f2; border-radius: 9px; padding: 9px 14px; margin-bottom: 12px; font-size: 12px; color: #52708c; flex-wrap: wrap; }
.stage-bar span.active { color: #176b87; font-weight: 700; }
.stage-bar span.done { color: #168b82; }
.stage-note { margin-left: auto; }
.notice { background: #eef8f2; color: #1c5c3c; border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; }
.notice.error { background: #fdecea; color: #a8071a; }
.notice.warn { background: #fff6e8; color: #81540e; }
.warn-box { background: #fff6e8; border: 1px solid #f2dfbd; color: #81540e; border-radius: 10px; padding: 10px 16px; margin-bottom: 12px; font-size: 13px; }
.warn-box ul { margin: 6px 0 0; padding-left: 20px; line-height: 1.7; }
.empty { background: #fff; border: 1px dashed #cfe0e5; border-radius: 12px; padding: 44px 20px; text-align: center; color: #526d79; }
.empty.inner { border: 0; padding: 70px 20px; }
.empty a { color: #176b87; }
.editor { display: grid; grid-template-columns: 220px minmax(0, 1fr) 360px; gap: 14px; align-items: start; }
.col { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; }
.col h3 { margin: 0; padding: 14px 16px 10px; font-size: 14px; color: #15344d; border-bottom: 1px solid #edf3f5; }
.chapter-col { padding-bottom: 10px; }
.chapter-item { display: block; width: 100%; text-align: left; border: 0; border-left: 3px solid transparent; background: none; padding: 10px 14px; cursor: pointer; font-family: inherit; }
.chapter-item:hover { background: #f7fbfc; }
.chapter-item.active { background: #eef4fb; border-left-color: #176b87; }
.chapter-item .t { display: block; font-size: 13px; color: #193448; line-height: 1.5; }
.chapter-item .meta { display: block; margin-top: 4px; font-size: 11px; color: #6d8290; }
.badge { display: inline-block; border-radius: 9px; padding: 1px 7px; background: #eef4fb; color: #176b87; margin-right: 5px; }
.badge.confirmed { background: #e6f5f0; color: #168b82; }
.issue-dot { display: block; margin-top: 3px; font-size: 11px; color: #a8071a; }
.back-link { display: block; padding: 10px 16px; font-size: 12px; color: #176b87; text-decoration: none; }
.tree-note { margin: 6px 14px 0; line-height: 1.6; }
.main-col { padding: 18px 22px 26px; min-height: 520px; }
.doc-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; }
.doc-head h2 { margin: 0; font-size: 20px; color: #15344d; }
.doc-meta { margin-top: 5px; font-size: 12px; color: #6d8290; }
.skill-meta { margin-top: 5px; display: inline-block; border-radius: 999px; padding: 2px 10px; background: #e6f5f0; color: #168b82; font-size: 11.5px; }
.skill-meta.historical { background: #fff6e8; color: #81540e; }
.state { font-size: 11px; border-radius: 10px; padding: 3px 10px; background: #eef4fb; color: #176b87; white-space: nowrap; }
.state.has_sources { background: #e6f5f0; color: #168b82; }
.state.needs_check { background: #fff6e8; color: #81540e; }
.state.checked { background: #e6f5f0; color: #168b82; }
.toolbar { display: flex; align-items: center; gap: 10px; margin: 12px 0 6px; padding: 9px 12px; background: #f7fbfc; border: 1px dashed #cfe0e5; border-radius: 8px; }
.muted { color: #6d8290; }
.small { font-size: 12px; }
.doc-body { margin-top: 14px; }
.doc-h { margin: 18px 0 8px; font-size: 16px; color: #15344d; }
.doc-h.lv3 { font-size: 14px; color: #33484f; }
.para { position: relative; margin: 0 0 12px; padding-right: 76px; }
.para p { margin: 0; line-height: 1.9; font-size: 14px; color: #193448; text-indent: 2em; }
.doc-list { margin: 4px 0 0; padding-left: 24px; line-height: 1.9; font-size: 14px; color: #193448; }
.refs { position: absolute; right: 0; top: 0; display: flex; flex-direction: column; gap: 4px; align-items: flex-end; }
.ref { font-size: 10.5px; border-radius: 9px; padding: 1px 7px; white-space: nowrap; }
.ref.cite { background: #eef4fb; color: #176b87; border: 1px solid #cfe3ef; }
.ref.fact { background: #e6f5f0; color: #168b82; border: 1px solid #c8e8df; }
.ref.none { background: #fdecea; color: #a8071a; border: 1px solid #f0b8b2; }
.mark { background: #fff0b3; color: #81540e; border-radius: 3px; padding: 0 2px; }
.edit-area { width: 100%; border: 1px solid #c8d6dc; border-radius: 8px; padding: 9px 11px; font: inherit; line-height: 1.85; color: #193448; background: #fbfdfe; resize: vertical; }
.table-wrap { margin: 14px 0; border: 1px solid #dce7eb; border-radius: 10px; padding: 10px 12px; overflow-x: auto; }
.table-wrap figcaption { font-size: 13px; color: #33484f; margin-bottom: 8px; font-weight: 600; }
.table-wrap table { width: 100%; border-collapse: collapse; font-size: 13px; }
.table-wrap th, .table-wrap td { border: 1px solid #dce7eb; padding: 7px 10px; text-align: left; }
.table-wrap th { background: #f3f8f9; color: #15344d; }
.evidence-col { padding-bottom: 16px; max-height: 900px; overflow: auto; }
.panel-block { padding: 12px 16px; border-bottom: 1px solid #edf3f5; }
.panel-block h4 { margin: 0 0 8px; font-size: 13px; color: #15344d; display: flex; justify-content: space-between; }
.panel-block h4 span { color: #176b87; font-weight: 500; }
.claim { border: 1px solid #edf3f5; border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.claim-quote { font-size: 12px; line-height: 1.65; color: #33484f; }
.claim-meta { font-size: 10.5px; color: #6d8290; margin: 4px 0 6px; }
.src-line { font-size: 11.5px; color: #193448; background: #f7fbfc; border-radius: 6px; padding: 5px 7px; margin-bottom: 4px; line-height: 1.55; }
.src-line b { color: #176b87; margin-right: 4px; }
.src-line span { color: #526d79; }
.src-text { margin-top: 3px; color: #526d79; font-size: 10.5px; line-height: 1.5; }
.fact-line { font-size: 12px; line-height: 1.65; margin-bottom: 6px; }
.fact-line b { color: #15344d; }
.fact-value { color: #a8071a; font-weight: 700; margin-left: 6px; }
.response-line { font-size: 12px; margin-bottom: 6px; line-height: 1.6; }
.cov { border-radius: 9px; padding: 1px 7px; font-size: 10.5px; margin-right: 6px; background: #eef4fb; color: #176b87; }
.cov.partial { background: #fff6e8; color: #81540e; }
.cov.unaddressed { background: #fdecea; color: #a8071a; }
.req-id { color: #6d8290; font-size: 10.5px; }
.q-list, .issue-list { margin: 0; padding-left: 18px; font-size: 12px; line-height: 1.7; color: #33484f; }
.q-list li, .issue-list li { margin-bottom: 6px; }
.issue-list b { color: #a8071a; font-size: 10.5px; margin-right: 4px; }
.recheck-dot { color: #81540e; }
.chapter-regen { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 10px 0 4px; padding: 9px 12px; background: #eef4fb; border: 1px solid #d5e3f2; border-radius: 8px; font-size: 12px; color: #526d79; }
.chapter-regen label { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 280px; }
.chapter-regen input { flex: 1; border: 1px solid #c8d6dc; border-radius: 7px; padding: 6px 9px; font-size: 12px; font-family: inherit; color: #193448; }
.block-ops { display: flex; gap: 6px; align-items: center; margin-top: 6px; opacity: .35; transition: opacity .15s; }
.para:hover .block-ops, .table-wrap:hover .block-ops, .block-ops:focus-within { opacity: 1; }
.block-ops input { flex: 1; border: 1px solid #d5e3f2; border-radius: 6px; padding: 4px 8px; font-size: 11.5px; font-family: inherit; color: #193448; background: #fbfdfe; }
.btn.tiny { padding: 3px 9px; font-size: 11px; background: #176b87; }
.btn.tiny[disabled] { background: #9aa5b1; }
.diff-box { margin: 8px 0 10px; border: 1px solid #cfe3ef; border-radius: 9px; padding: 9px 12px; background: #f7fbfc; }
.diff-head { display: flex; align-items: center; gap: 12px; font-size: 12px; color: #526d79; }
.diff-head b { color: #176b87; }
.diff-head .btn.link { margin-left: auto; }
.diff-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 8px; }
.diff-col { border-radius: 7px; padding: 8px 10px; font-size: 12px; line-height: 1.7; }
.diff-col b { display: block; margin-bottom: 4px; font-size: 11px; }
.diff-col p { margin: 0; white-space: pre-wrap; color: #193448; }
.diff-col.old { background: #f3f3f3; border: 1px solid #e0e0e0; }
.diff-col.new { background: #eef8f2; border: 1px solid #c8e8df; }
.chapter-item.child { padding-left: 26px; background: #fbfdfe; }
.chapter-item.child .t::before { content: "↳ "; color: #7fa9b8; }
.btn.ok { background: #168b82; }
.quality-box { background: #fff; border: 1px solid #d5e3f2; border-radius: 12px; padding: 9px 14px; margin-bottom: 12px; font-size: 12.5px; color: #193448; }
.quality-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.quality-chip { border-radius: 999px; padding: 2px 9px; background: #e6f5f0; color: #168b82; font-size: 11.5px; }
.quality-chip.bp { background: #eef4fb; color: #176b87; }
.quality-chip.bp.empty { background: #f1f4f6; color: #6d8290; }
.quality-chip.bad { background: #fff6e8; color: #81540e; }
.quality-style { color: #526d79; font-size: 11.5px; flex: 1; min-width: 260px; line-height: 1.55; }
.quality-issues { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 7px; }
.quality-issue { border-radius: 5px; padding: 1px 7px; font-size: 10.5px; background: #fff8f7; color: #a8071a; }
.quality-issue.info { background: #f4f8fa; color: #176b87; }
.sub-outline-list { margin: 6px 0 0; padding-left: 18px; font-size: 12px; line-height: 1.65; }
.sub-outline-list li { margin-bottom: 5px; }
.sub-outline-list b { color: #15344d; }
.sub-outline-source { margin-bottom: 4px; }
.issue-list.style-list b { color: #81540e; }
.issue-status { display: inline-block; margin: 0 5px 0 2px; padding: 0 6px; border-radius: 8px; font-size: 10px; background: #eef2f5; color: #526d79; }
.issue-status.applied { background: #eef8f2; color: #1c7c43; }
.issue-status.verified { background: #e8f6f5; color: #168b82; }
.issue-status.suggested { background: #fff6e8; color: #965808; }
.issue-status.found { background: #fdecea; color: #a8071a; }
.batch-box { background: #fff; border: 1px solid #cfe3ef; border-radius: 12px; padding: 12px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.batch-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.batch-head b { color: #176b87; }
.batch-count { color: #168b82; font-weight: 600; }
.batch-current { color: #526d79; font-size: 12px; }
.batch-head .btn.tiny { margin-left: auto; }
.batch-progress { height: 7px; background: #eef4fb; border-radius: 999px; overflow: hidden; margin: 9px 0; }
.batch-progress-fill { height: 100%; background: linear-gradient(90deg, #176b87, #168b82); transition: width .25s; }
.batch-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.batch-table th, .batch-table td { border-bottom: 1px solid #edf3f5; padding: 6px 7px; text-align: left; vertical-align: top; }
.batch-table th { background: #f7fbfc; color: #526d79; font-weight: 600; }
.batch-table tr.failed td { background: #fff8f7; }
.batch-status { border-radius: 9px; padding: 1px 8px; font-size: 11px; background: #eef4fb; color: #176b87; }
.batch-status.succeeded { background: #e6f5f0; color: #168b82; }
.batch-status.failed { background: #fdecea; color: #a8071a; }
.batch-error { margin-top: 4px; color: #a8071a; font-size: 11px; line-height: 1.5; }
.batch-hint { margin-top: 4px; color: #81540e; font-size: 11px; }
.batch-note { margin-top: 8px; }
@media (max-width: 1280px) { .editor { grid-template-columns: 200px minmax(0, 1fr); } .evidence-col { grid-column: 1 / -1; max-height: none; } .diff-cols { grid-template-columns: 1fr; } }
@media (max-width: 900px) { .editor { grid-template-columns: 1fr; } .para { padding-right: 0; } .refs { position: static; flex-direction: row; justify-content: flex-end; margin-top: 5px; } }
</style>
