<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { apiFetch } from '../api/client'
const props = defineProps({ projectId: String, showExtract: Boolean })
const emit = defineEmits(['completed'])
const tasks = ref([]), error = ref(''), starting = ref(false)
const active = computed(() => tasks.value.find(t => ['queued', 'running', 'unknown'].includes(t.status)))
const latest = computed(() => active.value || tasks.value[0])
let timer, disposed = false, request = 0
const seen = new Set()
async function refresh() {
  const id = props.projectId, seq = ++request
  if (!id) return
  try {
    const data = await apiFetch(`/api/v1/projects/${id}/processing-tasks`)
    if (disposed || seq !== request || id !== props.projectId) return
    tasks.value = data
    for (const task of data) if (['succeeded', 'failed'].includes(task.status) && !seen.has(task.id)) {
      seen.add(task.id); emit('completed')
    }
  } catch (e) { if (!disposed && seq === request) error.value = e.message }
}
async function poll() { await refresh(); if (!disposed) timer = setTimeout(poll, 2500) }
async function start(path) {
  if (starting.value || active.value) return
  starting.value = true; error.value = ''
  try { await apiFetch(path, { method: 'POST' }); await refresh() }
  catch (e) { error.value = e.message }
  finally { starting.value = false }
}
function startOcr(id) { return start(`/api/v1/document-versions/${id}/ocr-task`) }
function extract() { return start(`/api/v1/projects/${props.projectId}/extract`) }
async function resolve() {
  if (!active.value || starting.value) return
  starting.value = true; error.value = ''
  try { await apiFetch(`/api/v1/processing-tasks/${active.value.id}/resolve`, { method: 'POST' }); await refresh() }
  catch (e) { error.value = e.message }
  finally { starting.value = false }
}
defineExpose({ startOcr, busy: computed(() => starting.value || Boolean(active.value)) })
onMounted(poll)
watch(() => props.projectId, () => { tasks.value = []; seen.clear(); error.value = ''; refresh() })
onUnmounted(() => { disposed = true; request++; clearTimeout(timer) })
</script>

<template>
  <section class="processing" aria-live="polite">
    <div class="processing-head"><b>资料处理</b><button v-if="showExtract" :disabled="starting || !!active" @click="extract">{{ starting ? '正在提交…' : active ? '资料处理中' : latest?.kind === 'extraction' && latest.status === 'failed' ? '继续抽取要求与事实' : '开始抽取要求与事实' }}</button></div>
    <p v-if="showExtract" class="hint">完成文字解析和扫描页OCR后，点击抽取。结果进入待核对列表；刷新页面不会重复启动。</p>
    <template v-if="latest"><p>{{ latest.kind === 'ocr' ? '扫描页识别' : '要求与事实抽取' }} · {{ ({ queued: '等待中', running: '处理中', succeeded: '已完成', failed: '未完成', unknown: '中断待核对' })[latest.status] }}：{{ latest.progress.stage }}</p><p v-if="latest.progress.total">{{ latest.progress.done || 0 }} / {{ latest.progress.total }} {{ latest.kind === 'ocr' ? '页' : '批' }}<span v-if="latest.kind === 'extraction'"> · 本次新增要求 {{ latest.progress.requirements || 0 }} 条、事实 {{ latest.progress.facts || 0 }} 条</span></p><progress v-if="latest.progress.total" :value="latest.progress.done || 0" :max="latest.progress.total" /><p v-if="latest.error" class="error">{{ latest.error }}<span v-if="latest.progress.failed_stage">（{{ latest.progress.failed_stage }}）</span></p><button v-if="latest.status === 'unknown'" :disabled="starting" @click="resolve">确认旧进程已停止，解除中断状态</button></template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="latest?.progress.semantic_review_rejected" class="hint">复核已标记 {{ latest.progress.semantic_review_rejected }} 条事实不通过，{{ latest.progress.facts_remaining_candidates }} 条事实保留待核对。</p>
    <p v-if="latest?.kind === 'extraction' && ['failed', 'unknown'].includes(latest.status)" class="hint">继续时会跳过已保存的批次。若网络中断导致某批未返回，其计费情况无法确认，继续会重新调用该批。</p>
  </section>
</template>

<style scoped>
.processing{padding:15px 18px;border:1px solid #dce7eb;border-radius:10px;background:#fff;margin-bottom:15px;font-size:13px;color:#334f65}.processing-head{display:flex;align-items:center;justify-content:space-between;gap:12px}.processing p{margin:8px 0 0}.processing .hint{color:#687e89;font-size:12px}.processing button{background:#176b87;color:white;border:0;border-radius:7px;padding:8px 12px;cursor:pointer}.processing button:disabled{opacity:.55;cursor:default}.processing progress{width:100%;height:10px;margin-top:8px}.processing .error{color:#a8071a}
</style>
