<script>
 import SidebarIcon from '$lib/components/icons/Sidebar.svelte';
 import { showSidebar } from '$lib/stores';
 import { visibleSystems } from '$lib/internal-systems';
 const apps = visibleSystems();
</script>
<svelte:head><title>内部系统</title></svelte:head>
<section class="systems flex-1 min-w-0 text-gray-800 dark:text-gray-200 {$showSidebar ? 'md:max-w-[calc(100%-var(--sidebar-width))]' : 'md:max-w-[calc(100%-42px)]'}">
 <header class="px-3 pt-2 pb-4">
  <div class="flex h-8 items-center gap-2">
   <button class="md:hidden rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850 focus-ring" aria-label="打开侧边栏" on:click={() => showSidebar.set(true)}><SidebarIcon className="size-4" /></button>
   <h1 class="text-sm font-medium">内部系统</h1>
  </div>
  <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">常用业务应用，从这里进入。</p>
 </header>
 <div class="apps px-3 pb-4">
 {#each apps as app (app.id)}
  <a class="app-card group rounded-xl border border-gray-200 p-3 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-850" href={app.href} target="_blank" rel="noopener noreferrer" data-sveltekit-reload aria-label={`${app.name}，进入系统（在新标签页打开）`}>
   <div class="flex items-start gap-2.5">
    <svg class="mt-0.5 size-5 shrink-0 text-gray-500 dark:text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Z"/><path stroke-linecap="round" stroke-linejoin="round" d="M14 3v6h6M8 13h8M8 17h5"/></svg>
    <div class="min-w-0"><h2 class="truncate text-[0.8125rem] font-medium leading-5">{app.name}</h2><p class="mt-1 line-clamp-2 text-xs leading-[18px] text-gray-500 dark:text-gray-400">{app.description}</p></div>
   </div>
   <div class="mt-3 flex items-center justify-between gap-2 text-[0.6875rem] leading-4 text-gray-400 dark:text-gray-500"><span>新标签页打开</span><span class="inline-flex items-center gap-1 text-xs text-gray-600 dark:text-gray-300">进入系统 <svg class="size-3" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M4 12 12 4M4 4h8v8"/></svg></span></div>
  </a>
 {:else}<p class="text-sm text-gray-500">暂无可用内部系统</p>{/each}
 </div>
</section>
<style>
.systems{width:100%;height:100dvh;overflow:auto}.apps{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),250px));gap:12px}.app-card{display:block;min-width:0;transition:background-color .15s,border-color .15s}.app-card:focus-visible{outline:2px solid currentColor;outline-offset:3px}@media(max-width:480px){.apps{grid-template-columns:minmax(0,1fr)}}
</style>
