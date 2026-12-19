'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const TokenStatus=require('../workbench/static/tokenstatus.js');
const el=(tag,text)=>({tag,textContent:text,children:[],append(...nodes){this.children.push(...nodes);}});
const flatten=node=>[node.textContent||'',...node.children.flatMap(flatten)].join(' ');
test('BENCH-204: token status renders writes and tokens from GET /api/auth/tokens without token values or hashes',async()=>{
  const payload={scope:'all',items:[
    {id:'tok-1',agent:'codex-mac',label:'Laptop',scope:'exact',last_used_at:200,revoked_at:null,token_hash:'hash-secret',token:'wb_secret'},
    {id:'tok-2',agent:'old-bot',label:'Retired',scope:'prefix',last_used_at:null,revoked_at:300,revoked_by:'human'}
  ],unauthenticated_writes:[{actor:'claude-mac',method:'POST',route:'/api/tasks',count:3,first_seen:10,last_seen:20}]};
  let path;const data=await TokenStatus.fetchStatus(async requested=>{path=requested;return payload;});
  assert.equal(path,'/auth/tokens');
  const view=TokenStatus.create({el,time:value=>`t${value}`,empty:(title)=>el('empty',title)});
  const text=view.render(data).map(flatten).join(' ');
  for(const expected of ['claude-mac · POST /api/tasks','3 times','first seen t10','last seen t20','Laptop (codex-mac)','scope exact',
    'last used t200','active','Retired (old-bot)','last used never','revoked t300 by human'])assert.ok(text.includes(expected),expected);
  assert.ok(!text.includes('hash-secret')&&!text.includes('wb_secret'));
  const none=view.render({items:[],unauthenticated_writes:[]}).map(flatten).join(' ');
  assert.ok(none.includes('No unauthenticated writes')&&none.includes('No tokens'));
});
test('BENCH-204: token status link shows only to a signed-in human when login is configured',()=>{
  for(const [session,hidden] of [[{login_configured:false,signed_in:false},true],[{login_configured:true,signed_in:false},true],
    [{login_configured:true,signed_in:true},false],[null,true]])assert.equal(TokenStatus.linkHidden(session),hidden,JSON.stringify(session));
});
