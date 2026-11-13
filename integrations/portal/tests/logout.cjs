const fs = require('fs'), assert = require('node:assert/strict'), vm = require('node:vm');
const ts = require('../../../workbench/integration-src/node_modules/typescript');
const source = fs.readFileSync('integrations/portal/overlay/src/lib/apis/auths/index.ts', 'utf8');
function load(base) {
 const code = source.replace(/import .*?from '\$lib\/constants';/, `const WEBUI_BASE_URL=${JSON.stringify(base)},WEBUI_API_BASE_URL=${JSON.stringify(base + '/api/v1')};`);
 const compiled = ts.transpileModule(code, {compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
 const context = {exports:{},URL,window:{location:{origin:'http://192.168.17.200'}}};
 vm.runInNewContext(compiled,context);return context.exports.getLogoutRedirectUrl;
}
let cases=0;
for (const base of ['/apps/workbench', '/apps/workbench/', '']) {
 const logout=load(base), path=base.replace(/\/$/,'')+'/auth', origin='http://192.168.17.200';
 for (const input of [undefined,null,'','/auth','/auth?form=signin',path,path+'?form=signin',origin+'/auth']) {
  const url=new URL(logout(input));assert.equal(url.origin,origin);assert.equal(url.pathname,path);assert.equal(url.searchParams.get('state'),'logout');
  if(input && input.includes('form=signin'))assert.equal(url.searchParams.get('form'),'signin');cases++;
 }
 for(const input of ['https://idp.example/logout', 'https://idp.example/logout?post_logout_redirect_uri='+encodeURIComponent(origin+'/auth?form=signin')]) {
  const url=new URL(logout(input));assert.equal(url.origin,'https://idp.example');assert.equal(url.pathname,'/logout');assert.equal(url.searchParams.get('state'),'logout');
  const post=new URL(url.searchParams.get('post_logout_redirect_uri'));assert.equal(post.origin,origin);assert.equal(post.pathname,path);cases++;
 }
 const outside='https://idp.example/logout?post_logout_redirect_uri='+encodeURIComponent('https://other.example/callback');
 assert.equal(logout(outside),outside);cases++;
}
console.log(`PASS ${cases} logout cases: prefix, existing state/query, identity-provider callbacks, root deployment`);
