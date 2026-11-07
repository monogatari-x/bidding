<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
import { apiFetch, apiUrl } from '../api/client'

const route = useRoute()
const session = useSessionStore()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

const projectId = computed(() => {
  const direct = String(route.params.projectId || '')
  if (UUID_RE.test(direct)) return direct
  const pkg = String(route.params.packageId || '')
  if (UUID_RE.test(pkg) && UUID_RE.test(session.projectId || '')) return session.projectId
  return UUID_RE.test(session.projectId || '') ? session.projectId : ''
})

const project = ref(null)
const chapters = ref([])
const coverage = ref({})
const exports = ref([])
const loading = ref(false)
const exporting = ref(false)
const downloadingId = ref('')
const error = ref('')
const notice = ref('')
const noticeKind = ref('ok')
const mode = ref('review_draft')
const lastExport = ref(null)
const revisionChoices = ref({})
const selectedRevisionIds = ref({})
const selectedRevisions = ref({})
const selectingRevision = ref(false)
const exportRevision = (chapter) => selectedRevisions.value[chapter.id] || chapter.latest_revision

// D12：Word 只按一级章节渲染正文；二级小节标题来自一级章节正文 blocks，不单独成节。
const level1Chapters = computed(() => chapters.value.filter((c) => c.level === 1 && !c.parent_id))
const chapterTotal = computed(() => level1Chapters.value.length)
const subsectionCount = computed(() => chapters.value.length - level1Chapters.value.length)
const generatedCount = computed(() => level1Chapters.value.filter((c) => c.latest_revision).length)
const missingChapters = computed(() => level1Chapters.value.filter((c) => !c.latest_revision))
const technicalTotal = computed(() => Number(coverage.value.technical_total || 0))
const technicalCovered = computed(() => Number(coverage.value.covered || 0))
const commercialCount = computed(() => Number(coverage.value.commercial_count || 0))
const priceCount = computed(() => Number(coverage.value.price_count || 0))
const rulesCount = computed(() => Number(coverage.value.rules_count || 0))
const structure = computed(() => coverage.value.tender_structure || {})
const scoringTotal = computed(() => Number(structure.value.scoring_total || 0))
const scoringCovered = computed(() => Number(structure.value.scoring_covered || 0))
const formatTotal = computed(() => Number(structure.value.format_total || 0))
const formatCovered = computed(() => Number(structure.value.format_covered || 0))
const contentsTotal = computed(() => Number(structure.value.contents_total || 0))
const contentsCovered = computed(() => Number(structure.value.contents_covered || 0))
const hasStructure = computed(
  () => scoringTotal.value > 0 || formatTotal.value > 0 || contentsTotal.value > 0,
)
const hasTechnical = computed(() => technicalTotal.value > 0)
const issueRows = computed(() =>
  level1Chapters.value.flatMap((chapter) =>
    (exportRevision(chapter)?.issues || []).map((issue) => ({ ...issue, chapter })),
  ),
)
const ISSUE_STATUS_LABEL = {
  found: '已发现',
  suggested: '建议修改（未执行）',
  applied: '已执行',
  verified: '复核通过',
}
const issueStatusLabel = (issue) =>
  ISSUE_STATUS_LABEL[issue?.status || 'found'] || (issue?.status || '已发现')

function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const [projectData, chapterData, exportData] = await Promise.all([
      apiFetch(`/api/v1/projects/${projectId.value}`),
      apiFetch(`/api/v1/projects/${projectId.value}/chapters?with_coverage=1`),
      apiFetch(`/api/v1/projects/${projectId.value}/exports`),
    ])
    project.value = projectData
    chapters.value = chapterData.chapters || []
    coverage.value = chapterData.coverage || {}
    exports.value = exportData.items || []
    const choices = await Promise.all(level1Chapters.value.map(async (c) => [
      c.id, await apiFetch(`/api/v1/chapters/${c.id}/revisions`),
    ]))
    revisionChoices.value = Object.fromEntries(choices)
    // Keep explicit choices after refresh/export; never replace them with a new trial draft.
    const details = await Promise.all(Object.entries(selectedRevisionIds.value)
      .filter(([cid]) => level1Chapters.value.some(c => c.id === cid))
      .map(async ([cid, rid]) => [cid, await apiFetch(`/api/v1/chapter-revisions/${rid}`)]))
    selectedRevisions.value = Object.fromEntries(details)
    selectedRevisionIds.value = Object.fromEntries(details.map(([cid, r]) => [cid, r.id]))
    session.projectId = projectId.value
  } catch (e) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

async function runExport() {
  if (!projectId.value || exporting.value || loading.value || selectingRevision.value) return
  exporting.value = true
  error.value = ''
  notice.value = ''
  try {
    const job = await apiFetch(`/api/v1/projects/${projectId.value}/exports`, {
      method: 'POST',
      body: JSON.stringify({ mode: mode.value, revision_selection: selectedRevisionIds.value, snapshot: {
        revisions: level1Chapters.value.filter(c => exportRevision(c)).map(c => ({
          chapter_id: c.id, revision_id: exportRevision(c).id, revision: exportRevision(c).revision,
        })),
      } }),
    })
    lastExport.value = job
    setNotice(`已生成审阅草稿：${job.file_name}（${formatSize(job.size_bytes)}）。`)
    await load()
  } catch (e) {
    error.value = e?.message || String(e)
  } finally {
    exporting.value = false
  }
}

async function selectRevision(chapter, revisionId) {
  if (!revisionId || selectingRevision.value) return
  selectingRevision.value = true
  error.value = ''
  try {
    const detail = await apiFetch(`/api/v1/chapter-revisions/${revisionId}`)
    if (detail.chapter_id !== chapter.id || detail.needs_recheck) throw new Error('该章节版本不可用，请刷新后选择。')
    selectedRevisions.value = { ...selectedRevisions.value, [chapter.id]: detail }
    selectedRevisionIds.value = { ...selectedRevisionIds.value, [chapter.id]: revisionId }
  } catch (e) {
    error.value = e?.message || String(e)
  } finally {
    selectingRevision.value = false
  }
}

async function download(item) {
  if (!item?.download_url || downloadingId.value) return
  downloadingId.value = item.id
  error.value = ''
  try {
    const resp = await fetch(apiUrl(item.download_url), {
      headers: { 'X-POC-User': localStorage.getItem('pocUser') || 'alice' },
    })
    if (!resp.ok) {
      let body = null
      try { body = await resp.json() } catch { /* 非 JSON 错误体 */ }
      throw new Error(body?.message || `下载失败（HTTP ${resp.status}）`)
    }
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = item.file_name || '技术标审阅草稿.docx'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 2000)
    setNotice(`已开始下载：${item.file_name}`)
  } catch (e) {
    error.value = e?.message || String(e)
  } finally {
    downloadingId.value = ''
  }
}

function formatTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

function formatSize(bytes) {
  const n = Number(bytes || 0)
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

function shortSha(sha) {
  return sha ? `${sha.slice(0, 10)}…` : '—'
}

onMounted(load)
watch(projectId, (value, old) => {
  if (value && value !== old) {
    selectedRevisionIds.value = {}
    selectedRevisions.value = {}
    revisionChoices.value = {}
    load()
  }
})
</script>

<template>
  <PageShell
    code="P06"
    title="审查与导出"
    purpose="导出 POC 审阅草稿 Word、查看本次覆盖范围与导出历史；已审样稿需审批流，POC 暂未实现。"
    :help="[
      '这一页负责“交卷前的出稿”：把当前目录和已生成正文导出成 Word，并说明这份稿子覆盖了哪些章节。',
      'POC 只能导出“审阅草稿”：封面和正文会明确写“非正式投标文件”，一级章节没写正文会写“本章待编写”，不会留空或编造。',
      'Word 按一级章节成章；二级小节标题已经写在一级章节正文里，不单独成节，避免标题重复。',
      '覆盖范围同时列出招标文件结构：评标办法评分项、投标文件格式章节各覆盖多少项。',
      '“已审样稿”要求每一章都审批通过；审批功能下一轮才做，所以这里置灰，不能选。',
      '每次导出都会生成一个新文件，旧文件不会被覆盖；历史列表里可以随时重新下载。',
    ]"
  >
    <template #actions>
      <button class="btn" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新' }}</button>
      <button class="btn primary" :disabled="exporting || loading || selectingRevision || !chapterTotal" @click="runExport">
        {{ exporting ? '正在生成 Word…' : '导出审阅草稿' }}
      </button>
    </template>

    <div v-if="!projectId" class="empty">
      <p><b>还没有项目 ID</b></p>
      <p>请从左侧“目录与响应”等页面进入，或在入口页先填写项目 ID；本页按项目导出，不按成果包导出。</p>
    </div>

    <template v-else>
      <div v-if="error" class="notice error">{{ error }}</div>
      <div v-if="notice" class="notice" :class="{ warn: noticeKind === 'warn' }">{{ notice }}</div>

      <section class="panel">
        <div class="panel-head">
          <h2>导出设置</h2>
          <span class="muted small">{{ project?.name || projectId }}</span>
        </div>
        <label class="mode-card" :class="{ active: mode === 'review_draft' }">
          <input v-model="mode" type="radio" value="review_draft" />
          <div>
            <b>审阅草稿（review_draft）</b>
            <p>可带内部引用 [n] 与“待确认事项”，供内部审查；封面标注 POC、非正式投标文件。</p>
          </div>
        </label>
        <label class="mode-card disabled">
          <input v-model="mode" type="radio" value="reviewed_sample" disabled />
          <div>
            <b>已审样稿（reviewed_sample）</b>
            <p>要求所有包含章节审批有效。POC 未实现审批流，暂不可选，也不会导出冒充已审的样稿。</p>
          </div>
        </label>
        <div class="actions-row">
          <button class="btn primary" :disabled="exporting || loading || selectingRevision || !chapterTotal" @click="runExport">
            {{ exporting ? '正在生成 Word…' : '导出审阅草稿' }}
          </button>
          <button v-if="lastExport" class="btn ok" @click="download(lastExport)">下载刚生成的文件</button>
          <span class="muted small">每次导出生成新文件，不覆盖历史文件。</span>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head"><h2>本次出稿版本</h2></div>
        <p class="muted small">默认使用最新稿；已核对的旧稿可单独选择。新试稿不会替换本页已选版本，问题单与 Word 使用同一版本。</p>
        <table class="history">
          <thead><tr><th>章节</th><th>出稿版本</th></tr></thead>
          <tbody>
            <tr v-for="c in level1Chapters" :key="c.id">
              <td>{{ c.order_no }}. {{ c.title }}</td>
              <td>
                <select v-if="c.latest_revision" :value="exportRevision(c)?.id"
                  :disabled="loading || selectingRevision || exporting" @change="selectRevision(c, $event.target.value)">
                  <option v-for="r in (revisionChoices[c.id] || [])" :key="r.id" :value="r.id" :disabled="r.needs_recheck">
                    第 {{ r.revision }} 版{{ r.needs_recheck ? '（需重新核对）' : '' }}
                  </option>
                </select>
                <span v-else class="muted">尚未生成</span>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>本次覆盖范围</h2>
          <span class="muted small">目录覆盖按当前目录统计；正文与问题单按本次所选版本出稿</span>
        </div>
        <div class="stats">
          <div class="stat"><span>一级章节</span><b>{{ chapterTotal }} 章</b></div>
          <div class="stat"><span>二级小节</span><b>{{ subsectionCount }} 节</b></div>
          <div class="stat"><span>已生成正文</span><b class="ok-text">{{ generatedCount }} 章</b></div>
          <div class="stat"><span>未生成正文</span><b :class="{ 'warn-text': missingChapters.length }">{{ missingChapters.length }} 章</b></div>
          <div class="stat">
            <span>技术标评分项</span>
            <b v-if="hasTechnical">{{ technicalCovered }}/{{ technicalTotal }}</b>
            <b v-else class="warn-text">结构未识别</b>
          </div>
        </div>
        <p v-if="hasStructure" class="coverage-line">
          招标文件结构：
          <template v-if="scoringTotal">评标办法 {{ scoringTotal }} 个评分项，已覆盖 {{ scoringCovered }}；</template>
          <template v-else>评标办法评分项：结构未识别，覆盖率不可用；</template>
          <template v-if="formatTotal">投标文件格式 {{ formatTotal }} 项，已覆盖 {{ formatCovered }}。</template>
          <template v-else>投标文件格式：结构未识别，覆盖率不可用。</template>
          <template v-if="contentsTotal">方案内容清单 {{ contentsTotal }} 项，已覆盖 {{ contentsCovered }}。</template>
        </p>
        <p v-else class="coverage-line warn-text">招标文件结构未识别，覆盖率不可用；不得把“0/0”理解为全部通过。</p>
        <p v-if="hasTechnical" class="coverage-line">
          技术标评分项已覆盖 {{ technicalCovered }} 条、未覆盖 {{ Math.max(0, technicalTotal - technicalCovered) }} 条；
          商务/资信 {{ commercialCount }} 条、报价 {{ priceCount }} 条、评标规则 {{ rulesCount }} 条由其他分册或评标规则响应，不计入技术标缺章。
        </p>
        <p v-else class="coverage-line warn-text">
          未抽取到技术标评分项，技术标覆盖率不可用（不是 0/0 通过）；
          商务/资信 {{ commercialCount }} 条、报价 {{ priceCount }} 条、评标规则 {{ rulesCount }} 条。
        </p>
        <details v-if="missingChapters.length" class="missing">
          <summary>未生成正文的一级章节（Word 中写“本章待编写”）</summary>
          <div v-for="c in missingChapters" :key="c.id" class="missing-item">
            {{ c.order_no }}. {{ c.title }}
          </div>
        </details>
        <p v-else class="ok-text small">当前目录所有一级章节都已有正文版本。导出仍会附覆盖说明与引用附录。</p>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>问题单执行状态</h2>
          <span class="muted small">共 {{ issueRows.length }} 条；导出快照会绑定各章正文版本与问题单版本</span>
        </div>
        <div v-if="!issueRows.length" class="empty small">本次所选章节版本没有问题单记录。</div>
        <table v-else class="history">
          <thead><tr><th>章节</th><th>规则</th><th>状态</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="(it, i) in issueRows.slice(0, 60)" :key="i">
              <td>{{ it.chapter.order_no }}. {{ it.chapter.title }}</td>
              <td>{{ it.code }}</td>
              <td><span class="issue-status" :class="it.status || 'found'">{{ issueStatusLabel(it) }}</span></td>
              <td>{{ it.message }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>导出历史</h2>
          <span class="muted small">共 {{ exports.length }} 份</span>
        </div>
        <div v-if="!exports.length" class="empty small">还没有导出记录；点击上方“导出审阅草稿”生成第一份 Word。</div>
        <table v-else class="history">
          <thead>
            <tr><th>时间</th><th>模式</th><th>大小</th><th>文件</th><th>SHA256</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in exports" :key="item.id">
              <td>{{ formatTime(item.created_at) }}</td>
              <td>{{ item.mode_label || item.mode }}</td>
              <td>{{ formatSize(item.size_bytes) }}</td>
              <td class="file">{{ item.file_name }}</td>
              <td class="mono">{{ shortSha(item.sha256) }}</td>
              <td><button class="btn small" :disabled="downloadingId === item.id" @click="download(item)">
                {{ downloadingId === item.id ? '下载中…' : '下载' }}
              </button></td>
            </tr>
          </tbody>
        </table>
      </section>

      <div class="disclaimer">
        <b>这是审阅草稿，不是正式投标文件。</b>
        封面、页脚与覆盖说明都会标注 POC；未生成正文的一级章节明确写“本章待编写”，二级小节标题包含在一级章节正文内。正式投标前仍需补齐全部章节、走完审批，并按招标文件格式复核。
      </div>
    </template>
  </PageShell>
</template>

<style scoped>
.btn { padding: 7px 16px; border: 0; border-radius: 8px; cursor: pointer; background: #5b6b7c; color: #fff; font-size: 13px; }
.btn.primary { background: #176b87; }
.btn.ok { background: #168b82; }
.btn.small { padding: 5px 12px; font-size: 12px; }
.btn[disabled] { background: #9aa5b1; cursor: not-allowed; }
.notice { background: #eef8f2; color: #1c5c3c; border-radius: 8px; padding: 9px 13px; margin-bottom: 12px; font-size: 13px; }
.notice.error { background: #fdecea; color: #a8071a; }
.notice.warn { background: #fff6e8; color: #81540e; }
.panel { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; }
.panel-head { display: flex; justify-content: space-between; align-items: baseline; gap: 14px; margin-bottom: 12px; }
.panel-head h2 { margin: 0; font-size: 15px; color: #15344d; }
.mode-card { display: flex; align-items: flex-start; gap: 10px; border: 1px solid #dce7eb; border-radius: 10px; padding: 11px 13px; margin-bottom: 9px; cursor: pointer; color: #193448; }
.mode-card.active { border-color: #176b87; background: #f3f9fb; }
.mode-card.disabled { opacity: .62; cursor: not-allowed; background: #f7f9fa; }
.mode-card input { margin-top: 3px; }
.mode-card b { font-size: 13px; }
.mode-card p { margin: 3px 0 0; color: #526d79; font-size: 12px; line-height: 1.6; }
.actions-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 10px; }
.stats { display: flex; flex-wrap: wrap; gap: 26px; padding: 4px 0 10px; }
.stat { display: flex; flex-direction: column; gap: 2px; font-size: 12px; color: #6d8290; }
.stat b { font-size: 20px; color: #193448; font-weight: 650; }
.stat b.ok-text { color: #168b82; }
.stat b.warn-text { color: #81540e; }
.coverage-line { margin: 0; color: #3c5563; font-size: 13px; line-height: 1.75; }
.missing { margin-top: 10px; border-top: 1px dashed #e3ebee; padding-top: 8px; font-size: 12px; color: #526d79; }
.missing summary { cursor: pointer; color: #81540e; }
.missing-item { margin-top: 4px; line-height: 1.7; }
.ok-text { color: #168b82; }
.warn-text { color: #81540e; }
.history { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.history th { text-align: left; color: #6d8290; font-weight: 500; border-bottom: 1px solid #dce7eb; padding: 8px 7px; }
.history td { border-bottom: 1px solid #edf3f5; padding: 9px 7px; color: #33484f; vertical-align: middle; }
.history .file { max-width: 320px; word-break: break-all; }
.history .mono { font-family: Consolas, monospace; color: #6d8290; }
.issue-status { display: inline-block; padding: 0 7px; border-radius: 9px; font-size: 10.5px; background: #eef2f5; color: #526d79; }
.issue-status.applied { background: #eef8f2; color: #1c7c43; }
.issue-status.verified { background: #e8f6f5; color: #168b82; }
.issue-status.suggested { background: #fff6e8; color: #965808; }
.issue-status.found { background: #fdecea; color: #a8071a; }
.empty { background: #fff; border: 1px dashed #cfe0e5; border-radius: 12px; padding: 40px 20px; text-align: center; color: #526d79; }
.empty p { margin: 4px 0; }
.disclaimer { margin-top: 16px; background: #fff6e8; border: 1px solid #f2dfbd; border-radius: 10px; padding: 12px 16px; color: #81540e; font-size: 13px; line-height: 1.8; }
.muted { color: #6d8290; }
.small { font-size: 12px; }
@media (max-width: 860px) { .history .file { max-width: 150px; } }
</style>
