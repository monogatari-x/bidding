<script setup>
import { ref } from 'vue'

const props = defineProps({
  buttonText: { type: String, default: '重新识别此条' },
  busy: { type: Boolean, default: false },
  placeholder: { type: String, default: '修改意见，例如：这条应归为否决项 / 数值应为 50 万元' },
  oldLabel: { type: String, default: '' },
  oldText: { type: String, default: '' },
})
const emit = defineEmits(['submit'])
const instruction = ref('')

function submit() {
  const text = instruction.value.trim()
  if (!text || props.busy) return
  emit('submit', text)
}
</script>

<template>
  <details class="reextract-box">
    <summary>修改意见 / {{ buttonText }}</summary>
    <textarea v-model="instruction" rows="2" :placeholder="placeholder" />
    <div class="reextract-actions">
      <button class="reextract-btn" :disabled="busy || !instruction.trim()" @click="submit">
        {{ busy ? '识别中…' : buttonText }}
      </button>
      <span class="reextract-hint">会生成新版本，旧版本保留，且不会自动确认。</span>
    </div>
    <div v-if="oldText" class="reextract-old">
      <b>{{ oldLabel || '旧版本' }}</b>
      <div>{{ oldText }}</div>
    </div>
  </details>
</template>

<style scoped>
.reextract-box { margin-top: 8px; border-top: 1px dashed #e3ebee; padding-top: 6px; font-size: 12px; color: #526d79; }
.reextract-box summary { cursor: pointer; color: #176b87; }
.reextract-box textarea { width: 100%; margin: 7px 0 6px; border: 1px solid #c8d6dc; border-radius: 6px; padding: 6px 8px; font-family: inherit; font-size: 12px; color: #193448; background: #fbfdfe; resize: vertical; }
.reextract-actions { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.reextract-btn { padding: 4px 12px; border: 0; border-radius: 5px; background: #176b87; color: #fff; font-size: 12px; cursor: pointer; }
.reextract-btn[disabled] { background: #9aa5b1; cursor: not-allowed; }
.reextract-hint { color: #6d8290; font-size: 11px; }
.reextract-old { margin-top: 7px; background: #f5f6f8; border-radius: 6px; padding: 6px 9px; line-height: 1.6; color: #526d79; }
.reextract-old b { color: #81540e; margin-right: 5px; }
</style>
