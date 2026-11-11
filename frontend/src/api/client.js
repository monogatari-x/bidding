// 统一 API 客户端：附加 POC 认证头，解析后端统一错误体 {code,message,details,request_id}
// 部署在 nginx 子路径（如 /apps/techbid/）时，API 走同一前缀；开发环境 BASE_URL='/'
const BASE = (import.meta.env.BASE_URL || '/').replace(/\/$/, '')

/** 把以 /api 或 /healthz 开头的绝对路径加上部署前缀，供 fetch/img 等原生场景使用 */
export function apiUrl(path) {
  const p = String(path || '')
  return (p.startsWith('/api/') || p.startsWith('/healthz')) ? BASE + p : p
}

export class ApiError extends Error {
  constructor(code, message, details, requestId, status) {
    super(message)
    this.code = code
    this.details = details
    this.requestId = requestId
    this.status = status
  }
}

export function authHeaders() {
  const token = localStorage.getItem('token')
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export async function apiFetch(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...authHeaders(), ...(options.headers || {}) }
  const resp = await fetch(apiUrl(path), { ...options, headers })
  let body = null
  try { body = await resp.json() } catch { /* 非 JSON 响应 */ }
  if (!resp.ok) {
    const d = body || {}
    throw new ApiError(d.code || 'HTTP_ERROR', d.message || `HTTP ${resp.status}`, d.details || {}, d.request_id || '', resp.status)
  }
  return body
}
