import { createRouter, createWebHistory } from 'vue-router'
import HomeView from './pages/HomeView.vue'

const routes = [
  { path: '/', name: 'home', component: HomeView },
  { path: '/projects/:projectId/overview', name: 'p01', component: () => import('./pages/P01Overview.vue'), props: true },
  { path: '/projects/:projectId/documents', name: 'p02', component: () => import('./pages/P02Documents.vue'), props: true },
  { path: '/packages/:packageId/confirm', name: 'p03', component: () => import('./pages/P03Confirm.vue'), props: true },
  // 别名：允许 /projects/:projectId/confirm 直接进入要求/事实确认页（POC 无独立成果包 ID 时的自然写法）
  { path: '/projects/:projectId/confirm', name: 'p03-alias', component: () => import('./pages/P03Confirm.vue'), props: true },
  { path: '/packages/:packageId/outline', name: 'p04', component: () => import('./pages/P04Outline.vue'), props: true },
  { path: '/packages/:packageId/chapters/:chapterId?', name: 'p05', component: () => import('./pages/P05Chapter.vue'), props: true },
  // 别名：按项目直接进入目录/章节（POC 无独立成果包 ID 时的自然写法；旧 packages 路由保留）
  { path: '/projects/:projectId/outline', name: 'p04-alias', component: () => import('./pages/P04Outline.vue'), props: true },
  { path: '/projects/:projectId/chapters/:chapterId?', name: 'p05-alias', component: () => import('./pages/P05Chapter.vue'), props: true },
  { path: '/packages/:packageId/review', name: 'p06', component: () => import('./pages/P06Review.vue'), props: true },
  // 别名：POC 导出按项目进行（无独立成果包 ID 时从项目直接进入 P06）
  { path: '/projects/:projectId/review', name: 'p06-alias', component: () => import('./pages/P06Review.vue'), props: true },
  { path: '/packages/:packageId/usage', name: 'p07', component: () => import('./pages/P07Usage.vue'), props: true },
  // D14：专业能力包（全局入口 + 带项目上下文入口，用于从该项目反馈归纳候选）
  { path: '/personnel', name: 'p09-personnel', component: () => import('./pages/P09Personnel.vue') },
  { path: '/skills', name: 'p08-skills', component: () => import('./pages/P08Skills.vue') },
  { path: '/projects/:projectId/skills', name: 'p08-skills-project', component: () => import('./pages/P08Skills.vue'), props: true },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

// history 基址跟随部署前缀（vite base），子路径部署时路由不会跳到站点根
export default createRouter({ history: createWebHistory(import.meta.env.BASE_URL), routes })
