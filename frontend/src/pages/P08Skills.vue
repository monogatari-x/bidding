<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
import { apiFetch } from '../api/client'

const route = useRoute()
const session = useSessionStore()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const projectId = computed(() => {
  const direct = String(route.params.projectId || '')
  if (UUID_RE.test(direct)) return direct
  return session.projectId || ''
})

const SKILL_NAME = 'water_design_v1'
const loading = ref(false)
const error = ref('')
const notice = ref('')
const noticeKind = ref('ok')
const detail = ref(null)
const versions = ref([])
const candidates = ref([])
const statusFilter = ref('all')
const generating = ref(false)
const busyId = ref('')
const rejectFor = ref(null)
const rejectReason = ref('')
const ruleView = ref(null)
const ruleLoading = ref(false)
const ruleError = ref('')
const ruleQuery = ref('')
const ruleFile = ref('')
let ruleRequest = 0
const ruleFiles = computed(() => (ruleView.value?.files || []).filter(f => !ruleQuery.value || `${f.path}\n${f.content}`.toLowerCase().includes(ruleQuery.value.toLowerCase())))
const currentRuleFile = computed(() => ruleFiles.value.find(f => f.path === ruleFile.value) || ruleFiles.value[0])
function ruleLabel(path) {
  if (path === 'system.md') return '全局写作要求'
  if (path === 'generation_brief.md') return '生成前要求'
  if (path.startsWith('chapters/')) return '章节规则 · ' + path.split('/').pop()
  if (path.startsWith('rules/')) return '审查规则 · ' + path.split('/').pop()
  if (path.startsWith('learned/')) return '院内补充 · ' + path.split('/').pop()
  return ({ 'manifest.yaml': '版本及章节配置', 'terminology.md': '专业术语', 'sources.md': '规则来源', 'river_methods.yaml': '专业方法', 'method_assets.yaml': '公式与图表' })[path] || path
}
async function viewRules(version) {
  const request = ++ruleRequest
  ruleView.value = null; ruleLoading.value = true; ruleError.value = ''; ruleQuery.value = ''
  try {
    const result = await apiFetch(`/api/v1/skills/${SKILL_NAME}/versions/${version}/content`)
    if (request !== ruleRequest) return
    ruleView.value = result
    ruleFile.value = result.files.some(f => f.path === 'system.md') ? 'system.md' : result.files[0]?.path || ''
  } catch (e) { if (request === ruleRequest) ruleError.value = e.message }
  finally { if (request === ruleRequest) ruleLoading.value = false }
}

const TYPE_LABEL = { rule: '规则', prompt: '提示词', terminology: '术语', example: '示例' }
const STATUS_LABEL = { draft: '待审批', approved: '已通过', rejected: '已驳回' }
const shownCandidates = computed(() =>
  candidates.value.filter((c) => statusFilter.value === 'all' || c.status === statusFilter.value),
)
const activeVersion = computed(() => versions.value.find((v) => v.status === 'active') || null)

function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const list = await apiFetch('/api/v1/skills')
    const item = (list || []).find((s) => s.name === SKILL_NAME) || (list || [])[0]
    if (!item) {
      error.value = '没有可用的专业能力包'
      return
    }
    detail.value = await apiFetch(`/api/v1/skills/${item.name}`)
    versions.value = await apiFetch(`/api/v1/skills/${item.name}/versions`)
    candidates.value = await apiFetch(`/api/v1/skills/${item.name}/candidates`)
  } catch (e) {
    error.value = `${e.code}：${e.message}`
  } finally {
    loading.value = false
  }
}

async function generateCandidates() {
  if (generating.value) return
  generating.value = true
  notice.value = ''
  try {
    const body = { limit: 20 }
    if (projectId.value) body.project_id = projectId.value
    const r = await apiFetch(`/api/v1/skills/${SKILL_NAME}/candidates:generate`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
    setNotice(
      `已从 ${r.feedback_count} 条反馈归纳出 ${r.candidates.length} 条候选${
        r.dropped?.length ? `，另有 ${r.dropped.length} 条因无法追溯或未通过脱敏被丢弃` : ''
      }。候选不会自动生效，需人工审批。`,
      r.dropped?.length ? 'warn' : 'ok',
    )
    await load()
  } catch (e) {
    setNotice(`生成候选失败 ${e.code}：${e.message}`, 'error')
  } finally {
    generating.value = false
  }
}

async function approve(candidate) {
  if (busyId.value) return
  if (!window.confirm(`采纳候选「${candidate.title}」？\n采纳后会写入专业包文件并新增一个小版本，旧版本保留、可回滚。`)) return
  busyId.value = candidate.id
  try {
    const r = await apiFetch(`/api/v1/skills/candidates/${candidate.id}/approve`, {
      method: 'POST',
    })
    setNotice(
      `已采纳「${r.candidate.title}」：专业包 ${r.previous_version} → ${r.version}；旧版本已置为 retired，可在版本表回滚。`,
    )
    await load()
  } catch (e) {
    setNotice(`审批失败 ${e.code}：${e.message}`, 'error')
  } finally {
    busyId.value = ''
  }
}

function openReject(candidate) {
  rejectFor.value = candidate
  rejectReason.value = ''
}
async function submitReject() {
  if (!rejectReason.value.trim()) {
    setNotice('驳回候选必须填写理由', 'warn')
    return
  }
  const candidate = rejectFor.value
  busyId.value = candidate.id
  try {
    await apiFetch(`/api/v1/skills/candidates/${candidate.id}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason: rejectReason.value.trim() }),
    })
    setNotice(`已驳回候选「${candidate.title}」。`)
    rejectFor.value = null
    await load()
  } catch (e) {
    setNotice(`驳回失败 ${e.code}：${e.message}`, 'error')
  } finally {
    busyId.value = ''
  }
}

async function activate(version) {
  if (!window.confirm(`回滚到 ${version.version}？\n会恢复该版本的专业包文件，当前版本保留为 retired。`)) return
  busyId.value = version.id
  try {
    const r = await apiFetch(`/api/v1/skills/${SKILL_NAME}/versions/${version.version}:activate`, {
      method: 'POST',
    })
    setNotice(`已回滚：${r.previous_version} → ${r.version}；下次生成将使用该版本。`)
    await load()
  } catch (e) {
    setNotice(`回滚失败 ${e.code}：${e.message}`, 'error')
  } finally {
    busyId.value = ''
  }
}

function pretty(value) {
  return JSON.stringify(value || {}, null, 2)
}

onMounted(load)
watch(projectId, load)
</script>

<template>
  <PageShell
    code="P08"
    title="专业能力包"
    :purpose="`水利率专业包 ${SKILL_NAME}：版本、院内沉淀规则与候选审批；候选不自动生效。`"
    :help="[
      '这页管理“专业能力包”：它规定技术标章节怎么写、哪些数值不能编、常用术语与审查规则。',
      '每个版本都有记录：采纳一条候选会新增一个小版本（例如 1.0.0 → 1.0.1），旧版本不会被删除，可以回滚。',
      '候选来自你在 P03/P04/P05 留下的意见（确认、驳回、重新识别、重做目录、重写章节），系统会把它们归纳成通用规则。',
      '候选必须引用具体反馈编号，且不允许出现项目名、地名或数字；不合格的建议会被系统直接丢弃。',
      '候选只有点“采纳”才会写入专业包；驳回必须写理由。采纳或回滚都不会改写历史章节，下一次生成才使用新版本。',
    ]"
  >
    <template #actions>
      <button class="btn primary" :disabled="generating" @click="generateCandidates">
        {{ generating ? '归纳中…' : '从最近反馈归纳候选' }}
      </button>
    </template>

    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice" :class="noticeKind">{{ notice }}</div>

    <div v-if="loading" class="empty">加载专业包中…</div>
    <template v-else-if="detail">
      <section class="skill-card">
        <div class="skill-head">
          <div>
            <h2>{{ detail.name }} <span class="ver">v{{ detail.version }}</span></h2>
            <p class="muted">
              适用范围：{{ detail.scope }} ｜ 状态：{{ detail.status === 'released' ? '正式可用' : detail.status === 'draft' ? '草稿（院内专家审核前）' : detail.status }}
              ｜ 章节指引 {{ detail.chapter_count }} 个 ｜ 审查规则 {{ detail.rule_count }} 条
            </p>
          </div>
          <div class="badges">
            <span class="pill">当前生效 {{ activeVersion?.version || detail.active_version }}</span>
            <span v-if="detail.has_learned_prompt" class="pill learned">含院内补充提示词</span>
            <span v-if="detail.learned_rule_count" class="pill learned">含 {{ detail.learned_rule_count }} 条沉淀规则</span>
          </div>
        </div>
        <div class="chapter-tags">
          <button class="btn tiny" @click="viewRules(detail.version)">查看当前版本规则</button>
          <span v-for="ch in detail.chapters" :key="ch.key" class="tag">{{ ch.key }} · {{ ch.title }}</span>
        </div>
        <p class="muted small">
          来源：{{ (detail.sources || []).map((s) => `${s.name}（${s.license}）`).join('、') }}；
          只吸收原则与结构，未复制第三方正文。
        </p>
      </section>

      <section v-if="ruleView || ruleLoading || ruleError" class="panel rule-view" aria-live="polite">
        <div class="rule-head"><h3>版本规则详情 <span v-if="ruleView">v{{ ruleView.version }} · {{ ruleView.status === 'active' ? '当前生效' : '历史版本' }}</span></h3><button class="btn tiny" @click="ruleRequest++; ruleView = null; ruleError = ''; ruleLoading = false">收起</button></div>
        <p v-if="ruleLoading">正在读取该版本规则…</p><p v-else-if="ruleError" class="notice error">{{ ruleError }}</p>
        <template v-else-if="ruleView"><p class="muted small">以下为该版本保存的完整规则，查看不会切换生效版本。</p><label class="rule-search">搜索规则<input v-model="ruleQuery" placeholder="如：文风、人员、工程概况" /></label><div class="rule-layout"><nav aria-label="规则文件"><button v-for="file in ruleFiles" :key="file.path" :class="{ chosen: currentRuleFile?.path === file.path }" @click="ruleFile = file.path">{{ ruleLabel(file.path) }}</button></nav><article v-if="currentRuleFile"><h4>{{ ruleLabel(currentRuleFile.path) }}</h4><p class="muted small">{{ currentRuleFile.path }}</p><pre>{{ currentRuleFile.content }}</pre></article><p v-else class="muted">没有找到匹配规则。</p></div></template>
      </section>
      <div class="grid">
        <section class="panel">
          <h3>版本记录 <span>{{ versions.length }}</span></h3>
          <table class="ver-table">
            <thead><tr><th>版本</th><th>状态</th><th>变更</th><th>时间</th><th></th></tr></thead>
            <tbody>
              <tr v-for="v in versions" :key="v.id">
                <td><b>{{ v.version }}</b></td>
                <td>
                  <button class="btn tiny view-rules" @click="viewRules(v.version)">查看规则</button>
                  <span class="state" :class="v.status">{{ v.status === 'active' ? '生效中' : '已退役' }}</span>
                </td>
                <td class="muted small">{{ v.change_summary || '—' }}</td>
                <td class="muted small">{{ (v.created_at || '').replace('T', ' ').slice(0, 19) }}</td>
                <td>
                  <button
                    v-if="v.status !== 'active'"
                    class="btn tiny"
                    :disabled="busyId === v.id"
                    @click="activate(v)"
                  >回滚到此版</button>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="panel">
          <h3>
            候选规则 <span>{{ candidates.length }}</span>
            <select v-model="statusFilter" class="filter">
              <option value="all">全部状态</option>
              <option value="draft">待审批</option>
              <option value="approved">已通过</option>
              <option value="rejected">已驳回</option>
            </select>
          </h3>
          <div v-if="!shownCandidates.length" class="muted small">
            暂无候选。先在 P03/P04/P05 留下意见，再点右上角“从最近反馈归纳候选”。
          </div>
          <div v-for="c in shownCandidates" :key="c.id" class="candidate" :class="c.status">
            <div class="cand-head">
              <span class="type" :class="c.type">{{ TYPE_LABEL[c.type] || c.type }}</span>
              <b>{{ c.title }}</b>
              <span class="state" :class="c.status">{{ STATUS_LABEL[c.status] || c.status }}</span>
            </div>
            <p v-if="c.rationale" class="rationale">{{ c.rationale }}</p>
            <pre class="diff">{{ pretty(c.diff_json) }}</pre>
            <div class="cand-meta">
              <span>基线 v{{ c.base_version }}</span>
              <span>来源反馈：{{ (c.source_feedback_ids || []).join('、') }}</span>
            </div>
            <p v-if="c.review_note" class="muted small">审核意见：{{ c.review_note }}</p>
            <div v-if="c.status === 'draft'" class="cand-ops">
              <button class="btn ok" :disabled="busyId === c.id" @click="approve(c)">
                {{ busyId === c.id ? '处理中…' : '采纳（生成新版本）' }}
              </button>
              <button class="btn bad" :disabled="busyId === c.id" @click="openReject(c)">驳回</button>
            </div>
          </div>
        </section>
      </div>
    </template>

    <div v-if="rejectFor" class="mask" @click.self="rejectFor = null">
      <div class="dialog">
        <h3>驳回候选</h3>
        <p class="dq">{{ rejectFor.title }}</p>
        <textarea v-model="rejectReason" rows="3" placeholder="驳回理由（必填）：例如已有同类规则/表述不适合本院流程"></textarea>
        <div class="row">
          <button class="btn bad" :disabled="busyId === rejectFor.id" @click="submitReject">提交驳回</button>
          <button class="btn" @click="rejectFor = null">取消</button>
        </div>
      </div>
    </div>
  </PageShell>
</template>

<style scoped>
.rule-view{margin-bottom:16px}.rule-head{display:flex;align-items:center;justify-content:space-between}.rule-head h3{margin:0}.rule-search{display:block;margin:12px 0;color:#526d79;font-size:12px}.rule-search input{margin-left:10px;padding:7px;border:1px solid #c8d6dc;border-radius:6px;width:min(380px,70%)}.rule-layout{display:grid;grid-template-columns:240px minmax(0,1fr);gap:16px;margin-top:12px}.rule-layout nav{max-height:560px;overflow:auto}.rule-layout nav button{display:block;width:100%;text-align:left;border:0;border-radius:5px;padding:9px;background:#f5f9fb;margin-bottom:4px;overflow-wrap:anywhere;color:#334f65;cursor:pointer}.rule-layout nav button.chosen{background:#dceef5;color:#176b87;font-weight:600}.rule-layout article{min-width:0}.rule-layout h4{margin:0 0 5px}.rule-layout pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:560px;overflow:auto;background:#f7fafb;padding:16px;font-size:13px;line-height:1.8}.view-rules{white-space:nowrap;margin-bottom:6px}@media(max-width:700px){.rule-layout{grid-template-columns:1fr}.rule-layout nav{max-height:180px}}
.btn { padding: 6px 14px; border: 0; border-radius: 8px; cursor: pointer; background: #5b6b7c; color: #fff; font-size: 13px; }
.btn.primary { background: #176b87; }
.btn.ok { background: #168b82; }
.btn.bad { background: #a8071a; }
.btn.tiny { padding: 3px 9px; font-size: 11px; background: #176b87; }
.btn[disabled] { background: #9aa5b1; cursor: not-allowed; }
.notice { background: #eef8f2; color: #1c5c3c; border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; }
.notice.error { background: #fdecea; color: #a8071a; }
.notice.warn { background: #fff6e8; color: #81540e; }
.empty { background: #fff; border: 1px dashed #cfe0e5; border-radius: 12px; padding: 44px 20px; text-align: center; color: #526d79; }
.skill-card { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 18px 20px; margin-bottom: 14px; }
.skill-head { display: flex; justify-content: space-between; gap: 18px; align-items: flex-start; }
.skill-head h2 { margin: 0; font-size: 20px; color: #15344d; }
.ver { color: #176b87; font-size: 15px; }
.muted { color: #6d8290; }
.small { font-size: 12px; }
.badges { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.pill { background: #eef4fb; color: #176b87; border-radius: 999px; padding: 3px 10px; font-size: 11.5px; white-space: nowrap; }
.pill.learned { background: #e6f5f0; color: #168b82; }
.chapter-tags { display: flex; gap: 7px; flex-wrap: wrap; margin: 13px 0 9px; }
.tag { background: #f7fbfc; border: 1px solid #dce7eb; color: #33484f; border-radius: 7px; padding: 4px 9px; font-size: 11.5px; }
.grid { display: grid; grid-template-columns: minmax(360px, 0.9fr) minmax(0, 1.1fr); gap: 14px; align-items: start; }
.panel { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 16px 18px; }
.panel h3 { margin: 0 0 12px; font-size: 14px; color: #15344d; display: flex; gap: 8px; align-items: center; }
.panel h3 span { color: #176b87; font-weight: 500; }
.filter { margin-left: auto; border: 1px solid #c8d6dc; border-radius: 7px; padding: 5px 8px; font-size: 12px; color: #193448; background: #fff; }
.ver-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.ver-table th, .ver-table td { border-bottom: 1px solid #edf3f5; padding: 8px 6px; text-align: left; vertical-align: top; }
.ver-table th { background: #f7fbfc; color: #526d79; font-weight: 600; }
.state { border-radius: 999px; padding: 1px 8px; font-size: 11px; background: #eef4fb; color: #176b87; white-space: nowrap; }
.state.active, .state.approved { background: #e6f5f0; color: #168b82; }
.state.rejected { background: #fdecea; color: #a8071a; }
.state.draft { background: #fff6e8; color: #81540e; }
.candidate { border: 1px solid #dce7eb; border-left: 3px solid #176b87; border-radius: 9px; padding: 11px 13px; margin-bottom: 10px; }
.candidate.approved { border-left-color: #168b82; }
.candidate.rejected { border-left-color: #a8071a; opacity: .8; }
.cand-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cand-head b { color: #15344d; font-size: 13.5px; }
.type { border-radius: 6px; padding: 1px 7px; font-size: 10.5px; background: #eef4fb; color: #176b87; }
.type.rule { background: #f2eefb; color: #6b4fa0; }
.type.terminology { background: #e6f5f0; color: #168b82; }
.type.example { background: #fff6e8; color: #81540e; }
.rationale { margin: 7px 0; font-size: 12.5px; color: #33484f; line-height: 1.65; }
.diff { margin: 8px 0; background: #f7fbfc; border: 1px solid #edf3f5; border-radius: 7px; padding: 8px 10px; font-size: 11.5px; line-height: 1.6; color: #193448; white-space: pre-wrap; max-height: 220px; overflow: auto; }
.cand-meta { display: flex; gap: 14px; flex-wrap: wrap; font-size: 11px; color: #6d8290; }
.cand-ops { display: flex; gap: 8px; margin-top: 9px; }
.mask { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid; place-items: center; z-index: 9; }
.dialog { background: #fff; border-radius: 10px; padding: 18px; width: 440px; }
.dialog h3 { margin: 0 0 8px; font-size: 15px; color: #15344d; }
.dq { font-size: 12px; color: #526d79; background: #f5f6f8; padding: 8px; border-radius: 6px; margin-bottom: 8px; }
textarea { width: 100%; border: 1px solid #c8d6dc; border-radius: 7px; padding: 8px; font: inherit; font-size: 13px; color: #193448; }
.row { margin-top: 10px; display: flex; gap: 10px; }
@media (max-width: 1100px) { .grid { grid-template-columns: 1fr; } }
</style>
