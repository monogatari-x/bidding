<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import PageShell from '../components/PageShell.vue'
import { apiFetch } from '../api/client'

const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 30
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const loading = ref(false)
const detailLoading = ref(false)
const saving = ref(false)
const error = ref('')
const detailError = ref('')
const formError = ref('')
const notice = ref('')
const selected = ref(null)
const canManage = ref(false)
const filters = ref({ q: '', specialty: '', role: '', title: '', availability: '' })
const editor = ref(false)
const editingId = ref('')
const form = ref(emptyForm())
const dialogRef = ref(null)
const statusEditor = ref(null)
const statusDialogRef = ref(null)
const statusValue = ref('')
const statusNote = ref('')
const statusError = ref('')
const statusSaving = ref(false)
let lastFocus = null
let listRequest = 0
let detailRequest = 0

const availabilityLabel = { unknown: '待确认', available: '可投入', unavailable: '暂不可投入' }
const verificationLabel = { unverified: '待核实', candidate: '待核实', pending: '待核实', verified: '已核实', conflict: '信息有冲突', conflicting: '信息有冲突', disputed: '信息有冲突' }
const shownAssignments = computed(() => selected.value?.assignments || selected.value?.project_assignments || [])
const shownSources = computed(() => selected.value?.sources || selected.value?.source_evidence || [])
const sourceFields = [
  ['学历', 'education'], ['职称', 'title'], ['专业', 'specialties'],
  ['从业经验', 'experience_text'], ['任职机构', 'organization'],
]

function emptyForm() {
  return { name: '', organization: '', specialtiesText: '', education: '', title: '',
    experience_years: '', experience_text: '', skillsText: '', certificates: [],
    verification_status: 'candidate', availability: 'unknown', availability_note: '', notes: '' }
}
function textList(value) {
  if (Array.isArray(value)) return value.map(v => typeof v === 'string' ? v : v.name || v.title || '').filter(Boolean)
  return value ? [String(value)] : []
}
function splitList(value) {
  return [...new Set(String(value || '').split(/[\n、,，;；]+/).map(x => x.trim()).filter(Boolean))]
}
function label(value, labels) { return labels[value] || value || '待核实' }
function display(value) { return textList(value).join('、') || '未提供' }
function specialtyGroups(value) {
  const groups = new Map()
  for (const text of textList(value)) {
    const match = text.match(/^(学历证专业|学历专业|职称专业|注册专业)[：:]\s*(.+)$/)
    const key = match ? match[1].replace('学历证专业', '学历专业') : '其他专业'
    const values = groups.get(key) || []
    const content = match ? match[2] : text
    if (!values.includes(content)) values.push(content)
    groups.set(key, values)
  }
  return [...groups].map(([label, values]) => ({ label, values }))
}
function titleLines(value) { return String(value || '职称未提供').split(/[\n、；;]+/).map(x => x.trim()).filter(Boolean) }
async function startStatus(person, field) {
  if (statusSaving.value || !canManage.value) return
  const origin = document.activeElement
  try {
    const fresh = await apiFetch(`/api/v1/personnel/${person.id}`)
    if (!fresh.can_manage) return
    lastFocus = origin
    statusEditor.value = { person: fresh, field }
    statusValue.value = fresh[field] || (field === 'availability' ? 'unknown' : 'candidate')
    statusNote.value = fresh.availability_note || ''
    statusError.value = ''
    nextTick(() => statusDialogRef.value?.querySelector('select')?.focus())
  } catch (e) { error.value = readableError(e) }
}
function closeStatus() {
  if (statusSaving.value) return
  statusEditor.value = null
  nextTick(() => lastFocus?.focus?.())
}
async function saveStatus() {
  if (!statusEditor.value || statusSaving.value) return
  const { person, field } = statusEditor.value
  const body = { row_version: person.row_version, [field]: statusValue.value }
  if (field === 'availability') body.availability_note = statusNote.value.trim()
  statusSaving.value = true
  statusError.value = ''
  try {
    const result = await apiFetch(`/api/v1/personnel/${person.id}`, { method: 'PATCH', body: JSON.stringify(body) })
    if (selected.value?.id === person.id) selected.value = result
    notice.value = `${person.name}的${field === 'availability' ? '可投入状态' : '资料核实状态'}已更新。`
    statusEditor.value = null
    await load(false)
    nextTick(() => lastFocus?.focus?.())
  } catch (e) { statusError.value = readableError(e) }
  finally { statusSaving.value = false }
}
function formatDate(value) { return value ? String(value).replace('T', ' ').slice(0, 16) : '未记录' }
function readableError(e) { return e?.message || '暂时无法完成操作，请稍后重试。' }
function sourceName(source) { return source.file_name || source.filename || source.document_title || source.file || source.source_file || source.file_path || '来源资料' }
function sourceLocation(source) {
  if (typeof source.locator === 'string') return source.locator
  if (typeof source.location === 'string') return source.location
  const loc = source.locator || source.location || source
  const parts = []
  if (loc.page !== undefined || loc.page_no !== undefined) parts.push(`第 ${loc.page ?? loc.page_no} 页`)
  if (loc.table !== undefined || loc.table_index !== undefined) parts.push(`表格 ${loc.table ?? loc.table_index}`)
  if (loc.row !== undefined || loc.row_index !== undefined) parts.push(`行 ${loc.row ?? loc.row_index}`)
  if (loc.paragraph !== undefined || loc.paragraph_index !== undefined) parts.push(`段落 ${loc.paragraph ?? loc.paragraph_index}`)
  return parts.join(' · ') || '见来源原文'
}
async function load(reset = true) {
  if (reset) page.value = 1
  const request = ++listRequest
  loading.value = true
  error.value = ''
  const params = new URLSearchParams()
  params.set('limit', String(pageSize))
  params.set('offset', String((page.value - 1) * pageSize))
  Object.entries(filters.value).forEach(([key, value]) => { if (value.trim()) params.set(key, value.trim()) })
  try {
    const result = await apiFetch(`/api/v1/personnel?${params}`)
    if (request !== listRequest) return
    items.value = result.items || []
    total.value = Number(result.total ?? items.value.length)
    canManage.value = Boolean(result.can_manage ?? result.permissions?.manage)
  } catch (e) {
    if (request === listRequest) error.value = readableError(e)
  } finally {
    if (request === listRequest) loading.value = false
  }
}
function changePage(change) {
  page.value = Math.min(pages.value, Math.max(1, page.value + change))
  load(false)
}
function resetFilters() { filters.value = { q: '', specialty: '', role: '', title: '', availability: '' }; load() }
async function openPerson(person) {
  const request = ++detailRequest
  detailLoading.value = true
  detailError.value = ''
  selected.value = null
  try {
    const result = await apiFetch(`/api/v1/personnel/${person.id}`)
    if (request === detailRequest) {
      selected.value = result
      if (typeof result.can_manage === 'boolean') canManage.value = result.can_manage
    }
  } catch (e) {
    if (request === detailRequest) detailError.value = readableError(e)
  } finally {
    if (request === detailRequest) detailLoading.value = false
  }
}
function startCreate() {
  editingId.value = ''
  form.value = emptyForm()
  formError.value = ''
  lastFocus = document.activeElement
  editor.value = true
  nextTick(() => dialogRef.value?.querySelector('input')?.focus())
}
function startEdit() {
  if (!selected.value) return
  const person = selected.value
  editingId.value = person.id
  form.value = { ...emptyForm(), ...person,
    specialtiesText: textList(person.specialties).join('、'),
    skillsText: textList(person.skills).join('\n'),
    experience_years: person.experience_years ?? '',
    certificates: (person.certificates || []).map(c => typeof c === 'string' ? { name: c } : { ...c }),
  }
  formError.value = ''
  lastFocus = document.activeElement
  editor.value = true
  nextTick(() => dialogRef.value?.querySelector('input')?.focus())
}
function addCertificate() { form.value.certificates.push({ name: '', number: '', level: '', specialty: '', valid_until: '', issuer: '' }) }
function closeEditor() {
  if (!saving.value) {
    editor.value = false
    nextTick(() => lastFocus?.focus?.())
  }
}
function onDialogKeydown(event) {
  if (event.key === 'Escape') { event.preventDefault(); statusEditor.value ? closeStatus() : closeEditor(); return }
  if (event.key !== 'Tab') return
  const targets = [...event.currentTarget.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])')]
  if (!targets.length) return
  const first = targets[0]
  const last = targets[targets.length - 1]
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
  if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
}
async function save() {
  if (saving.value) return
  formError.value = ''
  if (!form.value.name.trim()) { formError.value = '请填写姓名。'; return }
  const years = form.value.experience_years === '' ? null : Number(form.value.experience_years)
  if (years !== null && (!Number.isInteger(years) || years < 0 || years > 100)) {
    formError.value = '从业年限应填写 0 至 100 之间的整数；没有明确依据时留空。'; return
  }
  if (form.value.certificates.some(c => !String(c.name || '').trim())) {
    formError.value = '请填写证书名称，或移除空白证书。'; return
  }
  const body = {
    name: form.value.name.trim(), organization: String(form.value.organization || '').trim(),
    specialties: splitList(form.value.specialtiesText), education: String(form.value.education || '').trim(),
    title: String(form.value.title || '').trim(), experience_years: years,
    experience_text: String(form.value.experience_text || '').trim(), skills: splitList(form.value.skillsText),
    certificates: form.value.certificates.map(c => ({
      ...c,
      name: String(c.name || '').trim(), number: String(c.number || '').trim(),
      level: String(c.level || '').trim(), specialty: String(c.specialty || '').trim(),
      issuer: String(c.issuer || '').trim(), valid_until: c.valid_until || null,
    })),
    verification_status: form.value.verification_status,
    availability: form.value.availability, availability_note: String(form.value.availability_note || '').trim(),
    notes: String(form.value.notes || '').trim(),
  }
  if (editingId.value) body.row_version = form.value.row_version
  saving.value = true
  try {
    const result = await apiFetch(editingId.value ? `/api/v1/personnel/${editingId.value}` : '/api/v1/personnel', {
      method: editingId.value ? 'PATCH' : 'POST', body: JSON.stringify(body),
    })
    editor.value = false
    notice.value = editingId.value ? '人员资料已更新。' : '人员已录入。'
    await load()
    if (result.id) await openPerson(result)
  } catch (e) { formError.value = readableError(e) }
  finally { saving.value = false }
}
onMounted(load)
</script>

<template>
  <PageShell code="P09" title="专家人员库" purpose="查询人员专业能力、资格与历史任职，核对来源后安排项目岗位。">
    <template #actions>
      <button class="btn" :disabled="loading" @click="load">刷新</button>
      <button v-if="canManage" class="btn primary" @click="startCreate">新增人员</button>
    </template>
    <div class="scope-note">人员库供本机构项目查询使用。历史方案中的任职记录只说明曾如何安排，当前能否投入以人员状态及最新确认资料为准。</div>
    <div v-if="notice" class="notice" role="status">{{ notice }}</div>
    <div v-if="error" class="notice error" role="alert">{{ error }}</div>

    <form class="filters" @submit.prevent="load">
      <label>姓名或关键词<input v-model="filters.q" placeholder="查找人员" /></label>
      <label>专业<input v-model="filters.specialty" placeholder="如水文、测绘、地质" /></label>
      <label>历史岗位<input v-model="filters.role" placeholder="如项目负责人" /></label>
      <label>职称<input v-model="filters.title" placeholder="如高级工程师" /></label>
      <label>当前可投入状态<select v-model="filters.availability"><option value="">全部</option><option value="unknown">待确认</option><option value="available">可投入</option><option value="unavailable">暂不可投入</option></select></label>
      <div class="filter-actions"><button class="btn primary" :disabled="loading" type="submit">查询</button><button class="btn light" type="button" @click="resetFilters">重置</button></div>
    </form>

    <div class="workspace" :class="{ 'has-detail': selected || detailLoading || detailError }">
      <section class="panel list-panel" aria-label="人员列表">
        <div class="panel-head"><h2>人员 <span>{{ total }} 位</span></h2><span v-if="total" class="muted small">第 {{ page }} / {{ pages }} 页</span></div>
        <p v-if="loading" class="empty" role="status">正在查询人员…</p>
        <p v-else-if="!items.length" class="empty">{{ filters.q || filters.specialty || filters.role || filters.title || filters.availability ? '未找到符合条件的人员。' : '人员库暂未录入资料。' }}</p>
        <div v-else class="table-scroll">
          <table class="people-table">
            <thead><tr><th>姓名</th><th>专业</th><th>职称</th><th>资料核实</th><th>可投入状态</th></tr></thead>
            <tbody><tr v-for="person in items" :key="person.id" :class="{ selected: selected?.id === person.id }">
              <td><button class="name-button" @click="openPerson(person)">{{ person.name }}</button><div v-if="person.organization" class="muted small">{{ person.organization }}</div></td>
              <td><div v-for="group in specialtyGroups(person.specialties)" :key="group.label" class="specialty-group"><span class="specialty-label">{{ group.label }}</span><div class="specialty-values"><span v-for="value in group.values" :key="value">{{ value }}</span></div></div><span v-if="!person.specialties?.length" class="muted">未提供</span></td>
              <td><div v-for="line in titleLines(person.title)" :key="line" class="title-line">{{ line }}</div></td>
              <td><span class="badge" :class="person.verification_status">{{ label(person.verification_status, verificationLabel) }}</span><button v-if="canManage" class="text-button status-change" :disabled="statusSaving" :aria-label="`修改${person.name}的资料核实状态`" @click="startStatus(person, 'verification_status')">修改</button></td>
              <td><span class="badge" :class="person.availability">{{ label(person.availability || 'unknown', availabilityLabel) }}</span><button v-if="canManage" class="text-button status-change" :disabled="statusSaving" :aria-label="`修改${person.name}的可投入状态`" @click="startStatus(person, 'availability')">修改</button></td>
            </tr></tbody>
          </table>
        </div>
        <div v-if="pages > 1" class="pagination"><button class="btn light" :disabled="loading || page <= 1" @click="changePage(-1)">上一页</button><span class="muted small">每页 {{ pageSize }} 位</span><button class="btn light" :disabled="loading || page >= pages" @click="changePage(1)">下一页</button></div>
      </section>

      <section v-if="selected || detailLoading || detailError" class="panel detail-panel" aria-label="人员详情" aria-live="polite">
        <p v-if="detailLoading" class="empty">正在读取人员详情…</p>
        <div v-else-if="detailError" class="notice error" role="alert">{{ detailError }}</div>
        <template v-else>
          <div class="person-head"><div><h2>{{ selected.name }}</h2><p class="muted">{{ selected.organization || '任职机构未提供' }}</p></div><div><button v-if="canManage" class="btn primary" @click="startEdit">编辑资料</button> <button class="btn light" @click="detailRequest++; selected = null; detailError = ''; detailLoading = false">收起详情</button></div></div>
          <div class="status-row"><span class="badge" :class="selected.verification_status">资料：{{ label(selected.verification_status, verificationLabel) }}</span><button v-if="canManage" class="text-button" @click="startStatus(selected, 'verification_status')">修改核实状态</button><span class="badge" :class="selected.availability">当前投入：{{ label(selected.availability || 'unknown', availabilityLabel) }}</span><button v-if="canManage" class="text-button" @click="startStatus(selected, 'availability')">修改投入状态</button></div>
          <p v-if="selected.availability_note" class="note">投入情况：{{ selected.availability_note }}</p>
          <dl class="facts"><template v-for="[title, key] in sourceFields" :key="key"><dt>{{ title }}</dt><dd><template v-if="key === 'specialties'"><div v-for="group in specialtyGroups(selected[key])" :key="group.label" class="specialty-group"><span class="specialty-label">{{ group.label }}</span><div class="specialty-values"><span v-for="value in group.values" :key="value">{{ value }}</span></div></div><span v-if="!selected[key]?.length">未提供</span></template><template v-else-if="key === 'title'"><div v-for="line in titleLines(selected[key])" :key="line">{{ line }}</div></template><template v-else>{{ display(selected[key]) }}</template></dd></template><dt>明确从业年限</dt><dd>{{ selected.experience_years == null ? '未提供' : `${selected.experience_years} 年` }}</dd><dt>能力与技能</dt><dd>{{ display(selected.skills) }}</dd></dl>

          <template v-if="selected.conflicts?.length">
            <h3>待核实的差异</h3>
            <article v-for="(conflict, index) in selected.conflicts" :key="index" class="record difference">
              <b>{{ ({ organization: '任职机构', specialties: '专业', education: '学历', title: '职称', experience_years: '从业年限', experience_text: '从业经验', certificates: '资格证书', skills: '能力与技能' })[conflict.field] || '人员信息' }}</b>
              <p>已有资料：{{ display(conflict.existing) }}</p><p>另一份资料：{{ display(conflict.incoming) }}</p>
            </article>
          </template>

          <h3>资格证书</h3>
          <p v-if="!selected.certificates?.length" class="muted small">未提供可核对的证书资料。</p>
          <div v-for="(cert, index) in selected.certificates || []" :key="index" class="record">
            <b>{{ typeof cert === 'string' ? cert : cert.name || cert.certificate_name || '资格证书' }}</b>
            <template v-if="typeof cert === 'object'"><p>{{ [cert.level, cert.specialty, cert.number || cert.certificate_number].filter(Boolean).join(' · ') || '其他信息未提供' }}</p><p v-if="cert.issuer || cert.valid_until" class="muted small">{{ cert.issuer ? `发证机构：${cert.issuer}` : '' }} {{ cert.valid_until ? `有效期至：${cert.valid_until}` : '' }}</p></template>
          </div>

          <h3>历史项目任职</h3>
          <p class="muted small">以下是资料中记载的安排，不代表当前仍在岗或本次已获安排。</p>
          <p v-if="!shownAssignments.length" class="muted small">尚无历史任职记录。</p>
          <article v-for="(assignment, index) in shownAssignments" :key="assignment.id || index" class="record">
            <b>{{ assignment.project_name || '项目名称未提供' }}</b>
            <p>{{ [assignment.role || assignment.position, assignment.specialty].filter(Boolean).join(' · ') || '岗位未提供' }}</p>
            <p v-if="assignment.start_date || assignment.end_date" class="muted small">{{ assignment.start_date || '起始时间未提供' }} — {{ assignment.end_date || '结束时间未提供' }}</p>
            <p v-if="assignment.notes || assignment.description">{{ assignment.notes || assignment.description }}</p>
            <p v-if="assignment.source_file || assignment.file_name" class="muted small">{{ sourceName(assignment) }} · {{ sourceLocation(assignment) }}</p>
          </article>

          <h3>资料来源</h3>
          <p v-if="!shownSources.length" class="muted small">尚无原文来源记录，请补充核实依据。</p>
          <article v-for="(source, index) in shownSources" :key="source.id || index" class="record evidence">
            <b>{{ sourceName(source) }}</b><p class="muted small">{{ sourceLocation(source) }}</p>
            <blockquote v-if="source.quote || source.excerpt || source.original_text">{{ source.quote || source.excerpt || source.original_text }}</blockquote>
            <p v-if="source.sha256 || source.file_sha256 || source.source_sha256" class="muted small">文件校验：{{ String(source.sha256 || source.file_sha256 || source.source_sha256).slice(0, 16) }}…</p>
          </article>
          <p v-if="selected.notes" class="note">补充说明：{{ selected.notes }}</p>
          <p class="muted small updated">更新于 {{ formatDate(selected.updated_at) }}</p>
        </template>
      </section>
    </div>

    <div v-if="statusEditor" class="mask" @click.self="closeStatus">
      <section ref="statusDialogRef" class="editor status-dialog" role="dialog" aria-modal="true" aria-labelledby="status-title" @keydown="onDialogKeydown">
        <div class="panel-head"><h2 id="status-title">{{ statusEditor.person.name }} · {{ statusEditor.field === 'availability' ? '可投入状态' : '资料核实状态' }}</h2><button class="close" aria-label="关闭状态修改" :disabled="statusSaving" @click="closeStatus">×</button></div>
        <form @submit.prevent="saveStatus">
          <label>选择状态<select v-model="statusValue"><template v-if="statusEditor.field === 'availability'"><option value="unknown">待确认</option><option value="available">可投入</option><option value="unavailable">暂不可投入</option></template><template v-else><option value="candidate">待核实</option><option value="verified">已核实</option><option value="disputed">信息有冲突</option></template></select></label>
          <label v-if="statusEditor.field === 'availability'">投入情况说明<textarea v-model="statusNote" rows="3" placeholder="可填写确认时间、适用项目或暂不可投入原因" /></label>
          <p v-else class="muted small">核对来源资料后选择状态；原有差异及来源记录会保留。</p>
          <div v-if="statusError" class="notice error" role="alert">{{ statusError }}</div>
          <div class="editor-actions"><button type="button" class="btn light" :disabled="statusSaving" @click="closeStatus">取消</button><button class="btn primary" type="submit" :disabled="statusSaving">{{ statusSaving ? '保存中…' : '保存状态' }}</button></div>
        </form>
      </section>
    </div>
    <div v-if="editor" class="mask" @click.self="closeEditor">
      <section ref="dialogRef" class="editor" role="dialog" @keydown="onDialogKeydown" aria-modal="true" aria-labelledby="personnel-editor-title" tabindex="-1">
        <div class="panel-head"><h2 id="personnel-editor-title">{{ editingId ? '编辑人员资料' : '新增人员' }}</h2><button class="close" aria-label="关闭编辑" :disabled="saving" @click="closeEditor">×</button></div>
        <p class="muted small">只录入有依据的信息；资料没有提供的字段可留空。请勿录入身份证号码、住址等无关个人信息。</p>
        <form @submit.prevent="save">
          <div class="form-grid">
            <label>姓名 <span class="required">*</span><input v-model="form.name" required maxlength="100" /></label>
            <label>任职机构<input v-model="form.organization" maxlength="300" /></label>
            <label>专业<input v-model="form.specialtiesText" placeholder="多个专业用顿号分开" /></label>
            <label>学历<input v-model="form.education" placeholder="按来源填写" /></label>
            <label>职称<input v-model="form.title" /></label>
            <label>明确从业年限<input v-model="form.experience_years" type="number" min="0" max="100" step="1" placeholder="无明确依据时留空" /></label>
            <label class="wide">经验说明<textarea v-model="form.experience_text" rows="2" placeholder="保留原文的年限、岗位与适用条件" /></label>
            <label class="wide">能力与技能<textarea v-model="form.skillsText" rows="2" placeholder="每行一项" /></label>
          </div>
          <div class="panel-head cert-head"><h3>资格证书</h3><button type="button" class="btn light" @click="addCertificate">添加证书</button></div>
          <div v-for="(cert, index) in form.certificates" :key="index" class="certificate-form">
            <div class="form-grid"><label>证书名称<input v-model="cert.name" /></label><label>证书编号<input v-model="cert.number" /></label><label>级别<input v-model="cert.level" /></label><label>专业<input v-model="cert.specialty" /></label><label>发证机构<input v-model="cert.issuer" /></label><label>有效期至<input v-model="cert.valid_until" type="date" /></label></div>
            <button type="button" class="text-button remove" @click="form.certificates.splice(index, 1)">移除此证书</button>
          </div>
          <div class="form-grid status-form">
            <label>资料核实状态<select v-model="form.verification_status"><option value="candidate">待核实</option><option value="verified">已核实</option><option value="disputed">信息有冲突</option></select></label>
            <label>当前可投入状态<select v-model="form.availability"><option value="unknown">待确认</option><option value="available">可投入</option><option value="unavailable">暂不可投入</option></select></label>
            <label class="wide">投入情况说明<input v-model="form.availability_note" placeholder="例如确认时间、适用项目或暂不可投入原因" /></label>
            <label class="wide">补充说明<textarea v-model="form.notes" rows="2" /></label>
          </div>
          <div v-if="formError" class="notice error" role="alert">{{ formError }}</div>
          <div class="editor-actions"><button class="btn light" type="button" :disabled="saving" @click="closeEditor">取消</button><button class="btn primary" type="submit" :disabled="saving">{{ saving ? '保存中…' : '保存人员资料' }}</button></div>
        </form>
      </section>
    </div>
  </PageShell>
</template>

<style scoped>
.specialty-group{display:flex;gap:10px;margin:0 0 8px;line-height:1.6}.specialty-label{font-size:12px;color:#607985;white-space:nowrap;min-width:52px}.specialty-values{display:flex;flex-direction:column;gap:3px}.specialty-values span{background:#f1f7fa;padding:1px 7px;border-radius:4px;width:fit-content}.title-line{white-space:nowrap;line-height:1.8}.status-change{display:block;margin-top:7px;font-size:12px}.status-dialog{width:min(480px,100%)}.status-dialog form{margin-top:18px}.status-dialog label{margin:12px 0}.status-dialog p{margin-top:12px}
.btn{padding:7px 13px;border:0;border-radius:8px;background:#5b6b7c;color:#fff;font:inherit;font-size:13px;cursor:pointer}.btn.primary{background:#176b87}.btn.light{background:#edf4f6;color:#176b87}.btn:disabled{opacity:.55;cursor:not-allowed}.scope-note{padding:11px 14px;border-radius:9px;background:#eef4fb;color:#334f65;margin-bottom:16px;font-size:13px}.notice{padding:10px 13px;background:#e8f5ee;color:#246040;border-radius:8px;margin:12px 0}.notice.error{background:#fdecea;color:#a8071a}.filters{display:grid;grid-template-columns:1.2fr 1fr 1fr 1fr 1fr auto;align-items:end;gap:10px;padding:16px;background:#fff;border:1px solid #dce7eb;border-radius:12px;margin-bottom:16px}label{display:block;font-size:12px;color:#526d79}input,select,textarea{display:block;width:100%;margin-top:5px;padding:8px 10px;border:1px solid #c8d6dc;border-radius:7px;background:#fff;color:#193448;font:inherit;font-size:13px}input:focus,select:focus,textarea:focus{outline:2px solid #a4d2df;outline-offset:1px}.filter-actions{display:flex;gap:6px}.workspace{display:grid;grid-template-columns:1fr;gap:16px;align-items:start}.workspace.has-detail{grid-template-columns:minmax(390px,.95fr) minmax(0,1.15fr)}.panel{background:#fff;border:1px solid #dce7eb;border-radius:12px;padding:18px;min-width:0}.panel-head,.person-head{display:flex;justify-content:space-between;gap:14px;align-items:center}.panel h2,.editor h2{font-size:18px;color:#15344d;margin:0}.panel-head h2{font-size:15px}.panel-head h2 span{font-size:12px;color:#6d8290;font-weight:400;margin-left:8px}.panel h3,.editor h3{font-size:14px;color:#15344d;margin:20px 0 8px}.person-head p{margin-top:4px}.muted{color:#6d8290}.small{font-size:12px}.empty{padding:42px 12px;text-align:center;color:#6d8290}.table-scroll{overflow:auto}.people-table{width:100%;border-collapse:collapse;font-size:13px;margin-top:12px}.people-table th,.people-table td{padding:11px 7px;border-bottom:1px solid #edf3f5;text-align:left;vertical-align:top}.people-table th{font-size:12px;color:#526d79;white-space:nowrap;background:#f7fbfc}.people-table .selected{background:#eef8fa}.name-button,.text-button{border:0;padding:0;background:none;color:#176b87;font:inherit;cursor:pointer;text-align:left}.name-button{font-weight:700;white-space:nowrap}.name-button:hover,.text-button:hover{text-decoration:underline}.badge{display:inline-block;background:#f0f3f6;color:#526d79;padding:2px 7px;border-radius:6px;font-size:11px;white-space:nowrap}.badge.verified,.badge.available{background:#e6f5ef;color:#20735d}.badge.conflict,.badge.conflicting,.badge.disputed,.badge.unavailable{background:#fff0ea;color:#9c512d}.badge.unknown,.badge.unverified,.badge.candidate{background:#fff6e8;color:#81540e}.pagination{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:14px}.record.difference{border-color:#ecd0ba;background:#fffaf5}.status-row{display:flex;flex-wrap:wrap;gap:7px;margin:12px 0 14px}.facts{display:grid;grid-template-columns:100px 1fr;font-size:13px;margin-top:12px}.facts dt,.facts dd{padding:7px 0;border-bottom:1px solid #edf3f5}.facts dt{color:#6d8290}.facts dd{margin:0;overflow-wrap:anywhere}.record{border:1px solid #e3edf0;background:#fafcfd;border-radius:8px;padding:10px 12px;margin:8px 0;font-size:13px;overflow-wrap:anywhere}.record b{font-weight:600;color:#23475a}.record p{margin-top:4px}.evidence blockquote{border-left:3px solid #b9d5df;margin:8px 0 4px;padding:3px 10px;color:#465d69;white-space:pre-line;font-size:12px}.note{font-size:13px;white-space:pre-line;background:#f7fafb;padding:10px 12px;border-radius:8px;margin:10px 0}.updated{margin-top:18px}.mask{position:fixed;inset:0;background:rgba(15,35,49,.45);display:grid;place-items:center;z-index:20;padding:18px}.editor{width:min(760px,100%);max-height:90vh;overflow:auto;border-radius:14px;background:#fff;padding:22px 25px;box-shadow:0 18px 55px rgba(0,0,0,.18)}.editor>.muted{margin:10px 0 16px}.close{background:none;border:0;font-size:27px;color:#6d8290;cursor:pointer;padding:0 4px}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px 16px}.wide{grid-column:1/-1}.required{color:#a8071a}.cert-head{margin-top:16px}.cert-head h3{margin:0}.certificate-form{margin-top:9px;padding:13px;background:#f7fafb;border:1px solid #e2ecef;border-radius:9px}.remove{color:#9e453c;font-size:12px;margin-top:9px}.status-form{margin-top:18px}.editor-actions{display:flex;justify-content:flex-end;gap:9px;margin-top:18px;padding-top:14px;border-top:1px solid #e3edf0}@media(max-width:1250px){.filters{grid-template-columns:repeat(3,1fr)}.workspace.has-detail{grid-template-columns:1fr}.filter-actions{align-self:end}}@media(max-width:650px){.filters{grid-template-columns:1fr 1fr}.form-grid{grid-template-columns:1fr}.wide{grid-column:auto}.panel{padding:14px}.editor{padding:18px 16px}.people-table{font-size:12px}.facts{grid-template-columns:80px 1fr}.person-head{align-items:flex-start}}
</style>
