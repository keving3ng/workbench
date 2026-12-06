const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const R=require('../workbench/static/recovery.js');
class Node{constructor(tag){this.tag=tag;this.children=[];this.className='';this.textContent='';this.attrs={};this.title='';}append(...n){this.children.push(...n);}setAttribute(k,v){this.attrs[k]=v;}}
const doc={createElement:t=>new Node(t)};
const text=n=>[n.textContent,...n.children.map(text)].join('|');
const expired={id:'APP-1',status:'in_progress',claim_owner:'agent-a',claim_active:false,version:4,checkpoint:{worktree_path:'/w/APP-1',git_branch:'task/APP-1',last_commit_sha:'abc123',progress_summary:'Store done',step:'Wire routes'}};
test('stalled detects expired in-progress leases and server-flagged priority stalls only',()=>{
  assert.equal(R.stalled(expired).label,'Agent stalled / lease expired');
  assert.equal(R.stalled({...expired,claim_active:true}),null);
  assert.equal(R.stalled({...expired,claim_active:true,interruption_reason:'priority_stalled'}).reason,'priority_stalled');
  for(const status of ['ready','done','review','blocked','needs_spec','cancelled'])assert.equal(R.stalled({...expired,status}),null);
});
test('badge appears only for stalled tasks and is announced as status',()=>{
  const b=R.badge(doc,expired);assert.match(b.textContent,/Agent stalled \/ lease expired/);assert.equal(b.attrs.role,'status');assert.match(b.title,/agent-a/);
  assert.equal(R.badge(doc,{...expired,status:'ready'}),null);
});
test('checkpoint panel shows worktree, branch, commit, progress and step; absent when none recorded',()=>{
  const t=text(R.panel(doc,expired));
  for(const v of ['/w/APP-1','task/APP-1','abc123','Store done','Wire routes','Recovery checkpoint','resume from this point'])assert.ok(t.includes(v),v);
  assert.equal(R.panel(doc,{...expired,checkpoint:null}),null);
  assert.equal(R.panel(doc,{...expired,checkpoint:{}}),null);
  assert.match(text(R.panel(doc,{...expired,status:'ready',claim_owner:null})),/successor claim receives/);
});
test('re-queue button only for stalled tasks and calls handler once with the task',async()=>{
  assert.equal(R.requeueButton(doc,{...expired,status:'ready'},()=>{}),null);
  const calls=[];const b=R.requeueButton(doc,expired,t=>calls.push(t.id));assert.equal(b.textContent,'Resume / Re-queue task');
  b.onclick();assert.deepEqual(calls,['APP-1']);
});
test('scripts, routes and UI hooks are wired',()=>{
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/recovery\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/recovery.js':'recovery.js'/);
  const app=fs.readFileSync('workbench/static/app.js','utf8');
  for(const hook of ['WorkbenchRecovery.badge(document,task)','WorkbenchRecovery.panel(document,task)','WorkbenchRecovery.requeueButton'])assert.ok(app.includes(hook),hook);
  const css=fs.readFileSync('workbench/static/style.css','utf8');assert.match(css,/\.stalled-badge/);assert.match(css,/@media\(max-width:720px\)\{\.stalled-banner/);
});
test('coordinator docs include the interrupted-agent sweep and resume procedure',()=>{
  const loop=fs.readFileSync('docs/agent-loop.md','utf8');
  for(const phrase of ['Interrupted-agent sweep','interrupted_tasks','last_commit_sha','Resume / Re-queue task','Inspect the on-disk worktree'])assert.ok(loop.includes(phrase),phrase);
});
