const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const B=require('../workbench/static/blockers.js');
class Node {constructor(tag){this.tagName=tag;this.children=[];this.attrs={};this.textContent='';this.className='';}append(...nodes){for(const n of nodes){if(n===null||n===undefined)continue;const node=typeof n==='string'?{tagName:'text',textContent:n,children:[],className:''}:n;node.parent=this;this.children.push(node);}}get firstChild(){return this.children[0];}querySelectorAll(){return this.children.flatMap(n=>[...(['input','select','textarea'].includes(n.tagName)?[n]:[]),...(n.querySelectorAll?n.querySelectorAll():[])]);}closest(tag){return this.tagName===tag?this:this.parent?.closest(tag);}setAttribute(k,v){this.attrs[k]=v;}}
const doc={createElement:tag=>new Node(tag)};
const text=n=>n.textContent+n.children.map(text).join(' ');
const blocker=(owner='agent')=>({cause:'custom',reason:'Unbounded custom explanation\n'+ 'details '.repeat(1000),resolution:{owner,action:'Retry the failing verification',user_action:owner==='shared'?'Grant access':''}});
test('every structured category is readable and custom reason stays whole',()=>{for(const cause of Object.keys(B.causes)){const b=blocker();b.cause=cause;const model=B.describe({status:'blocked',blocker:b});assert.equal(model.cause,B.causes[cause]);assert.equal(model.reason,b.reason);}assert.equal(B.describe({status:'ready'}),null);});
test('user actions never turn agent or external waits into user work',()=>{for(const owner of ['agent','external_party','dependency_owner'])assert.equal(B.describe({status:'blocked',blocker:blocker(owner)}).userAction,'No action needed from you.');assert.equal(B.describe({status:'blocked',blocker:blocker('user')}).userAction,'You need to: Retry the failing verification');assert.equal(B.describe({status:'blocked',blocker:blocker('shared')}).userAction,'You need to: Grant access');});
test('legacy blockers surface missing reason and keep real dependencies',()=>{const m=B.describe({status:'blocked',blocked_by:['APP-1']});assert.equal(m.cause,'Block reason not recorded');assert.match(m.userAction,/not been recorded/);assert.deepEqual(m.taskIds,['APP-1']);});
test('rendered panel exposes full reason, accessible controls, safe references and task navigation',()=>{let edit=0,opened;const b=blocker('user');b.resolution.task_id='APP-2';b.resolution.url='https://example.com/review';const panel=B.panel(doc,{status:'blocked',blocker:b,blocked_by:['APP-2']},()=>edit++,id=>opened=id);assert.equal(panel.attrs['aria-label'],'Why it’s blocked');assert.ok(text(panel).includes(b.reason));const buttons=panel.children.filter(n=>n.tagName==='button');assert.equal(buttons.length,2);buttons[0].onclick();assert.equal(opened,'APP-2');buttons[1].onclick();assert.equal(edit,1);const link=panel.children.find(n=>n.tagName==='a');assert.equal(link.rel,'noopener noreferrer');});
test('legacy panel offers an add-details action, active owner disables edits',()=>{const panel=B.panel(doc,{status:'blocked',claim_active:true},()=>{},()=>{});const button=panel.children.find(n=>n.tagName==='button');assert.equal(button.textContent,'Add block details');assert.equal(button.disabled,true);});
test('panel precedes description in task detail, script and route are wired',()=>{const app=fs.readFileSync('workbench/static/app.js','utf8');assert.ok(app.indexOf('const blockedPanel=')<app.indexOf("root.append(section('Description'"));assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/blockers\.js.*app\.js/);assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/blockers.js':'blockers.js'/);});

test('browser blocker form guides structured/custom causes, shared user actions and serializes nested data',()=>{
  const vm=require('node:vm'),source=fs.readFileSync('workbench/static/app.js','utf8');
  const el=(tag,text)=>{const n=new Node(tag);n.textContent=text||'';return n;};
  const field=(form,label,name,value,type='input')=>{const wrap=el('label',label),input=el(type);input.name=name;input.value=value||'';wrap.append(input);form.append(wrap);return input;};
  const context={el,field,WorkbenchBlockers:B};vm.createContext(context);vm.runInContext(source.slice(source.indexOf('function blockerFields('),source.indexOf('function split(value)')),context);
  const form=new Node('form'),state=new Node('select');state.value='ready';const box=context.blockerFields(form,state,{});form.append(box);
  Object.defineProperty(form,'elements',{get(){return Object.fromEntries(form.querySelectorAll().map(n=>[n.name,n]));}});
  assert.equal(box.hidden,true);assert.ok(form.querySelectorAll().every(n=>n.disabled));
  state.value='blocked';state.onchange();assert.equal(box.hidden,false);assert.equal(form.elements.blocker_cause.required,true);
  assert.ok(form.elements.blocker_cause.children.some(n=>n.value==='custom'));
  form.elements.blocker_owner.value='shared';form.elements.blocker_owner.onchange();assert.equal(form.elements.blocker_user_action.required,true);
  form.elements.blocker_cause.value='custom';form.elements.blocker_reason.value='Anything can be written here';form.elements.blocker_action.value='Finish access setup';form.elements.blocker_user_action.value='Approve the access request';
  const data={status:'blocked',blocker_cause:'custom'};context.readBlocker(form,data);assert.equal(data.blocker.resolution.user_action,'Approve the access request');assert.equal(data.blocker.reason,'Anything can be written here');assert.equal('blocker_cause' in data,false);
  form.elements.blocker_owner.value='agent';form.elements.blocker_owner.onchange();assert.equal(form.elements.blocker_user_action.disabled,true);const next={status:'blocked'};context.readBlocker(form,next);assert.equal(next.blocker.resolution.user_action,'');
});

test('BENCH-38: compact and detail dependency badges render clickable prerequisite links and overflow count without inventing badges',()=>{
  assert.equal(B.badges(doc,{status:'ready',blocked_by:['APP-1']},()=>{}),null);
  assert.equal(B.badges(doc,{status:'blocked',blocked_by:[],blocker:blocker('external_party')},()=>{}),null);
  let clicked=null;
  const single=B.badges(doc,{id:'BENCH-34',status:'blocked',blocked_by:['BENCH-33']},id=>clicked=id,{compact:true,buildHref:id=>'/?status=blocked#'+id});
  assert.equal(single.attrs['aria-label'],'Blocked by BENCH-33');
  assert.equal(single.children.length,1);
  assert.equal(single.children[0].textContent,'Blocked by BENCH-33');
  assert.equal(single.children[0].href,'/?status=blocked#BENCH-33');
  single.children[0].onclick({button:0,preventDefault(){},stopPropagation(){}});
  assert.equal(clicked,'BENCH-33');

  const multiTask={id:'BENCH-32',status:'blocked',blocked_by:['MAP-5','POUR-3','POUR-4','VIVI-25']};
  const compactMulti=B.badges(doc,multiTask,id=>clicked=id,{compact:true});
  assert.equal(compactMulti.children.length,3);
  assert.equal(compactMulti.children[0].textContent,'Blocked by MAP-5');
  assert.equal(compactMulti.children[1].textContent,'POUR-3');
  assert.equal(compactMulti.children[2].textContent,'+2');
  assert.match(compactMulti.children[2].attrs['aria-label'],/POUR-4, VIVI-25/);
  compactMulti.children[2].onclick({preventDefault(){},stopPropagation(){}});
  assert.equal(clicked,'BENCH-32');

  const detailMulti=B.badges(doc,multiTask,id=>clicked=id,{compact:false});
  const links=detailMulti.children.filter(n=>n.tagName==='a');
  assert.deepEqual(links.map(l=>l.textContent),['MAP-5','POUR-3','POUR-4','VIVI-25']);
  links[3].onclick({button:0,preventDefault(){},stopPropagation(){}});
  assert.equal(clicked,'VIVI-25');
});

test('BENCH-37, BENCH-34, BENCH-28, BENCH-29, BENCH-30: UI helpers for cancellation, modal backdrop close, omnibox search, priority actions and compact stats',()=>{
  const vm=require('node:vm'),source=fs.readFileSync('workbench/static/app.js','utf8'),css=fs.readFileSync('workbench/static/style.css','utf8'),html=fs.readFileSync('workbench/static/index.html','utf8');
  assert.match(html,/id="omnibox-dialog"/);
  assert.match(html,/id="omnibox-trigger"/);
  assert.match(css,/\.stats\{display:grid;grid-template-columns:repeat\(7,minmax\(0,1fr\)\);gap:10px;margin:14px 0 18px\}/);
  assert.match(css,/\.priority-group\{/);
  const el=(tag,text,cls)=>{const n=new Node(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const field=(form,label,name,value,type='input')=>{const wrap=el('label',label),input=el(type);input.name=name;input.value=value||'';wrap.append(input);form.append(wrap);return input;};
  const workspaceNode={hidden:false};
  const context={
    el,field,
    $:sel=>sel==='#workspace'?workspaceNode:null,
    names:{needs_spec:'Needs spec',ready:'Ready',in_progress:'In progress',blocked:'Blocked',review:'In review',done:'Done',cancelled:'Cancelled'},
    priorities:['P0','P1','P2','P3'],
    priorityHelp:['Critical','High','Normal','Low'],
    documentStates:{approved:'Approved',in_review:'Awaiting review'},
    milestoneNames:{active:'Active',planned:'Planned'},
    cancellationResolutions:{wont_do:"Won't do",cancelled:'Cancelled',duplicate:'Duplicate',superseded:'Superseded',requester_withdrew:'Withdrawn'},
    cancellationChoices:[['wont_do',"Won't do"],['cancelled','Cancelled'],['duplicate','Duplicate'],['superseded','Superseded'],['requester_withdrew','Withdrawn'],['','Unspecified']]
  };
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function cancellationLabel('),source.indexOf('const workTypes=')),context);
  vm.runInContext(source.slice(source.indexOf('function cancellationFields('),source.indexOf('function editProject(')),context);
  vm.runInContext(source.slice(source.indexOf('function isBackdropClick('),source.indexOf("$('#task-dialog').addEventListener('close'")),context);
  vm.runInContext(source.slice(source.indexOf('const omniboxViews='),source.indexOf('function renderOmniboxResults(')),context);

  // BENCH-37: cancellation label & form fields
  assert.equal(context.cancellationLabel({status:'cancelled',cancellation:{resolution:'wont_do'}}),"Won't do");
  assert.equal(context.cancellationLabel({status:'cancelled',cancellation:null}),'Cancelled');
  const form=new Node('form'),state=new Node('select');state.value='ready';
  const cBox=context.cancellationFields(form,state,{status:'ready'});form.append(cBox);
  Object.defineProperty(form,'elements',{get(){return Object.fromEntries(form.querySelectorAll().map(n=>[n.name,n]));}});
  assert.equal(cBox.hidden,true);
  state.value='cancelled';state.onchange();
  assert.equal(cBox.hidden,false);
  assert.equal(form.elements.cancellation_resolution.value,'wont_do');
  assert.equal(form.elements.cancellation_reason.required,true);
  form.elements.cancellation_reason.value='Meta API does not expose metric';
  const payload={status:'cancelled',cancellation_resolution:'wont_do'};context.readCancellation(form,payload);
  assert.equal(payload.cancellation.resolution,'wont_do');
  assert.equal(payload.cancellation.reason,'Meta API does not expose metric');
  assert.equal('cancellation_resolution' in payload,false);

  // BENCH-34: backdrop click outside closes dialog, inner click does not
  const dialog={open:true,dataset:{},getBoundingClientRect:()=>({left:100,right:500,top:80,bottom:400,width:400,height:320}),querySelector:()=>null};
  assert.equal(context.isBackdropClick(dialog,{target:dialog,clientX:50,clientY:200}),true);
  assert.equal(context.isBackdropClick(dialog,{target:dialog,clientX:250,clientY:200}),false);
  assert.equal(context.isBackdropClick(dialog,{target:{},clientX:50,clientY:200}),false);
  dialog.dataset.submitting='true';
  assert.equal(context.isBackdropClick(dialog,{target:dialog,clientX:50,clientY:200}),false);

  // BENCH-28: Cmd/Ctrl+K shortcut & omnibox search ranking
  assert.equal(context.isOmniboxShortcut({key:'k',metaKey:true,ctrlKey:false,target:{tagName:'DIV'}},'MacIntel'),true);
  assert.equal(context.isOmniboxShortcut({key:'k',metaKey:false,ctrlKey:true,target:{tagName:'INPUT'}},'MacIntel'),false);
  assert.equal(context.isOmniboxShortcut({key:'k',metaKey:false,ctrlKey:true,target:{tagName:'INPUT'}},'Linux x86_64'),true);
});

test('taskRow renders complexity badge and delivery receipt disclosure',()=>{
  const vm=require('node:vm'),source=fs.readFileSync('workbench/static/app.js','utf8');
  const el=(tag,text='',cls='')=>{const n=new Node(tag);n.textContent=text;n.className=cls;return n;};
  const context={
    el,dot:s=>el('span','','status-dot '+s),cancellationLabel:()=>'Cancelled',names:{ready:'Ready'},workTypes:{planned:'Planned'},
    priorities:['P0','P1','P2','P3'],priorityHelp:['Critical','High','Normal','Low'],date:()=>'today',time:()=>'12:00',tab:'ready',
    WorkbenchBlockers:{badges:()=>null},WorkbenchRecovery:require('../workbench/static/recovery.js'),routeState:()=>({}),WorkbenchNavigation:{build:()=>''},location:{pathname:'/'},
    projects:[{id:'app',repo_url:'https://github.com/acme/app'}],document:{createTextNode:t=>new Node('text'),createElement:t=>new Node(t)}
  };
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function taskRow('),source.indexOf('function projectTimestamp(')),context);

  const row=context.taskRow({
    id:'APP-1',title:'Release feature',status:'ready',priority:1,complexity:5,work_type:'planned',labels:[],depends_on:[],blocked_by:[],
    project_id:'app',delivery_receipt:{commit_sha:'abc123',branch:'main',release_id:'r-42',live_url:'https://app.example',health_status:'healthy'}
  });
  const innerRow=row.children.find(c=>c.className==='task-row')||row;
  const main=innerRow.children.find(c=>c.className==='task-main');
  const badge=main.children.find(c=>c.className==='complexity-badge');
  assert.equal(badge?.textContent,'[C: 5]');
  const disclosure=row.children.find(c=>c.className==='delivery-list-popover');
  assert.equal(disclosure?.children[0].textContent,'Delivery · healthy');
  const links=disclosure.children[1].children.filter(c=>c.tagName==='a');
  assert.deepEqual(Array.from(links,l=>l.href),['https://github.com/acme/app/commit/abc123','https://app.example']);

  const unrated=context.taskRow({id:'APP-2',title:'No complexity',status:'ready',priority:2,complexity:null,work_type:'planned',labels:[],depends_on:[],blocked_by:[]});
  const unratedMain=unrated.children.find(c=>c.className==='task-main');
  assert.equal(unratedMain.children.find(c=>c.className==='complexity-badge'),undefined);
});
