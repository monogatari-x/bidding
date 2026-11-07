<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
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

const project = ref(null)
const chapters = ref([])
const coverage = ref(null)
const structure = ref(null)
const warnings = ref([])
const loading = ref(false)
const generating = ref(false)
const regenerating = ref(false)
const unconfirming = ref(false)
const confirming = ref(false)
const error = ref('')
const errorDetails = ref(null)
const notice = ref('')
const noticeKind = ref('ok')
const regenerateText = ref('')
const checked = ref(new Set())
const savingId = ref('')
const genStage = ref('')
const demoMode = ref(false)
const showUncovered = ref(false)
const addOpen = ref(false)
const addBusy = ref(false)
const movingId = ref('')
const newChapter = ref({ title: '', objective: '', target_length: 1800 })
const replanText = ref({})
const replanBusy = ref('')
const replanInfo = ref({})
// D16：全篇蓝图 / 一致性终审
const blueprintInfo = ref(null)
const blueprintOpen = ref(false)
const blueprintEdit = ref(null)
const blueprintInstruction = ref('')
const blueprintBusy = ref(false)
const blueprintSaving = ref(false)
const consistencyReport = ref(null)
const consistencyBusy = ref(false)
const consistencyUseLlm = ref(false)

const STATUS_LABEL = { draft: '草稿', confirmed: '已确认', frozen: '已冻结' }
const SOURCE_LABEL = {
  none: '无来源',
  has_sources: '有来源',
  needs_check: '待核对',
  checked: '已核对',
}
const allChecked = computed(
  () => chapters.value.length > 0 && chapters.value.every((c) => c.status === 'confirmed' || checked.value.has(c.id)),
)
const draftCount = computed(() => chapters.value.filter((c) => c.status === 'draft').length)
const level1Count = computed(() => chapters.value.filter((c) => c.level === 1).length)
const totalRequirements = computed(() =>
  chapters.value.reduce((n, c) => n + (c.requirement_count || 0), 0),
)
const uncovered = computed(() => coverage.value?.uncovered || [])
const hasTechnicalCoverage = computed(() => Number(coverage.value?.technical_total || 0) > 0)
const coverageText = computed(() => {
  if (!coverage.value) return ''
  if (!hasTechnicalCoverage.value) {
    return '技术标评分项：结构未识别，覆盖率不可用（不得按 0/0 视为全部通过）'
  }
  return `技术标评分项 ${coverage.value.technical_total} 条，已覆盖 ${coverage.value.covered}，未覆盖 ${uncovered.value.length}`
})
const nonTechCoverage = computed(() => {
  if (!coverage.value) return []
  return [
    { key: 'commercial', label: '商务/资信', count: coverage.value.commercial_count || 0, items: coverage.value.commercial || [] },
    { key: 'price', label: '报价', count: coverage.value.price_count || 0, items: coverage.value.price || [] },
    { key: 'rules', label: '评标规则', count: coverage.value.rules_count || 0, items: coverage.value.rules || [] },
  ]
})
const nonTechTotal = computed(() => nonTechCoverage.value.reduce((n, g) => n + g.count, 0))
const nonTechLine = computed(() => {
  if (!coverage.value) return ''
  const parts = nonTechCoverage.value.map((g) => `${g.label} ${g.count} 条`)
  return `${parts.join('、')}由其他分册或评标规则响应`
})
// 目录按“一级 → 其二级子章节”展开，避免所有二级被排到末尾
const orderedChapters = computed(() => {
  const roots = chapters.value.filter((c) => c.level === 1).slice().sort((a, b) => a.order_no - b.order_no)
  const out = []
  for (const root of roots) {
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
const rootChapters = computed(() =>
  chapters.value.filter((c) => c.level === 1 && !c.parent_id).slice().sort((a, b) => a.order_no - b.order_no),
)
function childrenOf(root) {
  return chapters.value
    .filter((c) => c.parent_id === root.id)
    .slice()
    .sort((a, b) => a.order_no - b.order_no)
}
const scoringSections = computed(() => structure.value?.scoring_sections || [])
const formatSections = computed(() => structure.value?.format_sections || [])
const schemeContents = computed(() => structure.value?.scheme_contents || [])
const structureAvailable = computed(
  () => scoringSections.value.length > 0 || schemeContents.value.length > 0 || formatSections.value.length > 0,
)
const extractionMethod = computed(
  () => structure.value?.extraction_method || structure.value?.extraction?.source || 'rules',
)
const extractionMethodLabel = computed(() =>
  extractionMethod.value === 'rules+llm' ? '规则 + LLM 辅助' : '规则提取',
)
const hasConfirmed = computed(() => chapters.value.some((c) => c.status === 'confirmed'))
const structureSourceLine = computed(() => {
  if (!structureAvailable.value) return '未识别到招标文件结构，目录由标准章节库/模型规划生成'
  const parts = [`方案内容清单（${schemeContents.value.length} 项）`, `评标办法评分项（${scoringSections.value.length} 项）`]
  if (formatSections.value.length) parts.push(`投标文件格式章节（${formatSections.value.length} 项）`)
  return `目录依据：${parts.join(' / ')}`
})
const structureCountsLine = computed(
  () =>
    `提取方式：${extractionMethodLabel.value} · 评分项 ${scoringSections.value.length} / 内容清单 ${schemeContents.value.length} / 格式章节 ${formatSections.value.length}`,
)
const activeBlueprint = computed(() => blueprintInfo.value?.blueprint || null)
const latestBlueprint = computed(() => blueprintInfo.value?.latest || null)
const blueprintSummary = computed(() => {
  const bp = activeBlueprint.value || latestBlueprint.value
  if (!bp) return '尚未生成全篇蓝图'
  return `v${bp.version} · ${bp.status === 'active' ? '已启用' : '草稿'} · 术语 ${bp.terminology?.length || 0} 条 · 章节 ${bp.chapters?.length || 0} 个`
})
const consistencyCount = computed(() => consistencyReport.value?.summary?.issues_total || 0)

function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}

function selectChapter(id) {
  router.push(`/projects/${projectId.value}/chapters/${id}`)
}

function statusLabel(s) {
  return STATUS_LABEL[s] || s
}
function sourceLabel(s) {
  return SOURCE_LABEL[s] || s || '—'
}
function toggleCheck(id) {
  const next = new Set(checked.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  checked.value = next
}
function siblingsOf(ch) {
  return chapters.value
    .filter((c) => c.level === ch.level && (c.parent_id || null) === (ch.parent_id || null))
    .slice()
    .sort((a, b) => a.order_no - b.order_no)
}
function canMove(ch, delta) {
  const siblings = siblingsOf(ch)
  const idx = siblings.findIndex((c) => c.id === ch.id)
  return idx + delta >= 0 && idx + delta < siblings.length
}

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const [p, data, st, bp, cs] = await Promise.all([
      apiFetch(`/api/v1/projects/${projectId.value}`),
      apiFetch(`/api/v1/projects/${projectId.value}/chapters?with_coverage=1`),
      apiFetch(`/api/v1/projects/${projectId.value}/structure`).catch(() => null),
      apiFetch(`/api/v1/projects/${projectId.value}/blueprint`).catch(() => null),
      apiFetch(`/api/v1/projects/${projectId.value}/consistency`).catch(() => null),
    ])
    project.value = p
    structure.value = st
    blueprintInfo.value = bp
    consistencyReport.value = cs?.report || null
    applyChapterData(data)
    checked.value = new Set(chapters.value.filter((c) => c.status === 'confirmed').map((c) => c.id))
  } catch (e) {
    error.value = `${e.code}：${e.message}`
  } finally {
    loading.value = false
  }
}

function applyChapterData(data) {
  if (Array.isArray(data)) {
    chapters.value = data
    coverage.value = null
  } else {
    chapters.value = data.chapters || []
    coverage.value = data.coverage || null
  }
}

async function refreshChapters() {
  const data = await apiFetch(`/api/v1/projects/${projectId.value}/chapters?with_coverage=1`)
  applyChapterData(data)
}

function applyOutlineResult(r) {
  chapters.value = r.chapters
  coverage.value = r.coverage
  warnings.value = r.warnings || []
  if (r.structure) structure.value = r.structure
  checked.value = new Set()
  const cov = r.coverage || {
    technical_total: 0,
    covered: 0,
    uncovered: [],
    commercial_count: 0,
    price_count: 0,
    rules_count: 0,
  }
  const tenderCov = cov.tender_structure || {}
  const modeText =
    r.mode === 'tender_structure'
      ? `按招标文件结构生成（方案内容清单 ${tenderCov.contents_covered || 0} / 评分项 ${tenderCov.scoring_covered || 0} / 格式 ${tenderCov.format_covered || 0}）`
      : r.mode === 'demo'
        ? '快速演示'
        : '模型规划（未识别到招标结构，已回退）'
  setNotice(
    `${modeText}：共 ${r.chapters.length} 章（一级 ${r.chapters.filter((c) => c.level === 1).length} 章）；` +
      `技术标评分项 ${cov.technical_total} 条，已覆盖 ${cov.covered}，未覆盖 ${cov.uncovered.length}；` +
      `商务/资信 ${cov.commercial_count} 条、报价 ${cov.price_count} 条、评标规则 ${cov.rules_count} 条由其他分册响应；` +
      `模型 ${r.usage.model || '规则（未调用）'}，tokens ${r.usage.input_tokens}/${r.usage.output_tokens}。` +
      (r.revisions_marked_recheck ? `旧正文 ${r.revisions_marked_recheck} 个版本已标记“目录已变更，需复核”。` : ''),
    cov.uncovered.length ? 'warn' : 'ok',
  )
}

async function generate() {
  if (generating.value) return
  if (chapters.value.length && !window.confirm('重新生成会归档当前草稿目录（旧章节与正文版本保留，不会删除）。已确认的目录不能重新生成。继续？')) return
  generating.value = true
  error.value = ''
  errorDetails.value = null
  notice.value = ''
  warnings.value = []
  replanInfo.value = {}
  genStage.value = demoMode.value
    ? '快速演示：正在生成 3 章代表性目录…'
    : '正在读取招标文件结构（评标办法评分项 + 投标文件格式方案内容清单），按原文顺序规划目录…'
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/outline:generate`, {
      method: 'POST',
      body: JSON.stringify({ demo: demoMode.value }),
    })
    applyOutlineResult(r)
  } catch (e) {
    error.value = `${e.code}：${e.message}`
    errorDetails.value = e.details || null
  } finally {
    generating.value = false
    genStage.value = ''
  }
}

async function regenerateOutline() {
  if (regenerating.value) return
  const instruction = regenerateText.value.trim()
  if (
    !window.confirm(
      '按意见重新生成整个目录会归档当前草稿章节（旧正文版本保留，并标记“目录已变更，需复核”）；已确认的目录不能重新生成，需先解除确认。继续？',
    )
  )
    return
  regenerating.value = true
  error.value = ''
  errorDetails.value = null
  notice.value = ''
  warnings.value = []
  replanInfo.value = {}
  genStage.value = '正在重新提取招标文件结构并按修改意见生成整个目录…'
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/outline:regenerate`, {
      method: 'POST',
      body: JSON.stringify({ instruction: instruction || null }),
    })
    applyOutlineResult(r)
    regenerateText.value = ''
  } catch (e) {
    error.value = `${e.code}：${e.message}`
    errorDetails.value = e.details || null
  } finally {
    regenerating.value = false
    genStage.value = ''
  }
}

async function unconfirmOutline() {
  if (unconfirming.value || !hasConfirmed.value) return
  if (!window.confirm('解除目录确认会把已确认章节改回草稿（不删除章节与正文），之后才能按意见重新生成。继续？')) return
  unconfirming.value = true
  error.value = ''
  errorDetails.value = null
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/outline:unconfirm`, {
      method: 'POST',
    })
    chapters.value = r.chapters
    checked.value = new Set()
    setNotice(`已解除目录确认（${r.unconfirmed} 章改回草稿），现在可以按意见重新生成。`, 'warn')
  } catch (e) {
    error.value = `解除确认失败 ${e.code}：${e.message}`
    errorDetails.value = e.details || null
  } finally {
    unconfirming.value = false
  }
}

async function saveChapter(ch) {
  savingId.value = ch.id
  error.value = ''
  try {
    const saved = await apiFetch(`/api/v1/chapters/${ch.id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: ch.title,
        objective: ch.objective,
        target_length: Number(ch.target_length) || null,
      }),
    })
    Object.assign(ch, saved)
    setNotice(`已保存「${saved.title}」`)
  } catch (e) {
    error.value = `保存失败 ${e.code}：${e.message}`
  } finally {
    savingId.value = ''
  }
}

async function moveChapter(ch, delta) {
  if (movingId.value || !canMove(ch, delta)) return
  const siblings = siblingsOf(ch)
  const idx = siblings.findIndex((c) => c.id === ch.id)
  const target = siblings[idx + delta]
  movingId.value = ch.id
  error.value = ''
  try {
    await apiFetch(`/api/v1/chapters/${ch.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ order_no: target.order_no }),
    })
    await refreshChapters()
    setNotice(`已调整「${ch.title}」的顺序`)
  } catch (e) {
    error.value = `排序失败 ${e.code}：${e.message}`
  } finally {
    movingId.value = ''
  }
}

async function addChapter() {
  const title = newChapter.value.title.trim()
  if (!title || addBusy.value) return
  addBusy.value = true
  error.value = ''
  try {
    const created = await apiFetch(`/api/v1/projects/${projectId.value}/chapters`, {
      method: 'POST',
      body: JSON.stringify({
        title,
        objective: newChapter.value.objective || null,
        target_length: Number(newChapter.value.target_length) || null,
        requirement_revision_ids: [],
      }),
    })
    newChapter.value = { title: '', objective: '', target_length: 1800 }
    addOpen.value = false
    await refreshChapters()
    setNotice(`已新增「${created.title}」，可在卡片中补充目标并关联要求`)
  } catch (e) {
    error.value = `新增失败 ${e.code}：${e.message}`
  } finally {
    addBusy.value = false
  }
}

async function deleteChapter(ch) {
  if (!window.confirm(`删除「${ch.title}」？只有没有正文版本的草稿章节可以删除。`)) return
  error.value = ''
  try {
    await apiFetch(`/api/v1/chapters/${ch.id}`, { method: 'DELETE' })
    await refreshChapters()
    setNotice(`已删除「${ch.title}」`)
  } catch (e) {
    error.value =
      e.code === 'CHAPTER_HAS_REVISIONS'
        ? `不能删除「${ch.title}」：本章已有正文版本，旧版本必须保留；可保留章节或先处理正文版本。`
        : `删除失败 ${e.code}：${e.message}`
  }
}

async function replanChapter(ch) {
  const instruction = (replanText.value[ch.id] || '').trim()
  if (!instruction) {
    setNotice('请先填写修改意见，再按意见重做本章目录。', 'warn')
    return
  }
  replanBusy.value = ch.id
  error.value = ''
  try {
    const r = await apiFetch(`/api/v1/chapters/${ch.id}/replan`, {
      method: 'POST',
      body: JSON.stringify({ instruction }),
    })
    replanInfo.value[ch.id] = {
      oldTitle: r.history.old_values.title,
      oldObjective: r.history.old_values.objective,
      newTitle: r.chapter.title,
      instruction,
      bodyNeedsRecheck: r.body_needs_recheck,
    }
    replanText.value[ch.id] = ''
    await refreshChapters()
    setNotice(
      r.body_needs_recheck
        ? `已按意见重做「${r.chapter.title}」；本章已有正文版本，已标记“正文需复核”（旧版本保留）。`
        : `已按意见重做「${r.chapter.title}」目录（旧值已写入目录修订历史）。`,
      r.body_needs_recheck ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value = `重做目录失败 ${e.code}：${e.message}`
  } finally {
    replanBusy.value = ''
  }
}

async function confirmOutline() {
  if (!allChecked.value) {
    setNotice(`请先逐章勾选“我已核对本章”，${chapters.value.length} 章都核对后才能确认目录。`, 'warn')
    return
  }
  if (!window.confirm(`确认后目录状态变为“已确认”，重新生成将被禁止。确认这 ${chapters.value.length} 章目录？`)) return
  confirming.value = true
  error.value = ''
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/outline:confirm`, {
      method: 'POST',
      body: JSON.stringify({ chapter_ids: chapters.value.map((c) => c.id) }),
    })
    chapters.value = r.chapters
    checked.value = new Set(r.chapters.map((c) => c.id))
    setNotice(`目录已确认（${r.confirmed} 章）。`)
  } catch (e) {
    error.value = `确认失败 ${e.code}：${e.message}`
  } finally {
    confirming.value = false
  }
}

async function refreshBlueprint() {
  blueprintInfo.value = await apiFetch(`/api/v1/projects/${projectId.value}/blueprint`)
}

function openBlueprintEditor(bp) {
  if (!bp) return
  blueprintEdit.value = {
    id: bp.id,
    version: bp.version,
    status: bp.status,
    style_basis: bp.style_basis || '',
    global_caution: bp.global_caution || '',
    terminology: JSON.parse(JSON.stringify(bp.terminology || [])),
    chapters: JSON.parse(JSON.stringify(bp.chapters || [])),
  }
  blueprintOpen.value = true
}

async function generateBlueprint() {
  if (blueprintBusy.value || !projectId.value) return
  blueprintBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/blueprint:generate`, {
      method: 'POST',
      body: JSON.stringify({ instruction: blueprintInstruction.value.trim() || null }),
    })
    blueprintInfo.value = {
      blueprint: r.blueprint.status === 'active' ? r.blueprint : activeBlueprint.value,
      active: !!activeBlueprint.value,
      latest: r.blueprint,
      warnings: r.warnings || [],
    }
    openBlueprintEditor(r.blueprint)
    setNotice(
      `已生成全篇蓝图 v${r.blueprint.version}（草稿）：术语 ${r.blueprint.terminology.length} 条，` +
        `覆盖 ${r.blueprint.chapters.length} 个一级章节；模型 ${r.usage.model}，tokens ${r.usage.input_tokens}/${r.usage.output_tokens}。` +
        (r.warnings?.length ? `提示：${r.warnings.join('；')}` : ''),
      r.warnings?.length ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value = `生成蓝图失败 ${e.code}：${e.message}`
  } finally {
    blueprintBusy.value = false
  }
}

async function saveBlueprint() {
  if (!blueprintEdit.value || blueprintSaving.value) return
  blueprintSaving.value = true
  error.value = ''
  try {
    const r = await apiFetch(`/api/v1/blueprints/${blueprintEdit.value.id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        style_basis: blueprintEdit.value.style_basis,
        global_caution: blueprintEdit.value.global_caution,
        terminology: blueprintEdit.value.terminology,
        chapters: blueprintEdit.value.chapters,
      }),
    })
    blueprintInfo.value = {
      ...(blueprintInfo.value || {}),
      latest: r.blueprint,
      blueprint: r.blueprint.status === 'active' ? r.blueprint : activeBlueprint.value,
      active: !!activeBlueprint.value || r.blueprint.status === 'active',
    }
    setNotice(
      `蓝图 v${r.blueprint.version} 已保存同版本修订。` +
        (r.warnings?.length ? ` ${r.warnings.join('；')}` : ''),
      r.warnings?.length ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value = `保存蓝图失败 ${e.code}：${e.message}`
  } finally {
    blueprintSaving.value = false
  }
}

async function activateBlueprint(bp) {
  if (blueprintBusy.value) return
  blueprintBusy.value = true
  error.value = ''
  try {
    const r = await apiFetch(`/api/v1/projects/${projectId.value}/blueprint:activate`, {
      method: 'POST',
      body: JSON.stringify({ blueprint_id: bp?.id || null }),
    })
    await refreshBlueprint()
    setNotice(r.warning || `已启用蓝图 v${r.blueprint.version}。`)
  } catch (e) {
    error.value = `启用蓝图失败 ${e.code}：${e.message}`
  } finally {
    blueprintBusy.value = false
  }
}

function addTerm() {
  if (!blueprintEdit.value) return
  blueprintEdit.value.terminology.push({ term: '', definition: '', usage: '' })
}

function addKeyPoint(chapter) {
  chapter.key_points = chapter.key_points || []
  chapter.key_points.push('')
}

async function runConsistency() {
  if (consistencyBusy.value || !projectId.value) return
  consistencyBusy.value = true
  error.value = ''
  try {
    consistencyReport.value = await apiFetch(
      `/api/v1/projects/${projectId.value}/consistency:review`,
      { method: 'POST', body: JSON.stringify({ use_llm: consistencyUseLlm.value }) },
    )
    const s = consistencyReport.value.summary || {}
    setNotice(
      `全篇终审完成：共 ${s.issues_total || 0} 个问题` +
        `（重复对 ${s.duplicate_pairs || 0}，术语 ${s.by_code?.TERM_INCONSISTENT || 0}，` +
        `缺主题 ${s.by_code?.TOPIC_NOT_COVERED || 0}）；检查 ${s.chapters_checked || 0} 章。`,
      (s.issues_total || 0) ? 'warn' : 'ok',
    )
  } catch (e) {
    error.value = `全篇终审失败 ${e.code}：${e.message}`
  } finally {
    consistencyBusy.value = false
  }
}

onMounted(load)
watch(projectId, load)
</script>

<template>
  <PageShell
    code="P04"
    title="目录与响应"
    :purpose="`项目 ${projectId || '（未选择）'}：按评分项、强制目录要求与标准章节库规划技术标目录，核对覆盖矩阵后确认。`"
    :help="[
      '这页用来排技术标目录：目录依据 = 评分表（评标办法 2.2.4(2) 评分项）∪ 编制大纲（投标文件格式“勘察设计方案应包括的内容”）。有方案内容清单时，一级章节按清单原文标题和顺序生成；评分项、投标文件格式章节只有未被清单覆盖时才追加，避免重复建章。',
      '顶部会显示“目录依据”、提取方式（规则 / 规则+LLM）和评分项/内容清单/格式章节的项数，以及每项来源页；结构提取不完整时后端会拒绝生成，并提示已识别项与处理建议。',
      'AI 先读 P03 确认过的评分项、强制目录/格式要求和内置标准章节库，再规划一级章节；结构优先模式下不再生成招标文件没要求的一级章节。',
      '评分项会先分类：只有“技术标”评分项（技术方案、勘察设计、质量、进度、人员配置、后续服务、成果交付等）要求技术章节覆盖；资信业绩/资质/职称等商务类、报价类、评标规则说明类会单独计数，由商务标、报价文件或评标办法响应，不算技术标缺章。',
      '顶部“覆盖矩阵”显示技术标评分项总数、哪些章节响应了它们、还有哪几条没有被任何章节覆盖。未覆盖的技术标评分项会标红，不能假装没看见；可以展开查看商务/报价/评标规则条目，或手工新增章节、调整章节关联要求来补技术标缺口。',
      '想快速看效果可以勾选“快速演示（3 章）”，它只生成 3 个代表章节，默认关闭；正式生成为 8~15 章。',
      '每章可以改标题、目标、目标字数，也可以上移/下移、删除草稿章节；已有正文版本的章节不能删除（旧版本必须保留）。',
      '“修改意见 + 按意见重做本章目录”只调整这一章的标题/目标/关联要求/目标字数，不重写正文，旧值写入目录修订历史；如果本章已有正文，会提示“正文需复核”。',
      '“按意见重新生成整个目录”会重新提取结构并重建全部一级章节（例如“按方案内容清单十项组织”“合并质量和进度章节”）；旧草稿章节归档，旧正文版本保留但标记“目录已变更，需复核”。',
      '目录只是草稿，必须逐章勾选“我已核对”再点“确认目录”；已确认的目录不能重新生成，需先在右上角“解除目录确认”改回草稿，避免把写好的章节冲掉。',
    ]"
  >
    <template #actions>
      <label class="demo-toggle" title="只生成 3 个代表章节，用于快速演示；默认关闭">
        <input v-model="demoMode" type="checkbox" :disabled="generating" />
        快速演示（3 章）
      </label>
      <button class="btn" :disabled="generating || regenerating || !projectId" @click="addOpen = !addOpen">＋ 新增章节</button>
      <button
        v-if="hasConfirmed"
        class="btn warn"
        :disabled="unconfirming || generating || regenerating"
        @click="unconfirmOutline"
      >
        {{ unconfirming ? '解除中…' : '解除目录确认' }}
      </button>
      <button class="btn primary" :disabled="generating || regenerating || !projectId" @click="generate">
        {{ generating ? '生成中…' : (chapters.length ? '重新生成目录' : '生成正式目录') }}
      </button>
      <button class="btn ok" :disabled="confirming || generating || regenerating || !chapters.length || !allChecked" @click="confirmOutline">
        {{ confirming ? '确认中…' : '确认目录' }}
      </button>
    </template>

    <div v-if="generating || regenerating" class="stage">{{ genStage }}</div>
    <div v-if="error" class="notice error">
      <div>{{ error }}</div>
      <div v-if="errorDetails?.suggestion" class="error-detail">建议：{{ errorDetails.suggestion }}</div>
      <div
        v-if="errorDetails?.scoring_count !== undefined || errorDetails?.contents_count !== undefined || errorDetails?.format_count !== undefined"
        class="error-detail"
      >
        已识别：评分项 {{ errorDetails.scoring_count ?? 0 }} / 内容清单 {{ errorDetails.contents_count ?? 0 }} / 格式章节 {{ errorDetails.format_count ?? 0 }}
      </div>
      <div v-if="errorDetails?.scoring_titles?.length" class="error-detail">
        评分项：{{ errorDetails.scoring_titles.join('、') }}
      </div>
      <div v-if="errorDetails?.format_titles?.length" class="error-detail">
        格式章节：{{ errorDetails.format_titles.join('、') }}
      </div>
    </div>
    <div v-if="notice" class="notice" :class="noticeKind">{{ notice }}</div>

    <div v-if="structure" class="structure-box">
      <div class="structure-head">
        <b>{{ structureSourceLine }}</b>
        <span class="muted small">{{ structureCountsLine }}</span>
        <span v-if="structure.document" class="muted small">
          {{ structure.document.title }} · 共 {{ structure.document.page_count }} 页
        </span>
      </div>
      <div v-if="schemeContents.length" class="structure-chips">
        <span v-for="c in schemeContents" :key="c.key" class="struct-chip content">
          第{{ c.order }}项 {{ c.title }}
          <em>{{ c.source_page_label || `p${c.source_page}` }}</em>
        </span>
      </div>
      <div v-if="scoringSections.length" class="structure-chips">
        <span v-for="s in scoringSections" :key="s.key" class="struct-chip scoring">
          第{{ s.order }}项 {{ s.title }}
          <em>{{ s.source_page_label || `p${s.source_page}` }}</em>
        </span>
      </div>
      <details v-if="formatSections.length" class="format-detail">
        <summary>查看投标文件格式章节（{{ formatSections.length }} 项）</summary>
        <div class="structure-chips">
          <span v-for="f in formatSections" :key="f.key" class="struct-chip format">
            {{ f.numeral }}、{{ f.title }}
            <em>{{ f.source_page_label || `p${f.source_page}` }}</em>
          </span>
        </div>
      </details>
      <div v-if="structure.extraction?.fallback" class="small muted">
        未识别到评标办法评分项或方案内容清单，本次目录回退到标准章节库/模型规划。
      </div>
    </div>

    <div class="blueprint-box">
      <div class="blueprint-head">
        <b>全篇蓝图</b>
        <span class="bp-meta">{{ blueprintSummary }}</span>
        <span v-if="activeBlueprint" class="bp-chip active">已启用</span>
        <span v-else-if="latestBlueprint" class="bp-chip">待启用</span>
        <span v-else class="bp-chip empty">未生成</span>
        <button class="btn primary small" :disabled="blueprintBusy || !projectId" @click="generateBlueprint">
          {{ blueprintBusy ? '生成中…' : (latestBlueprint ? '重新生成蓝图' : '生成全篇蓝图') }}
        </button>
        <button
          v-if="activeBlueprint"
          class="btn small"
          :disabled="blueprintBusy"
          @click="openBlueprintEditor(activeBlueprint)"
        >查看 / 编辑</button>
        <button
          v-if="latestBlueprint && latestBlueprint.status !== 'active'"
          class="btn ok small"
          :disabled="blueprintBusy"
          @click="openBlueprintEditor(latestBlueprint)"
        >查看 / 编辑</button>
        <button
          v-if="latestBlueprint && latestBlueprint.status !== 'active'"
          class="btn ok small"
          :disabled="blueprintBusy"
          @click="activateBlueprint(latestBlueprint)"
        >{{ blueprintBusy ? '启用中…' : '启用蓝图' }}</button>
      </div>
      <div v-if="activeBlueprint || latestBlueprint" class="bp-style">
        <div><b>文风基调：</b>{{ (activeBlueprint || latestBlueprint).style_basis || '（未填写）' }}</div>
        <div v-if="(activeBlueprint || latestBlueprint).global_caution" class="muted small">
          一致性注意事项：{{ (activeBlueprint || latestBlueprint).global_caution }}
        </div>
      </div>
      <div v-else class="muted small">
        生成全篇蓝图后，每章生成会统一注入文风基调、术语表、本章分工与前情摘要，降低章章自我介绍与重复。
      </div>
      <div class="bp-instruction">
        <input v-model="blueprintInstruction" placeholder="蓝图修改意见（可选），例如：统一用第三人称；第 5 章突出测绘/勘察/设计三大方案" :disabled="blueprintBusy" />
      </div>
    </div>

    <div class="consistency-box">
      <div class="consistency-head">
        <b>全篇一致性终审</b>
        <span class="bp-meta" :class="{ bad: consistencyCount }">全篇终审：{{ consistencyCount }} 个问题</span>
        <label class="demo-toggle">
          <input v-model="consistencyUseLlm" type="checkbox" :disabled="consistencyBusy" />
          附带 LLM 建议
        </label>
        <button class="btn primary small" :disabled="consistencyBusy || !chapters.length" @click="runConsistency">
          {{ consistencyBusy ? '终审中…' : '运行全篇终审' }}
        </button>
      </div>
      <div v-if="consistencyReport" class="consistency-body">
        <div class="muted small">
          检查 {{ consistencyReport.summary?.chapters_checked || 0 }} 章 ·
          重复对 {{ consistencyReport.summary?.duplicate_pairs || 0 }} ·
          术语 {{ consistencyReport.summary?.by_code?.TERM_INCONSISTENT || 0 }} ·
          缺主题 {{ consistencyReport.summary?.by_code?.TOPIC_NOT_COVERED || 0 }}
          <span v-if="consistencyReport.created_at">· {{ consistencyReport.created_at.slice(0, 19).replace('T', ' ') }}</span>
        </div>
        <div v-if="consistencyReport.issues?.length" class="consistency-list">
          <div v-for="(it, i) in consistencyReport.issues.slice(0, 12)" :key="i" class="consistency-item" :class="it.severity">
            <b>{{ it.code }}</b>
            <span>{{ it.message }}</span>
          </div>
        </div>
        <div v-else class="small muted">未发现跨章重复、术语冲突或主题缺失。</div>
      </div>
      <div v-else class="muted small">生成完全部章节后运行终审，检查跨章重复、术语一致性与多主题覆盖。</div>
    </div>

    <div class="regen-box">
      <div class="regen-head">
        <b>重新生成整个目录</b>
        <span class="muted small">输入修改意见后，重新提取招标文件结构并生成一级章节</span>
      </div>
      <textarea
        v-model="regenerateText"
        rows="3"
        placeholder="例如：按投标文件格式“勘察设计方案应包括的内容”十项组织一级章节；或“合并质量和进度章节”"
        :disabled="regenerating || generating"
      />
      <div class="regen-actions">
        <button
          class="btn primary"
          :disabled="regenerating || generating || !projectId"
          @click="regenerateOutline"
        >
          {{ regenerating ? '重新生成中…' : '按意见重新生成整个目录' }}
        </button>
        <span class="muted small">
          会归档当前草稿章节；旧正文版本保留并标记“目录已变更，需复核”。已确认目录请先解除确认。
        </span>
      </div>
    </div>

    <div v-if="addOpen" class="add-box">
      <b>新增一级章节</b>
      <div class="add-fields">
        <input v-model="newChapter.title" placeholder="章节标题（必填）" />
        <input v-model="newChapter.objective" placeholder="本章目标（可选）" />
        <input v-model.number="newChapter.target_length" type="number" min="200" max="20000" placeholder="目标字数" />
        <button class="btn primary" :disabled="addBusy || !newChapter.title.trim()" @click="addChapter">
          {{ addBusy ? '新增中…' : '保存新增' }}
        </button>
        <button class="btn" :disabled="addBusy" @click="addOpen = false">取消</button>
      </div>
    </div>

    <div v-if="coverage" class="coverage-box">
      <div class="coverage-head">
        <b>技术标评分项覆盖矩阵</b>
        <span class="coverage-text" :class="{ bad: uncovered.length }">{{ coverageText }}</span>
        <button v-if="uncovered.length" class="btn link" @click="showUncovered = !showUncovered">
          {{ showUncovered ? '收起未覆盖项' : '展开未覆盖项' }}
        </button>
      </div>
      <div class="non-tech-line">{{ nonTechLine }}</div>
      <div v-if="uncovered.length && showUncovered" class="uncovered-list">
        <div v-for="u in uncovered" :key="u.requirement_revision_id" class="uncovered-item">
          <span class="score">{{ u.score ? `${u.score} 分` : '未标分值' }}</span>
          <span class="pages">p{{ (u.source_pages || []).join('/p') || '?' }}</span>
          <div>{{ u.quote }}</div>
          <div class="muted small">要求 ID：{{ u.requirement_revision_id }}</div>
        </div>
      </div>
      <div v-else-if="uncovered.length" class="small muted coverage-hint">
        有 {{ uncovered.length }} 条技术标评分项没有被任何章节覆盖，请展开查看并补章/调整关联要求。
      </div>
      <div v-else-if="hasTechnicalCoverage" class="small coverage-ok">全部技术标评分项均已被章节覆盖；商务/报价/评标规则类不计入技术标缺章。</div>
      <div v-else class="small coverage-hint">未识别到技术标评分项，覆盖率不可用；“0/0”不代表全部通过。</div>
      <details v-if="nonTechTotal" class="non-tech-detail">
        <summary>查看商务/报价/评标规则条目（{{ nonTechTotal }} 条，不要求技术章节覆盖）</summary>
        <div v-for="g in nonTechCoverage" :key="g.key" class="non-tech-group">
          <b>{{ g.label }}（{{ g.count }} 条）</b>
          <div v-for="it in g.items" :key="it.requirement_revision_id" class="non-tech-item">
            <span v-if="it.score" class="score">{{ it.score }} 分</span>
            <span>{{ it.quote }}</span>
          </div>
          <div v-if="!g.items.length" class="muted small">无</div>
        </div>
      </details>
    </div>

    <div v-if="warnings.length" class="warn-box">
      <b>生成提示</b>
      <ul><li v-for="(w, i) in warnings" :key="i">{{ w }}</li></ul>
    </div>

    <div v-if="chapters.length" class="summary">
      <span>共 <b>{{ chapters.length }}</b> 章（一级 {{ level1Count }}）</span>
      <span>关联要求 <b>{{ totalRequirements }}</b> 条</span>
      <span>待确认章节 <b>{{ draftCount }}</b></span>
      <span class="muted">当前项目：{{ project?.name || projectId }}</span>
    </div>

    <div v-if="chapters.length" class="tree-box">
      <div class="tree-head"><b>目录树（一级 → 二级）</b><span class="muted small">来源标签显示每章依据</span></div>
      <ol class="tree-list">
        <li v-for="root in rootChapters" :key="root.id" class="tree-root">
          <div class="tree-row root">
            <span class="tree-title">{{ chapterNo[root.id] }}. {{ root.title }}</span>
            <span v-if="root.source" class="chapter-source">{{ root.source }}</span>
          </div>
          <ul v-if="childrenOf(root).length" class="tree-children">
            <li v-for="child in childrenOf(root)" :key="child.id" class="tree-row child">
              <span class="tree-title">{{ chapterNo[child.id] }} {{ child.title }}</span>
              <span v-if="child.source" class="chapter-source">{{ child.source }}</span>
            </li>
          </ul>
        </li>
      </ol>
    </div>

    <div v-if="loading" class="empty">加载中…</div>
    <div v-else-if="!chapters.length" class="empty">
      <p>还没有目录。</p>
      <p class="muted">点击右上角“生成正式目录”，系统会读取评分项、强制目录要求与标准章节库，调用模型规划 8~15 个一级章节。</p>
    </div>

    <div v-else class="chapter-grid">
      <article
        v-for="ch in orderedChapters"
        :key="ch.id"
        class="chapter-card"
        :class="[ch.status, { child: ch.level > 1 }]"
      >
        <div class="card-head">
          <span class="order">
            {{ ch.level === 1 ? `第 ${chapterNo[ch.id]} 章` : `${chapterNo[ch.id]} 二级章节` }}
          </span>
          <span class="badge" :class="ch.status">{{ statusLabel(ch.status) }}</span>
        </div>
        <div v-if="ch.source" class="chapter-source card-source">来源：{{ ch.source }}</div>
        <label class="field">
          <span>标题</span>
          <input v-model="ch.title" :disabled="ch.status === 'frozen'" @blur="saveChapter(ch)" />
        </label>
        <label class="field">
          <span>本章目标</span>
          <textarea v-model="ch.objective" rows="2" :disabled="ch.status === 'frozen'" @blur="saveChapter(ch)" />
        </label>
        <div class="row">
          <label class="field small">
            <span>目标字数</span>
            <input v-model.number="ch.target_length" type="number" min="200" max="20000" @blur="saveChapter(ch)" />
          </label>
          <div class="stat">
            <span class="muted">关联要求</span>
            <b>{{ ch.requirement_count }} 条</b>
          </div>
          <div class="stat">
            <span class="muted">最新正文</span>
            <b v-if="ch.latest_revision">v{{ ch.latest_revision.revision }} · {{ sourceLabel(ch.latest_revision.source_state) }}</b>
            <b v-else class="muted">未生成</b>
          </div>
        </div>
        <div v-if="ch.latest_revision?.needs_recheck" class="amber-note">
          目录已改，正文需复核（v{{ ch.latest_revision.revision }} 保留）
        </div>
        <details class="replan">
          <summary>修改意见 / 按意见重做本章目录</summary>
          <textarea
            v-model="replanText[ch.id]"
            rows="2"
            placeholder="例如：把重点难点单独拆成一章，并关联质量评分项"
          />
          <button class="btn primary small" :disabled="replanBusy === ch.id" @click="replanChapter(ch)">
            {{ replanBusy === ch.id ? '重做中…' : '按意见重做本章目录' }}
          </button>
        </details>
        <div v-if="replanInfo[ch.id]" class="replan-note">
          已按意见重做。旧标题：{{ replanInfo[ch.id].oldTitle }}
          <span v-if="replanInfo[ch.id].bodyNeedsRecheck" class="amber-text">· 正文需复核</span>
        </div>
        <div class="card-foot">
          <div class="move-ops">
            <button class="btn tiny" :disabled="movingId === ch.id || !canMove(ch, -1)" @click="moveChapter(ch, -1)">↑ 上移</button>
            <button class="btn tiny" :disabled="movingId === ch.id || !canMove(ch, 1)" @click="moveChapter(ch, 1)">↓ 下移</button>
            <button
              v-if="ch.status === 'draft'"
              class="btn tiny danger"
              :disabled="movingId === ch.id"
              @click="deleteChapter(ch)"
            >删除</button>
          </div>
          <label v-if="ch.status === 'draft'" class="check">
            <input type="checkbox" :checked="checked.has(ch.id)" @change="toggleCheck(ch.id)" />
            我已核对本章
          </label>
          <span v-else class="confirmed-note">本章已人工确认</span>
          <span v-if="savingId === ch.id" class="muted small">保存中…</span>
          <button class="btn link" @click="selectChapter(ch.id)">编写正文 →</button>
        </div>
      </article>
    </div>

    <div v-if="chapters.length" class="confirm-bar">
      <span>已核对 {{ chapters.filter((c) => c.status === 'confirmed' || checked.has(c.id)).length }} / {{ chapters.length }} 章</span>
      <button class="btn ok" :disabled="confirming || generating || !chapters.length || !allChecked" @click="confirmOutline">确认目录</button>
      <span class="muted small">确认后禁止重新生成；重新生成只归档旧草稿目录，不删除已有正文版本。</span>
    </div>

    <div class="basis-note">
      <b>目录依据 = 评分表 ∪ 编制大纲。</b>
      评分表指评标办法 2.2.4(2) 的评分项；编制大纲指投标文件格式里的“勘察设计方案应包括的内容”清单。
      有清单时按清单原文标题和顺序建一级章节；评分项里未被清单覆盖的、以及投标文件格式要求但清单没有的章节，才会追加，避免重复建章。
    </div>

    <div v-if="blueprintOpen && blueprintEdit" class="modal-mask" @click.self="blueprintOpen = false">
      <div class="modal">
        <div class="modal-head">
          <b>全篇蓝图 v{{ blueprintEdit.version }}（{{ blueprintEdit.status === 'active' ? '已启用' : '草稿' }}）</b>
          <button class="btn small" @click="blueprintOpen = false">关闭</button>
        </div>
        <div class="modal-body">
          <label class="bp-field">
            <span>文风基调（3~5 句）</span>
            <textarea v-model="blueprintEdit.style_basis" rows="3" />
          </label>
          <label class="bp-field">
            <span>全篇一致性注意事项</span>
            <textarea v-model="blueprintEdit.global_caution" rows="2" />
          </label>
          <div class="bp-section">
            <div class="bp-section-head">
              <b>统一术语（{{ blueprintEdit.terminology.length }} 条）</b>
              <button class="btn tiny" @click="addTerm">＋ 术语</button>
            </div>
            <div v-for="(term, i) in blueprintEdit.terminology" :key="i" class="term-row">
              <input v-model="term.term" placeholder="术语" />
              <input v-model="term.definition" placeholder="定义" />
              <input v-model="term.usage" placeholder="用法（如：全篇统一用 X，不写 Y）" />
            </div>
          </div>
          <div class="bp-section">
            <div class="bp-section-head"><b>各章分工与要点（{{ blueprintEdit.chapters.length }} 章）</b></div>
            <div v-for="chapter in blueprintEdit.chapters" :key="chapter.order" class="bp-chapter">
              <div class="bp-chapter-title">{{ chapter.order }}. {{ chapter.title }}</div>
              <label class="bp-field">
                <span>本章分工</span>
                <textarea v-model="chapter.role" rows="2" />
              </label>
              <label class="bp-field">
                <span>写作要点（每行一条）</span>
                <textarea
                  :value="(chapter.key_points || []).join('\n')"
                  rows="3"
                  @input="chapter.key_points = $event.target.value.split('\n').filter((x) => x.trim())"
                />
              </label>
              <button class="btn tiny" @click="addKeyPoint(chapter)">＋ 要点</button>
              <label class="bp-field">
                <span>与下一章衔接</span>
                <input v-model="chapter.bridge_to_next" />
              </label>
            </div>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn primary" :disabled="blueprintSaving" @click="saveBlueprint">
            {{ blueprintSaving ? '保存中…' : '保存为同版本修订' }}
          </button>
          <button
            v-if="blueprintEdit.status !== 'active'"
            class="btn ok"
            :disabled="blueprintBusy"
            @click="activateBlueprint({ id: blueprintEdit.id })"
          >启用此蓝图</button>
          <span class="muted small">启用后，后续章节生成会统一注入该蓝图；历史正文版本不受影响。</span>
        </div>
      </div>
    </div>
  </PageShell>
</template>

<style scoped>
.btn { padding: 7px 16px; border: 0; border-radius: 8px; cursor: pointer; background: #5b6b7c; color: #fff; font-size: 13px; }
.btn.primary { background: #176b87; }
.btn.ok { background: #168b82; }
.btn.warn { background: #a86508; }
.btn.link { background: none; color: #176b87; padding: 0; }
.btn.small { padding: 5px 12px; font-size: 12px; }
.btn.tiny { padding: 3px 9px; font-size: 11px; }
.btn.danger { background: #a8071a; }
.btn[disabled] { background: #9aa5b1; cursor: not-allowed; }
.demo-toggle { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: #526d79; cursor: pointer; }
.stage { background: #eef4fb; border: 1px solid #d5e3f2; color: #176b87; border-radius: 8px; padding: 9px 14px; margin-bottom: 12px; font-size: 13px; }
.notice { background: #eef8f2; color: #1c5c3c; border-radius: 8px; padding: 8px 12px; margin-bottom: 12px; font-size: 13px; }
.notice.error { background: #fdecea; color: #a8071a; }
.notice.warn { background: #fff6e8; color: #81540e; }
.error-detail { margin-top: 5px; font-size: 12px; line-height: 1.6; color: #7a1016; }
.regen-box { background: #fff; border: 1px solid #cfe3ef; border-radius: 12px; padding: 13px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.regen-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 12px; margin-bottom: 8px; }
.regen-head b { color: #176b87; }
.regen-box textarea { width: 100%; box-sizing: border-box; border: 1px solid #c8d6dc; border-radius: 7px; padding: 8px 10px; font-family: inherit; font-size: 13px; color: #193448; resize: vertical; }
.regen-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 8px; }
.add-box { background: #fff; border: 1px solid #dce7eb; border-radius: 10px; padding: 12px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.add-fields { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.add-fields input { border: 1px solid #c8d6dc; border-radius: 7px; padding: 7px 9px; font-size: 13px; min-width: 180px; }
.coverage-box { background: #fff; border: 1px solid #dce7eb; border-radius: 10px; padding: 11px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.coverage-head { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; }
.coverage-text { color: #168b82; font-weight: 600; }
.coverage-text.bad { color: #a8071a; }
.non-tech-line { margin-top: 5px; color: #6d8290; font-size: 12px; }
.coverage-hint { margin-top: 7px; }
.coverage-ok { margin-top: 7px; color: #168b82; }
.non-tech-detail { margin-top: 8px; border-top: 1px dashed #dce7eb; padding-top: 7px; font-size: 12px; color: #526d79; }
.non-tech-detail summary { cursor: pointer; color: #176b87; }
.non-tech-group { margin-top: 7px; }
.non-tech-group b { color: #33484f; }
.non-tech-item { margin-top: 3px; line-height: 1.6; color: #526d79; }
.non-tech-item .score { color: #81540e; font-weight: 600; margin-right: 6px; }
.uncovered-list { margin-top: 9px; border-top: 1px dashed #f0b8b2; padding-top: 8px; }
.uncovered-item { background: #fdecea; border-radius: 7px; padding: 7px 10px; margin-bottom: 6px; color: #7a1016; line-height: 1.65; }
.uncovered-item .score { color: #a8071a; font-weight: 700; margin-right: 8px; }
.uncovered-item .pages { color: #a8071a; margin-right: 8px; font-size: 11px; }
.warn-box { background: #fff6e8; border: 1px solid #f2dfbd; color: #81540e; border-radius: 10px; padding: 10px 16px; margin-bottom: 14px; font-size: 13px; }
.warn-box ul { margin: 6px 0 0; padding-left: 20px; line-height: 1.7; }
.summary { display: flex; flex-wrap: wrap; gap: 18px; align-items: center; background: #fff; border: 1px solid #dce7eb; border-radius: 10px; padding: 11px 16px; margin-bottom: 14px; font-size: 13px; color: #193448; }
.summary b { color: #176b87; }
.muted { color: #6d8290; }
.small { font-size: 12px; }
.empty { background: #fff; border: 1px dashed #cfe0e5; border-radius: 12px; padding: 44px 20px; text-align: center; color: #526d79; }
.empty p { margin: 4px 0; }
.chapter-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.chapter-card { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.chapter-card.confirmed { border-top: 3px solid #168b82; }
.chapter-card.child { margin-left: 22px; border-left: 3px solid #cfe3ef; background: #fbfdfe; }
.card-head { display: flex; justify-content: space-between; align-items: center; }
.order { font-size: 12px; color: #6d8290; letter-spacing: .04em; }
.badge { font-size: 11px; border-radius: 10px; padding: 2px 9px; background: #eef4fb; color: #176b87; }
.badge.confirmed { background: #e6f5f0; color: #168b82; }
.badge.frozen { background: #f1eff8; color: #6b4fa0; }
.amber-note { background: #fff6e8; color: #81540e; border-radius: 7px; padding: 6px 9px; font-size: 12px; }
.amber-text { color: #81540e; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #526d79; }
.field input, .field textarea { border: 1px solid #c8d6dc; border-radius: 7px; padding: 7px 9px; font-size: 13px; color: #193448; background: #fbfdfe; font-family: inherit; resize: vertical; }
.field input:focus, .field textarea:focus { outline: 2px solid #b7dbe2; background: #fff; }
.field.small input { width: 110px; }
.row { display: flex; align-items: flex-end; gap: 16px; flex-wrap: wrap; }
.stat { display: flex; flex-direction: column; gap: 2px; font-size: 12px; }
.stat b { font-size: 13px; color: #193448; font-weight: 600; }
.replan { border-top: 1px dashed #e3ebee; padding-top: 7px; font-size: 12px; color: #526d79; }
.replan summary { cursor: pointer; color: #176b87; }
.replan textarea { width: 100%; margin: 7px 0; border: 1px solid #c8d6dc; border-radius: 7px; padding: 7px 9px; font-family: inherit; font-size: 12px; resize: vertical; }
.replan-note { background: #eef8f2; color: #1c5c3c; border-radius: 7px; padding: 6px 9px; font-size: 12px; line-height: 1.55; }
.card-foot { margin-top: auto; padding-top: 8px; border-top: 1px solid #edf3f5; display: flex; align-items: center; gap: 9px; flex-wrap: wrap; font-size: 12px; }
.move-ops { display: flex; gap: 4px; }
.check { display: flex; align-items: flex-start; gap: 6px; color: #33484f; line-height: 1.5; cursor: pointer; }
.check input { margin-top: 2px; }
.confirmed-note { color: #168b82; }
.card-foot .btn.link { margin-left: auto; }
.confirm-bar { margin-top: 16px; background: #fff; border: 1px solid #dce7eb; border-radius: 10px; padding: 12px 16px; display: flex; align-items: center; gap: 16px; font-size: 13px; }
.basis-note { margin-top: 14px; background: #f4f8fa; border: 1px dashed #cfe3ef; border-radius: 10px; padding: 11px 16px; font-size: 12.5px; line-height: 1.75; color: #526d79; }
.basis-note b { color: #176b87; }
.structure-box { background: #fff; border: 1px solid #cfe3ef; border-radius: 12px; padding: 13px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.structure-head { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; }
.structure-head b { color: #176b87; }
.structure-chips { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 9px; }
.struct-chip { display: inline-flex; align-items: center; gap: 6px; border-radius: 999px; padding: 4px 10px; font-size: 12px; line-height: 1.5; }
.struct-chip.scoring { background: #eef4fb; color: #176b87; border: 1px solid #cfe3ef; }
.struct-chip.content { background: #f3f0fb; color: #4b3c82; border: 1px solid #ddd5f0; }
.struct-chip.format { background: #eef8f2; color: #1c5c3c; border: 1px solid #c8e8df; }
.struct-chip em { font-style: normal; color: #6d8290; font-size: 11px; }
.format-detail { margin-top: 9px; border-top: 1px dashed #dce7eb; padding-top: 7px; }
.format-detail summary { cursor: pointer; color: #176b87; font-size: 12px; }
.chapter-source { font-size: 11.5px; color: #52708c; line-height: 1.5; background: #f4f8fa; border-radius: 6px; padding: 3px 8px; }
.card-source { margin-top: -2px; }
.tree-box { background: #fff; border: 1px solid #dce7eb; border-radius: 10px; padding: 12px 16px; margin-bottom: 14px; font-size: 13px; color: #193448; }
.tree-head { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; }
.tree-head b { color: #15344d; }
.tree-list { list-style: none; margin: 0; padding: 0; }
.tree-root { margin-bottom: 8px; }
.tree-row { display: flex; align-items: baseline; gap: 10px; padding: 3px 0; line-height: 1.6; }
.tree-row.root .tree-title { font-weight: 600; color: #15344d; }
.tree-children { list-style: none; margin: 2px 0 0 20px; padding: 0 0 0 12px; border-left: 2px solid #e3f0f4; }
.tree-row.child .tree-title { color: #3c5563; }
.tree-row.child .tree-title::before { content: "↳ "; color: #7fa9b8; }
.blueprint-box, .consistency-box { background: #fff; border: 1px solid #d5e3f2; border-radius: 12px; padding: 12px 16px; margin-bottom: 12px; font-size: 13px; color: #193448; }
.blueprint-head, .consistency-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.blueprint-head b, .consistency-head b { color: #176b87; }
.bp-meta { color: #526d79; font-size: 12px; }
.bp-meta.bad { color: #a8071a; font-weight: 600; }
.bp-chip { border-radius: 999px; padding: 1px 8px; font-size: 11px; background: #fff6e8; color: #81540e; }
.bp-chip.active { background: #e6f5f0; color: #168b82; }
.bp-chip.empty { background: #f1f4f6; color: #6d8290; }
.bp-style { margin-top: 8px; line-height: 1.7; background: #f7fbfc; border-radius: 8px; padding: 8px 10px; }
.bp-instruction { margin-top: 8px; }
.bp-instruction input { width: 100%; box-sizing: border-box; border: 1px solid #d5e3f2; border-radius: 7px; padding: 6px 9px; font-size: 12px; font-family: inherit; color: #193448; }
.consistency-body { margin-top: 9px; }
.consistency-list { margin-top: 7px; display: grid; gap: 5px; }
.consistency-item { border-left: 3px solid #a8071a; background: #fff8f7; border-radius: 5px; padding: 5px 8px; font-size: 12px; line-height: 1.55; }
.consistency-item.info { border-left-color: #176b87; background: #f4f8fa; }
.consistency-item b { color: #a8071a; margin-right: 6px; font-size: 10.5px; }
.consistency-item.info b { color: #176b87; }
.modal-mask { position: fixed; inset: 0; background: rgba(12, 32, 48, .45); display: flex; align-items: center; justify-content: center; z-index: 90; padding: 20px; }
.modal { background: #fff; border-radius: 14px; width: min(980px, 96vw); max-height: 90vh; display: flex; flex-direction: column; box-shadow: 0 18px 50px rgba(0, 0, 0, .25); }
.modal-head { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; border-bottom: 1px solid #edf3f5; color: #15344d; }
.modal-body { padding: 14px 18px; overflow: auto; }
.modal-foot { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 12px 18px; border-top: 1px solid #edf3f5; }
.bp-field { display: block; margin-bottom: 10px; }
.bp-field span { display: block; font-size: 12px; color: #526d79; margin-bottom: 4px; }
.bp-field textarea, .bp-field input, .term-row input { width: 100%; box-sizing: border-box; border: 1px solid #c8d6dc; border-radius: 7px; padding: 6px 9px; font-family: inherit; font-size: 12.5px; color: #193448; background: #fbfdfe; }
.bp-section { margin: 12px 0; border-top: 1px dashed #dce7eb; padding-top: 10px; }
.bp-section-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; color: #15344d; }
.term-row { display: grid; grid-template-columns: 1fr 1.4fr 2fr; gap: 6px; margin-bottom: 6px; }
.bp-chapter { border: 1px solid #edf3f5; border-radius: 9px; padding: 9px 11px; margin-bottom: 9px; background: #fbfdfe; }
.bp-chapter-title { font-weight: 600; color: #15344d; margin-bottom: 7px; }
@media (max-width: 1180px) { .chapter-grid { grid-template-columns: 1fr; } .chapter-card.child { margin-left: 0; } .term-row { grid-template-columns: 1fr; } }
</style>
