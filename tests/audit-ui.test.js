'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const navigation=require('../workbench/static/navigation.js');
const source=fs.readFileSync(require.resolve('../workbench/static/app.js'),'utf8');
class Node {
  constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.attrs={};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(name,value){this.attrs[name]=value;}
  focus(){this.focused=true;}
}
function harness(){
  const nodes={'#task-list':new Node('div'),'#load-more':new Node('button')};
  const context={URLSearchParams,selected:'bench',auditType:'review',auditItems:[],auditBefore:null,loadSequence:1,view:'audit',resource:'',
    $:selector=>nodes[selector],el:(tag,text)=>new Node(tag,text),empty:()=>new Node('empty'),toast:()=>{},
    document:{createTextNode:text=>new Node('text',text)},time:()=>'',names:{},cancellationResolutions:{},duration:()=>'',openTask:()=>{},
    closeOpenResource:()=>{},writeRoute:()=>{},load:async()=>{},api:async()=>({items:[],next_before:null})};
  vm.createContext(context);
  vm.runInContext(source.match(/const auditTypes=.*;/)[0]+'\n'+source.slice(source.indexOf('function auditQuery('),source.indexOf('let omniboxInvoker=')),context);
  return {context,nodes};
}
function find(node,tag){return node.tag===tag?node:node.children?.map(child=>find(child,tag)).find(Boolean);}
test('audit control is accessible and changing type resets cursor before requesting fresh data',async()=>{
  const {context:c,nodes}=harness();c.auditItems=[{id:20}];c.auditBefore=10;
  c.writeRoute=mode=>{assert.equal(mode,'push');c.url=navigation.build({view:'audit',project:c.selected,auditType:c.auditType});};
  c.load=async reset=>{assert.equal(reset,true);c.auditItems=[];c.auditBefore=null;c.request=String(c.auditQuery());};
  c.auditItems=[];c.renderAudit();const select=find(nodes['#task-list'],'select');nodes['#audit-event-type']=select;
  assert.equal(select.attrs['aria-label'],'Filter audit activity type');assert.equal(select.value,'review');
  select.value='completed';await select.onchange();
  assert.equal(c.auditBefore,null);assert.equal(c.request,'limit=50&project_id=bench&event_type=completed');
  assert.equal(navigation.parse(c.url).auditType,'completed');assert.equal(select.focused,true);
});
test('older audit pages keep project/type filters and discard a stale response after filter change',async()=>{
  const {context:c,nodes}=harness();c.auditItems=[{id:20,kind:'created',task_id:'BENCH-1',metadata:{},created_at:0}];c.auditBefore=20;
  let resolve;c.api=query=>{c.query=query;return new Promise(r=>resolve=r);};c.renderAudit();
  const older=nodes['#task-list'].children.at(-1),pending=older.onclick();
  assert.equal(c.query,'/audit?limit=50&project_id=bench&event_type=review&before=20');
  c.auditType='dispatch';c.loadSequence++;c.auditItems=[];c.auditBefore=null;
  resolve({items:[{id:10}],next_before:10});await pending;
  assert.equal(c.auditItems.length,0);assert.equal(c.auditBefore,null);
});
test('slate announcements render task links, complexity, time budget, and are filterable',async()=>{
  const {context:c,nodes}=harness();
  c.auditItems=[{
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
  c.renderAudit();
  const list=find(nodes['#task-list'],'ol');
  assert.ok(list);
  const entry=list.children[0];
  assert.ok(entry);
  const title=entry.children[0];
  assert.ok(title.children[0].textContent.includes('agent-1 announced a 6-point slate (3h): '));
  assert.equal(title.children.filter(ch=>ch.tag==='a').map(ch=>ch.textContent).join(','),'BENCH-65,BENCH-59');
  const rationale=entry.children.find(ch=>ch.tag==='p'&&ch.textContent.includes('Rationale: Focused on priority MCP tools'));
  assert.ok(rationale);

  // Test selecting slate filter
  c.writeRoute=mode=>{c.url=navigation.build({view:'audit',project:c.selected,auditType:c.auditType});};
  c.load=async reset=>{c.request=String(c.auditQuery());};
  const select=find(nodes['#task-list'],'select');
  select.value='slate';
  await select.onchange();
  assert.equal(c.request,'limit=50&project_id=bench&event_type=slate');
  assert.equal(navigation.parse(c.url).auditType,'slate');
});
