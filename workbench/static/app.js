'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const el = (tag, text, cls) => { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node; };
const states=['backlog','ready','in_progress','blocked','review','done','cancelled'];
const names={backlog:'Backlog',ready:'Ready',in_progress:'In progress',blocked:'Blocked',review:'In review',done:'Done',cancelled:'Cancelled'};
const workTypes={planned:'Planned',experimental:'Experimental',research:'Research',proposal:'Proposal'};
const documentStates={published:'Published',draft:'Draft',in_review:'Awaiting review',approved:'Approved',changes_requested:'Changes requested',rejected:'Rejected'};
let view='tasks',workType='',documentTab='in_review',documents=[],currentDocument=null,docKind='',artifacts=[];
const milestoneNames={planned:'Planned',active:'Active',done:'Done',cancelled:'Cancelled'};
let milestones=[],milestoneFilter='',currentMilestone=null;
const priorities=['Urgent','High','Medium','Normal','Low'];
let projects=[], tasks=[], selected=null, tab='active', search='', page=0, more=false, detail=null, replyTo=null, refreshTimer;
let projectSort=localStorage.getItem('workbench-project-sort')==='name'?'name':'updated';
const colors=['#8fa68b','#c3a889','#93a6b9','#afa1b5','#b5b889','#9bb7aa'];
const toast = message => { const dialog=Array.from(document.querySelectorAll('dialog[open]')).at(-1); if(dialog){let note=$('.error-banner',dialog);if(!note){note=el('div',undefined,'error-banner');note.setAttribute('role','status');dialog.append(note);}note.textContent=message;setTimeout(()=>note.remove(),6000);return;} $('#toast').textContent=message; $('#toast').hidden=false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('#toast').hidden=true,6000); };
const date = value => new Date(value*1000).toLocaleDateString(undefined,{month:'short',day:'numeric'});
const time = value => new Date(value*1000).toLocaleString();
async function api(path,method='GET',body) {
  const response=await fetch('/api'+path,{method,headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:body===undefined?undefined:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'Request failed');
  return result;
}
function showWorkspace(){ $('#workspace').hidden=false; clearInterval(refreshTimer); refreshTimer=setInterval(()=>{ if(!document.hidden && !document.querySelector('dialog[open]')) load().catch(()=>{}); },15000); }
function dot(state){return el('span','','status-dot '+state);}
function empty(title,text){const box=el('div',undefined,'empty');box.append(el('div','▤','empty-icon'),el('h3',title),el('p',text));return box;}
async function load(reset=false){
  if(reset)page=0;
  const query=new URLSearchParams({limit:String((page+1)*100)});
  if(selected)query.set('project_id',selected);
  if(search)query.set('q',search);
  if(workType)query.set('work_type',workType);
  if(view==='tasks'&&milestoneFilter)query.set('milestone_id',milestoneFilter);
  const [p,t]=await Promise.all([api('/projects'),api('/tasks?'+query)]);
  projects=p.items;tasks=t.items;
  milestones=[];for(let offset=0;;offset+=500){const batch=(await api('/milestones?'+new URLSearchParams({limit:'500',offset:String(offset)}))).items;milestones.push(...batch);if(batch.length<500)break;}
  if(view==='documents'){if(documentTab!=='all')query.set('status',documentTab);if(docKind)query.set('kind',docKind);documents=(await api('/documents?'+query)).items;}
  if(view==='artifacts')artifacts=(await api('/artifacts?'+query)).items;
  more=(view==='documents'?documents:view==='artifacts'?artifacts:view==='milestones'?milestones:tasks).length===(page+1)*100;render();
}
function projectTimestamp(project){const value=Number(project.updated_at);return Number.isFinite(value)&&value>0?value:0;}
function projectAge(project){const age=Math.max(0,Date.now()/1000-projectTimestamp(project));return age<86400?0:age<7*86400?1:age<30*86400?2:age<183*86400?3:4;}
function appendProjectGroup(parent,label,items){
  if(!items.length)return;
  if(label){const heading=el('div',label,'project-group-title');parent.append(heading);}
  items.forEach((p,i)=>{const button=el('button',undefined,'nav-item'+(selected===p.id?' active':''));button.append(el('span','','project-mark'),document.createTextNode(p.name));button.style.setProperty('--project-color',colors[projects.indexOf(p)%colors.length]);button.onclick=()=>{selected=p.id;milestoneFilter='';tab='active';load(true).catch(error=>toast(error.message));};parent.append(button);});
}
function render(){
  const project=projects.find(p=>p.id===selected);
  $('#tasks-view').classList.toggle('active',view==='tasks');$('#milestones-view').classList.toggle('active',view==='milestones');
  $('#milestone-task-filter').hidden=view!=='tasks';const milestoneSelect=$('#milestone-filter');milestoneSelect.replaceChildren(el('option','All milestones'));milestoneSelect.firstChild.value='';milestones.filter(m=>!selected||m.project_id===selected).forEach(m=>{const option=el('option',m.id+' · '+m.title);option.value=m.id;milestoneSelect.append(option);});milestoneSelect.value=milestoneFilter;$('#documents-view').classList.toggle('active',view==='documents'&&!docKind);$('#memories-view').classList.toggle('active',view==='documents'&&docKind==='memory');$('#artifacts-view').classList.toggle('active',view==='artifacts');
  $('#new-task').textContent=view==='milestones'?'+ New milestone':view==='artifacts'?'+ Save artifact':view==='documents'?(docKind==='memory'?'+ New memory':'+ New document'):'+ New task';
  $('#stats').hidden=view!=='tasks';$('.table-head').hidden=view!=='tasks';
  $('#breadcrumb-project').textContent=project?.name||'All projects';
  const title=$('#page-title');title.replaceChildren(document.createTextNode(project?.name||(view==='milestones'?'Milestones':view==='artifacts'?'Artifacts':view==='documents'?(docKind==='memory'?'Project memories':'Documents & reviews'):'All tasks')),el('span','.','title-dot'));
  $('#page-eyebrow').textContent=project?'PROJECT WORKSPACE':'ALL TASKS';
  $('#page-description').textContent=project?.description||'Tasks across all projects.';
  $('#all-projects').classList.toggle('active',!selected);
  $('#all-count').textContent=selected?'':tasks.filter(t=>!['done','cancelled'].includes(t.status)).length+(more?'+':'');
  const nav=$('#projects');nav.replaceChildren();
  const orderedProjects=[...projects].sort((a,b)=>projectSort==='name'
    ? a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id)
    : (projectTimestamp(b)-projectTimestamp(a))||a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id));
  if(projectSort==='name')appendProjectGroup(nav,'',orderedProjects);
  else {
    const groups=[['Today',[]],['This week',[]],['This month',[]],['Within six months',[]],['Older',[]]];
    orderedProjects.forEach(p=>groups[projectAge(p)][1].push(p));
    groups.forEach(([label,items])=>appendProjectGroup(nav,label,items));
  }
  $('#project-sort').value=projectSort;
  const context=$('#project-context');context.hidden=!project;
  if(project){
    context.replaceChildren();
    const header=el('div',undefined,'project-context-header'),locations=el('div',undefined,'project-context-locations');
    locations.append(el('div',project.repo_url||'No repository URL configured','project-context-repo'));
    Object.entries(project.locations).forEach(([machine,path])=>{const row=el('div',undefined,'project-location');row.append(el('span',machine,'project-location-machine'),el('code',path,'project-location-path'));locations.append(row);});
    const edit=el('button','Edit project','text-button');edit.onclick=()=>editProject(project);header.append(locations,edit);context.append(header);
    if(project.instructions){const section=el('section',undefined,'project-instructions');section.append(el('h2','Agent instructions'),el('p',project.instructions));context.append(section);}
  }
  if(view==='milestones'){renderMilestoneList();return;}
  if(view==='documents'){renderDocumentList();return;}
  if(view==='artifacts'){renderArtifactList();return;}
  const stats=$('#stats');stats.replaceChildren();
  [['Ready to start','ready','Available for agents'],['In progress','in_progress','Work in motion'],['Needs attention','attention','Blocked or in review'],['Completed','done','Done']].forEach(([name,state,caption])=>{const count=tasks.filter(t=>state==='attention'?['blocked','review'].includes(t.status):t.status===state).length;const box=el('div',undefined,'stat');const label=el('div',undefined,'stat-label');label.append(dot(state==='attention'?'review':state),document.createTextNode(name));box.append(label,el('span',String(count)+(more?'+':''),'stat-value'),el('span',caption,'stat-caption'));stats.append(box);});
  const tabs=$('#tabs');tabs.replaceChildren();
  [['active','Active'],['backlog','Backlog'],['ready','Ready'],['review','Review'],['done','Completed'],['all','All']].forEach(([key,label])=>{const button=el('button',label,'tab'+(tab===key?' active':''));button.onclick=()=>{tab=key;render();};tabs.append(button);});
  const filtered=tasks.filter(t=>tab==='active'?!['done','cancelled'].includes(t.status):tab==='all'||t.status===tab);
  const list=$('#task-list');list.replaceChildren();
  ['in_progress','ready','blocked','review','backlog','done','cancelled'].forEach(state=>{
    const rows=filtered.filter(t=>t.status===state);if(!rows.length)return;
    const heading=el('div',undefined,'group-title');heading.append(dot(state),document.createTextNode(names[state]),el('span',String(rows.length),'count'));list.append(heading);
    rows.forEach(task=>{const row=el('button',undefined,'task-row');row.setAttribute('aria-label',task.id+': '+task.title);const main=el('span',undefined,'task-main');main.append(dot(task.status),el('span',task.id,'ticket-key'),el('span',workTypes[task.work_type||'planned'],'work-type-badge '+(task.work_type||'planned')),el('span',(task.parent_id?'↳ ':'')+task.title,'task-name'));if(task.child_ids?.length)main.append(el('span',`${task.subtask_progress.done}/${task.subtask_progress.work_items}`,'subtask-count'));const priority=el('span',(task.priority<2?'▴ ': '≡ ')+priorities[task.priority],'priority '+priorities[task.priority].toLowerCase());const owner=el('span',undefined,'owner');const active=task.claim_active;owner.append(el('span',active?task.claim_owner.slice(0,2).toUpperCase():'·','avatar'),document.createTextNode(active?task.claim_owner:(task.claim_owner?'Lease expired':'Unassigned')));row.append(main,priority,owner,el('span',date(task.updated_at),'updated'));row.onclick=()=>openTask(task.id);list.append(row);});
  });
  if(!filtered.length)list.append(empty(search?'No matching tasks':'Room for your next idea',search?'Try another search or project.':'Create a task, give it context, and let an agent take it from here.'));
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${filtered.length} tasks shown${more?' · Load more for remaining tasks':''}${search?' · Search results':''}`;
}
async function openTask(id){
  try{detail=await api('/tasks/'+encodeURIComponent(id));replyTo=null;renderDetail();if(!$('#task-dialog').open)$('#task-dialog').showModal();location.hash=id;}catch(error){toast(error.message);}
}
function section(title,body){const box=el('section',undefined,'detail-section');box.append(el('h3',title),el('div',body||'—','prose'));return box;}
function renderDetail(){
  const task=detail,root=$('#task-detail');root.replaceChildren();
  const heading=el('div',undefined,'dialog-heading');heading.append(el('span',task.project.name+' / '+task.id,'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close task');close.onclick=()=>$('#task-dialog').close();heading.append(close);root.append(heading,el('h2',task.title,'detail-title'));
  const meta=el('div',undefined,'detail-meta');const status=el('span',undefined,'pill');status.append(dot(task.status),document.createTextNode(names[task.status]));meta.append(el('span',workTypes[task.work_type||'planned'],'pill'),status,el('span',priorities[task.priority]+' priority','pill'));task.labels.forEach(label=>meta.append(el('span',label,'pill')));root.append(meta);
  if(task.claim_active)root.append(section('Agent',`${task.claim_owner} · Lease ends ${time(task.claim_until)}`));
  else if(task.claim_owner)root.append(section('Expired claim',`${task.claim_owner} has stopped renewing. An agent can reclaim this task.`));
  root.append(taskHierarchy(task));
  root.append(section('Description',task.description),section('Acceptance criteria',task.acceptance));
  if(task.depends_on.length){const box=section('Dependencies','');const content=$('.prose',box);content.replaceChildren();task.depends_on.forEach(id=>{const button=el('button',id+(task.blocked_by.includes(id)?' · unfinished':' · done'),'secondary');button.onclick=()=>openTask(id);content.append(button,document.createTextNode(' '));});root.append(box);}
  if(task.result)root.append(section('Result & evidence',task.result));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Edit task','secondary');edit.disabled=task.claim_active;edit.title=task.claim_active?'The working agent owns this task until it releases its claim.':'';edit.onclick=()=>renderEdit();actions.append(edit);if(task.status==='backlog'){const ready=el('button','Make ready for agents ↗','primary');ready.onclick=async()=>{try{await api('/tasks/'+task.id,'PATCH',{version:task.version,status:'ready'});await openTask(task.id);await load();}catch(e){toast(e.message);}};actions.append(ready);}root.append(actions);
  root.append(taskDocuments(task));
  const activity=el('section',undefined,'detail-section');activity.append(el('h3','Conversation & activity'));
  task.events.forEach(event=>{const entry=el('div',undefined,'event '+event.kind);const header=el('div',undefined,'event-header');header.append(el('span',event.actor+(event.reply_to?' · reply to #'+event.reply_to:'')),el('span',time(event.created_at)));entry.append(header);if(event.kind==='comment'){entry.append(el('div',event.body,'prose'));const reply=el('button','Reply','reply-link');reply.onclick=()=>{replyTo=event.id;$('#reply-context').textContent='Replying to '+event.actor+' · #'+event.id+' (click to cancel)';$('#comment-body').focus();};entry.append(reply);}else{let text=event.kind.replaceAll('_',' ');try{const change=JSON.parse(event.body);text+=' · '+Object.entries(change).map(([key,value])=>`${key}: ${typeof value==='string'?value:JSON.stringify(value)}`).join(' · ');}catch{if(event.body!==event.kind)text+=' · '+event.body;}entry.append(el('div',text,'activity-note'));}activity.append(entry);});
  const form=el('form');const reply=el('button','','reply-context');reply.id='reply-context';reply.type='button';reply.onclick=()=>{replyTo=null;reply.textContent='';};const input=el('textarea');input.id='comment-body';input.rows=3;input.placeholder='Add context, ask an agent, or leave a handoff…';input.required=true;input.setAttribute('aria-label','Comment');const submit=el('button','Post comment ↗','primary');submit.type='submit';form.append(reply,input,el('div',undefined,'form-actions'));$('.form-actions',form).append(submit);form.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await api('/tasks/'+task.id+'/comments','POST',{body:input.value,reply_to:replyTo});await openTask(task.id);}catch(error){toast(error.message);submit.disabled=false;}};activity.append(form);root.append(activity);
}
function field(form,label,name,value,type='input'){
  const wrap=el('label',label);const input=el(type);input.name=name;input.value=value??'';if(type==='textarea')input.rows=4;wrap.append(input);form.append(wrap);return input;
}
function renderEdit(){
  const task=detail,root=$('#task-detail');root.replaceChildren();const head=el('div',undefined,'dialog-heading');head.append(el('h2','Edit '+task.id));const cancel=el('button','Cancel','text-button');cancel.onclick=renderDetail;head.append(cancel);root.append(head);const form=el('form',undefined,'edit-form');field(form,'Title','title',task.title).required=true;const kind=field(form,'Work type','work_type','','select');Object.entries(workTypes).forEach(([key,name])=>{const option=el('option',name);option.value=key;kind.append(option);});kind.value=task.work_type||'planned';field(form,'Parent ticket (optional)','parent_id',task.parent_id||'');const milestoneSelect=field(form,'Milestone (optional)','milestone_id','','select');fillMilestoneOptions(milestoneSelect,task.project_id,task.milestone_id);field(form,'Description','description',task.description,'textarea');field(form,'Acceptance criteria','acceptance',task.acceptance,'textarea');const state=field(form,'Status','status','','select');states.filter(s=>s!=='in_progress').forEach(s=>{const option=el('option',names[s]);option.value=s;state.append(option);});state.value=task.status==='in_progress'?'ready':task.status;const priority=field(form,'Priority','priority','','select');priorities.forEach((name,i)=>{const option=el('option',name);option.value=i;priority.append(option);});priority.value=task.priority;field(form,'Dependencies (comma separated)','depends_on',task.depends_on.join(', '));field(form,'Labels (comma separated)','labels',task.labels.join(', '));field(form,'Result & evidence (required to mark done)','result',task.result,'textarea');const button=el('button','Save changes ↗','primary');button.type='submit';form.append(button);form.onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(form));data.version=task.version;data.priority=Number(data.priority);data.depends_on=split(data.depends_on);data.labels=split(data.labels);button.disabled=true;try{await api('/tasks/'+task.id,'PATCH',data);await openTask(task.id);await load();}catch(error){toast(error.message);button.disabled=false;}};root.append(form);
}
function split(value){return value.split(',').map(v=>v.trim()).filter(Boolean);}
function editProject(project){const form=$('#project-form');form.reset();form.dataset.id=project.id;$('h2',form).textContent='Edit project';for(const name of ['name','id','description','repo_url','instructions'])form.elements[name].value=project[name];form.elements.id.disabled=true;const [machine,path]=Object.entries(project.locations)[0]||['mac',''];form.elements.machine.value=machine;form.elements.path.value=path;form.dataset.locations=JSON.stringify(project.locations);$('.primary',form).textContent='Save project ↗';$('#project-dialog').showModal();}
$('#project-sort').onchange=()=>{projectSort=$('#project-sort').value;localStorage.setItem('workbench-project-sort',projectSort);render();};
$('#all-projects').onclick=()=>{selected=null;milestoneFilter='';tab='active';load(true).catch(e=>toast(e.message));};
$('#new-task').onclick=()=>{if(view==='milestones'){editMilestone();return;}if(view==='artifacts'){openArtifactForm();return;}if(view==='documents'){editDocument();return;}openTaskForm();};
$('#add-project').onclick=()=>{const form=$('#project-form');form.reset();delete form.dataset.id;delete form.dataset.locations;form.elements.id.disabled=false;$('h2',form).textContent='Add project';$('.primary',form).textContent='Add project ↗';$('#project-dialog').showModal();};
document.querySelectorAll('.close-dialog').forEach(button=>button.onclick=()=>button.closest('dialog').close());
$('#create-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.project_id=form.elements.project_id.value;data.priority=Number(data.priority);data.labels=split(data.labels);data.depends_on=split(data.depends_on);try{const task=await api('/tasks','POST',data);$('#create-dialog').close();await load(true);await openTask(task.id);toast('Task created.');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#project-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.locations={...JSON.parse(form.dataset.locations||'{}'),[data.machine]:data.path};delete data.machine;delete data.path;const id=form.dataset.id;try{const project=await api(id?'/projects/'+id:'/projects',id?'PATCH':'POST',data);selected=project.id;$('#project-dialog').close();await load(true);toast('Project saved.');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#task-dialog').addEventListener('close',()=>{if(!$('#document-dialog').open&&!$('#milestone-dialog').open)history.replaceState(null,'',location.pathname+location.search);load().catch(()=>{});});
$('#task-dialog').addEventListener('click',event=>{
  const dialog=$('#task-dialog');
  if(event.target!==dialog)return;
  const bounds=dialog.getBoundingClientRect();
  if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)dialog.close();
});
$('#search').oninput=()=>{clearTimeout(window.searchTimer);window.searchTimer=setTimeout(()=>{search=$('#search').value;load(true).catch(e=>toast(e.message));},220);};
$('#load-more').onclick=()=>{page++;load().catch(e=>toast(e.message));};
(async()=>{try{await api('/meta');showWorkspace();await load();if(location.hash){const key=decodeURIComponent(location.hash.slice(1));if(key.startsWith('DOC-'))await openDocument(key);else if(/-M\d+$/.test(key))await openMilestone(key);else await openTask(key);}}catch(error){toast(error.message);}})();

function renderDocumentList(){
  const tabs=$('#tabs');tabs.replaceChildren();
  [['in_review','Awaiting review'],['published','Published'],['changes_requested','Changes requested'],['draft','Drafts'],['approved','Approved'],['all','All docs']].forEach(([key,name])=>{
    const button=el('button',name,'tab'+(documentTab===key?' active':''));button.onclick=()=>{documentTab=key;load(true).catch(e=>toast(e.message));};tabs.append(button);
  });
  const list=$('#task-list');list.replaceChildren();
  documents.forEach(doc=>{const row=el('button',undefined,'document-row');const main=el('div');main.append(el('div',doc.title,'document-title'),el('div',`${doc.task_id||doc.project_id} · ${doc.kind||workTypes[doc.work_type]||'Document'} · Revision ${doc.revision}`,'document-subtitle'));row.append(main,el('span',documentStates[doc.status],'document-status '+doc.status),el('span',date(doc.updated_at),'updated'));row.onclick=()=>openDocument(doc.id);list.append(row);});
  if(!documents.length)list.append(empty('Nothing here yet',documentTab==='in_review'?'Documents submitted by your agents will appear here for your review.':'Documents stay attached to their tasks, with every revision and decision preserved.'));
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${documents.length} documents shown${more?' · Load more available':''}`;
}
function taskDocuments(task){
  const box=el('section',undefined,'detail-section');box.append(el('h3','Documents & decisions'));
  (task.documents||[]).forEach(doc=>{const button=el('button',undefined,'task-document');button.append(el('span',doc.title),el('span',`${documentStates[doc.status]} · r${doc.revision}`,'muted'));button.onclick=()=>openDocument(doc.id);box.append(button);});
  if(!(task.documents||[]).length)box.append(el('p',`${workTypes[task.work_type||'planned']} work can include a proposal, research report, or experiment findings.`,'muted'));
  const create=el('button','+ Write document','secondary');create.disabled=task.claim_active||['done','cancelled'].includes(task.status);create.onclick=()=>editDocument(null,task.id);box.append(create);return box;
}
function inlineMarkdown(node,text){
  const pattern=/(\[([^\]]+)\]\(([^\s)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*)/g;
  let end=0,match;
  while((match=pattern.exec(text))){node.append(document.createTextNode(text.slice(end,match.index)));if(match[2]){let safe=false;try{const url=new URL(match[3]);safe=['http:','https:'].includes(url.protocol);}catch{}if(safe){const link=el('a',match[2]);link.href=match[3];link.target='_blank';link.rel='noreferrer noopener';node.append(link);}else if(!/^[a-z][a-z0-9+.-]*:/i.test(match[3])&&currentDocument?.source?.path){
      const source=currentDocument.source.path,project=currentDocument.project_id;
      const target=new URL(match[3],'https://workbench.invalid/'+source).pathname.slice(1);
      const link=el('button',match[2],'document-link');link.onclick=async()=>{try{const result=await api('/documents?'+new URLSearchParams({project_id:project,q:target.split('/').pop(),limit:'500'}));const doc=result.items.find(d=>d.source_path===decodeURIComponent(target));if(doc)await openDocument(doc.id);else toast('That referenced file has not been imported as a document.');}catch(error){toast(error.message);}};node.append(link);
    }else node.append(document.createTextNode(match[0]));}else node.append(el(match[4]?'code':'strong',match[4]||match[5]));end=pattern.lastIndex;}
  node.append(document.createTextNode(text.slice(end)));
}
function markdown(text){
  const root=el('article',undefined,'markdown');const lines=text.replaceAll('\r','').split('\n');let i=0;
  const cells=line=>line.trim().replace(/^\||\|$/g,'').split('|').map(cell=>cell.trim());
  while(i<lines.length){const line=lines[i];
    if(!line.trim()){i++;continue;}
    if(/^```/.test(line)){const code=[];i++;while(i<lines.length&&!/^```/.test(lines[i]))code.push(lines[i++]);i++;const pre=el('pre');pre.append(el('code',code.join('\n')));root.append(pre);continue;}
    if(i+1<lines.length&&line.includes('|')&&/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i+1])){
      const table=el('table'),head=el('tr');cells(line).forEach(cell=>{const th=el('th');inlineMarkdown(th,cell);head.append(th);});const thead=el('thead');thead.append(head);table.append(thead);i+=2;const tbody=el('tbody');while(i<lines.length&&lines[i].includes('|')&&lines[i].trim()){const row=el('tr');cells(lines[i++]).forEach(cell=>{const td=el('td');inlineMarkdown(td,cell);row.append(td);});tbody.append(row);}table.append(tbody);root.append(table);continue;
    }
    let match=line.match(/^(#{1,6})\s+(.+)$/);if(match){const heading=el('h'+match[1].length);inlineMarkdown(heading,match[2]);root.append(heading);i++;continue;}
    if(/^\s*([-*_])\1\1+\s*$/.test(line)){root.append(el('hr'));i++;continue;}
    if(/^\s*[-*+]\s+/.test(line)||/^\s*\d+\.\s+/.test(line)){const ordered=/^\s*\d+\./.test(line),list=el(ordered?'ol':'ul');const regex=ordered?/^\s*\d+\.\s+/:/^\s*[-*+]\s+/;while(i<lines.length&&regex.test(lines[i])){const item=el('li');inlineMarkdown(item,lines[i++].replace(regex,''));list.append(item);}root.append(list);continue;}
    if(/^>\s?/.test(line)){const quote=el('blockquote');inlineMarkdown(quote,line.replace(/^>\s?/,''));root.append(quote);i++;continue;}
    const paragraph=el('p');inlineMarkdown(paragraph,line);root.append(paragraph);i++;
  }
  return root;
}
async function openDocument(id){
  try{currentDocument=await api('/documents/'+encodeURIComponent(id));renderDocument(currentDocument.revision);if(!$('#document-dialog').open)$('#document-dialog').showModal();location.hash=currentDocument.id;}catch(error){toast(error.message);}
}
function renderDocument(revisionNumber){
  const doc=currentDocument,root=$('#document-detail');root.replaceChildren();const revision=doc.revisions.find(r=>r.revision===revisionNumber);const latest=revisionNumber===doc.revision;
  const head=el('div',undefined,'dialog-heading');head.append(el('span',`${doc.task_id||doc.project_id} / ${doc.kind||'document'} / ${doc.id}`,'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close document');close.onclick=()=>$('#document-dialog').close();head.append(close);root.append(head,el('h1',revision.title));
  const meta=el('div',undefined,'document-toolbar');meta.append(el('span',latest?documentStates[doc.status]:'Historical revision','document-status '+(latest?doc.status:'draft')));const select=el('select');select.setAttribute('aria-label','Document revision');doc.revisions.forEach(r=>{const option=el('option',`Revision ${r.revision} · ${r.actor} · ${date(r.created_at)}`);option.value=r.revision;select.append(option);});select.value=revisionNumber;select.onchange=()=>renderDocument(Number(select.value));meta.append(select);const task=el('button','Open '+doc.task_id,'secondary');task.onclick=()=>{$('#document-dialog').close();openTask(doc.task_id);};if(doc.task_id)meta.append(task);const refresh=el('button','Refresh','secondary');refresh.onclick=()=>openDocument(doc.id);meta.append(refresh);root.append(meta);
  if(!latest)root.append(el('p','This is a historical revision. Review decisions apply only to the latest submitted revision.','review-notice'));
  if(revision.source?.path||doc.source?.path){const source=revision.source?.path?revision.source:doc.source;root.append(el('p',`Imported from ${source.path}${source.git_revision?' · Git '+source.git_revision.slice(0,12):''}${source.working_tree_modified?' · working copy had changes':''}. Historical context; verify before acting.`,'review-notice'));}
  root.append(markdown(revision.content));
  const reviews=doc.reviews.filter(review=>review.revision===revisionNumber);const decisions=el('section',undefined,'detail-section');decisions.append(el('h3','Review history · revision '+revisionNumber));reviews.forEach(review=>{const entry=el('div',undefined,'event');entry.append(el('div',`${review.actor} · ${review.action.replaceAll('_',' ')} · ${time(review.created_at)}`,'event-header'));if(review.feedback)entry.append(el('div',review.feedback,'prose'));decisions.append(entry);});if(!reviews.length)decisions.append(el('p','No review decisions on this revision.','muted'));root.append(decisions);
  if(!latest)return;
  const closed=['done','cancelled'].includes(doc.task_status),busy=doc.task_status==='in_progress';
  if(busy)root.append(el('p','An agent is working on this task. Ask it to submit its documents before editing or reviewing here. Requeue the task first if its claim has expired.','review-notice'));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Write a new revision','secondary');edit.disabled=closed||busy;edit.onclick=()=>editDocument(doc);actions.append(edit);
  if(['draft','changes_requested','published'].includes(doc.status)&&!closed){const submit=el('button','Submit for review ↗','primary');submit.disabled=busy;submit.onclick=()=>documentDecision('submit');actions.append(submit);}
  if(!doc.task_id&&['draft','changes_requested'].includes(doc.status)&&!['proposal','research'].includes(doc.kind)){const publish=el('button','Publish document','primary');publish.onclick=()=>documentDecision('publish');actions.append(publish);}
  root.append(actions);
  if(doc.status==='in_review'&&!closed){
    const form=el('form',undefined,'review-form');const label=el('label','Review feedback');const feedback=el('textarea');feedback.id='document-feedback';feedback.rows=4;feedback.placeholder='What should change, or why does this look good?';label.append(feedback);form.append(label);const buttons=el('div',undefined,'review-actions');[['approve','Approve'],['request_changes','Request changes'],['reject','Reject']].forEach(([action,name])=>{const button=el('button',name,action==='approve'?'primary':'secondary');button.type='submit';button.disabled=busy;button.onclick=()=>form.dataset.action=action;buttons.append(button);});form.append(buttons);form.onsubmit=e=>{e.preventDefault();const action=form.dataset.action||'approve';if(action!=='approve'&&!feedback.value.trim()){feedback.setCustomValidity('Explain what needs to change or why this is rejected.');feedback.reportValidity();return;}feedback.setCustomValidity('');documentDecision(action,feedback.value);};feedback.oninput=()=>feedback.setCustomValidity('');root.append(form,el('p','Approval records your decision on this document. Implementation requires its own planned task.','review-notice'));
  }
  if(doc.task_id&&doc.status==='approved'&&!closed){const complete=el('button','Complete this task','primary');complete.disabled=busy;complete.onclick=async()=>{complete.disabled=true;try{const task=await api('/tasks/'+doc.task_id);await api('/tasks/'+doc.task_id,'PATCH',{version:task.version,status:'done',result:`Reviewed and approved ${doc.id} revision ${doc.revision}: ${doc.title}`});await refreshDocument();toast('Task completed.');}catch(error){toast(error.message);complete.disabled=false;}};root.append(el('p','This document is approved. You can complete the task after all its documents have been reviewed.','review-notice'),complete);}
}
async function refreshDocument(){
  currentDocument=await api('/documents/'+currentDocument.id);renderDocument(currentDocument.revision);await load();if($('#task-dialog').open&&detail?.id===currentDocument.task_id){detail=await api('/tasks/'+detail.id);renderDetail();}
}
async function documentDecision(action,feedback=''){
  const buttons=Array.from($('#document-detail').querySelectorAll('button')).map(button=>[button,button.disabled]);buttons.forEach(([button])=>button.disabled=true);
  try{await api('/documents/'+currentDocument.id+'/reviews','POST',{action,feedback,version:currentDocument.version,revision:currentDocument.revision});await refreshDocument();toast(action==='request_changes'?(currentDocument.task_id?'Changes requested. The task is ready for an agent.':'Changes requested on this project document.'):action==='submit'?'Submitted for human review.':action==='publish'?'Project knowledge published.':'Decision recorded.');}catch(error){toast(error.message);buttons.forEach(([button,disabled])=>button.disabled=disabled);}
}
function editDocument(doc=null,taskId=''){
  const form=$('#document-form');form.reset();const projectSelect=form.elements.project_id;projectSelect.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;projectSelect.append(option);});projectSelect.value=doc?.project_id||(taskId?detail?.project_id:null)||selected||projects[0]?.id||'';projectSelect.disabled=Boolean(doc);form.elements.kind.value=doc?.kind||docKind||'document';form.dataset.id=doc?.id||'';form.dataset.version=doc?.version||'';form.elements.task_id.value=doc?.task_id||taskId;form.elements.task_id.readOnly=Boolean(doc||taskId);form.elements.title.value=doc?.title||'';form.elements.content.value=doc?.content||'';$('#document-editor-title').textContent=doc?'Write a new revision':'Write document';$('#document-editor').showModal();
}
$('#document-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form);button.disabled=true;const body=Object.fromEntries(new FormData(form));const id=form.dataset.id;if(id){body.version=Number(form.dataset.version);delete body.task_id;}
  try{const doc=await api('/documents'+(id?'/'+id:''),id?'PATCH':'POST',body);$('#document-editor').close();await openDocument(doc.id);await load();}catch(error){toast(error.message);}finally{button.disabled=false;}
};
$('#document-dialog').addEventListener('close',()=>{if($('#task-dialog').open&&detail){location.hash=detail.id;api('/tasks/'+detail.id).then(task=>{detail=task;renderDetail();}).catch(e=>toast(e.message));}else history.replaceState(null,'',location.pathname+location.search);load().catch(()=>{});});
$('#tasks-view').onclick=()=>{view='tasks';load(true).catch(e=>toast(e.message));};
$('#documents-view').onclick=()=>{view='documents';docKind='';documentTab='in_review';load(true).catch(e=>toast(e.message));};
$('#work-type-filter').onchange=()=>{workType=$('#work-type-filter').value;load(true).catch(e=>toast(e.message));};
$('#memories-view').onclick=()=>{view='documents';docKind='memory';documentTab='all';workType='';$('#work-type-filter').value='';load(true).catch(e=>toast(e.message));};
$('#artifacts-view').onclick=()=>{view='artifacts';load(true).catch(e=>toast(e.message));};
function renderArtifactList(){
  $('#tabs').replaceChildren(el('span','Project files & outputs','tab active'));const list=$('#task-list');list.replaceChildren();
  artifacts.forEach(file=>{const row=el('div',undefined,'document-row');const info=el('div');info.append(el('div',file.filename,'document-title'),el('div',`${file.project_id} · ${Math.ceil(file.size/1024)} KiB · ${file.mime_type}`,'document-subtitle'));const link=el('a','Download ↗','secondary');link.href='/api/artifacts/'+encodeURIComponent(file.id)+'/download';link.download=file.filename;row.append(info,link,el('span',date(file.created_at),'updated'));list.append(row);});
  if(!artifacts.length)list.append(empty('Save files alongside your work','Reports, diagrams, screenshots, datasets, and other outputs stay with their project.'));
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${artifacts.length} artifacts shown`;
}
function openArtifactForm(){const form=$('#artifact-form');form.reset();const select=form.elements.project_id;select.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});if(selected)select.value=selected;$('#artifact-dialog').showModal();}
$('#artifact-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form),file=form.elements.file.files[0];if(!file||file.size>10*1024*1024||!file.size){toast('Choose a file between 1 byte and 10 MiB.');return;}button.disabled=true;
  try{const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file);});await api('/artifacts','POST',{project_id:form.elements.project_id.value,task_id:form.elements.task_id.value,filename:file.name,mime_type:file.type||'application/octet-stream',content_base64:encoded});$('#artifact-dialog').close();await load();toast('Artifact saved.');}catch(error){toast(error.message);}finally{button.disabled=false;}
};
function fillMilestoneOptions(select,projectId,value=''){
  select.replaceChildren(el('option','None / inherit from parent'));select.firstChild.value='';
  milestones.filter(m=>(m.project_id===projectId&&!['done','cancelled'].includes(m.status))||m.id===value).forEach(m=>{const option=el('option',m.id+' · '+m.title);option.value=m.id;select.append(option);});select.value=value||'';
}
function openTaskForm({projectId=selected,parent=null,milestoneId=null}={}){
  if(!projects.length){toast('Add a project first.');$('#add-project').click();return;}
  const form=$('#create-form');form.reset();const select=form.elements.project_id;select.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});select.value=projectId||projects[0].id;select.disabled=Boolean(parent);form.elements.parent_id.value=parent?.id||'';if(workType)form.elements.work_type.value=workType;
  fillMilestoneOptions(form.elements.milestone_id,select.value,milestoneId);select.onchange=()=>fillMilestoneOptions(form.elements.milestone_id,select.value);
  $('h2',form).textContent=parent?'Create subticket of '+parent.id:'Create task';$('#create-dialog').showModal();
}
function taskHierarchy(task){
  const box=el('section',undefined,'detail-section hierarchy');
  if(task.parent_id){const button=el('button','↑ Parent: '+task.parent_id+(task.parent?' · '+task.parent.title:''),'hierarchy-link');button.onclick=()=>openTask(task.parent_id);box.append(button);}
  if(task.effective_milestone_id){const button=el('button','◇ '+task.effective_milestone_id+(task.milestone?' · '+task.milestone.title:'')+(task.milestone_id?'':' · inherited'),'hierarchy-link');button.onclick=()=>openMilestone(task.effective_milestone_id);box.append(button);}
  const children=task.children||[];box.append(el('h3','Subtickets'));
  if(children.length){const summary=task.subtask_progress;box.append(el('p',`${summary.done} of ${summary.work_items} work items complete · ${summary.percent}%`,'muted'));const bar=el('progress');bar.max=100;bar.value=summary.percent;box.append(bar);children.forEach(child=>{const button=el('button',undefined,'task-document');const text=el('span',`${child.id} · ${child.title}`);button.append(text,el('span',names[child.status]+(child.child_ids?.length?' · '+child.child_ids.length+' subtickets':''),'muted'));button.onclick=()=>openTask(child.id);box.append(button);});}
  else box.append(el('p','Break this work into smaller tickets when it needs more than one step.','muted'));
  const add=el('button','+ Add subticket','secondary');add.disabled=task.claim_active||['done','cancelled'].includes(task.status);add.onclick=()=>openTaskForm({projectId:task.project_id,parent:task});box.append(add);return box;
}
function renderMilestoneList(){
  const tabs=$('#tabs');tabs.replaceChildren(el('span','Larger project outcomes','tab active'));const list=$('#task-list');list.replaceChildren();
  const filtered=milestones.filter(m=>(!selected||m.project_id===selected)&&(!search||[m.title,m.description,m.id].some(text=>text.toLowerCase().includes(search.toLowerCase()))));
  filtered.forEach(m=>{const card=el('button',undefined,'milestone-card');const head=el('div',undefined,'milestone-card-heading');head.append(el('span',m.id,'ticket-key'),el('span',milestoneNames[m.status],'pill'));card.append(head,el('h2',m.title),el('p',m.outcome||m.description,'muted'));const bar=el('progress');bar.max=100;bar.value=m.progress.percent;card.append(bar,el('div',`${m.progress.done}/${m.progress.work_items} work items complete · ${m.progress.total_tickets} tickets${m.target_date?' · Target '+m.target_date:''}`,'document-subtitle'));card.onclick=()=>openMilestone(m.id);list.append(card);});
  if(!filtered.length)list.append(empty('Plan the bigger picture','Create a milestone for a feature or outcome, then organize its tickets and subtickets.'));
  $('#load-more').hidden=true;$('#list-summary').textContent=`${filtered.length} milestones shown`;
}
async function openMilestone(id){try{currentMilestone=await api('/milestones/'+encodeURIComponent(id));renderMilestone();if(!$('#milestone-dialog').open)$('#milestone-dialog').showModal();location.hash=currentMilestone.id;}catch(error){toast(error.message);}}
function renderMilestone(){
  const m=currentMilestone,root=$('#milestone-detail');root.replaceChildren();const head=el('div',undefined,'dialog-heading');head.append(el('span',m.id+' / '+m.project_id,'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close milestone');close.onclick=()=>$('#milestone-dialog').close();head.append(close);root.append(head,el('h1',m.title),el('span',milestoneNames[m.status],'pill'));
  if(m.target_date)root.append(section('Target date',m.target_date));root.append(section('Description',m.description),section('Desired outcome',m.outcome));const bar=el('progress');bar.max=100;bar.value=m.progress.percent;root.append(bar,el('p',`${m.progress.done}/${m.progress.work_items} work items complete · ${m.progress.percent}% · ${m.progress.total_tickets} total tickets`,'muted'));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Edit milestone','secondary');edit.onclick=()=>editMilestone(m);const add=el('button','+ Add ticket','primary');add.disabled=['done','cancelled'].includes(m.status);add.onclick=()=>openTaskForm({projectId:m.project_id,milestoneId:m.id});actions.append(edit,add);root.append(actions);
  const sectionBox=el('section',undefined,'detail-section');sectionBox.append(el('h3','Tickets in this milestone'));(m.tasks||[]).forEach(task=>{const button=el('button',undefined,'task-document');button.append(el('span',`${task.parent_id?'↳ ':''}${task.id} · ${task.title}`),el('span',names[task.status],'muted'));button.onclick=()=>{$('#milestone-dialog').close();openTask(task.id);};sectionBox.append(button);});if(!(m.tasks||[]).length)sectionBox.append(el('p','No tickets yet. Add a ticket or assign existing work from its editor.','muted'));root.append(sectionBox);
}
function editMilestone(m=null){
  if(!projects.length){toast('Add a project first.');return;}
  const form=$('#milestone-form');form.reset();const select=form.elements.project_id;select.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});select.value=m?.project_id||selected||projects[0].id;select.disabled=Boolean(m);form.dataset.id=m?.id||'';form.dataset.version=m?.version||'';for(const name of ['title','description','outcome','target_date'])form.elements[name].value=m?.[name]||'';form.elements.status.value=m?.status||'planned';$('#milestone-editor-title').textContent=m?'Edit '+m.id:'Create milestone';$('#milestone-editor').showModal();
}
$('#milestone-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form),body=Object.fromEntries(new FormData(form));body.project_id=form.elements.project_id.value;body.target_date=body.target_date||null;const id=form.dataset.id;if(id)body.version=Number(form.dataset.version);button.disabled=true;
  try{const m=await api('/milestones'+(id?'/'+id:''),id?'PATCH':'POST',body);$('#milestone-editor').close();await load();await openMilestone(m.id);}catch(error){toast(error.message);}finally{button.disabled=false;}
};
$('#milestones-view').onclick=()=>{view='milestones';load(true).catch(e=>toast(e.message));};
$('#milestone-filter').onchange=()=>{milestoneFilter=$('#milestone-filter').value;load(true).catch(e=>toast(e.message));};
$('#milestone-dialog').addEventListener('close',()=>{if($('#task-dialog').open&&detail)location.hash=detail.id;else history.replaceState(null,'',location.pathname+location.search);load().catch(()=>{});});
