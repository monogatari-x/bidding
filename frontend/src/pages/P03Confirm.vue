<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
import ApiState from '../components/ApiState.vue'
import ReextractBox from '../components/ReextractBox.vue'
import ProcessingProgress from '../components/ProcessingProgress.vue'
import { apiFetch } from '../api/client'

const route = useRoute()
const session = useSessionStore()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
// 路由里的 package 槽位在 POC 约定为项目 UUID（便于直连验证）；占位符/空值回退到会话项目
const projectId = computed(() => {
  const direct = String(route.params.projectId || '')
  if (UUID_RE.test(direct)) return direct
  const p = String(route.params.packageId || '')
  if (UUID_RE.test(p)) return p
  return session.projectId || ''
})

const CATS = [
  ['all', '全部'], ['scoring', '评分项'], ['rejection', '否决/废标'], ['eligibility', '资格条件'],
  ['format', '格式要求'], ['service', '服务/技术'], ['deliverable', '成果交付'],
  ['schedule', '进度/工期'], ['personnel', '人员'], ['other', '其他'],
]
const CAT_NAME = Object.fromEntries(CATS)

const items = ref([])
const loading = ref(false)
const error = ref('')
const filterCat = ref('all')
const filterStatus = ref('all')  // 默认显示全部：确认/驳回后仍可回看
const busyId = ref('')
const reextractBusy = ref('')
const reextractOld = ref({})
const notice = ref('')
const noticeKind = ref('ok')
const rejectFor = ref(null) // 正在驳回的条目
const rejectKind = ref('requirement')
const rejectReason = ref('')
// 批量确认：勾选集合（按页签分开；只允许 candidate）
const selReq = ref(new Set())
const selFact = ref(new Set())
const batchBusy = ref(false)
// D6 精简视图：默认按“组”展示；所有原始条目仍可取到、可展开、可逐条确认
const compactReq = ref(null)
const showRaw = ref(false)
const expandedGroups = ref(new Set())
const expandedIgnored = ref(false)
// D7 按章节核对（默认）：sections 接口返回的节分组；所有条目都保留
const viewMode = ref('sections') // sections / items / critical
const sectionData = ref(null)
const expandedSections = ref(new Set())

// 事实页签
const activeTab = ref('requirements')
const facts = ref([])
const factsCompact = ref(null)
const showRawFacts = ref(false)
const factsLoading = ref(false)
const factsError = ref('')
const factScope = ref('all') // all / common / lot
const factStatus = ref('all')
const lots = ref([])
const FACT_NAMES = {
  bid_deadline: '投标截止时间', service_duration: '服务期限/工期', bid_validity: '投标有效期',
  bid_bond_amount: '投标保证金', tender_no: '项目/招标编号', quality_standard: '质量标准', project_scale: '工程规模',
  contract_scope: '合同工作范围', service_stage_scope: '服务阶段', river_length: '治理河长',
  dredging_length: '疏浚长度', embankment_length: '堤防长度', foundation_reinforcement: '基础加固长度', bank_protection: '护岸长度',
}
const CONDITION_NAMES = {
  start_event: '起算', stage: '阶段', condition: '条件',
  phase: '阶段',
  frequency: '频率', vertical_datum: '高程基准', station: '位置',
}
const currentLot = computed(() => lots.value.find((l) => l.code === session.lotCode) || null)

// 左侧原文
const pageText = ref('')
const pageNo = ref(1)
const totalPages = ref(0)
const highlight = ref('')

const stats = computed(() => {
  const by = {}
  for (const it of items.value) by[it.category] = (by[it.category] || 0) + 1
  const confirmed = items.value.filter((i) => i.status === 'confirmed').length
  const rejected = items.value.filter((i) => i.status === 'rejected').length
  return { by, confirmed, rejected, total: items.value.length }
})
const shown = computed(() =>
  items.value.filter(
    (i) =>
      (filterCat.value === 'all' || i.category === filterCat.value) &&
      (filterStatus.value === 'all' || i.status === filterStatus.value),
  ),
)

const factStats = computed(() => {
  const confirmed = facts.value.filter((i) => i.status === 'confirmed').length
  const rejected = facts.value.filter((i) => i.status === 'rejected').length
  const conflict = facts.value.filter((i) => i.status === 'conflict').length
  const gap = facts.value.filter((i) => i.status === 'gap').length
  return { total: facts.value.length, confirmed, rejected, conflict, gap }
})
const factShown = computed(() =>
  facts.value.filter((i) => factStatus.value === 'all' || i.status === factStatus.value),
)

// 批量确认：只对当前筛选下仍为 candidate 的卡片生效
const shownCandidates = computed(() => shown.value.filter((i) => i.status === 'candidate'))
const factShownCandidates = computed(() => factShown.value.filter((i) => i.status === 'candidate'))
const selReqCount = computed(() => shownCandidates.value.filter((i) => selReq.value.has(i.id)).length)
const selFactCount = computed(() => factShownCandidates.value.filter((i) => selFact.value.has(i.id)).length)
const allReqSelected = computed(
  () => shownCandidates.value.length > 0 && shownCandidates.value.every((i) => selReq.value.has(i.id)),
)
const allFactSelected = computed(
  () => factShownCandidates.value.length > 0 && factShownCandidates.value.every((i) => selFact.value.has(i.id)),
)

// ---- 精简视图（D6）：组只是展示层合并；成员一律可展开、可逐条确认 ----
const itemById = computed(() => Object.fromEntries(items.value.map((i) => [i.id, i])))
const liveMain = (g) => itemById.value[g.main.id] || g.main
const groupMembers = (g) =>
  [...g.merged_ids, ...g.child_ids].map((id) => itemById.value[id]).filter(Boolean)
const allGroupMembers = (g) => [liveMain(g), ...groupMembers(g)]
const groupCandidates = (g) => allGroupMembers(g).filter((m) => m.status === 'candidate')
const shownGroups = computed(() => {
  const groups = compactReq.value?.groups || []
  return groups.filter((g) => {
    if (filterCat.value !== 'all' && g.category !== filterCat.value) return false
    if (filterStatus.value === 'all') return true
    return allGroupMembers(g).some((m) => m.status === filterStatus.value)
  })
})
const ignoredItems = computed(() => {
  const ids = compactReq.value?.ignored_ids || []
  return ids.map((id) => itemById.value[id]).filter(Boolean)
})
const shownIgnored = computed(() =>
  ignoredItems.value.filter(
    (i) =>
      (filterCat.value === 'all' || i.category === filterCat.value) &&
      (filterStatus.value === 'all' || i.status === filterStatus.value),
  ),
)
function groupStatus(g) {
  const members = allGroupMembers(g)
  const confirmed = members.filter((m) => m.status === 'confirmed').length
  if (confirmed === members.length) return 'confirmed'
  if (members.some((m) => m.status === 'rejected')) return 'rejected'
  return confirmed > 0 ? 'partial' : ''
}
function toggleGroup(key) {
  const next = new Set(expandedGroups.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedGroups.value = next
}
async function confirmGroup(g) {
  const ids = groupCandidates(g).map((m) => m.id)
  if (!ids.length || batchBusy.value) return
  batchBusy.value = true
  try {
    const r = await apiFetch('/api/v1/requirements/batch-confirm', {
      method: 'POST', body: JSON.stringify({ ids }),
      headers: { 'Content-Type': 'application/json' },
    })
    const done = new Set(r.confirmed_ids || ids)
    for (const it of items.value) {
      if (done.has(it.id)) { it.status = 'confirmed'; it.needs_recheck = false }
    }
    setNotice(`已确认本组 ${r.confirmed} 条${r.skipped ? `，跳过 ${r.skipped} 条` : ''}`)
  } catch (e) {
    setNotice(`确认本组失败 ${e.code}：${e.message}`, 'error')
  } finally { batchBusy.value = false }
}

// 事实分组（同 key 只显示一条主条，值不同标冲突）
const factGroups = computed(() => factsCompact.value?.groups || [])
const factGroupMembers = (g) => g.ids.map((id) => facts.value.find((f) => f.id === id)).filter(Boolean)
const factLiveMain = (g) => facts.value.find((f) => f.id === g.main.id) || g.main
const factGroupCandidates = (g) => factGroupMembers(g).filter((f) => f.status === 'candidate')
// ---- D7 按章节核对 ----
const criticalOnly = computed(() => viewMode.value === 'critical')
function isCritical(it) {
  return !!(it.is_disqualifying || it.category === 'scoring' || (it.category === 'eligibility' && it.mandatory))
}
const sectionAllItems = (s) => (s.items || []).map((it) => itemById.value[it.id] || it)
const sectionPendingCount = (s) => sectionAllItems(s).filter((it) => it.status === 'candidate').length
const sectionLiveItems = (s) =>
  sectionAllItems(s)
    .filter((it) => {
      if (criticalOnly.value && !isCritical(it)) return false
      if (filterCat.value !== 'all' && it.category !== filterCat.value) return false
      if (filterStatus.value !== 'all' && it.status !== filterStatus.value) return false
      return true
    })
const shownSections = computed(() => {
  if (!sectionData.value) return []
  return sectionData.value.sections.filter((s) => {
    if (criticalOnly.value && !s.critical_count) return false
    return sectionLiveItems(s).length > 0
  })
})
const visibleCount = computed(() => {
  if (viewMode.value === 'items') return shown.value.length
  return shownSections.value.reduce((n, s) => n + sectionLiveItems(s).length, 0)
})
const sectionCandidates = (s) => sectionLiveItems(s).filter((it) => it.status === 'candidate')
const sectionStatus = (s) => {
  const list = sectionAllItems(s)
  const confirmed = list.filter((it) => it.status === 'confirmed').length
  if (list.length && confirmed === list.length) return 'confirmed'
  if (list.some((it) => it.status === 'rejected')) return 'rejected'
  return confirmed > 0 ? 'partial' : ''
}
const sectionLabel = (s) =>
  s.section_title || (s.chapter === '未分章' ? '未分节（无来源页或识别不到章节）' : '本章其他条款')
function toggleSection(key) {
  const next = new Set(expandedSections.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedSections.value = next
}
async function confirmSection(s) {
  const ids = sectionCandidates(s).map((it) => it.id)
  if (!ids.length || batchBusy.value) return
  // 一次可能确认几十条：必须让用户明确知道条数与影响，不能一点就生效
  const title = s.section_title ? `${s.chapter || ''} ${s.section_title}`.trim() : (s.chapter || '本节')
  if (!window.confirm(`将确认「${title}」下 ${ids.length} 条待确认要求。\n确认后这些条目会标记为已确认，仍可在列表中回看或逐条驳回。\n继续？`)) return
  batchBusy.value = true
  try {
    const r = await apiFetch('/api/v1/requirements/batch-confirm', {
      method: 'POST', body: JSON.stringify({ ids }),
      headers: { 'Content-Type': 'application/json' },
    })
    const done = new Set(r.confirmed_ids || ids)
    for (const it of items.value) {
      if (done.has(it.id)) { it.status = 'confirmed'; it.needs_recheck = false }
    }
    setNotice(`已确认本节 ${r.confirmed} 条${r.skipped ? `，跳过 ${r.skipped} 条` : ''}`)
  } catch (e) {
    setNotice(`确认本节失败 ${e.code}：${e.message}`, 'error')
  } finally { batchBusy.value = false }
}

async function confirmFactGroup(g) {
  const ids = factGroupCandidates(g).map((f) => f.id)
  if (!ids.length || batchBusy.value) return
  batchBusy.value = true
  try {
    const r = await apiFetch('/api/v1/facts/batch-confirm', {
      method: 'POST', body: JSON.stringify({ ids }),
      headers: { 'Content-Type': 'application/json' },
    })
    const done = new Set(r.confirmed_ids || ids)
    for (const f of facts.value) {
      if (done.has(f.id)) { f.status = 'confirmed'; f.needs_recheck = false }
    }
    setNotice(`已确认本组事实 ${r.confirmed} 条${r.skipped ? `，跳过 ${r.skipped} 条` : ''}`)
  } catch (e) {
    setNotice(`确认本组事实失败 ${e.code}：${e.message}`, 'error')
  } finally { batchBusy.value = false }
}

function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}

function toggleSel(kind, id, checked) {
  const target = kind === 'requirement' ? selReq : selFact
  const next = new Set(target.value)
  if (checked) next.add(id)
  else next.delete(id)
  target.value = next
}

function toggleAll(kind) {
  const list = kind === 'requirement' ? shownCandidates.value : factShownCandidates.value
  const target = kind === 'requirement' ? selReq : selFact
  const all = list.length > 0 && list.every((i) => target.value.has(i.id))
  target.value = all ? new Set() : new Set(list.map((i) => i.id))
}

async function batchConfirm(kind) {
  const list = kind === 'requirement' ? shownCandidates.value : factShownCandidates.value
  const sel = kind === 'requirement' ? selReq.value : selFact.value
  const ids = list.filter((i) => sel.has(i.id)).map((i) => i.id)
  if (!ids.length) return
  batchBusy.value = true
  try {
    const path = kind === 'requirement' ? 'requirements' : 'facts'
    const r = await apiFetch(`/api/v1/${path}/batch-confirm`, {
      method: 'POST',
      body: JSON.stringify({ ids }),
      headers: { 'Content-Type': 'application/json' },
    })
    const done = new Set(r.confirmed_ids || ids)
    for (const it of kind === 'requirement' ? items.value : facts.value) {
      if (done.has(it.id)) it.status = 'confirmed'
    }
    if (kind === 'requirement') selReq.value = new Set()
    else selFact.value = new Set()
    setNotice(
      `已确认 ${r.confirmed} 条${r.skipped ? `，跳过 ${r.skipped} 条` : ''}`,
      r.confirmed ? 'ok' : 'warn',
    )
    // “全部状态”下以后端为准重新拉取；停在“待确认”筛选时保留卡片在本页变绿，避免刚确认就消失
    if (kind === 'requirement') {
      if (filterStatus.value !== 'candidate') await refresh()
    } else if (factStatus.value !== 'candidate') {
      await refreshFacts()
    }
  } catch (e) {
    setNotice(`批量确认失败 ${e.code}：${e.message}`, 'error')
  } finally {
    batchBusy.value = false
  }
}

async function refresh() {
  loading.value = true; error.value = ''
  try {
    // 当前标段存在时按标段过滤：后端返回“公共 + 本标段”，不返回其他标段专有条目
    const lotQ = currentLot.value ? `&lot_id=${currentLot.value.id}` : ''
    const base = `/api/v1/projects/${projectId.value}/requirements`
    const [data, sections] = await Promise.all([
      apiFetch(`${base}?view=compact${lotQ}`),
      apiFetch(`${base}?view=sections${lotQ}`),
    ])
    compactReq.value = data
    sectionData.value = sections
    // compact.items 是完整现行条目，用于统计、筛选、展开与逐条确认（不是“已确认”）
    items.value = data.items
    if (items.value.length && items.value.some((i) => i.source_pages?.length)) {
      totalPages.value = Math.max(...items.value.flatMap((i) => i.source_pages || []))
    }
  } catch (e) { error.value = `${e.code}：${e.message}` } finally { loading.value = false }
}

async function refreshFacts() {
  if (!projectId.value) return
  factsLoading.value = true; factsError.value = ''
  try {
    const params = new URLSearchParams()
    if (factStatus.value !== 'all') params.set('status', factStatus.value)
    if (factScope.value === 'common') params.set('scope_type', 'project_common')
    if (factScope.value === 'lot') {
      if (currentLot.value) params.set('lot_id', currentLot.value.id)
      else params.set('scope_type', 'project_common') // 无标段时退化为公共事实
    }
    params.set('view', 'compact')
    const qs = params.toString()
    const data = await apiFetch(`/api/v1/projects/${projectId.value}/facts?${qs}`)
    factsCompact.value = data
    facts.value = data.items
    const pages = facts.value.flatMap((i) => i.source_pages || [])
    if (pages.length) totalPages.value = Math.max(totalPages.value, ...pages)
  } catch (e) { factsError.value = `${e.code}：${e.message}` } finally { factsLoading.value = false }
}

async function loadLots() {
  if (!projectId.value) return
  try { lots.value = await apiFetch(`/api/v1/projects/${projectId.value}/lots`) } catch { /* 标段加载失败不阻断要求页签 */ }
}

function switchTab(tab) {
  activeTab.value = tab
  if (tab === 'facts') refreshFacts()
}
onMounted(async () => { await loadLots(); refresh(); refreshFacts() })
// 顶部切换标段后，要求/事实列表按新标段重载（AC-04）
watch(() => session.lotCode, () => { refresh(); if (activeTab.value === 'facts') refreshFacts() })

async function loadPage(n, versionId) {
  pageNo.value = n
  try {
    const v = versionId ? `&version_id=${versionId}` : ''
    const blocks = await apiFetch(`/api/v1/projects/${projectId.value}/source-blocks?page=${n}${v}`)
    const textLayer = blocks.find((b) => b.extraction_quality === 'textlayer')
    const pick = textLayer || blocks[0]
    pageText.value = pick
      ? (pick.text || `（第 ${n} 页为扫描页，OCR 文本：见资料页详情）`)
      : '（该页无文字层或属于其他文档版本，请核对来源）'
  } catch (e) { pageText.value = `加载失败：${e.message}` }
}

function jumpToSource(it) {
  const p = it.source_pages?.[0]
  const v = it.source_version_ids?.[0]
  if (p) { highlight.value = (it.quote || '').slice(0, 24); loadPage(p, v) }
}

async function decide(it, decision, reason) {
  busyId.value = it.id
  try {
    const updated = await apiFetch(`/api/v1/requirements/${it.id}/confirm`, {
      method: 'POST', body: JSON.stringify({ decision, reason: reason || null }),
      headers: { 'Content-Type': 'application/json' },
    })
    it.status = updated.status
    it.needs_recheck = updated.needs_recheck
    setNotice(decision === 'confirm' ? '已确认' : '已驳回')
    if (decision === 'confirm') { const next = shown.value.find((i) => i.status === 'candidate'); if (next) jumpToSource(next) }
  } catch (e) { setNotice(`操作失败 ${e.code}：${e.message}`, 'error') } finally { busyId.value = '' }
}

async function decideFact(it, decision, reason) {
  busyId.value = it.id
  try {
    const updated = await apiFetch(`/api/v1/facts/${it.id}/confirm`, {
      method: 'POST', body: JSON.stringify({ decision, reason: reason || null }),
      headers: { 'Content-Type': 'application/json' },
    })
    it.status = updated.status
    it.confirmation_id = updated.confirmation_id
    it.needs_recheck = updated.needs_recheck
    setNotice(decision === 'confirm' ? '事实已确认' : '事实已驳回')
  } catch (e) { setNotice(`操作失败 ${e.code}：${e.message}`, 'error') } finally { busyId.value = '' }
}

async function reextractRequirement(it, instruction) {
  if (reextractBusy.value) return
  reextractBusy.value = it.id
  try {
    const r = await apiFetch(`/api/v1/requirements/${it.id}/reextract`, {
      method: 'POST',
      body: JSON.stringify({ instruction }),
    })
    reextractOld.value[it.logical_id] = {
      label: `旧版 v${r.previous_revision}（${CAT_NAME[r.previous_category] || r.previous_category}）`,
      text: r.previous_quote,
    }
    setNotice(
      `已生成新版本 v${r.revision.revision}，状态为“待确认”，请重新核对后再确认；旧版本保留。`,
      'warn',
    )
    await refresh()
  } catch (e) {
    setNotice(`重新识别失败 ${e.code}：${e.message}`, 'error')
  } finally {
    reextractBusy.value = ''
  }
}

async function reextractFact(f, instruction) {
  if (reextractBusy.value) return
  reextractBusy.value = f.id
  try {
    const r = await apiFetch(`/api/v1/facts/${f.id}/reextract`, {
      method: 'POST',
      body: JSON.stringify({ instruction }),
    })
    reextractOld.value[f.logical_id] = {
      label: `旧版 v${r.previous_revision}（${FACT_NAMES[r.previous_key] || r.previous_key}）`,
      text: `${r.previous_value == null || r.previous_value === '' ? '（未给出）' : r.previous_value}${r.previous_unit ? ` ${r.previous_unit}` : ''}`,
    }
    setNotice(
      `已生成事实新版本 v${r.revision.revision}，状态为“待确认”，请重新核对后再确认；旧版本保留。`,
      'warn',
    )
    await refreshFacts()
  } catch (e) {
    setNotice(`重新识别失败 ${e.code}：${e.message}`, 'error')
  } finally {
    reextractBusy.value = ''
  }
}

function reextractOldOf(it) {
  return reextractOld.value[it.logical_id] || null
}

function openReject(it, kind) {
  rejectFor.value = it; rejectKind.value = kind; rejectReason.value = ''
}
function submitReject() {
  if (!rejectReason.value.trim()) { notice.value = '驳回必须填写理由'; return }
  const it = rejectFor.value
  if (rejectKind.value === 'fact') decideFact(it, 'reject', rejectReason.value.trim())
  else decide(it, 'reject', rejectReason.value.trim())
  rejectFor.value = null; rejectReason.value = ''
}

function condSummary(c) {
  if (!c) return ''
  return Object.entries(CONDITION_NAMES)
    .filter(([k]) => c[k])
    .map(([k, label]) => `${label}：${c[k]}`)
    .join('；')
}
function factValue(f) {
  const v = f.value == null || f.value === '' ? '（未给出）' : f.value
  return f.unit ? `${v} ${f.unit}` : v
}
</script>

<template>
  <PageShell code="P03" title="要求与事实核对" :purpose="`项目 ${projectId}：左原文右条目；要求默认按招标文件章节分组核对，也可切逐条/只看关键项；确认或驳回（驳回必填理由）。`" :help="[
    '这页是“招标要求与关键事实核对表”：AI 先把招标文件里的资格条件、否决项、评分项、格式要求找出来，再把截止时间、工期、保证金、编号这类关键数字单独列出来，等人核对。',
    '为什么要有这页：招标文件一百多页，人工拿荧光笔挨个画很慢还容易漏；漏一个废标项可能直接白干，漏一个评分项就少拿分，写错一个工期数字同样麻烦。',
    '要求页签默认“按章节核对”：系统按招标文件的第X章/第X节/X.Y 条款，把每条要求归到它原文所在的章节；点“确认本节”会确认该节下所有待确认条目，也可以先展开逐条看、逐条确认。',
    '“只看关键项”只显示否决项、评分项和强制性资格条件，适合先过最要命的部分；“逐条核对”保留按类别/相似度分组的列表。',
    '要求页签：灰色框里是 AI 从原文抄下来的句子；点“原文 pXX”左边会跳到那一页，你对照原文看这句话是不是真的、数字对不对。',
    '事实页签：每条只显示一个关键参数（值 + 单位 + 适用条件）；值不对就驳回并写理由，不能把模型猜的值当原文。',
    '对的点“确认”，卡片变绿；不对、重复、没意义的点“驳回”，必须写一句理由。任何分组都不会自动确认，确认过的条目默认仍然留在列表里，可以随时回看。',
    '如果 AI 识别错了类别/分值/原文/数值，展开卡片里的“修改意见 + 重新识别此条”，写下意见（例如“这条应归为否决项”），系统会重新识别并生成新版本 vN；旧版本保留、新条目回到“待确认”，不会自动确认。',
    '顶部可以按类型/范围筛（先看“评分项”“否决/废标”和“当前标段”最要紧），右上角可以按状态筛选。',
  ]">
    <ProcessingProgress :project-id="projectId" show-extract @completed="refresh(); refreshFacts()" />
    <div class="tabs">
      <button :class="{ active: activeTab === 'requirements' }" @click="switchTab('requirements')">要求 {{ items.length }}</button>
      <button :class="{ active: activeTab === 'facts' }" @click="switchTab('facts')">项目事实 {{ facts.length }}</button>
    </div>
    <div v-if="notice" class="notice" :class="noticeKind">{{ notice }}</div>

    <template v-if="activeTab === 'requirements'">
      <div class="stats">
        候选 {{ stats.total }} ｜ 已确认 {{ stats.confirmed }} ｜ 已驳回 {{ stats.rejected }}
        <template v-for="[v, l] in CATS.slice(1)" :key="v">
          <span class="chip" :class="{ active: filterCat === v }" @click="filterCat = v">{{ l }} {{ stats.by[v] || 0 }}</span>
        </template>
        <select v-model="filterStatus" class="right">
          <option value="candidate">待确认</option>
          <option value="confirmed">已确认</option>
          <option value="rejected">已驳回</option>
          <option value="all">全部状态</option>
        </select>
      </div>
      <div class="view-switch">
        <button :class="{ active: viewMode === 'sections' }" @click="viewMode = 'sections'">按章节核对</button>
        <button :class="{ active: viewMode === 'items' }" @click="viewMode = 'items'">逐条核对</button>
        <button :class="{ active: viewMode === 'critical' }" @click="viewMode = 'critical'">只看关键项</button>
        <span class="small-text muted">当前显示 {{ visibleCount }} 条 / 共 {{ items.length }} 条</span>
      </div>
      <div v-if="viewMode === 'items' && showRaw" class="batch-bar">
        <label><input type="checkbox" :checked="allReqSelected" :disabled="!shownCandidates.length" @change="toggleAll('requirement')" /> 全选当前筛选</label>
        <button class="ok" :disabled="!selReqCount || batchBusy" @click="batchConfirm('requirement')">批量确认（{{ selReqCount }}）</button>
        <span class="small-text muted">当前筛选下待确认 {{ shownCandidates.length }} 条</span>
      </div>
    </template>
    <template v-else>
      <div class="stats">
        事实 {{ factStats.total }} ｜ 已确认 {{ factStats.confirmed }} ｜ 已驳回 {{ factStats.rejected }}
        ｜ <span class="conflict-text">冲突 {{ factStats.conflict }}</span>
        ｜ <span class="gap-text">缺口 {{ factStats.gap }}</span>
        <span class="chip" :class="{ active: factScope === 'all' }" @click="factScope = 'all'; refreshFacts()">全部范围</span>
        <span class="chip" :class="{ active: factScope === 'common' }" @click="factScope = 'common'; refreshFacts()">项目公共</span>
        <span class="chip" :class="{ active: factScope === 'lot' }" @click="factScope = 'lot'; refreshFacts()">当前标段{{ currentLot ? `（${currentLot.code}）` : '' }}</span>
        <select v-model="factStatus" class="right" @change="refreshFacts()">
          <option value="candidate">待确认</option>
          <option value="confirmed">已确认</option>
          <option value="conflict">冲突（保留双值）</option>
          <option value="gap">事实缺口</option>
          <option value="rejected">已驳回</option>
          <option value="all">全部状态</option>
        </select>
      </div>
      <div class="compact-summary">
        <b class="sum-main">事实 {{ factsCompact?.summary.raw ?? facts.length }} 条 → 按参数归并为 {{ factsCompact?.summary.groups ?? facts.length }} 组</b>
        <span class="sum-sub">当前显示 {{ facts.length }} 条</span>
        <span v-if="factsCompact?.summary.conflicts" class="sum-sub conflict-text">其中 {{ factsCompact.summary.conflicts }} 组存在不同取值（已标冲突）</span>
        <label class="raw-toggle"><input v-model="showRawFacts" type="checkbox" /> 显示全部原始条目</label>
      </div>
      <div v-if="showRawFacts" class="batch-bar">
        <label><input type="checkbox" :checked="allFactSelected" :disabled="!factShownCandidates.length" @change="toggleAll('fact')" /> 全选当前筛选</label>
        <button class="ok" :disabled="!selFactCount || batchBusy" @click="batchConfirm('fact')">批量确认（{{ selFactCount }}）</button>
        <span class="small-text muted">当前筛选下待确认 {{ factShownCandidates.length }} 条</span>
      </div>
    </template>

    <div class="split">
      <section class="source">
        <div class="src-head">
          原文 第 <input v-model.number="pageNo" @keyup.enter="loadPage(pageNo)" class="pg" /> 页 / {{ totalPages || '?' }}
          <button @click="loadPage(pageNo)">跳转</button>
        </div>
        <pre class="src-text" v-if="pageText">{{ pageText }}</pre>
        <div v-else class="src-empty">点击右侧条目的“原文”按钮定位来源页</div>
      </section>

      <section v-if="activeTab === 'requirements'" class="list">
        <template v-if="viewMode !== 'items'">
          <div v-if="sectionData" class="compact-summary">
            <b class="sum-main">原始 {{ sectionData.summary.raw }} 条 → {{ sectionData.summary.sections }} 节（其中关键项 {{ sectionData.summary.critical }} 条）</b>
            <span class="sum-sub">确认一节 = 确认该节下全部条目；可展开逐条查看，系统不会自动确认</span>
            <span v-if="sectionData.summary.unmapped" class="sum-sub">未分节 {{ sectionData.summary.unmapped }} 条（无来源页或识别不到章节）</span>
            <span class="sum-sub">当前显示 {{ visibleCount }} / {{ sectionData.summary.raw }} 条</span>
          </div>
          <details class="explain">
            <summary>按章节核对是怎么分组的？</summary>
            <p>
              系统读招标文件的“第X章 / 第X节 / X.Y 条款”标题，把每条要求按它的第一处原文页码归到所属章节；
              章内有“第X节”就按节分组（如合同条款），没有就按 X.Y 条款分组，识别不到标题的归入“未分节”。
              分组只影响展示和批量确认：<b>所有 {{ sectionData?.summary.raw ?? 0 }} 条都在这里，可展开逐条查看、逐条确认或驳回，
              系统不会自动确认任何一条</b>。硬性要求的逐条核对责任不因“确认本节”而减少。
            </p>
          </details>
          <ApiState :loading="loading" :error="error" :empty="!shownSections.length" empty-text="当前筛选无条目">
            <div v-for="s in shownSections" :key="s.section_key" class="section-card" :class="sectionStatus(s)">
              <div class="section-head">
                <div class="section-titles">
                  <b>{{ s.chapter }}</b>
                  <span class="section-name">{{ sectionLabel(s) }}</span>
                </div>
                <div class="section-badges">
                  <span class="chip blue">本节 {{ s.item_count }} 条</span>
                  <span v-if="s.critical_count" class="chip critical">关键项 {{ s.critical_count }}</span>
                  <span class="small-text muted">待确认 {{ sectionPendingCount(s) }}</span>
                </div>
              </div>
              <div class="section-ops">
                <button class="ok" :disabled="batchBusy || !sectionCandidates(s).length" @click="confirmSection(s)">
                  {{ criticalOnly ? '确认本节关键项' : '确认本节' }}（{{ sectionCandidates(s).length }} 条待确认）
                </button>
                <button class="link-btn" @click="toggleSection(s.section_key)">
                  {{ expandedSections.has(s.section_key) ? '收起' : `展开本节 ${sectionLiveItems(s).length} 条` }}
                </button>
                <span v-if="criticalOnly && s.item_count > s.critical_count" class="small-text muted">本节共 {{ s.item_count }} 条，此处只列关键项 {{ s.critical_count }} 条</span>
              </div>
              <div v-if="!expandedSections.has(s.section_key)" class="section-preview">
                <div v-for="it in sectionLiveItems(s).slice(0, 3)" :key="it.id" class="preview-line">· {{ it.quote }}</div>
                <div v-if="sectionLiveItems(s).length > 3" class="small-text muted">…另有 {{ sectionLiveItems(s).length - 3 }} 条，展开查看</div>
              </div>
              <div v-else class="section-items">
                <div v-for="it in sectionLiveItems(s)" :key="it.id" class="member" :class="it.status">
                  <div class="req-head">
                    <span class="cat">{{ CAT_NAME[it.category] || it.category }}</span>
                    <span v-if="it.score" class="score">{{ it.score }} 分</span>
                    <span v-if="it.is_disqualifying" class="tag red">否决项</span>
                    <span v-else-if="it.mandatory" class="tag">硬性</span>
                    <span v-if="it.needs_recheck" class="tag amber">原文已修改，需复核</span>
                    <span class="pages" @click="jumpToSource(it)">原文 p{{ (it.source_pages || []).join('/p') }}</span>
                  </div>
                  <div class="quote">{{ it.quote }}</div>
                  <div v-if="it.interpretation" class="note">{{ it.interpretation }}</div>
                  <div v-if="it.status === 'candidate'" class="ops">
                    <button :disabled="busyId === it.id" class="ok" @click="decide(it, 'confirm')">确认</button>
                    <button :disabled="busyId === it.id" class="bad" @click="openReject(it, 'requirement')">驳回</button>
                  </div>
                  <div v-else class="st">{{ it.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
                  <ReextractBox
                    :busy="reextractBusy === it.id"
                    :old-label="reextractOldOf(it)?.label"
                    :old-text="reextractOldOf(it)?.text"
                    @submit="(text) => reextractRequirement(it, text)"
                  />
                </div>
              </div>
            </div>
          </ApiState>
        </template>

        <template v-else>
        <div v-if="compactReq" class="compact-summary">
          <b class="sum-main">原始 {{ compactReq.summary.raw }} 条 → 合并/折叠后 {{ compactReq.summary.canonical }} 组</b>
          <span class="sum-sub">其中忽略碎片 {{ compactReq.summary.ignored }} 条</span>
          <span v-if="compactReq.summary.merged" class="sum-sub">另有 {{ compactReq.summary.merged }} 条近似/子项收进组内</span>
          <label class="raw-toggle"><input v-model="showRaw" type="checkbox" /> 显示全部原始条目（{{ compactReq.summary.raw }} 条）</label>
        </div>
        <details v-if="compactReq && !showRaw" class="explain">
          <summary>为什么可以合并？会不会替我判断？</summary>
          <p>
            同一类别里文字几乎一样的条目（例如同一句被重复抄录）会合成一组；评分项里分值 ≥ 20 的大项作为父项，同章节/同前缀的小项收在它下面；太短或只有页码、符号的碎片默认收起。
            合并只减少“要点几下确认”和视觉噪音，<b>不会替你做判断</b>：每组都能展开逐条查看、逐条确认或驳回，系统不会自动确认任何一条。
            硬性要求仍需逐条核对，审核责任不会因为分组而减少。
          </p>
        </details>
        <ApiState :loading="loading" :error="error" :empty="showRaw ? !shown.length : !shownGroups.length" empty-text="当前筛选无条目">
          <template v-if="showRaw">
            <div v-for="it in shown" :key="it.id" class="req" :class="it.status">
              <div class="req-head">
                <input v-if="it.status === 'candidate'" type="checkbox" class="pick" :checked="selReq.has(it.id)" @change="toggleSel('requirement', it.id, $event.target.checked)" />
                <span class="cat">{{ CAT_NAME[it.category] || it.category }}</span>
                <span v-if="it.score" class="score">{{ it.score }} 分</span>
                <span v-if="it.is_disqualifying" class="tag red">否决项</span>
                <span v-else-if="it.mandatory" class="tag">硬性</span>
                <span v-if="it.needs_recheck" class="tag amber">原文已修改，需复核</span>
                <span class="pages" @click="jumpToSource(it)">原文 p{{ (it.source_pages || []).join('/p') }}</span>
              </div>
              <div class="quote">{{ it.quote }}</div>
              <div v-if="it.interpretation" class="note">{{ it.interpretation }}</div>
              <div class="ops" v-if="it.status === 'candidate'">
                <button :disabled="busyId === it.id" class="ok" @click="decide(it, 'confirm')">确认</button>
                <button :disabled="busyId === it.id" class="bad" @click="openReject(it, 'requirement')">驳回</button>
              </div>
              <div class="st" v-else>{{ it.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
              <ReextractBox
                :busy="reextractBusy === it.id"
                :old-label="reextractOldOf(it)?.label"
                :old-text="reextractOldOf(it)?.text"
                @submit="(text) => reextractRequirement(it, text)"
              />
            </div>
          </template>

          <template v-else>
            <div v-for="g in shownGroups" :key="g.main.id" class="group-card" :class="groupStatus(g)">
              <div class="req group-main" :class="liveMain(g).status">
                <div class="req-head">
                  <span class="cat">{{ CAT_NAME[g.category] || g.category }}</span>
                  <span v-if="liveMain(g).score" class="score">{{ liveMain(g).score }} 分</span>
                  <span v-if="liveMain(g).is_disqualifying" class="tag red">否决项</span>
                  <span v-else-if="liveMain(g).mandatory" class="tag">硬性</span>
                  <span v-if="liveMain(g).needs_recheck" class="tag amber">原文已修改，需复核</span>
                  <span class="pages" @click="jumpToSource(liveMain(g))">原文 p{{ (liveMain(g).source_pages || []).join('/p') }}</span>
                </div>
                <div class="quote">{{ liveMain(g).quote }}</div>
                <div v-if="liveMain(g).interpretation" class="note">{{ liveMain(g).interpretation }}</div>
                <div class="group-ops">
                  <button v-if="groupCandidates(g).length" class="ok" :disabled="batchBusy" @click="confirmGroup(g)">
                    确认本组（{{ groupCandidates(g).length }} 条待确认）
                  </button>
                  <span v-else class="st inline">本组已全部确认</span>
                  <button v-if="g.count > 1" class="link-btn" @click="toggleGroup(g.main.id)">
                    {{ expandedGroups.has(g.main.id) ? '收起' : `展开另有 ${g.count - 1} 条近似/子项` }}
                  </button>
                  <span v-if="g.merged_ids.length" class="small-text muted">近似重复 {{ g.merged_ids.length }} 条</span>
                  <span v-if="g.child_ids.length" class="small-text muted">评分子项 {{ g.child_ids.length }} 条</span>
                </div>
                <div v-if="liveMain(g).status === 'candidate'" class="ops">
                  <button :disabled="busyId === liveMain(g).id" class="ok" @click="decide(liveMain(g), 'confirm')">确认主条</button>
                  <button :disabled="busyId === liveMain(g).id" class="bad" @click="openReject(liveMain(g), 'requirement')">驳回主条</button>
                </div>
                <div v-else class="st">{{ liveMain(g).status === 'confirmed' ? '✓ 主条已确认' : '✗ 主条已驳回' }}</div>
                <ReextractBox
                  :busy="reextractBusy === liveMain(g).id"
                  :old-label="reextractOldOf(liveMain(g))?.label"
                  :old-text="reextractOldOf(liveMain(g))?.text"
                  @submit="(text) => reextractRequirement(liveMain(g), text)"
                />
              </div>
              <div v-if="expandedGroups.has(g.main.id)" class="group-members">
                <div v-for="m in groupMembers(g)" :key="m.id" class="member" :class="m.status">
                  <div class="req-head">
                    <span class="kind-tag">{{ g.merged_ids.includes(m.id) ? '近似重复' : '评分子项' }}</span>
                    <span v-if="m.is_disqualifying" class="tag red">否决项</span>
                    <span v-else-if="m.mandatory" class="tag">硬性</span>
                    <span v-if="m.needs_recheck" class="tag amber">原文已修改，需复核</span>
                    <span class="pages" @click="jumpToSource(m)">原文 p{{ (m.source_pages || []).join('/p') }}</span>
                  </div>
                  <div class="quote">{{ m.quote }}</div>
                  <div v-if="m.interpretation" class="note">{{ m.interpretation }}</div>
                  <div v-if="m.status === 'candidate'" class="ops">
                    <button :disabled="busyId === m.id" class="ok" @click="decide(m, 'confirm')">确认</button>
                    <button :disabled="busyId === m.id" class="bad" @click="openReject(m, 'requirement')">驳回</button>
                  </div>
                  <div v-else class="st">{{ m.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
                  <ReextractBox
                    :busy="reextractBusy === m.id"
                    :old-label="reextractOldOf(m)?.label"
                    :old-text="reextractOldOf(m)?.text"
                    @submit="(text) => reextractRequirement(m, text)"
                  />
                </div>
              </div>
            </div>

            <div v-if="compactReq && compactReq.summary.ignored" class="ignored-box">
              <div class="ignored-head">
                <span>已忽略碎片 {{ compactReq.summary.ignored }} 条（太短或只有页码/符号，默认不显示；<b>没有被自动确认</b>）</span>
                <button class="btn-link" @click="expandedIgnored = !expandedIgnored">{{ expandedIgnored ? '收起' : '展开核对' }}</button>
              </div>
              <div v-if="expandedIgnored">
                <div v-for="it in shownIgnored" :key="it.id" class="member">
                  <div class="req-head">
                    <span class="kind-tag">碎片</span>
                    <span class="cat">{{ CAT_NAME[it.category] || it.category }}</span>
                    <span class="pages" @click="jumpToSource(it)">原文 p{{ (it.source_pages || []).join('/p') }}</span>
                  </div>
                  <div class="quote">{{ it.quote }}</div>
                  <div v-if="it.status === 'candidate'" class="ops">
                    <button :disabled="busyId === it.id" class="ok" @click="decide(it, 'confirm')">确认</button>
                    <button :disabled="busyId === it.id" class="bad" @click="openReject(it, 'requirement')">驳回</button>
                  </div>
                  <div v-else class="st">{{ it.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
                  <ReextractBox
                    :busy="reextractBusy === it.id"
                    :old-label="reextractOldOf(it)?.label"
                    :old-text="reextractOldOf(it)?.text"
                    @submit="(text) => reextractRequirement(it, text)"
                  />
                </div>
              </div>
            </div>
          </template>
        </ApiState>
        </template>
      </section>

      <section v-else class="list">
        <ApiState :loading="factsLoading" :error="factsError" :empty="showRawFacts ? !factShown.length : !factGroups.length" empty-text="当前范围暂无事实，请先点击上方“开始抽取要求与事实”。">
          <template v-if="showRawFacts">
            <div v-for="f in factShown" :key="f.id" class="req fact" :class="f.status">
              <div class="req-head">
                <input v-if="f.status === 'candidate'" type="checkbox" class="pick" :checked="selFact.has(f.id)" @change="toggleSel('fact', f.id, $event.target.checked)" />
                <span class="cat">{{ FACT_NAMES[f.key] || f.key }}</span>
                <span class="scope-tag">{{ f.scope_type === 'project_common' ? '项目公共' : '标段专有' }}</span>
                <span v-if="f.status === 'conflict'" class="tag red">冲突 · 保留双值</span>
                <span v-if="f.status === 'gap'" class="tag amber">事实缺口</span>
                <span v-if="f.needs_recheck" class="tag amber">原文已修改，需复核</span>
                <span class="pages" @click="jumpToSource(f)">原文 p{{ (f.source_pages || []).join('/p') }}</span>
              </div>
              <div class="fact-main">
                <b>{{ f.object_label }}</b>
                <span class="fact-value">{{ factValue(f) }}</span>
              </div>
              <div v-if="condSummary(f.conditions)" class="note">条件：{{ condSummary(f.conditions) }}</div>
              <div v-if="f.status === 'conflict' && f.conditions?.conflicts?.length" class="note conflict-text">
                另一口径：<span v-for="(c, i) in f.conditions.conflicts" :key="i">{{ c.value }}（来源 {{ (c.source_refs || []).length }} 块）<span v-if="i + 1 < f.conditions.conflicts.length">；</span></span>
              </div>
              <div v-if="f.status === 'candidate'" class="ops">
                <button :disabled="busyId === f.id" class="ok" @click="decideFact(f, 'confirm')">确认</button>
                <button :disabled="busyId === f.id" class="bad" @click="openReject(f, 'fact')">驳回</button>
              </div>
              <div class="st" v-else>{{ f.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
              <ReextractBox
                button-text="重新识别此条事实"
                :busy="reextractBusy === f.id"
                :old-label="reextractOldOf(f)?.label"
                :old-text="reextractOldOf(f)?.text"
                placeholder="修改意见，例如：保证金应为 50 万元 / 服务期应为 45 日历天"
                @submit="(text) => reextractFact(f, text)"
              />
            </div>
          </template>

          <template v-else>
            <div v-for="g in factGroups" :key="g.key" class="group-card" :class="factLiveMain(g).status === 'confirmed' ? 'confirmed' : ''">
              <div class="req fact group-main" :class="factLiveMain(g).status">
                <div class="req-head">
                  <span class="cat">{{ FACT_NAMES[g.key] || g.key }}</span>
                  <span class="scope-tag">{{ factLiveMain(g).scope_type === 'project_common' ? '项目公共' : '标段专有' }}</span>
                  <span v-if="g.has_conflict" class="tag red">取值冲突 · 保留双值</span>
                  <span v-if="g.has_gap" class="tag amber">分段缺口</span>
                  <span v-if="factLiveMain(g).needs_recheck" class="tag amber">原文已修改，需复核</span>
                  <span class="pages" @click="jumpToSource(factLiveMain(g))">原文 p{{ (factLiveMain(g).source_pages || []).join('/p') }}</span>
                </div>
                <div class="fact-main">
                  <b>{{ factLiveMain(g).object_label }}</b>
                  <span class="fact-value">{{ factValue(factLiveMain(g)) }}</span>
                </div>
                <div v-if="condSummary(factLiveMain(g).conditions)" class="note">条件：{{ condSummary(factLiveMain(g).conditions) }}</div>
                <div v-if="g.has_conflict" class="note conflict-text">
                  同一参数出现了不同取值，需人工判断哪条正确；系统不会自动选、不会凑平。
                  <template v-if="g.conflict_values?.length">
                    <br />另一口径：<span v-for="(c, i) in g.conflict_values" :key="i">{{ c.value }}（来源 {{ (c.source_refs || []).length }} 块）<span v-if="i + 1 < g.conflict_values.length">；</span></span>
                  </template>
                </div>
                <div v-if="g.has_gap" class="note gap-text">
                  分段枚举不完整：{{ (g.gap_detail || []).filter(Boolean).join('；') || '已声明多段但未取全，请人工补充' }}
                </div>
                <div class="group-ops">
                  <button v-if="factGroupCandidates(g).length" class="ok" :disabled="batchBusy" @click="confirmFactGroup(g)">
                    确认本组（{{ factGroupCandidates(g).length }} 条待确认）
                  </button>
                  <span v-else class="st inline">本组已确认</span>
                  <button v-if="g.count > 1" class="link-btn" @click="toggleGroup('fact:' + g.key)">
                    {{ expandedGroups.has('fact:' + g.key) ? '收起' : `展开同参数 ${g.count} 条` }}
                  </button>
                </div>
                <div v-if="factLiveMain(g).status === 'candidate'" class="ops">
                  <button :disabled="busyId === factLiveMain(g).id" class="ok" @click="decideFact(factLiveMain(g), 'confirm')">确认主条</button>
                  <button :disabled="busyId === factLiveMain(g).id" class="bad" @click="openReject(factLiveMain(g), 'fact')">驳回主条</button>
                </div>
                <div v-else class="st">{{ factLiveMain(g).status === 'confirmed' ? '✓ 主条已确认' : '✗ 主条已驳回' }}</div>
                <ReextractBox
                  button-text="重新识别此条事实"
                  :busy="reextractBusy === factLiveMain(g).id"
                  :old-label="reextractOldOf(factLiveMain(g))?.label"
                  :old-text="reextractOldOf(factLiveMain(g))?.text"
                  placeholder="修改意见，例如：保证金应为 50 万元"
                  @submit="(text) => reextractFact(factLiveMain(g), text)"
                />
              </div>
              <div v-if="expandedGroups.has('fact:' + g.key)" class="group-members">
                <div v-for="f in factGroupMembers(g).filter((m) => m.id !== g.main.id)" :key="f.id" class="member">
                  <div class="req-head">
                    <span class="kind-tag">同参数</span>
                    <span class="fact-value">{{ factValue(f) }}</span>
                    <span v-if="f.needs_recheck" class="tag amber">原文已修改，需复核</span>
                    <span class="pages" @click="jumpToSource(f)">原文 p{{ (f.source_pages || []).join('/p') }}</span>
                  </div>
                  <div v-if="f.status === 'candidate'" class="ops">
                    <button :disabled="busyId === f.id" class="ok" @click="decideFact(f, 'confirm')">确认</button>
                    <button :disabled="busyId === f.id" class="bad" @click="openReject(f, 'fact')">驳回</button>
                  </div>
                  <div v-else class="st">{{ f.status === 'confirmed' ? '✓ 已确认' : '✗ 已驳回' }}</div>
                  <ReextractBox
                    button-text="重新识别此条事实"
                    :busy="reextractBusy === f.id"
                    :old-label="reextractOldOf(f)?.label"
                    :old-text="reextractOldOf(f)?.text"
                    placeholder="修改意见，例如：服务期应为 45 日历天"
                    @submit="(text) => reextractFact(f, text)"
                  />
                </div>
              </div>
            </div>
          </template>
        </ApiState>
      </section>
    </div>

    <div v-if="rejectFor" class="mask" @click.self="rejectFor = null">
      <div class="dialog">
        <h3>{{ rejectKind === 'fact' ? '驳回该条事实' : '驳回该条要求' }}</h3>
        <p class="dq">
          {{ rejectKind === 'fact'
            ? `${rejectFor.object_label}：${factValue(rejectFor)}`
            : `${(rejectFor.quote || '').slice(0, 80)}…` }}
        </p>
        <textarea v-model="rejectReason" placeholder="驳回理由（必填）：例如 抽取错误/重复/与原文不符" rows="3"></textarea>
        <div class="row"><button class="bad" @click="submitReject">提交驳回</button><button @click="rejectFor = null">取消</button></div>
      </div>
    </div>
  </PageShell>
</template>

<style scoped>
.tabs { display: flex; gap: 8px; margin-bottom: 10px; }
.tabs button { background: #fff; color: #16324f; border: 1px solid #c8cdd4; padding: 5px 16px; }
.tabs button.active { background: #16324f; color: #fff; border-color: #16324f; }
.stats { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 13px; margin-bottom: 8px; }
.scope-tag { font-size: 11px; color: #1668dc; background: #eef4fb; padding: 0 6px; border-radius: 3px; }
.fact-main { display: flex; align-items: baseline; gap: 10px; font-size: 13px; }
.fact-value { color: #a8071a; font-weight: 700; font-size: 15px; }
.chip { padding: 2px 8px; border: 1px solid #c8cdd4; border-radius: 12px; cursor: pointer; }
.chip.active { background: #16324f; color: #fff; border-color: #16324f; }
.right { margin-left: auto; }
.notice { font-size: 13px; color: #1c5c3c; background: #eef8f2; padding: 5px 10px; border-radius: 4px; margin-bottom: 8px; }
.notice.error { color: #a8071a; background: #fdecea; }
.notice.warn { color: #81540e; background: #fff6e8; }
.batch-bar { display: flex; align-items: center; gap: 12px; margin: 0 0 10px; font-size: 13px; }
.batch-bar label { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
.batch-bar button { background: #1c7c43; color: #fff; border: 0; border-radius: 4px; padding: 5px 14px; cursor: pointer; }
.batch-bar button[disabled] { background: #9aa5b1; cursor: not-allowed; }
.pick { margin-right: 2px; }
.split { display: flex; gap: 12px; min-height: 480px; }
.source { width: 42%; background: #fff; border: 1px solid #e3e6ea; border-radius: 6px; padding: 10px; display: flex; flex-direction: column; }
.src-head { font-size: 13px; margin-bottom: 8px; display: flex; gap: 6px; align-items: center; }
.pg { width: 60px; padding: 3px 6px; border: 1px solid #c8cdd4; border-radius: 4px; }
.src-text { flex: 1; overflow: auto; white-space: pre-wrap; font-size: 12px; line-height: 1.8; background: #fafbfd; padding: 10px; max-height: 560px; }
.src-empty { color: #99a; display: grid; place-items: center; height: 100%; font-size: 13px; }
.list { flex: 1; overflow: auto; max-height: 620px; }
.req { background: #fff; border: 1px solid #e3e6ea; border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; font-size: 13px; }
.req.confirmed { border-left: 3px solid #1c7c43; }
.req.rejected { border-left: 3px solid #a8071a; opacity: .75; }
/* D6 精简视图 */
.compact-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; background: #eef4fb; border: 1px solid #d5e3f2; border-radius: 8px; padding: 8px 12px; margin-bottom: 8px; font-size: 13px; color: #16324f; }
.sum-main { font-size: 14px; }
.sum-sub { color: #52708c; }
.raw-toggle { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; font-size: 12px; color: #33484f; }
.explain { background: #f7fbfc; border: 1px dashed #cfe0e5; border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-size: 12px; color: #526d79; }
.explain summary { cursor: pointer; color: #176b87; font-weight: 600; }
.explain p { margin: 8px 0 2px; line-height: 1.75; }
.group-card { border-radius: 8px; margin-bottom: 10px; }
.group-card.confirmed .group-main { border-left: 3px solid #1c7c43; }
.group-card.partial .group-main { border-left: 3px solid #b45309; }
.group-card.rejected .group-main { border-left: 3px solid #a8071a; }
.group-main { margin-bottom: 0; }
.group-ops { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: 8px; }
.group-ops button { padding: 4px 12px; }
.link-btn, .btn-link { background: none; color: #1668dc; border: 0; padding: 0; font-size: 12px; cursor: pointer; text-decoration: underline; }
.group-members { border-left: 2px solid #e3e6ea; margin: 6px 0 0 10px; padding-left: 10px; }
.member { background: #fbfcfd; border: 1px solid #edf1f2; border-radius: 6px; padding: 8px 10px; margin: 6px 0; font-size: 12.5px; }
.member .quote { font-size: 12.5px; }
.kind-tag { font-size: 11px; color: #6b4fa0; background: #f2eefb; padding: 1px 6px; border-radius: 3px; }
.tag.amber { color: #965808; border-color: #d9a441; background: #fff6e8; }
.ignored-box { margin-top: 10px; border: 1px dashed #d8c9a8; background: #fffdf7; border-radius: 8px; padding: 8px 12px; font-size: 12px; color: #81540e; }
.ignored-head { display: flex; gap: 12px; align-items: center; justify-content: space-between; }
.conflict-text { color: #a8071a; }
.gap-text { color: #965808; }
.st.inline { margin-top: 0; }
/* D7 按章节核对 */
.view-switch { display: flex; align-items: center; gap: 8px; margin: 0 0 10px; flex-wrap: wrap; }
.view-switch button { background: #fff; color: #16324f; border: 1px solid #c8cdd4; padding: 4px 14px; }
.view-switch button.active { background: #16324f; color: #fff; border-color: #16324f; }
.view-switch .small-text { margin-left: auto; }
.section-card { background: #fff; border: 1px solid #e3e6ea; border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; font-size: 13px; }
.section-card.confirmed { border-left: 3px solid #1c7c43; }
.section-card.partial { border-left: 3px solid #b45309; }
.section-card.rejected { border-left: 3px solid #a8071a; }
.section-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.section-titles { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.section-titles b { color: #16324f; font-size: 13.5px; }
.section-name { color: #526d79; font-size: 12.5px; }
.section-badges { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.chip.critical { background: #fdecea; color: #a8071a; border-color: #f0b8b2; }
.section-ops { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 8px; }
.section-ops button.ok { padding: 4px 12px; }
.section-preview { margin-top: 8px; background: #fbfcfd; border: 1px dashed #e3ebee; border-radius: 6px; padding: 6px 10px; }
.preview-line { color: #33484f; font-size: 12.5px; line-height: 1.7; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.section-items { margin-top: 8px; border-top: 1px solid #edf1f2; padding-top: 6px; }
.req-head { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
.cat { background: #eef4fb; color: #16324f; padding: 1px 8px; border-radius: 3px; }
.score { color: #b45309; font-weight: 600; }
.tag { font-size: 11px; color: #556; border: 1px dashed #99a; padding: 0 5px; border-radius: 3px; }
.tag.red { color: #a8071a; border-color: #a8071a; }
.pages { margin-left: auto; color: #1668dc; cursor: pointer; font-size: 12px; }
.quote { line-height: 1.7; }
.note { color: #78838f; font-size: 12px; margin-top: 4px; }
.ops { margin-top: 8px; display: flex; gap: 8px; }
button { padding: 4px 14px; border: 0; border-radius: 4px; cursor: pointer; background: #5b6b7c; color: #fff; }
button.ok { background: #1c7c43; }
button.bad { background: #a8071a; }
button[disabled] { background: #9aa5b1; }
.st { margin-top: 6px; font-size: 12px; color: #556; }
.mask { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid; place-items: center; z-index: 9; }
.dialog { background: #fff; border-radius: 8px; padding: 18px; width: 420px; }
.dialog h3 { font-size: 15px; margin-bottom: 8px; }
.dq { font-size: 12px; color: #556; background: #f5f6f8; padding: 8px; border-radius: 4px; margin-bottom: 8px; }
textarea { width: 100%; border: 1px solid #c8cdd4; border-radius: 4px; padding: 6px; font-size: 13px; }
.row { margin-top: 10px; display: flex; gap: 10px; }
</style>
