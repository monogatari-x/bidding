<script setup>
defineProps({
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  empty: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无数据' },
})
</script>

<template>
  <div class="api-state">
    <div v-if="loading" class="st loading">加载中…</div>
    <div v-else-if="error" class="st error">{{ error }}</div>
    <div v-else-if="empty" class="st empty">{{ emptyText }}</div>
    <slot v-else />
  </div>
</template>

<style scoped>
.st { padding: 12px; border-radius: 4px; font-size: 13px; margin: 8px 0; }
.loading { background: #eef4fb; color: #16324f; }
.error { background: #ffeceb; color: #a8071a; }
.empty { background: #f0f0f0; color: #666; }
</style>
