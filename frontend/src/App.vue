<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiFetch } from './api/client'
import { useRoute, useRouter } from 'vue-router'
import { useSessionStore } from './stores/session'

const identityReady = ref(false)
const identityError = ref('')
onMounted(async () => {
  try { const me = await apiFetch('/api/v1/auth/me'); session.user = me.display_name; identityReady.value = true }
  catch (e) { identityError.value = e.message || '请先登录工作台' }
})
const route = useRoute()
const router = useRouter()
const session = useSessionStore()
session.syncFromRoute(route)
router.afterEach((r) => session.syncFromRoute(r))

const navs = computed(() => {
  const p = session.projectId && !session.projectId.startsWith(':') ? session.projectId : ''
  const k = session.packageId && !session.packageId.startsWith(':') ? session.packageId : ''
  return [
    { code: '⌂', label: '项目工作台', to: '/' },
    { code: '▦', label: '项目概览', to: p ? `/projects/${p}/overview` : '/' },
    { code: '▤', label: '资料与解析', to: p ? `/projects/${p}/documents` : '/' },
    // 要求与事实按项目进入（POC 无独立成果包 ID）；无项目时回入口并提示先选项目
    { code: '✓', label: '要求与事实', to: p ? `/projects/${p}/confirm` : '/' },
    { code: '☷', label: '目录与响应', to: p ? `/projects/${p}/outline` : '/' },
    { code: '✎', label: '章节编写', to: p ? `/projects/${p}/chapters/` : '/' },
    { code: '⌕', label: '审查与导出', to: p ? `/projects/${p}/review` : (k ? `/packages/${k}/review` : '/') },
    { code: '♙', label: '专家人员库', to: '/personnel' },
    { code: '◆', label: '专业能力包', to: p ? `/projects/${p}/skills` : '/skills' },
    { code: '◷', label: '任务与用量', to: k ? `/packages/${k}/usage` : '/' },
  ]
})
const lots = ['LOT-A', 'LOT-B']
function switchLot(code) {
  if (session.lotCode !== code && !confirm('切换标段前请先保存或确认放弃未保存内容。继续？')) return
  session.lotCode = code
}
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <a class="workbench-return" href="/apps/workbench/internal-systems">← 返回工作台</a>
      <span class="crumb">技术标 / {{ route.meta?.title || '项目工作流' }}</span>
      <span class="ctx">当前标段
        <select :value="session.lotCode" @change="switchLot($event.target.value)">
        <option v-for="l in lots" :key="l" :value="l">{{ l === 'LOT-A' ? 'A 标段 · 河道勘察设计' : 'B 标段 · 水库安全评价' }}</option>
        </select>
         ｜ 用户 {{ session.user }}</span>
    </header>
    <div class="body">
      <nav class="sidenav">
        <router-link v-for="n in navs" :key="n.label" :to="n.to" class="nav-item" active-class="active">
          <b>{{ n.code }}</b> {{ n.label }}
        </router-link>
      </nav>
      <main class="main"><div class="content"><router-view v-if="identityReady" /><p v-else role="status">{{ identityError || '正在核对工作台登录…' }} <a v-if="identityError" href="/apps/workbench/auth">前往工作台登录</a></p></div></main>
    </div>
    <footer class="foot">技术标 POC：PDF 文字层与扫描页 OCR 已接入；DOCX 解析、版本链与异步任务为预留项。</footer>
  </div>
</template>

<style>
* { box-sizing: border-box; margin: 0; }
body { font-family: 'Microsoft YaHei', 'PingFang SC', sans-serif; background: #f5f6f8; color: #222; }
  .shell { display: flex; flex-direction: column; height: 100vh; }
.topbar { display: flex; justify-content: space-between; align-items: center; padding: 10px 16px; background: #16324f; color: #fff; }
.topbar small { opacity: .7; }
.ctx select { margin: 0 2px; }
.body { display: flex; flex: 1; overflow: hidden; }
.sidenav { width: 220px; background: #fff; border-right: 1px solid #e3e6ea; padding: 12px 0; }
.nav-item { display: block; padding: 10px 16px; color: #333; text-decoration: none; font-size: 14px; }
.nav-item.active { background: #eef4fb; border-right: 3px solid #16324f; }
.nav-item b { color: #6b7f95; margin-right: 6px; }
.content { flex: 1; padding: 20px; overflow: auto; }
.foot { padding: 6px 16px; background: #eef0f3; color: #78838f; font-size: 12px; }
</style>

<style>
:root{--navy:#15344d;--blue:#176b87;--teal:#168b82;--ink:#193448;--muted:#6d8290;--line:#dce7eb;--bg:#f3f7f8}
*{box-sizing:border-box}body{background:var(--bg);color:var(--ink);font:14px/1.55 "Microsoft YaHei","PingFang SC",Arial,sans-serif}
.shell{display:flex;flex-direction:column;height:100vh}.topbar{height:66px;flex:none;background:#fff;border-bottom:1px solid var(--line);padding:0 30px}.topbar .crumb{font-size:13px;color:var(--muted)}.ctx{display:flex;align-items:center;gap:10px}.topbar .ctx{color:var(--muted)}.topbar select{border:1px solid var(--line);border-radius:8px;padding:8px 28px 8px 10px;color:var(--ink);background:#fff}.body{display:flex;flex:1;min-height:0;overflow:hidden}.sidenav{flex:none;width:238px;background:var(--navy);border:0;padding:22px 14px}.sidenav:before{content:'水利投标 AI';display:block;color:#fff;font-weight:700;font-size:15px;padding:0 10px 5px}.nav-item{color:#c9dce5;border-radius:9px;padding:10px 12px;margin:3px 0}.nav-item:hover,.nav-item.active{background:#244b65;color:#fff}.main{min-width:0;flex:1;overflow:auto}.content{padding:24px 30px 40px;max-width:1600px;margin:auto;width:100%}.foot{display:none}
@media(max-width:720px){.shell{display:block;height:auto}.body{display:block;overflow:visible}.sidenav{width:100%;padding:12px}.nav-item{display:inline-block}.main{overflow:visible}.content{padding:16px 12px}.topbar{padding:0 14px}}
</style>

<style>
.workbench-return { color: var(--blue, #176b87); text-decoration: none; white-space: nowrap; border-radius: 6px; padding: 4px; }
.workbench-return:hover { text-decoration: underline; }
.workbench-return:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; }
.topbar { gap: 12px; flex-wrap: wrap; min-height: 66px; height: auto; padding-top: 8px; padding-bottom: 8px; }
</style>
