import { defineStore } from 'pinia'

// POC 会话桩：当前项目/标段/成果包/用户。D2+ 接真实登录与项目列表后替换数据来源。
export const useSessionStore = defineStore('session', {
  state: () => ({
    user: 'alice',
    projectId: '',
    lotCode: 'LOT-A',
    packageId: '',
  }),
  actions: {
    syncFromRoute(route) {
      if (route.params.projectId) this.projectId = route.params.projectId
      if (route.params.packageId) this.packageId = route.params.packageId
    },
  },
})
