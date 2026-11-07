<script setup>
import { ref } from 'vue'
import PageShell from '../components/PageShell.vue'
import ApiState from '../components/ApiState.vue'
import { apiFetch } from '../api/client'

const loading = ref(false)
const error = ref('')
const ok = ref('')

async function ping() {
  loading.value = true; error.value = ''; ok.value = ''
  try { const r = await apiFetch('/healthz'); ok.value = `后端在线：${r.app} / ${r.stage}` }
  catch (e) { error.value = `${e.code}：${e.message}（request_id=${e.requestId}）` }
  finally { loading.value = false }
}
</script>

<template>
  <PageShell
    code="P01" title="项目概览" :purpose="`项目 ${$route.params.projectId}：标段与3章范围、核对/审批进度、未处理问题、最近任务。`"
    :fields="[
      'project.name / engineering_type / service_stage / owner_id / deadline_at',
      'lot 切换重载要求/事实/章节，不复用上一标段缓存',
      'package.coverage_mode 固定 selected_chapters（3 个代表章节）',
      'progress.* 用真实数量与分母，不给虚构综合分',
      '空状态提供建项目入口；权限不足不泄露项目元数据',
    ]"
    :help="[
      '这页是项目总览：这个投标项目现在到哪一步、有哪些资料、要求核了多少、还有多少没做完。',
      '左上角可以切换标段；同一个项目里不同标段的要求、事实和章节是分开管理的，不能互相串用。',
      'POC 阶段只做技术标的 3 个代表章节，不是完整标书；页面上的进度用真实数量显示，不编一个好看的百分比。',
      '后续会在这里看到待办任务、风险和负责人；现在先作为流程入口。',
    ]"
  >
    <button @click="ping">测试后端连通</button>
    <ApiState :loading="loading" :error="error" :empty="!ok && !error && !loading" empty-text="未发起连通测试">
      <div class="ok">{{ ok }}</div>
    </ApiState>
  </PageShell>
</template>

<style scoped>.ok { color: #1c7c43; font-size: 13px; }</style>
