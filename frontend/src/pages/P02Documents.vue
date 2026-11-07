<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PageShell from '../components/PageShell.vue'
import ApiState from '../components/ApiState.vue'
import ProcessingProgress from '../components/ProcessingProgress.vue'
import { apiFetch, ApiError, apiUrl } from '../api/client'

const route = useRoute()
const projectId = computed(() => String(route.params.projectId || ''))
const usableProject = computed(() => projectId.value && !projectId.value.startsWith(':'))
const lots = ref([]); const docs = ref([]); const loading = ref(false); const error = ref(''); const busy = ref(false); const notice = ref(''); const noticeKind = ref('ok'); const expanded = ref(null); const details = ref({}); const ocrBusy = ref(false); const ocrRunningId = ref('')
const delTarget = ref(null); const delBusy = ref(false)
// 分页查看器（D6）：一次取该版本的页列表，翻页/跳页，页文本可更正
const viewer = ref(null); const jumpNo = ref(1)
const processingRef = ref(null)
const form = ref({ title:'', role:'tender', classification:'unclassified', scope:'project_common', lotIds:[], file:null })
const ROLES = [['tender','招标文件'],['addendum','补遗/澄清'],['base','基础资料'],['reference','历史参考'],['standard','规范'],['corporate','企业证明']]
const CLS = [['unclassified','待分类 · 禁止外发'],['public','公开'],['redacted_allowed','获准脱敏外发'],['local_only','仅本地']]
const roleName = v => ROLES.find(x=>x[0]===v)?.[1] || v
const clsName = v => CLS.find(x=>x[0]===v)?.[1] || v
const fmtSize = n => n > 1048576 ? (n/1048576).toFixed(1)+' MB' : Math.max(1,Math.round(n/1024))+' KB'
// 非上传文件类资料：公开检索网页、历史回放表、标准核验元数据、人工采用决定——都直接入库，无"解析"概念
const STRUCTURED_PARSERS = ['research-text','reference-table','verified-standard-metadata','human-decision']
const TEXT_PARSERS = ['pypdf-textlayer','python-docx-virtualpage', ...STRUCTURED_PARSERS]
const runFor = d => (details.value[d.latest_version?.id]?.parse_runs||[]).find(r=>TEXT_PARSERS.includes(r.parser_id))
// 公开检索资料：网页正文直接入库，没有"页"的概念，展示与上传文件区分
const isResearchDoc = d => runFor(d)?.parser_id === 'research-text'
// 历史回放/标准核验/人工决定等结构化资料
const isStructuredDoc = d => STRUCTURED_PARSERS.includes(runFor(d)?.parser_id) && runFor(d)?.parser_id !== 'research-text'
const structuredLabel = d => ({'reference-table':'历史回放数据','verified-standard-metadata':'标准核验元数据','human-decision':'人工采用记录'})[runFor(d)?.parser_id] || '结构化资料'
const isDocx = d => d.latest_version?.mime === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
const parserName = id => id==='python-docx-virtualpage' ? 'DOCX 虚拟页' : id==='paddleocr' ? '扫描页 OCR' : id==='research-text' ? '公开检索资料' : id==='reference-table' ? '历史回放数据' : id==='verified-standard-metadata' ? '标准核验元数据' : id==='human-decision' ? '人工采用记录' : 'PDF 文字层'
const QUALITY_NAMES = { textlayer:'文字层', ocr:'OCR', docx:'DOCX 虚拟页', empty_or_scan:'空白/扫描页', corrected:'人工更正' }
const qualName = q => QUALITY_NAMES[q] || q || '未知'
const versionsOf = d => (d.versions?.length ? d.versions : (d.latest_version ? [d.latest_version] : []))
const coverageOf = v => { const r = (details.value[v.id]?.parse_runs||[]).find(x=>TEXT_PARSERS.includes(x.parser_id)); return r ? `${r.parsed_pages}/${r.total_pages} 页` : '未解析' }
const ocrDone = d => (details.value[d.latest_version?.id]?.parse_runs||[]).filter(r=>r.parser_id==='paddleocr').reduce((n,r)=>n+(r.parsed_pages||0),0)
const ocrRunFor = d => (details.value[d.latest_version?.id]?.parse_runs||[]).find(r=>r.parser_id==='paddleocr')
const statusOf = d => { if (ocrRunningId.value===d.latest_version?.id) return 'OCR 识别中'; if (isResearchDoc(d)) return '检索资料'; if (isStructuredDoc(d)) return structuredLabel(d); const o = ocrRunFor(d); const t = runFor(d); if (o && ocrDone(d) >= (t?.review_page_nos?.length || 0)) return '解析完成'; if (!t) return '未解析'; return t.status==='succeeded'?'解析完成':t.status==='needs_review'?'需人工核对':t.status }
// 分页查看器：页数取解析台账（文字层/OCR/DOCX 虚拟页），真正页文本按需从 pages 接口加载
const pageCount = d => runFor(d)?.total_pages || 0
const currentPage = computed(() => viewer.value?.pages?.[viewer.value.index] || null)
function setNotice(text, kind = 'ok'){ notice.value = text; noticeKind.value = kind }
function refHint(details){
  if (!details) return ''
  const parts = []
  if (details.requirements) parts.push(`${details.requirements} 条要求`)
  if (details.facts) parts.push(`${details.facts} 条事实`)
  return parts.length ? `（被 ${parts.join('、')}引用）` : ''
}
async function refresh(){ if(!usableProject.value)return; loading.value=true; error.value=''; try{ [lots.value,docs.value]=await Promise.all([apiFetch(`/api/v1/projects/${projectId.value}/lots`),apiFetch(`/api/v1/projects/${projectId.value}/documents`)]); details.value={}; await Promise.all(docs.value.filter(d=>d.latest_version).map(d=>detail(d.latest_version.id, true))) }catch(e){error.value=`${e.code}：${e.message}`}finally{loading.value=false} }
onMounted(refresh)
function setFile(e){form.value.file=e.target.files?.[0]||null}
async function submit(){ if(!form.value.file){setNotice('请选择一个 PDF 或 DOCX 文件','error');return} if(form.value.scope==='selected_lots'&&!form.value.lotIds.length){setNotice('指定标段至少选择一个标段','error');return} busy.value=true;notice.value='';try{const fd=new FormData();fd.append('file',form.value.file);fd.append('role',form.value.role);fd.append('classification',form.value.classification);fd.append('scope',form.value.scope);if(form.value.title)fd.append('title',form.value.title);form.value.lotIds.forEach(id=>fd.append('lot_ids',id));const resp=await fetch(apiUrl(`/api/v1/projects/${projectId.value}/documents`),{method:'POST',headers:{'X-POC-User':localStorage.getItem('pocUser')||'alice'},body:fd});const body=await resp.json().catch(()=>({}));if(!resp.ok)throw new ApiError(body.code||'HTTP_ERROR',body.message||`HTTP ${resp.status}`,body.details||{},body.request_id||'',resp.status);setNotice(`上传成功：${body.title}，正在建立解析台账`);form.value.file=null;form.value.title='';await refresh();await parse(body.latest_version.id)}catch(e){setNotice(`上传失败：${e.code} · ${e.message}`,'error')}finally{busy.value=false}}
async function parse(id){busy.value=true;try{const run=await apiFetch(`/api/v1/document-versions/${id}/parse`,{method:'POST'});setNotice(run.status==='succeeded'?`解析完成：${run.parsed_pages}/${run.total_pages} 页`:`解析完成但需核对：${run.parsed_pages} 页文字层，${run.blank_pages} 页待核对，${run.failed_pages} 页失败`);await refresh();expanded.value=id;await detail(id,true)}catch(e){setNotice(`解析失败：${e.code} · ${e.message}`,'error')}finally{busy.value=false}}
async function detail(id, silent){ if(!silent) expanded.value=expanded.value===id?null:id; const isOpen=expanded.value===id; if(!isOpen && !silent) return; try{ if(!details.value[id]) details.value[id]=await apiFetch(`/api/v1/document-versions/${id}`); const d=docs.value.find(x=>x.latest_version?.id===id); for(const v of versionsOf(d||{})){ if(v.id!==id && !details.value[v.id]) details.value[v.id]=await apiFetch(`/api/v1/document-versions/${v.id}`) } if(!silent) await nextTick(()=>scrollDetailIntoView(id)) }catch(e){ if(!silent) error.value=`${e.code}：${e.message}` } }

function scrollDetailIntoView(id){ const el=document.querySelector(`[data-detail-id="${id}"]`); if(!el) return; const r=el.getBoundingClientRect(); const vh=window.innerHeight||document.documentElement.clientHeight; if(r.top<0 || r.bottom>vh) el.scrollIntoView({ block:'nearest' }) }
async function runOcr(d){ if(d.latest_version?.id) await processingRef.value?.startOcr(d.latest_version.id) }

function askDeleteDoc(d){ delTarget.value={ kind:'document', doc:d } }
function askDeleteRun(d, run){ delTarget.value={ kind:'run', doc:d, run } }
async function confirmDelete(){
  const t=delTarget.value; if(!t) return; delBusy.value=true
  try{
    if(t.kind==='document'){
      await apiFetch(`/api/v1/documents/${t.doc.id}`, { method:'DELETE' })
      delTarget.value=null
      setNotice(`已删除资料《${t.doc.title}》：仅从列表隐藏，原文与引用保留`)
    } else {
      const res=await apiFetch(`/api/v1/parse-runs/${t.run.id}`, { method:'DELETE' })
      delTarget.value=null
      setNotice(`已删除解析记录 ${parserName(t.run.parser_id)}@${t.run.parser_version}（含 ${res.blocks} 个原文块）`)
    }
    await refresh()
  }catch(e){
    delTarget.value=null
    setNotice(e.status===409 ? `删除被拒绝（${e.code}）：${e.message}${refHint(e.details)}` : `删除失败：${e.code} · ${e.message}`, 'error')
  }finally{ delBusy.value=false }
}
const hasOcr = d => !!(details.value[d.latest_version?.id]?.parse_runs||[]).find(r=>r.parser_id==='paddleocr'&&(r.status==='succeeded'||r.status==='needs_review'))

// ---------- 分页查看器 / 页文本更正（D6） ----------
function viewerParser(d){
  const r = runFor(d)
  if (r) return `${parserName(r.parser_id)}@${r.parser_version}`
  const o = ocrRunFor(d)
  return o ? `${parserName(o.parser_id)}@${o.parser_version}` : '未解析'
}
async function openViewer(d){
  const vid = d.latest_version?.id
  if (!vid) return
  viewer.value = { docTitle: d.title, versionId: vid, parser: viewerParser(d), pages: [], index: 0,
    draft: '', reason: '', instruction: '', notice: '', noticeKind: 'ok', busy: false, history: [], showHistory: false }
  try {
    const pages = await apiFetch(`/api/v1/document-versions/${vid}/pages`)
    if (!pages.length) {
      viewer.value.notice = '该版本还没有页级原文块：点“解析”后再打开分页查看'
      viewer.value.noticeKind = 'error'
      return
    }
    viewer.value.pages = pages
    setViewerIndex(0)
  } catch (e) { viewer.value.notice = `加载页文本失败（${e.code}）：${e.message}`; viewer.value.noticeKind = 'error' }
}
function closeViewer(){ viewer.value = null }
function setViewerIndex(i){
  const v = viewer.value
  if (!v || !v.pages.length) return
  v.index = Math.min(Math.max(0, i), v.pages.length - 1)
  const p = v.pages[v.index]
  v.draft = p.text || ''
  v.reason = ''
  v.showHistory = false
  v.history = []
  jumpNo.value = p.page_no
}
function jumpToPage(){
  const v = viewer.value
  if (!v || !v.pages.length) return
  const target = Number(jumpNo.value)
  let idx = v.pages.findIndex(p => p.page_no === target)
  if (idx < 0) idx = v.pages.findIndex(p => p.page_no >= target)
  if (idx < 0) idx = v.pages.length - 1
  setViewerIndex(idx)
}
function clearDraft(){
  const v = viewer.value
  if (!v) return
  v.draft = ''
  v.notice = '编辑框已清空，点“保存更正”后生效；不会删除原文块'
  v.noticeKind = 'warn'
}
function patchCurrentPage(block){
  const v = viewer.value
  const p = v && v.pages[v.index]
  if (!p) return
  const next = { ...p, text: block.text, extraction_quality: block.extraction_quality, corrected: true }
  v.pages.splice(v.index, 1, next)
  v.draft = block.text
}
async function saveCorrection(restore){
  const v = viewer.value
  const p = currentPage.value
  if (!v || !p) return
  v.busy = true
  try {
    const body = restore
      ? { restore: true, reason: v.reason || null }
      : { text: v.draft, reason: v.reason || null }
    const r = await apiFetch(`/api/v1/source-blocks/${p.block_id}`, {
      method: 'PUT', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' },
    })
    if (!r.changed) {
      v.notice = '内容没有变化，未生成新的更正记录'
      v.noticeKind = 'warn'
    } else {
      // 首次更正时记住原文，保证“恢复原文”按钮可用（服务端也保存了 old_text）
      if (!restore && !p.original_text) p.original_text = p.text
      patchCurrentPage(r.block)
      const marked = []
      if (r.requirements_marked) marked.push(`${r.requirements_marked} 条要求`)
      if (r.facts_marked) marked.push(`${r.facts_marked} 条事实`)
      v.notice = `已保存更正${restore ? '（恢复原文）' : ''}${marked.length ? `；引用该页的 ${marked.join('、')} 已标记“原文已修改，需复核”` : ''}`
      v.noticeKind = 'ok'
      const cur = v.pages[v.index]
      if (cur) cur.corrections_count = (cur.corrections_count || 0) + 1
      if (v.showHistory) await loadHistory()
      await detail(v.versionId, true)
    }
  } catch (e) {
    v.notice = `保存失败（${e.code}）：${e.message}`
    v.noticeKind = 'error'
  } finally { v.busy = false }
}
async function rerecognizeCurrentPage(){
  const v = viewer.value
  const p = currentPage.value
  if (!v || !p) return
  const instruction = (v.instruction || '').trim()
  if (!instruction) {
    v.notice = '请先填写修改意见，再点“重新识别本页”'
    v.noticeKind = 'warn'
    return
  }
  v.busy = true
  v.notice = '正在按意见重新识别本页（OCR 页约 30 秒；文字层页重新解析）…'
  v.noticeKind = 'ok'
  try {
    const r = await apiFetch(`/api/v1/source-blocks/${p.block_id}/rerecognize`, {
      method: 'POST',
      body: JSON.stringify({ instruction }),
      headers: { 'Content-Type': 'application/json' },
    })
    if (!r.changed) {
      v.notice = '重新识别结果与当前文本一致，未生成新的更正记录'
      v.noticeKind = 'warn'
    } else {
      if (!p.original_text) p.original_text = p.text
      patchCurrentPage(r.block)
      const marked = []
      if (r.requirements_marked) marked.push(`${r.requirements_marked} 条要求`)
      if (r.facts_marked) marked.push(`${r.facts_marked} 条事实`)
      v.notice = `已按意见重新识别（${r.mode}）${marked.length ? `；引用该页的 ${marked.join('、')} 已标记“原文已修改，需复核”` : ''}`
      v.noticeKind = r.warnings && r.warnings.length ? 'warn' : 'ok'
      const cur = v.pages[v.index]
      if (cur) cur.corrections_count = (cur.corrections_count || 0) + 1
      if (v.showHistory) await loadHistory()
      await detail(v.versionId, true)
    }
  } catch (e) {
    v.notice = `重新识别失败（${e.code}）：${e.message}`
    v.noticeKind = 'error'
  } finally { v.busy = false }
}
async function loadHistory(){
  const v = viewer.value
  const p = currentPage.value
  if (!v || !p) return
  try {
    v.history = await apiFetch(`/api/v1/source-blocks/${p.block_id}/corrections`)
    v.showHistory = true
  } catch (e) {
    v.notice = `加载更正历史失败（${e.code}）：${e.message}`
    v.noticeKind = 'error'
  }
}
function onViewerKey(e){
  if (!viewer.value) return
  const tag = (e.target && e.target.tagName || '').toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return
  if (e.key === 'ArrowLeft') { e.preventDefault(); setViewerIndex(viewer.value.index - 1) }
  else if (e.key === 'ArrowRight') { e.preventDefault(); setViewerIndex(viewer.value.index + 1) }
  else if (e.key === 'Escape') closeViewer()
}
onMounted(() => window.addEventListener('keydown', onViewerKey))
onUnmounted(() => window.removeEventListener('keydown', onViewerKey))
</script>

<template>
<PageShell code="P02" title="资料与解析" :purpose="usableProject ? `项目 ${projectId}：PDF 文字层、扫描页本地 OCR 与 DOCX 虚拟页解析均已接入。` : '请先从入口选择一个项目，资料和解析结果会绑定到该项目。'" :help="[
  '这页是“资料入库与解析”：把招标文件、补遗、图纸等资料传进系统，系统自动读出文字，供后面提取要求和写标书用。',
  '左侧是已经上传的资料和解析状态；右侧是上传入口：选文件、填标题（不填就用文件名）、选用途和外发级别、选适用范围。',
  '“外发级别”决定这份资料能不能发给外部 AI：待分类的文件默认禁止外发；“适用范围”决定它属于整个项目还是某个标段。',
  '“解析”先读 PDF 自带的文字层（秒级）。如果状态显示“需人工核对”，说明有几页是扫描件（图片），点“OCR 扫描页”用本地 OCR 把图片里的字认出来（每页约 30 秒，4 页约 2 分钟）。',
  'DOCX 文件没有固定页码，系统按约 2500 字切成一页页“虚拟页”，页码从 1 开始，表格按行读成“单元格 | 单元格”。',
  '点“详情”能看到解析记录与识别出来的文字原文，方便核对项目编号、工期这类关键信息；旧版 .doc 暂不支持，请另存为 .docx 再上传。',
  '分页查看器里可以直接改页文本；也可以填“修改意见 + 重新识别本页”，OCR 页会重新跑 OCR、PDF 文字层页会重新解析，结果写成更正历史并提示引用该页的要求/事实需要复核，旧文本不会丢。',
]">
<template #actions><button class="btn" :disabled="!usableProject" @click="refresh">刷新资料</button></template>
<div v-if="!usableProject" class="card empty-project"><div class="empty-icon">▤</div><h2>尚未选择项目</h2><p>当前地址使用的是原型占位参数。请返回入口填写真实项目 ID。</p><router-link class="btn primary" to="/">返回项目入口</router-link></div>
<template v-else>
<div v-if="notice" class="notice notice-gap" :class="noticeKind === 'error' ? 'error' : 'success'">{{ notice }}</div>
<div class="grid two">
<section class="card"><ProcessingProgress ref="processingRef" :project-id="projectId" @completed="refresh" /><div class="card-head"><h2>项目资料与解析状态</h2><span class="chip blue">{{ docs.length }} 个文件</span></div>
<ApiState :loading="loading" :error="error" :empty="!docs.length" empty-text="尚无资料，请从右侧上传第一份招标文件"><div class="table-wrap"><table class="table"><thead><tr><th>文件 / 版本</th><th>页覆盖</th><th>状态</th><th></th></tr></thead><tbody><template v-for="d in docs" :key="d.id"><tr><td><div class="row-title">{{ d.title }}</div><div class="small-text muted">v{{ d.latest_version?.revision??'-' }} · {{ roleName(d.role) }} · {{ clsName(d.classification) }}</div><div class="mono">{{ fmtSize(d.latest_version?.size_bytes??0) }} · {{ (d.latest_version?.sha256||'').slice(0,12) }}</div></td><td><span v-if="isResearchDoc(d)" class="muted">网页正文已入库</span><span v-else-if="isStructuredDoc(d)" class="muted">结构化资料（非文件）</span><span v-else-if="runFor(d)">{{ runFor(d).parsed_pages }} {{ isDocx(d) ? '虚拟页' : '文字层' }} / {{ runFor(d).total_pages }} 页</span><span v-else class="muted">尚未解析</span><div v-if="ocrRunningId===d.latest_version?.id" class="small-text amber-text">OCR 识别中，4 页约 2 分钟…</div><div v-else-if="ocrRunFor(d)" class="small-text ok-text">OCR {{ ocrDone(d) }}/{{ runFor(d)?.review_page_nos?.length || 0 }} 扫描页</div></td><td><span class="chip" :class="statusOf(d)==='解析完成'?'green':statusOf(d)==='需人工核对'?'amber':'blue'">{{ statusOf(d) }}</span></td><td class="actions-cell"><button v-if="runFor(d)?.status==='needs_review' && ocrDone(d) < (runFor(d)?.review_page_nos?.length || 0)" class="btn small teal" :disabled="processingRef?.busy" :title="runFor(d).review_page_nos?.join('、')" @click="runOcr(d)">{{ processingRef?.busy?'处理中…':'OCR 扫描页' }}</button><button class="btn small primary" :disabled="busy" @click="parse(d.latest_version.id)">解析</button><button class="btn small" @click="detail(d.latest_version.id)">{{ expanded===d.latest_version.id?'收起':'详情' }}</button><button class="btn small danger" @click="askDeleteDoc(d)">删除</button></td></tr><tr v-if="expanded===d.latest_version?.id" class="detail-row" :data-detail-id="d.latest_version.id"><td colspan="4">
  <div v-if="!(details[d.latest_version.id]?.parse_runs||[]).length" class="small-text muted run-empty">暂无解析记录：点上方“解析”建立解析台账。</div>
  <div v-for="run in details[d.latest_version.id]?.parse_runs||[]" :key="run.id" class="run"><b>{{ parserName(run.parser_id) }}@{{ run.parser_version }}</b><span>{{ run.total_pages }} 页 = 成功 {{ run.parsed_pages }} + 失败 {{ run.failed_pages }}</span><span v-if="TEXT_PARSERS.includes(run.parser_id) && run.review_page_nos?.length" class="amber-text">待核对页：{{ run.review_page_nos.join('、') }}</span><span v-if="run.errors?.length" class="amber-text">{{ run.errors.map(e=>e.message).join('；') }}</span><button class="btn small danger run-del" :disabled="delBusy" @click="askDeleteRun(d, run)">删除记录</button></div>
  <div class="versions"><div class="small-text muted" style="margin:8px 0 4px">版本链（{{ versionsOf(d).length }} 个版本，新→旧）：</div><div v-for="v in versionsOf(d)" :key="v.id" class="version-row"><b>v{{ v.revision }}</b><span>{{ (v.mime||'').includes('wordprocessingml') ? 'DOCX 虚拟页' : 'PDF 文字层' }}</span><span>{{ fmtSize(v.size_bytes) }}</span><span class="mono">{{ v.sha256.slice(0,12) }}</span><span>{{ (v.created_at||'').slice(0,19).replace('T',' ') }}</span><span class="ok-text">页覆盖 {{ coverageOf(v) }}</span><span v-if="v.predecessor_id" class="muted">上一版 {{ String(v.predecessor_id).slice(0,8) }}</span></div></div>
  <div class="pages-entry">
    <div class="small-text muted">页文本按页查看与更正：{{ pageCount(d) ? `共 ${pageCount(d)} 页，逐页翻看` : '尚未解析' }}</div>
    <button class="btn small primary" :disabled="!pageCount(d)" @click="openViewer(d)">分页查看 / 更正页文本</button>
    <span class="small-text muted">原文按页显示，可逐页修改、清空或恢复原文；每次保存都会留更正历史与审计。</span>
  </div>
</td></tr></template></tbody></table></div></ApiState>
<div class="notice warn table-note">PDF 文字层、扫描页本地 OCR 与 DOCX 虚拟页解析已接入；OCR 仅处理文字层解析标记的待核对页（封面/分隔页等），全部本地执行不外发。块级定位与异步任务为预留项。</div></section>
<section class="card"><div class="card-head"><h2>选择本地文件</h2><span class="chip">仅项目成员可见</span></div><div class="file-drop"><b>选择 PDF / DOCX</b><p>文件先保存在本地服务，上传前请确认资料分级</p><input type="file" accept=".pdf,.doc,.docx" @change="setFile"><div class="small-text muted">{{ form.file?.name||'尚未选择文件' }}</div></div><div class="form-grid"><label>文件用途<select v-model="form.role" class="select"><option v-for="[v,l] in ROLES" :key="v" :value="v">{{ l }}</option></select></label><label>外发级别<select v-model="form.classification" class="select"><option v-for="[v,l] in CLS" :key="v" :value="v">{{ l }}</option></select></label><label class="full">标题（可选）<input v-model="form.title" class="input" placeholder="默认使用文件名"></label></div><div class="scope"><b>适用范围</b><label><input v-model="form.scope" type="radio" value="project_common"> 项目公共资料</label><label><input v-model="form.scope" type="radio" value="selected_lots"> 指定标段</label><div v-if="form.scope==='selected_lots'" class="lot-list"><label v-for="lot in lots" :key="lot.id"><input v-model="form.lotIds" type="checkbox" :value="lot.id"> {{ lot.code }} · {{ lot.name }}</label></div></div><button class="btn primary upload-btn" :disabled="busy" @click="submit">{{ busy?'处理中…':'上传并解析' }}</button><p class="small-text muted form-hint">待分类资料不会进入外部模型调用。</p></section>
</div>
<div v-if="delTarget" class="mask" @click.self="delTarget = null">
  <div class="dialog">
    <h3 v-if="delTarget.kind === 'document'">删除资料</h3>
    <h3 v-else>删除解析记录</h3>
    <p class="dq" v-if="delTarget.kind === 'document'">《{{ delTarget.doc.title }}》<br>仅从列表隐藏，不删除原文与引用（软删除）。如需彻底删除，请用接口 hard 模式并由系统检查引用。</p>
    <p class="dq" v-else>{{ parserName(delTarget.run.parser_id) }}@{{ delTarget.run.parser_version }}（{{ delTarget.run.total_pages }} 页 = 成功 {{ delTarget.run.parsed_pages }} + 失败 {{ delTarget.run.failed_pages }}）<br>将一并删除该次解析产出的原文块；若这些原文块已被要求/事实引用，系统会拒绝并说明原因。</p>
    <div class="row"><button class="btn danger" :disabled="delBusy" @click="confirmDelete">{{ delBusy ? '处理中…' : '确认删除' }}</button><button class="btn" :disabled="delBusy" @click="delTarget = null">取消</button></div>
  </div>
</div>

<div v-if="viewer" class="mask viewer-mask" @click.self="closeViewer">
  <div class="viewer">
    <div class="viewer-head">
      <div>
        <h3>{{ viewer.docTitle }}</h3>
        <div class="small-text muted">{{ viewer.parser }} · 共 {{ viewer.pages.length }} 页</div>
      </div>
      <button class="btn small" @click="closeViewer">关闭</button>
    </div>
    <div v-if="currentPage" class="viewer-toolbar">
      <button class="btn small" :disabled="viewer.index === 0" @click="setViewerIndex(viewer.index - 1)">上一页</button>
      <span class="pg-jump">第 <input v-model.number="jumpNo" class="pg-input" type="number" min="1" @keyup.enter="jumpToPage" /> / {{ viewer.pages.length }} 页</span>
      <button class="btn small" :disabled="viewer.index >= viewer.pages.length - 1" @click="setViewerIndex(viewer.index + 1)">下一页</button>
      <button class="btn small" @click="jumpToPage">跳转</button>
      <span class="small-text muted">当前显示第 {{ viewer.index + 1 }} 条 · 原文页 p{{ currentPage.page_no }}<template v-if="currentPage.printed_page">（印刷页 {{ currentPage.printed_page }}）</template></span>
      <span class="chip" :class="currentPage.corrected ? 'amber' : 'blue'">{{ currentPage.corrected ? '已更正' : qualName(currentPage.extraction_quality) }}</span>
    </div>
    <div v-if="viewer.notice" class="notice" :class="viewer.noticeKind === 'error' ? 'error' : viewer.noticeKind === 'warn' ? 'warn' : 'success'">{{ viewer.notice }}</div>
    <div v-if="currentPage" class="viewer-body">
      <textarea v-model="viewer.draft" class="page-text" spellcheck="false" aria-label="页文本"></textarea>
      <div class="viewer-side">
        <label class="reason-label">更正原因（可选）
          <input v-model="viewer.reason" class="input" placeholder="如：OCR 错字 / 页眉混入正文">
        </label>
        <button class="btn primary" :disabled="viewer.busy" @click="saveCorrection(false)">{{ viewer.busy ? '保存中…' : '保存更正' }}</button>
        <button class="btn" :disabled="viewer.busy" @click="clearDraft">清空本页</button>
        <button class="btn" :disabled="viewer.busy || !currentPage.original_text" :title="currentPage.original_text ? '' : '该页还没有更正历史'" @click="saveCorrection(true)">恢复原文</button>
        <p class="small-text muted viewer-hint">保存会新增一条更正历史并写审计；不会删除原文块，也不会自动改要求/事实的状态。引用该页的条目会被标记“原文已修改，需复核”。</p>
        <div class="rerecognize-box">
          <b>按意见重新识别本页</b>
          <input
            v-model="viewer.instruction"
            class="input"
            placeholder="例如：页眉混入正文，请去掉；服务期应为 45 日历天"
            :disabled="viewer.busy"
          />
          <button class="btn primary" :disabled="viewer.busy || !viewer.instruction.trim()" @click="rerecognizeCurrentPage">
            {{ viewer.busy ? '识别中…' : '重新识别本页' }}
          </button>
          <p class="small-text muted viewer-hint">OCR 页会重新跑 OCR，PDF 文字层页会重新解析；结果写成更正记录并标记引用条目需复核，不会删除旧文本。</p>
        </div>
        <button class="btn small" @click="loadHistory">更正历史（{{ currentPage.corrections_count || 0 }}）</button>
        <div v-if="viewer.showHistory" class="history">
          <div v-if="!viewer.history.length" class="small-text muted">暂无更正历史</div>
          <div v-for="(h, i) in viewer.history" :key="h.id" class="history-item">
            <b>#{{ i + 1 }}</b> {{ (h.created_at || '').slice(0, 19).replace('T', ' ') }} · {{ h.actor_name || '—' }}
            <div class="small-text muted">原因：{{ h.reason || '未填写' }}</div>
            <div class="small-text">改前 {{ (h.old_text || '').length }} 字 → 改后 {{ (h.new_text || '').length }} 字</div>
          </div>
        </div>
      </div>
    </div>
    <div v-else-if="!viewer.notice" class="small-text muted">正在加载页文本…</div>
  </div>
</div>
</template></PageShell>
</template>

<style scoped>
.grid.two{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(310px,.85fr);gap:16px}.card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}.card h2{font-size:15px}.table-wrap{overflow:auto}.table{width:100%;border-collapse:collapse}.table th,.table td{text-align:left;border-bottom:1px solid #edf1f2;padding:10px 9px;vertical-align:middle}.table th{font-size:11px;color:#6d8290;font-weight:600;background:#f9fbfc}.row-title{font-weight:600}.mono{font-family:Consolas,monospace;font-size:11px;color:#657c89}.actions-cell{white-space:nowrap}.actions-cell .btn{margin-left:5px}.detail-row td{background:#f7fafb}.run{display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:#526d79;padding:4px 0}.amber-text{color:#965808}.ok-text{color:#1c7c43}.notice-gap{margin-bottom:16px}.table-note{margin-top:14px}.file-drop{border:1px dashed #a9c5cc;background:#f7fbfc;border-radius:10px;padding:22px;text-align:center;color:#607984;margin-bottom:16px}.file-drop p{margin:5px 0 12px;font-size:12px}.file-drop input{max-width:230px}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px}.form-grid label,.scope{display:grid;gap:5px;color:#526d79;font-size:12px}.form-grid .full{grid-column:1/-1}.select,.input{width:100%;border:1px solid #dce7eb;border-radius:8px;background:#fff;padding:8px 10px;color:#193448}.scope{border-top:1px solid #edf1f2;padding-top:13px;margin-bottom:16px}.scope label{display:inline-flex;align-items:center;gap:6px;margin-right:12px}.lot-list{display:flex;flex-wrap:wrap;gap:8px;background:#f7fafb;border-radius:8px;padding:9px}.upload-btn{width:100%}.form-hint{margin-top:9px;text-align:center}.empty-project{text-align:center;padding:58px 24px}.empty-project h2{font-size:18px;margin:10px 0 5px}.empty-project p{max-width:480px;margin:0 auto 18px;color:#6d8290}.empty-icon{margin:auto;width:46px;height:46px;border-radius:14px;background:#eaf3f5;color:#176b87;display:grid;place-items:center;font-size:24px}.versions{margin-top:6px}.version-row{display:flex;gap:14px;flex-wrap:wrap;align-items:center;font-size:12px;color:#526d79;background:#fff;border:1px solid #e3ebee;border-radius:8px;padding:6px 10px;margin:4px 0}.version-row b{color:#193448}
.ocr-blocks .ocr-page{margin:6px 0;padding:8px 10px;background:#fff;border:1px solid #e3ebee;border-radius:8px;font-size:12px}.ocr-page pre{white-space:pre-wrap;margin:4px 0 0;color:#33484f;max-height:120px;overflow:auto}@media(max-width:1000px){.grid.two{grid-template-columns:1fr}}@media(max-width:600px){.form-grid{grid-template-columns:1fr}.form-grid .full{grid-column:auto}.table{min-width:680px}}
.notice.error{background:#fdecea;color:#a8071a}
.btn.danger{background:#a8071a;color:#fff;border:0;border-radius:4px;padding:4px 12px;cursor:pointer}
.btn:disabled{opacity:.6;cursor:not-allowed}
.quality{font-size:11px;color:#1668dc;background:#eef4fb;padding:0 6px;border-radius:3px;margin-left:6px}
.run-del{margin-left:auto}
.run-empty{margin:4px 0 2px}
.more-pages{margin:6px 0}
.pages-entry{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:10px;padding:10px 12px;background:#fff;border:1px solid #e3ebee;border-radius:8px}
.notice.warn{background:#fff6e8;color:#81540e}
.mask{position:fixed;inset:0;background:rgba(0,0,0,.35);display:grid;place-items:center;z-index:20}
.viewer-mask{z-index:30}
.viewer{background:#fff;border-radius:12px;padding:16px 18px;width:min(1040px,94vw);max-height:92vh;display:flex;flex-direction:column;color:#193448}
.viewer-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:10px}
.viewer-head h3{font-size:16px}
.viewer-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;font-size:12px;color:#526d79}
.pg-input{width:64px;border:1px solid #dce7eb;border-radius:6px;padding:4px 6px;font-size:13px}
.viewer-body{display:grid;grid-template-columns:minmax(0,1fr) 280px;gap:14px;min-height:0;flex:1}
.page-text{width:100%;min-height:52vh;max-height:62vh;overflow:auto;resize:vertical;border:1px solid #dce7eb;border-radius:8px;padding:10px 12px;font:13px/1.8 Consolas,"Microsoft YaHei",monospace;background:#fafbfd;color:#193448;white-space:pre-wrap}
.viewer-side{display:flex;flex-direction:column;gap:8px}
.reason-label{display:grid;gap:5px;font-size:12px;color:#526d79}
.viewer-hint{line-height:1.6}
.rerecognize-box{display:flex;flex-direction:column;gap:6px;border-top:1px dashed #e3ebee;padding-top:9px;margin-top:3px;font-size:12px;color:#176b87}
.rerecognize-box .input{width:100%}
.history{max-height:220px;overflow:auto;border-top:1px solid #edf1f2;padding-top:6px}
.history-item{font-size:12px;color:#526d79;border-bottom:1px dashed #edf1f2;padding:5px 0}
@media(max-width:860px){.viewer-body{grid-template-columns:1fr}.page-text{max-height:46vh}}
.dialog{background:#fff;border-radius:10px;padding:18px;width:460px;max-width:92vw;color:#193448;text-align:left}
.dialog h3{font-size:15px;margin-bottom:8px}
.dq{font-size:12px;color:#556;background:#f5f6f8;padding:10px;border-radius:6px;margin-bottom:10px;line-height:1.7}
.row{display:flex;gap:10px}
</style>
