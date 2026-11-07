<script setup>
import { ref, watch, onBeforeUnmount, h } from 'vue'
import { apiUrl } from '../api/client'
const props = defineProps({ block: { type: Object, required: true }, revisionId: { type: String, required: true } })
const imageUrl = ref('')
const error = ref('')
let controller
function clear() { if (imageUrl.value) URL.revokeObjectURL(imageUrl.value); imageUrl.value = '' }
function mathNode(value) {
  if (typeof value === 'string') return h('mtext', value)
  if (Array.isArray(value)) return h('mrow', value.map(mathNode))
  const [key, pair] = Object.entries(value)[0]
  return h({ frac: 'mfrac', sup: 'msup', sub: 'msub' }[key], pair.map(mathNode))
}
const Formula = () => h('math', { xmlns: 'http://www.w3.org/1998/Math/MathML', display: 'block' }, [mathNode(props.block.asset.math)])
watch(() => [props.revisionId, props.block.id, props.block.asset_hash], async () => {
  controller?.abort(); clear(); error.value = ''
  if (props.block.type !== 'diagram') return
  const request = controller = new AbortController()
  try {
    const response = await fetch(apiUrl(`/api/v1/chapter-revisions/${props.revisionId}/assets/${encodeURIComponent(props.block.id)}.png`), {
      signal: request.signal, headers: { 'X-POC-User': localStorage.getItem('pocUser') || 'alice' },
    })
    if (!response.ok) throw new Error(`图示读取失败（${response.status}）`)
    const blob = await response.blob()
    if (!request.signal.aborted) imageUrl.value = URL.createObjectURL(blob)
  } catch (e) { if (e.name !== 'AbortError') error.value = e.message }
}, { immediate: true })
onBeforeUnmount(() => { controller?.abort(); clear() })
</script>

<template>
  <figure class="method-asset">
    <figcaption>{{ block.caption }}</figcaption>
    <template v-if="block.type === 'equation'">
      <Formula />
      <p>{{ block.asset.variables }}</p>
    </template>
    <img v-else-if="imageUrl" :src="imageUrl" :alt="block.caption" />
    <p v-else>{{ error || '图示加载中…' }}</p>
    <p>{{ block.applicability }}</p>
    <small>方法参考：{{ block.asset.source_title }}</small>
  </figure>
</template>

<style scoped>
.method-asset { margin: 20px 0; padding: 16px; border: 1px solid #dce1e6; }
figcaption { font-weight: 600; margin-bottom: 14px; }
img { display: block; max-width: 100%; max-height: 850px; margin: auto; }
math { font-size: 1.25em; padding: 12px 0; overflow-x: auto; }
p { line-height: 1.8; }
small { color: #586675; }
</style>
