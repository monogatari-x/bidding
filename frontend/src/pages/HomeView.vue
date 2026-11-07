<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useSessionStore } from '../stores/session'
import PageShell from '../components/PageShell.vue'
import { apiFetch } from '../api/client'

const router = useRouter()
const session = useSessionStore()

const ENGINEERING_TYPES = [
  { value: 'river', label: '河道治理' },
  { value: 'reservoir', label: '水库工程' },
  { value: 'irrigation', label: '灌区工程' },
  { value: 'water_supply', label: '供水工程' },
  { value: 'other', label: '其他' },
]
const STAGE_OPTIONS = ['项目建议书', '可行性研究', '初步设计', '招标设计', '施工图设计']
const ROLE_LABEL = { owner: '负责人', admin: '管理员', writer: '编写', reviewer: '审阅' }

const projects = ref([])
const loading = ref(false)
const error = ref('')
const notice = ref('')
const showArchived = ref(false)

const showCreate = ref(false)
const creating = ref(false)
const form = ref({
  name: '',
  engineering_type: 'river',
  service_stage: '初步设计',
  deadline_at: '',
})

const archiveTarget = ref(null)
const archiving = ref(false)

const deleteTarget = ref(null)
const deleteInput = ref('')
const deleting = ref(false)

const advancedProjectId = ref(session.projectId || '')
const advancedPackageId = ref(session.packageId || '')

const deleteReady = computed(
  () => !!deleteTarget.value && deleteInput.value === deleteTarget.value.name,
)

const help = [
  '这是项目工作台：一个项目就是一次投标任务。新建后点“进入”即可开始上传资料、核对要求与事实、生成技术标章节。',
  '项目列表只显示你自己参与的项目；别人的项目不会出现在这里，也看不到名称。',
  '归档不是删除：归档只是把项目从默认列表里隐藏，资料、要求、事实、章节和导出全都保留，切到“显示已归档”后随时可以恢复。',
  '删除是永久操作，不可恢复：会把这个项目的资料原件、解析记录、要求、事实、章节版本、反馈和导出记录一起清掉，并删除服务器上的导出文件。',
  '为防止误删，删除前必须输入完整项目名；如果项目只是暂时不用，请优先选择归档。',
]

function typeLabel(value) {
  return ENGINEERING_TYPES.find((item) => item.value === value)?.label || value
}
function roleLabel(value) {
  return ROLE_LABEL[value] || value
}
function fmtDate(value) {
  return value ? String(value).replace('T', ' ').slice(0, 16) : '—'
}
function setNotice(text, kind = 'ok') {
  notice.value = text
  noticeKind.value = kind
}
const noticeKind = ref('ok')

async function load() {
  loading.value = true
  error.value = ''
  try {
    projects.value = await apiFetch(
      `/api/v1/projects?include_archived=${showArchived.value ? 'true' : 'false'}`,
    )
  } catch (e) {
    error.value = `加载项目失败 ${e.code}：${e.message}（request_id=${e.requestId}）`
  } finally {
    loading.value = false
  }
}

function enterProject(project) {
  session.projectId = project.id
  session.packageId = ''
  router.push(`/projects/${project.id}/overview`)
}

async function createProject() {
  const name = form.value.name.trim()
  if (!name) {
    setNotice('请填写项目名称。', 'error')
    return
  }
  creating.value = true
  setNotice('')
  try {
    const project = await apiFetch('/api/v1/projects', {
      method: 'POST',
      body: JSON.stringify({
        name,
        engineering_type: form.value.engineering_type,
        service_stage: form.value.service_stage.trim() || '初步设计',
        deadline_at: form.value.deadline_at
          ? new Date(form.value.deadline_at).toISOString()
          : null,
      }),
    })
    session.projectId = project.id
    session.packageId = ''
    showCreate.value = false
    form.value = { name: '', engineering_type: 'river', service_stage: '初步设计', deadline_at: '' }
    router.push(`/projects/${project.id}/overview`)
  } catch (e) {
    setNotice(`新建项目失败 ${e.code}：${e.message}`, 'error')
  } finally {
    creating.value = false
  }
}

function askArchive(project) {
  archiveTarget.value = project
}

async function confirmArchive() {
  const project = archiveTarget.value
  if (!project) return
  archiving.value = true
  try {
    await apiFetch(`/api/v1/projects/${project.id}/archive`, { method: 'POST' })
    archiveTarget.value = null
    setNotice(`已归档「${project.name}」。数据全部保留，可在“显示已归档”中恢复。`)
    await load()
  } catch (e) {
    setNotice(`归档失败 ${e.code}：${e.message}`, 'error')
  } finally {
    archiving.value = false
  }
}

async function restoreProject(project) {
  try {
    await apiFetch(`/api/v1/projects/${project.id}/unarchive`, { method: 'POST' })
    setNotice(`已恢复「${project.name}」，项目重新出现在默认列表。`)
    await load()
  } catch (e) {
    setNotice(`恢复失败 ${e.code}：${e.message}`, 'error')
  }
}

function askDelete(project) {
  deleteTarget.value = project
  deleteInput.value = ''
}

function closeDelete() {
  if (deleting.value) return
  deleteTarget.value = null
  deleteInput.value = ''
}

async function confirmDelete() {
  const project = deleteTarget.value
  if (!project || !deleteReady.value) return
  deleting.value = true
  try {
    const result = await apiFetch(`/api/v1/projects/${project.id}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirm_name: deleteInput.value }),
    })
    if (session.projectId === project.id) {
      session.projectId = ''
      session.packageId = ''
    }
    deleteTarget.value = null
    deleteInput.value = ''
    const c = result.counts || {}
    setNotice(
      `已永久删除「${project.name}」：资料 ${c.documents || 0} 份、要求 ${c.requirement_revisions || 0} 条、` +
        `事实 ${c.fact_revisions || 0} 条、章节 ${c.chapters || 0} 个、导出 ${c.export_jobs || 0} 个，` +
        `导出文件 ${result.export_files_removed || 0} 个。`,
    )
    await load()
  } catch (e) {
    if (e.code === 'CONFIRM_NAME_MISMATCH') {
      setNotice('项目名不一致，后端拒绝删除。请逐字输入完整项目名。', 'error')
    } else {
      setNotice(`删除失败 ${e.code}：${e.message}`, 'error')
    }
  } finally {
    deleting.value = false
  }
}

function saveAdvanced() {
  session.projectId = advancedProjectId.value.trim()
  session.packageId = advancedPackageId.value.trim()
  if (session.projectId) {
    router.push(`/projects/${session.projectId}/overview`)
  } else {
    setNotice('已清空当前项目。')
  }
}

onMounted(load)
</script>

<template>
  <PageShell
    code="P00"
    title="项目工作台"
    purpose="新建、进入、归档或删除项目；每个项目的数据完全隔离，删除不可恢复。"
    :help="help"
  >
    <template #actions>
      <button class="btn primary" data-testid="new-project" @click="showCreate = !showCreate">
        {{ showCreate ? '收起新建表单' : '新建项目' }}
      </button>
    </template>

    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice" :class="noticeKind">{{ notice }}</div>

    <section v-if="showCreate" class="create-card">
      <h2>新建项目</h2>
      <p class="muted">名称和工程类型用于生成封面与目录；服务阶段和截止时间可以稍后调整。</p>
      <div class="create-grid">
        <label class="field wide">
          <span>项目名称 *</span>
          <input v-model="form.name" data-testid="project-name" maxlength="200" placeholder="例如：某河道治理工程勘察设计" />
        </label>
        <label class="field">
          <span>工程类型 *</span>
          <select v-model="form.engineering_type" data-testid="project-type">
            <option v-for="item in ENGINEERING_TYPES" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </label>
        <label class="field">
          <span>服务阶段 *</span>
          <input v-model="form.service_stage" data-testid="project-stage" list="d13-stage-options" maxlength="100" placeholder="例如：初步设计" />
          <datalist id="d13-stage-options">
            <option v-for="stage in STAGE_OPTIONS" :key="stage" :value="stage" />
          </datalist>
        </label>
        <label class="field">
          <span>截止时间（可选）</span>
          <input v-model="form.deadline_at" data-testid="project-deadline" type="datetime-local" />
        </label>
      </div>
      <div class="row">
        <button class="btn primary" data-testid="create-project" :disabled="creating" @click="createProject">
          {{ creating ? '创建中…' : '创建并进入' }}
        </button>
        <button class="btn" :disabled="creating" @click="showCreate = false">取消</button>
      </div>
    </section>

    <div class="toolbar">
      <span class="muted">
        共 {{ projects.length }} 个项目{{ showArchived ? '（含已归档）' : '' }}
      </span>
      <label class="switch">
        <input v-model="showArchived" data-testid="show-archived" type="checkbox" @change="load" />
        显示已归档
      </label>
    </div>

    <div v-if="loading" class="empty">正在加载项目…</div>
    <div v-else-if="!projects.length" class="empty">
      <p>还没有项目。</p>
      <p class="muted">点右上角“新建项目”开始；如果你应该能看到某个项目，请确认自己已被加入项目成员。</p>
    </div>
    <div v-else class="project-grid">
      <article
        v-for="project in projects"
        :key="project.id"
        class="project-card"
        :class="{ archived: project.status === 'archived' }"
        data-testid="project-card"
        :data-project-id="project.id"
      >
        <div class="card-head">
          <h2>{{ project.name }}</h2>
          <span class="state" :class="project.status">
            {{ project.status === 'archived' ? '已归档' : '进行中' }}
          </span>
        </div>
        <p class="meta">
          {{ typeLabel(project.engineering_type) }} ｜ {{ project.service_stage }}
          <template v-if="project.deadline_at"> ｜ 截止 {{ fmtDate(project.deadline_at) }}</template>
        </p>
        <div class="stats">
          <span><b>{{ project.chapter_count }}</b> 章节</span>
          <span><b>{{ project.document_count }}</b> 资料</span>
          <span>我的角色：{{ roleLabel(project.role) }}</span>
        </div>
        <p class="muted small">最近更新：{{ fmtDate(project.updated_at) }}</p>
        <div class="card-actions">
          <button class="btn primary" data-testid="enter-project" @click="enterProject(project)">进入</button>
          <button
            v-if="project.status !== 'archived'"
            class="btn"
            data-testid="archive-project"
            @click="askArchive(project)"
          >归档</button>
          <button
            v-else
            class="btn ok"
            data-testid="unarchive-project"
            @click="restoreProject(project)"
          >恢复</button>
          <button class="btn bad ghost" data-testid="delete-project" @click="askDelete(project)">
            删除
          </button>
        </div>
      </article>
    </div>

    <details class="advanced">
      <summary>高级：手动输入项目 ID（兼容旧链接）</summary>
      <p class="muted">
        如果你手上只有一长串项目 UUID（例如从旧文档或接口调试记录里拿到的），可以在这里直接填入会话并进入。
        日常请优先使用上面的项目列表。
      </p>
      <div class="form">
        <label class="field">
          <span>项目 ID（UUID）</span>
          <input v-model="advancedProjectId" data-testid="advanced-project-id" placeholder="例如：52e51056-f87e-4f83-9264-a95379f6e7a5" />
        </label>
        <label class="field">
          <span>成果包 ID（可选）</span>
          <input v-model="advancedPackageId" data-testid="advanced-package-id" placeholder="留空即可" />
        </label>
        <button class="btn" data-testid="advanced-save" @click="saveAdvanced">保存到会话</button>
      </div>
    </details>

    <div v-if="archiveTarget" class="mask" @click.self="archiveTarget = null">
      <div class="dialog">
        <h3>归档项目</h3>
        <p class="dq">{{ archiveTarget.name }}</p>
        <p>归档后，这个项目只会从默认列表里隐藏；资料、要求、事实、章节和导出记录全部保留，随时可以恢复，不会删除任何数据。</p>
        <div class="row">
          <button class="btn primary" data-testid="confirm-archive" :disabled="archiving" @click="confirmArchive">
            {{ archiving ? '归档中…' : '确认归档' }}
          </button>
          <button class="btn" :disabled="archiving" @click="archiveTarget = null">取消</button>
        </div>
      </div>
    </div>

    <div v-if="deleteTarget" class="mask" @click.self="closeDelete">
      <div class="dialog danger">
        <h3>永久删除项目（不可逆）</h3>
        <p class="dq">{{ deleteTarget.name }}</p>
        <p>这项操作会永久删除该项目的：</p>
        <ul class="danger-list">
          <li>资料原件、解析记录与原文块</li>
          <li>要求、事实与全部确认记录</li>
          <li>技术标章节、章节版本与目录调整历史</li>
          <li>用户反馈、导出记录与服务器上的导出文件</li>
        </ul>
        <p class="warn-text">删除后无法恢复。如果只是暂时不用，请改用“归档”。</p>
        <label class="field">
          <span>请逐字输入完整项目名以确认：<code>{{ deleteTarget.name }}</code></span>
          <input v-model="deleteInput" data-testid="delete-confirm-name" autocomplete="off" placeholder="输入上面的项目名" />
        </label>
        <p v-if="deleteInput && !deleteReady" class="warn-text">项目名不一致，删除按钮保持禁用。</p>
        <div class="row">
          <button
            class="btn bad"
            data-testid="confirm-delete"
            :disabled="!deleteReady || deleting"
            @click="confirmDelete"
          >{{ deleting ? '删除中…' : '永久删除' }}</button>
          <button class="btn" :disabled="deleting" @click="closeDelete">取消</button>
        </div>
      </div>
    </div>
  </PageShell>
</template>

<style scoped>
.btn { padding: 6px 14px; border: 0; border-radius: 8px; cursor: pointer; background: #5b6b7c; color: #fff; font-size: 13px; }
.btn.primary { background: #176b87; }
.btn.ok { background: #168b82; }
.btn.bad { background: #a8071a; }
.btn.bad.ghost { background: #fff; color: #a8071a; border: 1px solid #e3b4b9; }
.btn[disabled] { background: #9aa5b1; cursor: not-allowed; border-color: #9aa5b1; }
.notice { background: #eef8f2; color: #1c5c3c; border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; }
.notice.error { background: #fdecea; color: #a8071a; }
.muted { color: #6d8290; }
.small { font-size: 12px; }
.create-card { background: #fff; border: 1px solid #cfe0e5; border-radius: 12px; padding: 18px 20px; margin-bottom: 16px; }
.create-card h2 { margin: 0 0 4px; font-size: 16px; color: #15344d; }
.create-card p { margin: 0 0 14px; font-size: 12px; }
.create-grid { display: grid; grid-template-columns: repeat(2, minmax(220px, 1fr)); gap: 12px 16px; }
.field { display: grid; gap: 5px; font-size: 12.5px; color: #33484f; }
.field.wide { grid-column: 1 / -1; }
.field input, .field select { padding: 7px 9px; border: 1px solid #c8d6dc; border-radius: 7px; font: inherit; font-size: 13px; color: #193448; background: #fff; }
.field code { background: #f5f6f8; border-radius: 5px; padding: 1px 6px; color: #a8071a; }
.row { display: flex; gap: 10px; margin-top: 14px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; margin: 4px 0 12px; font-size: 12.5px; }
.switch { display: flex; align-items: center; gap: 6px; color: #33484f; cursor: pointer; }
.empty { background: #fff; border: 1px dashed #cfe0e5; border-radius: 12px; padding: 44px 20px; text-align: center; color: #526d79; }
.empty p { margin: 4px 0; }
.project-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 14px; }
.project-card { background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 16px 18px; display: flex; flex-direction: column; gap: 7px; }
.project-card.archived { background: #fafbfc; opacity: 0.82; }
.card-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.card-head h2 { margin: 0; font-size: 16px; color: #15344d; line-height: 1.4; }
.state { border-radius: 999px; padding: 2px 9px; font-size: 11px; white-space: nowrap; background: #e6f5f0; color: #168b82; }
.state.archived { background: #eef0f3; color: #6d8290; }
.meta { margin: 0; font-size: 12.5px; color: #526d79; }
.stats { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12px; color: #33484f; }
.stats b { color: #176b87; font-size: 14px; }
.card-actions { display: flex; gap: 8px; margin-top: 5px; }
.advanced { margin-top: 22px; background: #fff; border: 1px solid #dce7eb; border-radius: 12px; padding: 14px 18px; }
.advanced summary { cursor: pointer; font-size: 13px; color: #526d79; }
.advanced p { margin: 10px 0; font-size: 12px; }
.advanced .form { display: grid; gap: 10px; max-width: 520px; }
.advanced .btn { justify-self: start; }
.mask { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.4); display: grid; place-items: center; z-index: 20; padding: 20px; }
.dialog { background: #fff; border-radius: 12px; padding: 20px; width: 520px; max-width: 100%; max-height: 90vh; overflow: auto; }
.dialog h3 { margin: 0 0 10px; font-size: 16px; color: #15344d; }
.dialog.danger h3 { color: #a8071a; }
.dq { font-size: 13px; color: #15344d; background: #f5f6f8; padding: 9px 11px; border-radius: 7px; margin: 8px 0 12px; font-weight: 600; word-break: break-all; }
.dialog p { font-size: 13px; line-height: 1.7; color: #33484f; margin: 6px 0; }
.danger-list { margin: 6px 0 10px; padding-left: 20px; font-size: 12.5px; color: #526d79; line-height: 1.8; }
.warn-text { color: #a8071a !important; font-size: 12.5px !important; }
@media (max-width: 720px) { .create-grid { grid-template-columns: 1fr; } .project-grid { grid-template-columns: 1fr; } }
</style>
