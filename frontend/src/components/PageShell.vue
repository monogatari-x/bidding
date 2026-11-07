<script setup>
defineProps({
  code: { type: String, required: true },
  title: { type: String, required: true },
  purpose: { type: String, required: true },
  fields: { type: Array, default: () => [] },
  help: { type: Array, default: () => [] },
})
</script>

<template>
  <div class="demo-banner"><b>技术标 POC</b><span>{{ purpose }}</span></div>
  <div class="page-head">
    <div><h1>{{ title }}</h1><p>{{ code }} · 资料范围、来源和状态均以当前项目数据为准</p></div>
    <div class="actions"><slot name="actions" /></div>
  </div>
  <slot />

  <section v-if="help.length" class="page-help">
    <h2>这页是干嘛的（大白话）</h2>
    <ul>
      <li v-for="(h, i) in help" :key="i">{{ h }}</li>
    </ul>
  </section>
</template>

<style scoped>
.demo-banner{display:flex;align-items:center;gap:10px;padding:11px 14px;background:#fff6e8;border:1px solid #f2dfbd;border-radius:10px;color:#81540e;margin-bottom:20px;font-size:12px}
.demo-banner b{white-space:nowrap}
.page-head{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin:0 0 20px}
.page-head h1{margin:0;font-size:22px;letter-spacing:-.02em}
.page-head p{margin:5px 0 0;color:#6d8290}
.actions{display:flex;gap:9px;align-items:center}
.page-help{margin:26px 0 8px;background:#fff;border:1px solid #dce7eb;border-radius:12px;padding:18px 22px}
.page-help h2{margin:0 0 10px;font-size:15px;color:#15344d}
.page-help ul{margin:0;padding-left:20px;color:#3c5563;font-size:13px;line-height:1.9}
.page-help li{margin:2px 0}
.page-help li::marker{color:#168b82}
@media(max-width:720px){.page-head{display:block}.actions{margin-top:12px}}
</style>
