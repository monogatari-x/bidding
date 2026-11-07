<script setup>
import PageShell from '../components/PageShell.vue'
</script>

<template>
  <PageShell
    code="P07" title="任务与用量" purpose="阶段、任务、尝试、耗时与金额（估算/实际/未知分开）；重试发起新尝试。"
    :fields="[
      'job.stage：parse/extract/retrieve/generate/review/render；限定本成果包授权范围',
      'attempt.status：running/succeeded/failed/unknown（unknown 不伪装成免费失败）',
      'usage：estimated/actual 分开；actual 未知为 null 不为 0；币种一致才可加总',
      'token 明细与管理员可见的 provider_request_id；密钥永不显示',
      '刷新不是重跑；仅可重试状态允许 POST retry（新 attempt、预算重检）',
    ]"
    :help="[
      '这页以后用来看后台任务的进度和费用：解析、生成、审查各自跑了多久、花了多少钱。',
      '费用分三种：实际花了多少、预计多少、供应商超时说不清的记“未知”——不会把未知当成 0 元。',
      '任务失败可以重试，每次重试是新的尝试，会重新算预算；刷新页面不会重新跑任务。',
      '当前是占位页，POC 阶段还没实现。',
    ]"
  />
</template>
