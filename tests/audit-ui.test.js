'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const navigation=require('../workbench/static/navigation.js'),Audit=require('../workbench/static/audit.js');
class Node {
  constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.attrs={};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(name,value){this.attrs[name]=value;}
  focus(){this.focused=true;}
}
function harness(){
  const nodes={'#task-list':new Node('div'),'#load-more':new Node('button')},c={sequence:1,selected:'bench'};
  c.audit=Audit.create({$:selector=>nodes[selector],el:(tag,text)=>new Node(tag,text),empty:()=>new Node('empty'),toast:()=>{},
    document:{createTextNode:text=>new Node('text',text)},time:()=>'',duration:()=>'',labels:require('../workbench/static/labels.js'),
    openTask:()=>{},load:async()=>{},api:(...args)=>c.api(...args),onTypeChange:()=>c.onTypeChange(),
    selectedProject:()=>c.selected,currentSequence:()=>c.sequence,currentView:()=>'audit'});
  c.audit.state.type='review';
  return {context:c,nodes,audit:c.audit};
}
function find(node,tag){return node.tag===tag?node:node.children?.map(child=>find(child,tag)).find(Boolean);}
test('audit control is accessible and changing type resets cursor before requesting fresh data',async()=>{
  const {context:c,nodes,audit}=harness();audit.state.items=[{id:20}];audit.state.before=10;
  c.onTypeChange=async()=>{c.url=navigation.build({view:'audit',project:c.selected,auditType:audit.state.type});c.request=String(audit.query());};
  audit.state.items=[];audit.render();const select=find(nodes['#task-list'],'select');nodes['#audit-event-type']=select;
  assert.equal(select.attrs['aria-label'],'Filter audit activity type');assert.equal(select.value,'review');
  select.value='completed';await select.onchange();
  assert.equal(audit.state.before,null);assert.equal(c.request,'limit=50&project_id=bench&event_type=completed');
  assert.equal(navigation.parse(c.url).auditType,'completed');assert.equal(select.focused,true);
});
test('older audit pages keep project/type filters and discard a stale response after filter change',async()=>{
  const {context:c,nodes,audit}=harness();audit.state.items=[{id:20,kind:'created',task_id:'BENCH-1',metadata:{},created_at:0}];audit.state.before=20;
  let resolve;c.api=query=>{c.query=query;return new Promise(r=>resolve=r);};audit.render();
  const older=nodes['#task-list'].children.at(-1),pending=older.onclick();
  assert.equal(c.query,'/audit?limit=50&project_id=bench&event_type=review&before=20');
  audit.state.type='dispatch';c.sequence++;audit.reset();
  resolve({items:[{id:10}],next_before:10});await pending;
  assert.equal(audit.state.items.length,0);assert.equal(audit.state.before,null);
});
test('slate announcements render task links, complexity, time budget, and are filterable',async()=>{
  const {context:c,nodes,audit}=harness();
  audit.state.items=[{
    id:55,
    kind:'slate',
    actor:'agent-1',
    project_id:'bench',
    task_id:'BENCH-65',
    metadata:{
      task_ids:['BENCH-65','BENCH-59'],
      total_complexity:6,
      time_budget_hours:3,
      rationale:'Focused on priority MCP tools'
    },
    created_at:0
  }];
  audit.render();
  const list=find(nodes['#task-list'],'ol');
  assert.ok(list);
  const entry=list.children[0];
  assert.ok(entry);
  const title=entry.children[0];
  assert.ok(title.children[0].textContent.includes('agent-1 announced a 6-point slate (3h): '));
  assert.equal(title.children.filter(ch=>ch.tag==='a').map(ch=>ch.textContent).join(','),'BENCH-65,BENCH-59');
  const rationale=entry.children.find(ch=>ch.tag==='p'&&ch.textContent.includes('Rationale: Focused on priority MCP tools'));
  assert.ok(rationale);

  c.onTypeChange=async()=>{c.url=navigation.build({view:'audit',project:c.selected,auditType:audit.state.type});c.request=String(audit.query());};
  const select=find(nodes['#task-list'],'select');
  select.value='slate';
  await select.onchange();
  assert.equal(c.request,'limit=50&project_id=bench&event_type=slate');
  assert.equal(navigation.parse(c.url).auditType,'slate');
});
test('BENCH-119/BENCH-251: claim and status events use the recorded destination label, never "undefined" or an invented status',()=>{
  const {nodes,audit}=harness(),base={actor:'agent-1',project_id:'vivi',task_id:'VIVI-111',created_at:0};
  [
    ['claim_resumed',{owner:'agent-1',via:'heartbeat'},'VIVI-111 resumed work'],
    ['claim_recovered',{old_owner:'agent-0',new_owner:'agent-1',reason:'lease expired'},'VIVI-111 recovered from agent-0'],
    ['claim_transferred',{old_owner:'agent-1',new_owner:'agent-2',reason:'handoff'},'VIVI-111 transferred to agent-2'],
    ['block_expired',{reason:'vendor',check_after:1,expiry:1,to:'ready',keeps_coming_back:false,blocker:{reason:'vendor'}},'VIVI-111 moved to Ready — blocker expired'],
    ['block_expired',{reason:'vendor',expiry:3,to:'blocked',keeps_coming_back:true},'VIVI-111 stayed Blocked — blocker expired'],
    ['block_expired',{reason:'vendor'},'VIVI-111 · blocker expired'],
    ['dependencies_released',{trigger:'VIVI-110',from:'blocked',to:'ready'},'VIVI-111 moved to Ready'],
    ['updated',{status:'in_progress'},'VIVI-111 moved to In progress'],
    ['updated',{status:'cancelled',cancellation:{resolution:'duplicate'}},'VIVI-111 moved to Cancelled (Duplicate)'],
    ['updated',{title:'renamed'},'VIVI-111 · updated'],
    ['review_decided',{action:'request_changes',to:'ready'},'VIVI-111 requested changes for · moved to Ready'],
  ].forEach(([kind,metadata,expected],index)=>{
    audit.state.items=[{...base,id:10411+index,kind,metadata}];audit.render();assert.equal(find(nodes['#task-list'],'ol').children[0].children[0].children.map(ch=>ch.textContent).join(''),expected);
  });
});
