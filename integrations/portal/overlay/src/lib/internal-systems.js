// Visibility is navigation only, never business authorization.
export const internalSystems = Object.freeze([
 Object.freeze({id:'techbid',name:'技术标书生成',description:'招标资料解析、章节编制、人工审阅与 Word 导出。',href:'/apps/techbid/',enabled:true,sortOrder:10})
]);
export function visibleSystems(apps = internalSystems) {
 return apps.filter(a => a.enabled && a.href === '/apps/techbid/').sort((a,b) => a.sortOrder-b.sortOrder);
}
