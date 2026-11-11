const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
const tools=path.resolve('workbench/data/integration-tools/node_modules');
const {compile}=require(path.join(tools,'svelte/compiler'));
const {JSDOM}=require(path.join(tools,'jsdom'));
const root='integrations/portal/overlay/';
for(const file of ['src/lib/components/layout/Sidebar.svelte','src/routes/(app)/internal-systems/+page.svelte']) {
 const result=compile(fs.readFileSync(root+file,'utf8'),{filename:file,generate:'client'});
 console.log('COMPILE PASS',file,'warnings',result.warnings.length);
}
let nav=fs.readFileSync(root+'src/lib/nav.js','utf8');
nav=nav.replace(/export \*.*;/,'').replace(/import .*;/g,'').replace(/export /g,'');
const withBase=new Function('base',nav+'; return withBase;')('/apps/workbench');
for(const [input,expected] of [['/auth','/apps/workbench/auth'],['/c/123','/apps/workbench/c/123'],['/workspace','/apps/workbench/workspace'],['/apps/techbid/','/apps/techbid/'],['/apps/workbench?x=1','/apps/workbench?x=1'],['/apps/workbench/auth','/apps/workbench/auth'],['//example.com/x','//example.com/x'],['https://example.com','https://example.com'],['#x','#x']]) assert.equal(withBase(input),expected);
console.log('PASS withBase 9 cases');
const html=fs.readFileSync(root+'src/app.html','utf8');
const script=html.match(/<script>\s*\/\/ Change href[\s\S]*?<\/script>/)[0].replace(/<\/?script>/g,'');
const dom=new JSDOM('<body><a id="app" href="/apps/techbid/" target="_blank">app</a><a id="chat" href="/c/123">chat</a><a id="external" href="//example.com">external</a>',{runScripts:'outside-only',url:'http://localhost/apps/workbench/'});
dom.window.eval(script);dom.window.document.dispatchEvent(new dom.window.Event('DOMContentLoaded'));
for(const [id,href] of [['app','/apps/techbid/'],['chat','/apps/workbench/c/123'],['external','//example.com']]) {
 const a=dom.window.document.getElementById(id);assert.equal(a.getAttribute('href'),href);
 const ev=new dom.window.MouseEvent('click',{bubbles:true,cancelable:true,ctrlKey:true});
 a.addEventListener('click',e=>e.preventDefault(),{once:true});
 let reached=false;dom.window.document.addEventListener('click',()=>reached=true,{once:true});a.dispatchEvent(ev);assert.ok(reached);
}
console.log('PASS DOM href and propagation');dom.window.close();
