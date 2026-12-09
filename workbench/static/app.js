'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const el = (tag, text, cls) => { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node; };
const states=['needs_spec','ready','in_progress','blocked','review','done','cancelled'];
const names={needs_spec:'Needs spec',ready:'Ready',in_progress:'In progress',blocked:'Blocked',review:'In review',done:'Done',cancelled:'Cancelled'};
const cancellationResolutions={wont_do:"Won't do",cancelled:'Cancelled',duplicate:'Duplicate',superseded:'Superseded',requester_withdrew:'Withdrawn'};
const cancellationChoices=[['wont_do',"Won't do — intentionally not pursuing"],['cancelled','Cancelled — general cancellation'],['duplicate','Duplicate — tracked elsewhere'],['superseded','Superseded — replaced by another approach'],['requester_withdrew','Withdrawn — no longer requested'],['','Unspecified (legacy cancelled)']];
function cancellationLabel(task){if(!task||task.status!=='cancelled')return names[task?.status]||task?.status||'';const r=task.cancellation?.resolution;return (r&&cancellationResolutions[r])||'Cancelled';}
const workTypes={planned:'Planned',experimental:'Experimental',research:'Research',proposal:'Proposal'};
const documentStates={published:'Published',draft:'Draft',in_review:'Awaiting review',approved:'Approved',answered:'Answered',changes_requested:'Changes requested',rejected:'Rejected'};
let auditItems=[],auditBefore=null,loadSequence=0;
const initialRoute=WorkbenchNavigation.parse(location.href);
let auditType=initialRoute.auditType||'';
const auditTypes=[['','All activity'],['dispatch','Dispatches'],['claim','Starts / claims'],['release','Released claims'],['created','Task creations'],['status','Status changes'],['completed','Completions'],['review','Review decisions'],['delivery','Deliveries'],['slate','Slate announcements'],['schedule','Scheduled runs']];
let view=initialRoute.view==='memories'?'documents':initialRoute.view,workType=initialRoute.workType,documentTab=initialRoute.documentStatus,documentRevision=initialRoute.documentRevision,documents=[],currentDocument=null,docKind=initialRoute.view==='memories'?'memory':'',artifacts=[],reviewItems=[],reviewFilter=initialRoute.reviewFilter||'all',reviewIndex=initialRoute.reviewIndex||0,reviewKey=initialRoute.reviewKey||'',reviewEntries=[];
const milestoneNames={planned:'Planned',active:'Active',done:'Done',cancelled:'Cancelled'};
let milestones=[],milestoneFilter=initialRoute.milestone,currentMilestone=null,schedules=[],scheduleTab='all',statsData=null;
const priorities=['P0','P1','P2','P3'];
const priorityHelp=['Exceptional critical or urgent work','High priority','Normal priority (default)','Low priority or deferred'];
let projects=[], tasks=[], reviewTasks=[], taskCounts={}, selected=initialRoute.project||null, tab=initialRoute.status, search=initialRoute.query, page=0, more=false, detail=null, detailTab='overview', replyTo=null, refreshTimer;
let resource=initialRoute.resource, resourceHistory=Boolean(history.state?.workbenchResource), restoringLocation=false;
let taskSort=initialRoute.taskSort||'',taskDirection=initialRoute.taskDirection||'';
const projectSortModes=[
  {key:'updated',label:'Last updated',symbol:'⇅'},
  {key:'name',label:'A–Z',symbol:'↓'},
  {key:'name_desc',label:'Z–A',symbol:'↑'},
  {key:'active',label:'Most active',symbol:'★'},
  {key:'created',label:'Newest',symbol:'✦'}
];
const validProjectSorts=new Set(projectSortModes.map(m=>m.key));
let projectSort=initialRoute.sort||(validProjectSorts.has(localStorage.getItem('workbench-project-sort'))?localStorage.getItem('workbench-project-sort'):'updated');
const colors=['#8fa68b','#c3a889','#93a6b9','#afa1b5','#b5b889','#9bb7aa'];
const toast = message => { const dialog=Array.from(document.querySelectorAll('dialog[open]')).at(-1); if(dialog){let note=$('.error-banner',dialog);if(!note){note=el('div',undefined,'error-banner');note.setAttribute('role','status');dialog.append(note);}note.textContent=message;setTimeout(()=>note.remove(),6000);return;} $('#toast').textContent=message; $('#toast').hidden=false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('#toast').hidden=true,6000); };
const date = value => new Date(value*1000).toLocaleDateString(undefined,{month:'short',day:'numeric'});
const time = value => new Date(value*1000).toLocaleString();
async function api(path,method='GET',body) {
  const response=await fetch('/api'+path,{method,headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:body===undefined?undefined:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok){if(response.status===401&&result.code==='login_required')openLogin();throw Error(result.error||'Request failed');}
  return result;
}
// BENCH-85: web sign-in. The session cookie is HttpOnly; the page only learns whether it is signed in.
async function refreshAuth(){const button=$('#auth-button');try{const state=await api('/auth/session');button.hidden=!state.login_configured;button.textContent=state.signed_in?'Sign out':'Sign in';button.dataset.signedIn=state.signed_in?'1':'';}catch{button.hidden=true;}}
function openLogin(){const dialog=$('#login-dialog');if(!dialog.open)dialog.showModal();$('#login-password').focus();}
function showWorkspace(){ $('#workspace').hidden=false; clearInterval(refreshTimer); refreshTimer=setInterval(()=>{ if(document.hidden)return; if(view==='audit'||document.querySelector('dialog[open]')||isWritingReview())updateReviewBadge();else load().catch(()=>{}); },15000); }
// True while the review queue has a field in focus or typed-in feedback: a redraw would throw that text away.
function isWritingReview(){
  if(view!=='reviews')return false;
  const fields=[...document.querySelectorAll('#task-list textarea, #task-list input[type=text]')];
  return fields.some(field=>field===document.activeElement||field.value.trim()!=='');
}
async function updateReviewBadge(){const badge=$('#review-badge'),count=$('#review-count');try{const result=await api('/review-count');const value=Number(result.count);if(!Number.isSafeInteger(value)||value<0)throw Error('Invalid review count');count.textContent=String(value);badge.setAttribute('aria-label',`${value} review item${value===1?'':'s'} awaiting your decision`);badge.title=`Open ${value} review item${value===1?'':'s'} awaiting your decision`;badge.hidden=value===0;}catch{badge.hidden=true;}}
function routeState(){return {view:view==='documents'&&docKind==='memory'?'memories':view,project:selected||'',status:tab,sort:projectSort,taskSort,taskDirection,milestone:milestoneFilter,workType,query:search,documentStatus:documentTab,documentRevision,auditType,reviewFilter,reviewIndex,reviewKey,resource};}
function writeRoute(mode='push'){WorkbenchNavigation.commit(history,routeState(),mode,location.pathname);resourceHistory=Boolean(resource);}
function closeOpenResource(){const wasRestoring=restoringLocation;restoringLocation=true;for(const id of ['task-dialog','document-dialog','milestone-dialog']){const dialog=$('#'+id);if(dialog.open)dialog.close();}detail=null;currentDocument=null;currentMilestone=null;restoringLocation=wasRestoring;}
function applyLocation(){const route=WorkbenchNavigation.parse(location.href);auditType=route.auditType||'';view=route.view==='memories'?'documents':route.view;selected=route.project||null;tab=route.status;taskSort=route.taskSort||'';taskDirection=route.taskDirection||'';milestoneFilter=route.milestone;workType=route.workType;search=route.query;documentTab=route.documentStatus;documentRevision=route.documentRevision;reviewFilter=route.reviewFilter||'all';reviewIndex=route.reviewIndex||0;reviewKey=route.reviewKey||'';docKind=route.view==='memories'?'memory':'';resource=route.resource;resourceHistory=Boolean(history.state?.workbenchResource);projectSort=route.sort||(validProjectSorts.has(localStorage.getItem('workbench-project-sort'))?localStorage.getItem('workbench-project-sort'):'updated');localStorage.setItem('workbench-project-sort',projectSort);updateProjectSortUI();$('#search').value=search;$('#work-type-filter').value=workType;restoringLocation=true;closeOpenResource();restoringLocation=false;load(true).then(()=>openRouteResource()).catch(error=>toast(error.message));}
async function openRouteResource(){if(!resource)return;const id=resource;if(id.startsWith('DOC-'))await openDocument(id,{writeHistory:false});else if(/-M\d+$/.test(id))await openMilestone(id,{writeHistory:false});else await openTask(id,{writeHistory:false});}
window.addEventListener('popstate',applyLocation);window.addEventListener('hashchange',()=>{if(WorkbenchNavigation.parse(location.href).resource!==resource)applyLocation();});
function leaveResourceRoute(){if(resourceHistory){resourceHistory=false;history.back();return;}resource='';writeRoute('replace');}
function navigateView(next){view=next==='memories'?'documents':next;if(next==='memories')docKind='memory';else if(next!=='documents')docKind='';if(next==='reviews'){reviewIndex=0;reviewKey='';}resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));}
function dot(state){const node=el('span','','status-dot '+state);node.title=names[state]||state;return node;}
function empty(title,text){const box=el('div',undefined,'empty');box.append(el('div','▤','empty-icon'),el('h3',title),el('p',text));return box;}
async function load(reset=false){
  const sequence=++loadSequence;
  if(reset){page=0;auditItems=[];auditBefore=null;}
  updateReviewBadge();
  if(view==='audit'&&!auditItems.length){const result=await api('/audit?'+auditQuery());if(sequence!==loadSequence)return;auditItems=result.items;auditBefore=result.next_before;}
  const query=new URLSearchParams({limit:String((page+1)*100)});
  if(selected)query.set('project_id',selected);
  if(search)query.set('q',search);
  if(workType)query.set('work_type',workType);
  if(view==='tasks'&&milestoneFilter)query.set('milestone_id',milestoneFilter);
  if(view==='tasks'){query.set('status',tab==='attention'?'review':tab);const order=taskOrder();if(order.column){query.set('sort_by',order.column);query.set('sort_direction',order.direction);}}
  const countQuery=new URLSearchParams(query);countQuery.delete('limit');countQuery.delete('offset');countQuery.delete('status');
  const [p,t,counts,reviews]=await Promise.all([api('/projects'),fetchTaskPage(query,(page+1)*100),api('/task-counts?'+countQuery),view==='reviews'?api('/reviews'+(selected?'?'+new URLSearchParams({project_id:selected}):'')):Promise.resolve(null)]);
  if(sequence!==loadSequence)return;
  taskCounts=counts.counts||{};
  projects=p.items;tasks=t.items;
  reviewItems=reviews?.items||[];
  reviewTasks=(view==='tasks'&&(tab==='review'||tab==='attention'))?tasks:[];
  milestones=[];for(let offset=0;;offset+=500){const batch=(await api('/milestones?'+new URLSearchParams({limit:'500',offset:String(offset)}))).items;milestones.push(...batch);if(batch.length<500)break;}
  if(view==='documents'){if(documentTab!=='all')query.set('status',documentTab);if(docKind)query.set('kind',docKind);documents=(await api('/documents?'+query)).items;}
  if(view==='artifacts')artifacts=(await api('/artifacts?'+query)).items;
  if(view==='schedules'){const schedQuery=new URLSearchParams({limit:'500'});if(selected)schedQuery.set('project_id',selected);if(search)schedQuery.set('q',search);schedules=(await api('/schedules?'+schedQuery)).items;}
  if(view==='stats'){const statsQuery=new URLSearchParams();if(selected)statsQuery.set('project_id',selected);statsData=await api('/stats'+(statsQuery.toString()?'?'+statsQuery:''));}
  if(sequence!==loadSequence)return;
  more=view==='tasks'?t.more:(view==='schedules'||view==='stats')?false:(view==='documents'?documents:view==='artifacts'?artifacts:view==='milestones'?milestones:view==='tasks'&&(tab==='review'||tab==='attention')?reviewTasks:tasks).length===(page+1)*100;render();
}
function taskOrder(){return {column:taskSort||(tab==='done'?'completed':''),direction:taskDirection||(taskSort&& !['updated','completed'].includes(taskSort)?'asc':'desc')};}
function changeTaskTab(next){tab=next;taskSort='';taskDirection='';resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));}
async function fetchTaskPage(query,limit){
  const items=[];const params=new URLSearchParams(query);
  while(items.length<=limit){const size=Math.min(500,limit+1-items.length);params.set('limit',String(size));params.set('offset',String(items.length));const batch=(await api('/tasks?'+params)).items;items.push(...batch);if(batch.length<size)break;}
  return {items:items.slice(0,limit),more:items.length>limit};
}
function renderTaskHeaders(){
  const head=$('.table-head'),order=taskOrder();head.replaceChildren();head.setAttribute('aria-label','Sort tasks by column');
  const dateColumn=tab==='done'?'completed':'updated';
  [['task','Task'],['priority','Priority'],['agent','Agent'],[dateColumn,tab==='done'?'Completed':'Updated']].forEach(([column,label])=>{
    const active=order.column===column,wrap=el('span'),button=el('button',label+(active?(order.direction==='asc'?' ↑':' ↓'):' ↕'),'task-sort-button');button.type='button';button.dataset.sort=column;button.setAttribute('aria-pressed',String(active));button.setAttribute('aria-label',`${label}${active?', sorted '+(order.direction==='asc'?'ascending':'descending'):''}. Sort ${active&&order.direction==='asc'?'descending':'ascending'}`);
    button.onclick=async()=>{taskSort=column;taskDirection=active&&order.direction==='asc'?'desc':'asc';resource='';writeRoute('push');try{await load(true);$(`.task-sort-button[data-sort="${column}"]`)?.focus();}catch(error){toast(error.message);}};wrap.append(button);head.append(wrap);
  });
}
function taskRow(task){
  const review=task.status==='review',statusText=task.status==='cancelled'?cancellationLabel(task):names[task.status],row=el(review?'a':'button',undefined,'task-row');row.setAttribute('aria-label',task.id+': '+task.title+' · '+statusText+(task.status==='cancelled'&&task.cancellation?.reason?' ('+task.cancellation.reason+')':''));if(review){row.href=WorkbenchNavigation.build({...routeState(),resource:task.id},location.pathname);row.target='_blank';row.rel='noopener';}
  const main=el('span',undefined,'task-main');main.append(dot(task.status),el('span',task.id,'ticket-key'),el('span',workTypes[task.work_type||'planned'],'work-type-badge '+(task.work_type||'planned')));
  if(task.complexity!==null&&task.complexity!==undefined)main.append(el('span',`[C: ${task.complexity}]`,'complexity-badge'));
  main.append(el('span',(task.parent_id?'↳ ':'')+task.title,'task-name'));
  if(task.status==='cancelled'){const badge=el('span',cancellationLabel(task),'cancellation-badge '+(task.cancellation?.resolution||'cancelled'));if(task.cancellation?.reason){badge.title=task.cancellation.reason;main.append(badge,el('span',task.cancellation.reason,'cancellation-reason-inline'));}else main.append(badge);}
  const stalledBadge=WorkbenchRecovery.badge(document,task);if(stalledBadge)main.append(stalledBadge);
  const blockerBadges=WorkbenchBlockers.badges(document,task,id=>openTask(id),{compact:true,buildHref:id=>WorkbenchNavigation.build({...routeState(),resource:id},location.pathname)});if(blockerBadges)main.append(blockerBadges);
  if(task.child_ids?.length)main.append(el('span',`${task.subtask_progress.done}/${task.subtask_progress.work_items}`,'subtask-count'));
  const priority=el('span',(task.priority<2?'▴ ':'≡ ')+priorities[task.priority],'priority '+priorities[task.priority].toLowerCase());priority.title=priorityHelp[task.priority];
  const assigned=task.claim_owner,expired=assigned&&!task.claim_active&&task.status==='in_progress',owner=el('span',undefined,'owner');owner.append(el('span',assigned?assigned.slice(0,2).toUpperCase():'·','avatar'),document.createTextNode(assigned?assigned+(expired?' · lease expired':''):'Unassigned'));owner.title=assigned||'Unassigned';
  const completed=tab==='done',known=task.completed_at!==null&&task.completed_at!==undefined,stamp=el('span',completed?(known?date(task.completed_at):'Unknown'):date(task.updated_at),'updated');stamp.title=completed?(known?'Completed '+time(task.completed_at):'Completion date unknown; last updated ('+time(task.updated_at)+')'):'Updated '+time(task.updated_at);if(completed&&!known)stamp.append(el('small','Updated '+date(task.updated_at),'completion-fallback'));
  row.append(main,priority,owner,stamp);if(!review)row.onclick=()=>openTask(task.id);
  if(!task.delivery_receipt)return row;
  const wrapper=el('div',undefined,'task-row-with-delivery');wrapper.append(row,deliveryPopover(task));return wrapper;
}
function deliveryPopover(task){
  const receipt=task.delivery_receipt,details=el('details',undefined,'delivery-list-popover'),summary=el('summary','Delivery · '+receipt.health_status,'delivery-badge '+receipt.health_status);details.append(summary);
  const content=el('div',undefined,'delivery-list-content');[['Commit',receipt.commit_sha],['Branch',receipt.branch],['Release',receipt.release_id],['Health',receipt.health_status]].filter(([,v])=>v).forEach(([label,value])=>content.append(el('div',label+': '+value)));
  const project=task.project||projects.find(item=>item.id===task.project_id),repo=project?.repo_url||'',match=repo.match(/github\.com[:/]([^/]+\/[^/.]+)(?:\.git)?$/);if(match){const link=el('a','View commit ↗');link.href='https://github.com/'+match[1]+'/commit/'+encodeURIComponent(receipt.commit_sha);link.target='_blank';link.rel='noreferrer';content.append(link);}
  if(receipt.live_url){const link=el('a','Open live release ↗');link.href=receipt.live_url;link.target='_blank';link.rel='noreferrer';content.append(link);}
  details.append(content);return details;
}
function projectTimestamp(project){if(project.updated_at===null||project.updated_at===undefined||project.updated_at==='')return null;const value=Number(project.updated_at);return Number.isFinite(value)&&value>0?value:null;}
function projectCreatedTimestamp(project){if(project.created_at===null||project.created_at===undefined||project.created_at==='')return null;const value=Number(project.created_at);return Number.isFinite(value)&&value>0?value:null;}
function projectAgeSeconds(project){const timestamp=projectTimestamp(project);return timestamp===null?Infinity:Math.max(0,Date.now()/1000-timestamp);}
function projectAge(project){const age=projectAgeSeconds(project);return age<86400?0:age<7*86400?1:age<30*86400?2:age<183*86400?3:4;}
function projectAgeLabel(project){const age=projectAgeSeconds(project);if(!Number.isFinite(age))return 'never';if(age<60)return 'just now';if(age<3600)return `${Math.floor(age/60)}m`;if(age<86400)return `${Math.floor(age/3600)}h`;if(age<7*86400)return `${Math.floor(age/86400)}d`;if(age<30*86400)return `${Math.floor(age/(7*86400))}w`;if(age<183*86400)return `${Math.floor(age/(30*86400))}mo`;return '6mo+';}
function appendProjectGroup(parent,label,items){
  if(!items.length)return;
  if(label){const heading=el('div',label,'project-group-title');parent.append(heading);}
  items.forEach((p)=>{
    const button=el('button',undefined,'nav-item'+(selected===p.id?' active':''));
    button.append(el('span','','project-mark'),el('span',p.name,'project-nav-name'));
    if(projectSort==='updated')button.append(el('span',projectAgeLabel(p),'project-age'));
    else if(projectSort==='active')button.append(el('span',`${p.active_tasks??0} active`,'project-age'));
    else if(projectSort==='created'&&p.created_at)button.append(el('span',date(p.created_at),'project-age'));
    button.style.setProperty('--project-color',colors[projects.indexOf(p)%colors.length]);
    button.onclick=()=>{selected=p.id;milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';recordOmniboxRecent({id:'project:'+p.id,kind:'Project',code:p.id,title:p.name,status:'Project',context:p.description||p.repo_url||'Project workspace',targetType:'project',targetId:p.id});writeRoute('push');closeOpenResource();load(true).catch(error=>toast(error.message));};
    parent.append(button);
  });
}
function updateProjectSortUI(){
  const btn=$('#project-sort');
  if(!btn)return;
  const current=projectSortModes.find(m=>m.key===projectSort)||projectSortModes[0];
  const idx=projectSortModes.indexOf(current);
  const next=projectSortModes[(idx+1)%projectSortModes.length];
  btn.textContent=current.symbol;
  btn.setAttribute('aria-label',`Sort projects: currently ${current.label}`);
  btn.title=`Sort projects: ${current.label} (click to switch to ${next.label})`;
  btn.dataset.sort=projectSort;
  btn.classList.toggle('active',projectSort!=='updated');
  if('value' in btn)btn.value=projectSort;
}
const workTypeOptions=[['','All types'],['planned','Planned'],['experimental','Experimental'],['research','Research'],['proposal','Proposal']];
function closeFilterMenus(exceptId=''){
  [['work-type-trigger','work-type-menu'],['milestone-trigger','milestone-menu']].forEach(([triggerId,menuId])=>{
    if(menuId===exceptId)return;
    const trigger=$('#'+triggerId),menu=$('#'+menuId);
    if(menu)menu.hidden=true;
    if(trigger)trigger.setAttribute('aria-expanded','false');
  });
}
function toggleFilterMenu(triggerId,menuId){
  const trigger=$('#'+triggerId),menu=$('#'+menuId);
  if(!trigger||!menu)return;
  const open=menu.hidden;
  closeFilterMenus(open?menuId:'');
  menu.hidden=!open;
  trigger.setAttribute('aria-expanded',String(open));
  if(open){
    const target=menu.querySelector('[role="option"][aria-selected="true"]')||menu.querySelector('[role="option"]');
    target?.focus();
  }
}
function bindFilterMenuKeys(triggerId,menuId){
  const trigger=$('#'+triggerId),menu=$('#'+menuId);
  if(!trigger||!menu)return;
  trigger.onclick=event=>{event.stopPropagation();toggleFilterMenu(triggerId,menuId);};
  trigger.onkeydown=event=>{if(event.key==='ArrowDown'||event.key==='Enter'||event.key===' '){event.preventDefault();if(menu.hidden)toggleFilterMenu(triggerId,menuId);}};
  menu.onkeydown=event=>{
    const options=Array.from(menu.querySelectorAll('[role="option"]'));
    if(!options.length)return;
    const idx=options.indexOf(document.activeElement);
    if(event.key==='Escape'){event.preventDefault();closeFilterMenus();trigger.focus();return;}
    if(event.key==='ArrowDown'){event.preventDefault();options[(idx+1)%options.length].focus();return;}
    if(event.key==='ArrowUp'){event.preventDefault();options[(idx-1+options.length)%options.length].focus();return;}
    if(event.key==='Home'){event.preventDefault();options[0].focus();return;}
    if(event.key==='End'){event.preventDefault();options.at(-1).focus();return;}
  };
}
function updateFilterDropdownUI(){
  const wtTrigger=$('#work-type-trigger'),wtMenu=$('#work-type-menu'),wtSelect=$('#work-type-filter');
  if(wtSelect)wtSelect.value=workType;
  if(wtTrigger&&wtMenu){
    const activeOption=workTypeOptions.find(([val])=>val===workType)||workTypeOptions[0];
    const isActive=Boolean(workType);
    wtTrigger.classList.toggle('active',isActive);
    wtTrigger.setAttribute('aria-label',`Filter work type: ${activeOption[1]}`);
    wtTrigger.title=`Filter work type: ${activeOption[1]}`;
    wtTrigger.dataset.value=workType;
    wtMenu.replaceChildren();
    workTypeOptions.forEach(([val,label])=>{
      const selectedOpt=val===workType,item=el('button',undefined,'filter-option'+(selectedOpt?' active':''));
      item.type='button';item.setAttribute('role','option');item.setAttribute('aria-selected',String(selectedOpt));item.dataset.value=val;
      item.append(el('span',selectedOpt?'✓':'','filter-check'),el('span',label,'filter-option-label'));
      item.onclick=event=>{event.stopPropagation();workType=val;if(wtSelect)wtSelect.value=val;closeFilterMenus();wtTrigger.focus();resource='';writeRoute('replace');closeOpenResource();load(true).catch(e=>toast(e.message));};
      wtMenu.append(item);
    });
  }
  const msTrigger=$('#milestone-trigger'),msMenu=$('#milestone-menu'),msSelect=$('#milestone-filter');
  const scopedMilestones=milestones.filter(m=>!selected||(m.project_ids||[m.project_id]).includes(selected));
  const msOptions=[['','All milestones'],...scopedMilestones.map(m=>[m.id,m.id+' · '+m.title])];
  if(msSelect){
    msSelect.replaceChildren();
    msOptions.forEach(([val,label])=>{const option=el('option',label);option.value=val;msSelect.append(option);});
    msSelect.value=milestoneFilter;
  }
  if(msTrigger&&msMenu){
    const activeMs=msOptions.find(([val])=>val===milestoneFilter)||msOptions[0];
    const isActive=Boolean(milestoneFilter);
    msTrigger.classList.toggle('active',isActive);
    msTrigger.setAttribute('aria-label',`Filter by milestone: ${activeMs[1]}`);
    msTrigger.title=`Filter by milestone: ${activeMs[1]}`;
    msTrigger.dataset.value=milestoneFilter;
    msMenu.replaceChildren();
    msOptions.forEach(([val,label])=>{
      const selectedOpt=val===milestoneFilter,item=el('button',undefined,'filter-option'+(selectedOpt?' active':''));
      item.type='button';item.setAttribute('role','option');item.setAttribute('aria-selected',String(selectedOpt));item.dataset.value=val;
      item.append(el('span',selectedOpt?'✓':'','filter-check'),el('span',label,'filter-option-label'));
      item.onclick=event=>{event.stopPropagation();milestoneFilter=val;if(msSelect)msSelect.value=val;closeFilterMenus();msTrigger.focus();resource='';writeRoute('replace');closeOpenResource();load(true).catch(e=>toast(e.message));};
      msMenu.append(item);
    });
  }
}
function render(){
  const project=projects.find(p=>p.id===selected);
  $('#audit-view').classList.toggle('active',view==='audit');$('#audit-view').removeAttribute('aria-current');$('#review-view').classList.toggle('active',view==='reviews');$('#stats-view-link')?.classList.toggle('active',view==='stats');$('#stats-view-link')?.removeAttribute('aria-current');
  $('#new-task').hidden=view==='audit'||view==='reviews'||view==='stats';$('.kind-filter').hidden=view==='audit'||view==='reviews'||view==='stats';$('.toolbar').hidden=view==='audit'||view==='reviews'||view==='stats';$('.list-footer').hidden=view==='audit'||view==='reviews'||view==='stats';
  $('#tasks-view').classList.toggle('active',view==='tasks');$('#milestones-view').classList.toggle('active',view==='milestones');$('#schedules-view')?.classList.toggle('active',view==='schedules');
  $('#milestone-task-filter').hidden=view!=='tasks';updateFilterDropdownUI();$('#documents-view').classList.toggle('active',view==='documents'&&!docKind);$('#memories-view').classList.toggle('active',view==='documents'&&docKind==='memory');$('#artifacts-view').classList.toggle('active',view==='artifacts');
  $('#new-task').textContent=view==='milestones'?'+ New milestone':view==='schedules'?'+ New schedule':view==='artifacts'?'+ Save artifact':view==='documents'?(docKind==='memory'?'+ New memory':'+ New document'):'+ New task';
  $('#stats').hidden=view!=='tasks';$('#tabs').hidden=view==='tasks';$('.table-head').hidden=view!=='tasks';$('#review-controls').hidden=view!=='reviews';$('#milestone-task-filter').hidden=view!=='tasks';
  $('#breadcrumb-project').textContent=project?.name||'All projects';
  const titleText=view==='reviews'?'Review queue':(project?.name||(view==='milestones'?'Milestones':view==='schedules'?'Schedules':view==='stats'?'Stats':view==='artifacts'?'Artifacts':view==='documents'?(docKind==='memory'?'Project memories':'Documents & reviews'):'Dashboard'));
  $('#page-title')?.replaceChildren(document.createTextNode(titleText),el('span','.','title-dot'));
  $('#page-eyebrow')?.remove();
  $('#page-description')?.remove();
  $('#all-projects')?.classList.toggle('active',!selected);
  const allCount=$('#all-count');if(allCount)allCount.textContent=selected?'':Object.entries(taskCounts).filter(([state])=>!['done','cancelled'].includes(state)).reduce((sum,[,count])=>sum+count,0);
  const nav=$('#projects');nav.replaceChildren();
  const orderedProjects=[...projects].sort((a,b)=>{
    if(projectSort==='name')return a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id);
    if(projectSort==='name_desc')return b.name.localeCompare(a.name,undefined,{sensitivity:'base'})||b.id.localeCompare(a.id);
    if(projectSort==='active')return ((b.active_tasks??0)-(a.active_tasks??0))||a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id);
    if(projectSort==='created')return ((projectCreatedTimestamp(b)??-Infinity)-(projectCreatedTimestamp(a)??-Infinity))||a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id);
    return ((projectTimestamp(b)??-Infinity)-(projectTimestamp(a)??-Infinity))||a.name.localeCompare(b.name,undefined,{sensitivity:'base'})||a.id.localeCompare(b.id);
  });
  if(projectSort==='updated'){
    const groups=[['Today',[]],['This week',[]],['This month',[]],['Within six months',[]],['Older',[]]];
    orderedProjects.forEach(p=>groups[projectAge(p)][1].push(p));
    groups.forEach(([label,items])=>appendProjectGroup(nav,label,items));
  }else{
    appendProjectGroup(nav,'',orderedProjects);
  }
  updateProjectSortUI();
  const editProjectBtn=$('#edit-project');if(editProjectBtn)editProjectBtn.hidden=!project;
  const context=$('#project-context');context.hidden=!project;
  if(project){
    context.replaceChildren();
    const details=el('details',undefined,'agent-project-details');
    const summary=el('summary','Technical details & repository','project-tech-summary');
    const body=el('div',undefined,'project-tech-body');
    const locations=el('div',undefined,'project-context-locations');
    if(project.repo_url){
      const top=el('div',undefined,'project-context-top'),repo=el('a',project.repo_url,'project-context-repo');
      repo.href=project.repo_url.startsWith('http')?project.repo_url:'#';
      if(repo.href!=='#'){repo.target='_blank';repo.rel='noreferrer';}
      top.append(el('span','Repository','project-location-machine'),repo);
      locations.append(top);
    }else{
      locations.append(el('div','No repository URL configured','project-context-repo'));
    }
    Object.entries(project.locations||{}).forEach(([machine,path])=>{const row=el('div',undefined,'project-location');row.append(el('span',machine,'project-location-machine'),el('code',path,'project-context-path'));locations.append(row);});
    body.append(locations);
    if(project.instructions){const section=el('section',undefined,'project-instructions');section.append(el('h2','Agent instructions'),el('p',project.instructions));body.append(section);}
    details.append(summary,body);
    context.append(details);
  }
  if(view==='audit'){$('#audit-view').setAttribute('aria-current','page');$('#page-title')?.replaceChildren(document.createTextNode('Audit log'),el('span','.','title-dot'));renderAudit();return;}
  if(view==='stats'){$('#stats-view-link')?.setAttribute('aria-current','page');$('#page-title')?.replaceChildren(document.createTextNode(project?`${project.name} · Stats`:'Workspace stats'),el('span','.','title-dot'));renderStatsDashboard();return;}
  if(view==='reviews'){renderReviewQueue();return;}
  if(view==='milestones'){renderMilestoneList();return;}
  if(view==='schedules'){renderScheduleList();return;}
  if(view==='documents'){renderDocumentList();return;}
  if(view==='artifacts'){renderArtifactList();return;}
  const stats=$('#stats');stats.replaceChildren();
  const totalTasks=Object.values(taskCounts).reduce((sum,c)=>sum+c,0);
  [['All','all','All tasks'],['Needs spec','needs_spec','What to build or what done looks like is unclear'],['Ready','ready','Available for agents'],['In progress','in_progress','Work in motion'],['Blocked','blocked','Waiting on tasks or prerequisites'],['Needs attention (reviews)','review','Waiting for your review'],['Completed','done','Done']].forEach(([name,state,tooltip])=>{const count=state==='all'?totalTasks:(taskCounts[state]||0),active=tab===state||(state==='review'&&tab==='attention');const box=el('button',undefined,'stat'+(active?' active':''));box.type='button';box.dataset.state=state;box.setAttribute('aria-pressed',String(active));box.setAttribute('aria-label',`${name}: ${count} tasks`);box.title=tooltip;const label=el('div',undefined,'stat-label');label.append(dot(state),document.createTextNode(name));box.append(label,el('span',String(count),'stat-value'));box.onclick=()=>{changeTaskTab(state);$('#task-list')?.scrollIntoView({block:'nearest'});};stats.append(box);});
  const tabs=$('#tabs');tabs.replaceChildren();
  const filtered=(tab==='review'||tab==='attention')?reviewTasks:tasks.filter(t=>tab==='active'?!['done','cancelled'].includes(t.status):tab==='all'||t.status===tab);
  const list=$('#task-list');list.replaceChildren();
  renderTaskHeaders();
  if(taskSort||tab==='done')filtered.forEach(task=>list.append(taskRow(task)));
  else ['in_progress','ready','blocked','review','needs_spec','done','cancelled'].forEach(state=>{
    const rows=filtered.filter(t=>t.status===state);if(!rows.length)return;
    const heading=el('div',undefined,'group-title');heading.append(dot(state),document.createTextNode(state==='review'?'Needs attention (reviews)':names[state]),el('span',String(rows.length),'count'));list.append(heading);
    rows.forEach(task=>list.append(taskRow(task)));
  });
  if(!filtered.length){const emptyCopy=tab==='blocked'?['No blocked tasks','Tasks waiting on another task or prerequisite will appear here.']:tab==='review'||tab==='attention'?['Nothing awaiting your review','When an agent submits work for review, it will appear here.']:['Room for your next idea','Create a task, give it context, and let an agent take it from here.'];list.append(empty(search?'No matching tasks':emptyCopy[0],search?'Try another search or project.':emptyCopy[1]));}
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${filtered.length} tasks shown${more?' · Load more for remaining tasks':''}${search?' · Search results':''}`;
}
async function openTask(id,{writeHistory=true}={}){
  try{const dialog=$('#task-dialog'),opening=!dialog.open,previousId=detail?.id;if(writeHistory&&resource!==id){resource=id;writeRoute('push');}else resource=id;detail=await api('/tasks/'+encodeURIComponent(id));const statusLabel=detail.status==='cancelled'?cancellationLabel(detail):(names[detail.status]||detail.status);recordOmniboxRecent({id:'task:'+detail.id,kind:'Ticket',code:detail.id,title:detail.title,status:statusLabel,context:`${detail.project_id} · ${priorities[detail.priority]||'P2'} · ${statusLabel}`,targetType:'task',targetId:detail.id});if(opening||previousId!==detail.id)detailTab='overview';replyTo=null;renderDetail();if(opening)dialog.showModal();if(opening||previousId!==detail.id){dialog.scrollTop=0;$('#task-dialog-title').focus({preventScroll:true});}}catch(error){toast(error.message);}
}
function section(title,body){const box=el('section',undefined,'detail-section');box.append(el('h3',title),el('div',body||'—','prose'));return box;}
function priorityActions(task){
  const group=el('div',undefined,'priority-group');group.setAttribute('role','group');group.setAttribute('aria-label','Ticket priority');
  group.append(el('span','Priority','priority-group-label'));
  priorities.forEach((name,index)=>{
    const selectedPriority=task.priority===index,button=el('button',name,'priority-action p'+index+(selectedPriority?' active':''));
    button.type='button';button.dataset.priority=String(index);button.setAttribute('aria-pressed',String(selectedPriority));
    button.setAttribute('aria-label',`Set priority to ${name} (${priorityHelp[index]})`);
    button.title=task.claim_active?'The working agent owns this task until it releases its claim.':`${name} — ${priorityHelp[index]}`;
    button.disabled=Boolean(task.claim_active);
    button.onclick=async()=>{
      if(task.priority===index||group.dataset.saving==='true')return;
      group.dataset.saving='true';group.setAttribute('aria-busy','true');
      group.querySelectorAll('button').forEach(b=>b.disabled=true);
      try{
        await api('/tasks/'+encodeURIComponent(task.id),'PATCH',{version:task.version,priority:index});
        detail=await api('/tasks/'+encodeURIComponent(task.id));
        renderDetail();
        $(`.priority-action[data-priority="${index}"]`,$('#task-detail'))?.focus();
        await load();
        toast(`Priority updated to ${name}.`);
      }catch(error){
        delete group.dataset.saving;group.removeAttribute('aria-busy');
        group.querySelectorAll('button').forEach(b=>b.disabled=Boolean(task.claim_active));
        toast(error.message);
      }
    };
    group.append(button);
  });
  return group;
}
function cancellationPanel(task){
  if(task.status!=='cancelled')return null;
  const label=cancellationLabel(task),res=task.cancellation?.resolution;
  const box=el('section',undefined,'cancellation-panel '+(res||'cancelled'));
  box.setAttribute('aria-label','Cancellation outcome');
  box.append(el('h3',res==='wont_do'?"Won't do outcome":'Cancellation outcome'),el('p',label+(res&&res!=='cancelled'?' (cancelled)':''),'cancellation-outcome-label'));
  if(task.cancellation?.reason)box.append(el('p',task.cancellation.reason,'prose cancellation-reason'));
  else if(!task.cancellation)box.append(el('p','No specific cancellation reason was recorded on this ticket.','muted'));
  return box;
}
function formatEventChange(key,value){
  if(key==='cancellation'&&value&&typeof value==='object'){
    const label=cancellationResolutions[value.resolution]||value.resolution||'Cancelled';
    return `cancellation: ${label}${value.reason?' ('+value.reason+')':''}`;
  }
  return `${key}: ${typeof value==='string'?value:JSON.stringify(value)}`;
}
function switchDetailTab(nextTab,focusTab=false){
  detailTab=nextTab==='technical'?'technical':'overview';
  const overviewBtn=$('#detail-tab-overview'),techBtn=$('#detail-tab-technical');
  const overviewPanel=$('#detail-panel-overview'),techPanel=$('#detail-panel-technical');
  const isOverview=detailTab==='overview';
  if(overviewBtn){overviewBtn.classList.toggle('active',isOverview);overviewBtn.setAttribute('aria-selected',String(isOverview));overviewBtn.tabIndex=isOverview?0:-1;}
  if(techBtn){techBtn.classList.toggle('active',!isOverview);techBtn.setAttribute('aria-selected',String(!isOverview));techBtn.tabIndex=!isOverview?0:-1;}
  if(overviewPanel)overviewPanel.hidden=!isOverview;
  if(techPanel)techPanel.hidden=isOverview;
  if(focusTab)(isOverview?overviewBtn:techBtn)?.focus();
}
function renderDetail(){
  const task=detail,modalRoot=$('#task-detail');modalRoot.replaceChildren();
  const heading=el('div',undefined,'dialog-heading task-modal-heading');heading.append(el('span',task.project.name+' / '+task.id,'eyebrow'));const controls=el('div',undefined,'task-modal-controls');const open=el('a','Open in new tab ↗','secondary');open.href=WorkbenchNavigation.build({...routeState(),resource:task.id},location.pathname);open.target='_blank';open.rel='noopener';const close=el('button','×','icon-button');close.setAttribute('aria-label','Close task');close.onclick=()=>$('#task-dialog').close();controls.append(open,close);heading.append(controls);const title=el('h2',task.title,'detail-title');title.id='task-dialog-title';title.tabIndex=-1;modalRoot.append(heading,title);
  const meta=el('div',undefined,'detail-meta');const status=el('span',undefined,'pill'+(task.status==='cancelled'?' cancellation-pill '+(task.cancellation?.resolution||'cancelled'):''));status.append(dot(task.status),document.createTextNode(task.status==='cancelled'?cancellationLabel(task):names[task.status]));meta.append(el('span',workTypes[task.work_type||'planned'],'pill'),status,priorityActions(task));
  if(task.complexity!==null&&task.complexity!==undefined)meta.append(el('span',`[C: ${task.complexity}]`,'pill complexity-pill'));
  const blockerBadges=WorkbenchBlockers.badges(document,task,id=>openTask(id),{compact:false,buildHref:id=>WorkbenchNavigation.build({...routeState(),resource:id},location.pathname)});if(blockerBadges)meta.append(blockerBadges);
  task.labels.forEach(label=>meta.append(el('span',label,'pill')));modalRoot.append(meta);
  const cancelBox=cancellationPanel(task);if(cancelBox)modalRoot.append(cancelBox);
  const blockedPanel=WorkbenchBlockers.panel(document,task,()=>renderEdit(),id=>openTask(id));if(blockedPanel)modalRoot.append(blockedPanel);
  const tabBar=el('div',undefined,'detail-tabs');tabBar.setAttribute('role','tablist');tabBar.setAttribute('aria-label','Task detail sections');
  const overviewTabBtn=el('button','Overview','detail-tab');overviewTabBtn.type='button';overviewTabBtn.id='detail-tab-overview';overviewTabBtn.setAttribute('role','tab');overviewTabBtn.setAttribute('aria-controls','detail-panel-overview');overviewTabBtn.onclick=()=>switchDetailTab('overview');
  const techTabBtn=el('button','Technical details','detail-tab');techTabBtn.type='button';techTabBtn.id='detail-tab-technical';techTabBtn.setAttribute('role','tab');techTabBtn.setAttribute('aria-controls','detail-panel-technical');techTabBtn.onclick=()=>switchDetailTab('technical');
  tabBar.onkeydown=event=>{
    if(event.key==='ArrowRight'||event.key==='ArrowLeft'){event.preventDefault();switchDetailTab(detailTab==='overview'?'technical':'overview',true);}
    else if(event.key==='Home'){event.preventDefault();switchDetailTab('overview',true);}
    else if(event.key==='End'){event.preventDefault();switchDetailTab('technical',true);}
  };
  tabBar.append(overviewTabBtn,techTabBtn);
  const root=el('div',undefined,'detail-tab-panel');root.id='detail-panel-overview';root.setAttribute('role','tabpanel');root.setAttribute('aria-labelledby','detail-tab-overview');
  const techPanel=el('div',undefined,'detail-tab-panel technical-details-panel');techPanel.id='detail-panel-technical';techPanel.setAttribute('role','tabpanel');techPanel.setAttribute('aria-labelledby','detail-tab-technical');
  modalRoot.append(tabBar,root,techPanel);
  if(task.status==='done')root.append(section('Completed',task.completed_at?time(task.completed_at):'Completion date unknown (legacy ticket)'));
  const detailStalled=WorkbenchRecovery.badge(document,task);if(detailStalled){const warn=el('div',undefined,'stalled-banner');warn.append(detailStalled);const resume=WorkbenchRecovery.requeueButton(document,task,async()=>{try{await api('/tasks/'+task.id,'PATCH',{version:task.version,status:'ready'});toast('Task re-queued for the next agent.');await openTask(task.id);await load();}catch(error){toast(error.message);await openTask(task.id);}});if(resume)warn.append(resume);root.append(warn);}
  const recoveryPanel=WorkbenchRecovery.panel(document,task);if(recoveryPanel)root.append(recoveryPanel);
  root.append(taskHierarchy(task));
  root.append(section('Description',task.description),section('Acceptance criteria',task.acceptance));
  if(task.depends_on.length){const box=section('Dependencies','');const content=$('.prose',box);content.replaceChildren();task.depends_on.forEach(id=>{const button=el('button',id+(task.blocked_by.includes(id)?' · unfinished':' · done'),'secondary');button.onclick=()=>openTask(id);content.append(button,document.createTextNode(' '));});root.append(box);}
  if(task.result){const result=section('Result & evidence','');result.id='task-result';$('.prose',result).replaceChildren(markdown(task.result));root.append(result);}
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Edit task','secondary');edit.disabled=task.claim_active;edit.title=task.claim_active?'The working agent owns this task until it releases its claim.':'';edit.onclick=()=>renderEdit();actions.append(edit);if(task.status==='needs_spec'){const ready=el('button','Make ready for agents ↗','primary');ready.onclick=async()=>{try{await api('/tasks/'+task.id,'PATCH',{version:task.version,status:'ready'});await openTask(task.id);await load();}catch(e){toast(e.message);}};actions.append(ready);}root.append(actions);
  root.append(taskDocuments(task));
  const activity=el('section',undefined,'detail-section');activity.append(el('h3','Conversation & activity'));
  task.events.forEach(event=>{const entry=el('div',undefined,'event '+event.kind);const header=el('div',undefined,'event-header');header.append(el('span',event.actor+(event.reply_to?' · reply to #'+event.reply_to:'')),el('span',time(event.created_at)));entry.append(header);if(event.kind==='comment'){entry.append(el('div',event.body,'prose'));const reply=el('button','Reply','reply-link');reply.onclick=()=>{replyTo=event.id;$('#reply-context').textContent='Replying to '+event.actor+' · #'+event.id+' (click to cancel)';$('#comment-body').focus();};entry.append(reply);}else{let text=event.kind.replaceAll('_',' ');try{const change=JSON.parse(event.body);text+=' · '+Object.entries(change).map(([key,value])=>formatEventChange(key,value)).join(' · ');}catch{if(event.body!==event.kind)text+=' · '+event.body;}entry.append(el('div',text,'activity-note'));}activity.append(entry);});
  const form=el('form');const reply=el('button','','reply-context');reply.id='reply-context';reply.type='button';reply.onclick=()=>{replyTo=null;reply.textContent='';};const input=el('textarea');input.id='comment-body';input.rows=3;input.placeholder='Add context, ask an agent, or leave a handoff…';input.required=true;input.setAttribute('aria-label','Comment');const submit=el('button','Post comment ↗','primary');submit.type='submit';form.append(reply,input,el('div',undefined,'form-actions'));$('.form-actions',form).append(submit);form.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await api('/tasks/'+task.id+'/comments','POST',{body:input.value,reply_to:replyTo});await openTask(task.id);}catch(error){toast(error.message);submit.disabled=false;}};activity.append(form);root.append(activity);

  if(task.claim_active)techPanel.append(section('Agent',`${task.claim_owner} · Lease ends ${time(task.claim_until)}`));
  else if(task.claim_owner)techPanel.append(task.status==='done'?section('Last assigned agent',task.claim_owner):section('Expired claim',`${task.claim_owner} has stopped renewing. An agent can reclaim this task.`));
  else techPanel.append(section('Agent','Unassigned — no active agent claim'));
  if(task.delivery_receipt){
    const receipt=task.delivery_receipt,box=el('details',undefined,'detail-section delivery-receipt');box.open=true;box.append(el('summary','Delivery & Release · '+receipt.health_status));
    const lines=el('dl',undefined,'delivery-receipt-grid');[['Commit',receipt.commit_sha],['Branch',receipt.branch],['Worktree',receipt.worktree],['Keg job',receipt.keg_job_id],['Release',receipt.release_id],['Health',receipt.health_status],['Summary',receipt.summary],['Evidence',receipt.evidence]].filter(([,v])=>v).forEach(([label,value])=>lines.append(el('dt',label),el('dd',value)));
    const commit=receipt.commit_sha,repo=task.project.repo_url||'',match=repo.match(/github\.com[:/]([^/]+\/[^/.]+)(?:\.git)?$/);if(match){const link=el('a','View commit ↗');link.href='https://github.com/'+match[1]+'/commit/'+encodeURIComponent(commit);link.target='_blank';link.rel='noreferrer';lines.append(el('dt',''),el('dd').appendChild(link).parentElement);}
    if(receipt.live_url){const link=el('a','Open live release ↗');link.href=receipt.live_url;link.target='_blank';link.rel='noreferrer';lines.append(el('dt','Live URL'),el('dd').appendChild(link).parentElement);}
    box.append(lines);techPanel.append(box);
  }
  const execBox=agentExecution(task);execBox.open=true;techPanel.append(execBox);
  const sysBox=el('section',undefined,'detail-section technical-metadata');sysBox.append(el('h3','Repository & system metadata'));
  const sysGrid=el('dl',undefined,'agent-execution-grid');
  sysGrid.append(el('dt','Task ID'),el('dd',task.id),el('dt','Project'),el('dd',`${task.project.name} (${task.project_id})`),el('dt','Version'),el('dd',`v${task.version}`),el('dt','Created'),el('dd',`${time(task.created_at)} by ${task.created_by}`),el('dt','Updated'),el('dd',time(task.updated_at)));
  if(task.project.repo_url){
    const repoLink=el('a',task.project.repo_url,'project-context-repo');
    repoLink.href=task.project.repo_url.startsWith('http')?task.project.repo_url:'#';
    if(repoLink.href!=='#'){repoLink.target='_blank';repoLink.rel='noreferrer';}
    const dd=el('dd');dd.append(repoLink);
    sysGrid.append(el('dt','Repository'),dd);
  }
  Object.entries(task.project.locations||{}).forEach(([machine,path])=>{
    const dd=el('dd');dd.append(el('code',path,'project-context-path'));
    sysGrid.append(el('dt',`Checkout (${machine})`),dd);
  });
  sysBox.append(sysGrid);techPanel.append(sysBox);
  switchDetailTab(detailTab);
}
function field(form,label,name,value,type='input'){
  const wrap=el('label',label);const input=el(type);input.name=name;input.value=value??'';if(type==='textarea')input.rows=4;wrap.append(input);form.append(wrap);return input;
}
function agentExecution(task){
  const box=el('details',undefined,'detail-section agent-execution');box.append(el('summary','Agent execution'));
  const recommendation=task.model_selection;
  const lines=[
    ['Complexity',recommendation?.complexity||'Unset'],
    ['Separate planning phase',recommendation?.separate_plan===null||recommendation?.separate_plan===undefined?'Unset':recommendation.separate_plan?'Recommended':'Not recommended'],
    ['Planning model',recommendation?.planning_model||'Unset'],
    ['Implementation model',recommendation?.implementation_model||'Unset'],
    ['Selection rationale',recommendation?.rationale||'Unset']
  ];
  const details=el('dl',undefined,'agent-execution-grid');lines.forEach(([label,value])=>details.append(el('dt',label),el('dd',value)));box.append(details);
  const dispatches=(task.events||[]).filter(event=>event.kind==='dispatch');
  if(dispatches.length){box.append(el('h3','Actual dispatches'));const list=el('ul',undefined,'agent-dispatch-list');dispatches.forEach(event=>{try{const data=JSON.parse(event.body);const phase=data.phase?data.phase+' · ':'Phase unrecorded · ';list.append(el('li',phase+(data.model||'Unknown model')+' · '+(data.effort||'Effort unrecorded')+' effort · '+time(event.created_at)));}catch{list.append(el('li','Dispatch details unavailable'));}});box.append(list);}
  return box;
}
function modelSelectionFields(task){
  const group=el('fieldset',undefined,'agent-selection-fields');group.append(el('legend','Agent execution recommendations'));
  const current=task.model_selection||{};
  const complexity=field(group,'Complexity','agent_complexity','','select');[['','Unset'],['bounded','Bounded'],['moderate','Moderate'],['complex','Complex']].forEach(([value,label])=>{const option=el('option',label);option.value=value;complexity.append(option);});complexity.value=current.complexity||'';
  const plan=field(group,'Separate planning phase','agent_separate_plan','','select');[['','Unset'],['yes','Recommended'],['no','Not recommended']].forEach(([value,label])=>{const option=el('option',label);option.value=value;plan.append(option);});plan.value=current.separate_plan===true?'yes':current.separate_plan===false?'no':'';
  const planningModel=field(group,'Planning model','agent_planning_model',current.planning_model||'');planningModel.maxLength=120;
  const implementationModel=field(group,'Implementation model','agent_implementation_model',current.implementation_model||'');implementationModel.maxLength=120;
  const rationale=field(group,'Selection rationale','agent_rationale',current.rationale||'','textarea');rationale.maxLength=3000;
  plan.onchange=()=>{planningModel.disabled=plan.value==='no';if(planningModel.disabled)planningModel.value='';};plan.onchange();
  return group;
}
function readModelSelection(form,data){
  const complexity=form.elements.agent_complexity.value,plan=form.elements.agent_separate_plan.value;
  const planningModel=form.elements.agent_planning_model.value.trim(),implementationModel=form.elements.agent_implementation_model.value.trim(),rationale=form.elements.agent_rationale.value.trim();
  data.model_selection=complexity||plan||planningModel||implementationModel||rationale?{
    complexity:complexity||null,separate_plan:plan==='yes'?true:plan==='no'?false:null,
    planning_model:planningModel||null,implementation_model:implementationModel||null,rationale:rationale||null
  }:null;
  Object.keys(data).filter(key=>key.startsWith('agent_')).forEach(key=>delete data[key]);
}
function renderEdit(){
  const task=detail,root=$('#task-detail');root.replaceChildren();const head=el('div',undefined,'dialog-heading');const title=el('h2','Edit '+task.id);title.id='task-dialog-title';head.append(title);const cancel=el('button','Cancel','text-button');cancel.onclick=renderDetail;head.append(cancel);root.append(head);const form=el('form',undefined,'edit-form');field(form,'Title','title',task.title).required=true;const kind=field(form,'Work type','work_type','','select');Object.entries(workTypes).forEach(([key,name])=>{const option=el('option',name);option.value=key;kind.append(option);});kind.value=task.work_type||'planned';field(form,'Parent ticket (optional)','parent_id',task.parent_id||'');const milestoneSelect=field(form,'Milestone (optional)','milestone_id','','select');fillMilestoneOptions(milestoneSelect,task.project_id,task.milestone_id);field(form,'Description','description',task.description,'textarea');field(form,'Acceptance criteria','acceptance',task.acceptance,'textarea');const state=field(form,'Status','status','','select');states.filter(s=>s!=='in_progress').forEach(s=>{const option=el('option',names[s]);option.value=s;state.append(option);});state.value=task.status==='in_progress'?'ready':task.status;const priority=field(form,'Priority','priority','','select');priorities.forEach((name,i)=>{const option=el('option',name+' — '+priorityHelp[i]);option.value=i;priority.append(option);});priority.value=task.priority;const complexity=field(form,'Complexity (1–10, optional)','complexity',task.complexity??'');complexity.type='number';complexity.min='1';complexity.max='10';complexity.placeholder='1–10';field(form,'Dependencies (comma separated)','depends_on',task.depends_on.join(', '));field(form,'Labels (comma separated)','labels',task.labels.join(', '));field(form,'Result & evidence (required to mark done)','result',task.result,'textarea');const blockFields=blockerFields(form,state,task),cancelFields=cancellationFields(form,state,task);form.append(blockFields,cancelFields,modelSelectionFields(task));const button=el('button','Save changes ↗','primary');button.type='submit';form.append(button);form.onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(form));data.version=task.version;data.priority=Number(data.priority);if('complexity' in data)data.complexity=data.complexity.trim()===''?null:Number(data.complexity);data.depends_on=split(data.depends_on);data.labels=split(data.labels);readBlocker(form,data);readCancellation(form,data);readModelSelection(form,data);button.disabled=true;try{await api('/tasks/'+task.id,'PATCH',data);await openTask(task.id);await load();}catch(error){toast(error.message);button.disabled=false;}};root.append(form);
}
function blockerFields(form,state,task){
  const box=el('fieldset',undefined,'blocker-fields');box.append(el('legend','Why is this blocked?'),el('p','Choose a structured cause when it fits. Custom reasons can describe anything.','muted'));
  const b=task.blocker,r=b?.resolution;
  const cause=field(box,'Cause','blocker_cause','','select');cause.append(el('option','Choose a cause'));cause.firstChild.value='';Object.entries(WorkbenchBlockers.causes).forEach(([value,label])=>{const option=el('option',label);option.value=value;cause.append(option);});cause.value=b?.cause||'';
  const reason=field(box,'Specific reason (including any custom details)','blocker_reason',b?.reason||'','textarea');
  const owner=field(box,'Who can unblock?','blocker_owner','','select');owner.append(el('option','Choose an owner'));owner.firstChild.value='';Object.entries(WorkbenchBlockers.owners).forEach(([value,label])=>{const option=el('option',label);option.value=value;owner.append(option);});owner.value=r?.owner||'';
  const action=field(box,'Exact next action','blocker_action',r?.action||'','textarea');
  const userAction=field(box,'Your specific action (required for a shared resolution)','blocker_user_action',r?.user_action||'','textarea');
  field(box,'Related task (optional)','blocker_task_id',r?.task_id||'');const url=field(box,'Resolution link (optional)','blocker_url',r?.url||'');url.type='url';
  const sync=()=>{box.hidden=state.value!=='blocked';box.querySelectorAll('input,select,textarea').forEach(input=>input.disabled=box.hidden);[cause,reason,owner,action].forEach(input=>input.required=!box.hidden);userAction.closest('label').hidden=!['user','shared'].includes(owner.value);userAction.disabled=box.hidden||!['user','shared'].includes(owner.value);userAction.required=!box.hidden&&owner.value==='shared';};
  state.onchange=sync;owner.onchange=sync;sync();return box;
}
function readBlocker(form,data){
  if(data.status==='blocked')data.blocker={cause:form.elements.blocker_cause.value,reason:form.elements.blocker_reason.value,resolution:{owner:form.elements.blocker_owner.value,action:form.elements.blocker_action.value,user_action:['user','shared'].includes(form.elements.blocker_owner.value)?form.elements.blocker_user_action.value:'',task_id:form.elements.blocker_task_id.value,url:form.elements.blocker_url.value}};
  Object.keys(data).filter(key=>key.startsWith('blocker_')).forEach(key=>delete data[key]);
}
function split(value){return value.split(',').map(v=>v.trim()).filter(Boolean);}
function cancellationFields(form,state,task){
  const box=el('fieldset',undefined,'cancellation-fields');box.append(el('legend','Cancellation outcome'),el('p',"Choose Won't do when this work is intentionally not being pursued, and record why so future agents and humans have context.",'muted'));
  const current=task.cancellation;
  const resolution=field(box,'Resolution','cancellation_resolution','','select');
  cancellationChoices.forEach(([value,label])=>{const option=el('option',label);option.value=value;resolution.append(option);});
  resolution.value=current?.resolution||(task.status==='cancelled'?'':'wont_do');
  const reason=field(box,"Reason (required for Won't do)",'cancellation_reason',current?.reason||'','textarea');
  reason.placeholder="Explain why this ticket won't be done, is duplicate/superseded, or was cancelled…";
  const previousChange=state.onchange;
  const sync=()=>{
    box.hidden=state.value!=='cancelled';
    box.querySelectorAll('input,select,textarea').forEach(input=>input.disabled=box.hidden);
    reason.required=!box.hidden&&resolution.value==='wont_do';
  };
  state.onchange=()=>{if(previousChange)previousChange();sync();};
  resolution.onchange=sync;sync();return box;
}
function readCancellation(form,data){
  if(data.status==='cancelled'){
    const res=form.elements.cancellation_resolution?.value||'',reason=(form.elements.cancellation_reason?.value||'').trim();
    data.cancellation=res?{resolution:res,reason}:null;
  }else if(data.status)data.cancellation=null;
  Object.keys(data).filter(key=>key.startsWith('cancellation_')).forEach(key=>delete data[key]);
}
function editProject(project){const form=$('#project-form');form.reset();form.dataset.id=project.id;$('h2',form).textContent='Edit project';for(const name of ['name','id','description','repo_url','instructions'])form.elements[name].value=project[name];form.elements.id.disabled=true;const [machine,path]=Object.entries(project.locations)[0]||['mac',''];form.elements.machine.value=machine;form.elements.path.value=path;form.dataset.locations=JSON.stringify(project.locations);$('.primary',form).textContent='Save project ↗';$('#project-dialog').showModal();}
const projectSortBtn=$('#project-sort');
if(projectSortBtn){
  projectSortBtn.onclick=()=>{
    const idx=projectSortModes.findIndex(m=>m.key===projectSort);
    const next=projectSortModes[(idx+1)%projectSortModes.length];
    projectSort=next.key;
    localStorage.setItem('workbench-project-sort',projectSort);
    writeRoute('push');
    render();
  };
}
const allProjectsBtn=$('#all-projects');if(allProjectsBtn)allProjectsBtn.onclick=()=>{selected=null;milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));};
$('#review-badge').addEventListener('click',event=>{if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;event.preventDefault();selected=null;view='reviews';reviewFilter='all';reviewIndex=0;reviewKey='';navigateView('reviews');});
const editProjectBtn=$('#edit-project');if(editProjectBtn)editProjectBtn.onclick=()=>{const project=projects.find(p=>p.id===selected);if(project)editProject(project);};
$('#new-task').onclick=()=>{if(view==='milestones'){editMilestone();return;}if(view==='schedules'){editSchedule();return;}if(view==='artifacts'){openArtifactForm();return;}if(view==='documents'){editDocument();return;}openTaskForm();};
document.querySelectorAll('.close-dialog').forEach(button=>button.onclick=()=>button.closest('dialog').close());
$('#auth-button').onclick=async()=>{if($('#auth-button').dataset.signedIn){await api('/auth/logout','POST',{}).catch(error=>toast(error.message));await refreshAuth();return;}openLogin();};
$('#login-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;try{await api('/auth/login','POST',{password:form.elements.password.value});form.reset();$('#login-dialog').close();await refreshAuth();toast('Signed in');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#create-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.project_id=form.elements.project_id.value;data.priority=Number(data.priority);if('complexity' in data)data.complexity=data.complexity.trim()===''?null:Number(data.complexity);data.labels=split(data.labels);data.depends_on=split(data.depends_on);readBlocker(form,data);try{const task=await api('/tasks','POST',data);$('#create-dialog').close();await load(true);await openTask(task.id);toast('Task created.');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#project-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.locations={...JSON.parse(form.dataset.locations||'{}'),[data.machine]:data.path};delete data.machine;delete data.path;const id=form.dataset.id;try{const project=await api(id?'/projects/'+id:'/projects',id?'PATCH':'POST',data);selected=project.id;resource='';writeRoute('push');$('#project-dialog').close();await load(true);toast('Project saved.');}catch(error){toast(error.message);}finally{button.disabled=false;}};
function isBackdropClick(dialog,event){
  if(!dialog||!dialog.open||event.target!==dialog||dialog.dataset?.submitting==='true')return false;
  if(dialog.querySelector?.('button[type="submit"]:disabled'))return false;
  if(typeof dialog.getBoundingClientRect!=='function')return true;
  const bounds=dialog.getBoundingClientRect();
  if(!bounds||(bounds.width===0&&bounds.height===0))return true;
  return event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom;
}
function bindDialogBackdropClose(dialog){
  if(!dialog)return;
  dialog.addEventListener('click',event=>{if(isBackdropClick(dialog,event))dialog.close();});
}
$('#task-dialog').addEventListener('close',()=>{if(!restoringLocation&&resource&&resource===detail?.id)leaveResourceRoute();if(!restoringLocation)load().catch(()=>{});});
document.querySelectorAll('dialog').forEach(bindDialogBackdropClose);
let searchTimer;
$('#search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{search=$('#search').value;resource='';writeRoute('replace');load(true).catch(e=>toast(e.message));},220);};
$('#load-more').onclick=()=>{page++;load().catch(e=>toast(e.message));};
(async()=>{try{await api('/meta');showWorkspace();refreshAuth();await load();if(!new URLSearchParams(location.search).has('sort')&&projectSort==='name'){history.replaceState({workbenchResource:false},'',WorkbenchNavigation.build(routeState(),location.pathname));resourceHistory=false;}await openRouteResource();}catch(error){toast(error.message);}})();

function renderDocumentList(){
  const tabs=$('#tabs');tabs.replaceChildren();
  [['in_review','Awaiting review'],['published','Published'],['changes_requested','Changes requested'],['draft','Drafts'],['approved','Approved'],['answered','Answered'],['all','All docs']].forEach(([key,name])=>{
    const button=el('button',name,'tab'+(documentTab===key?' active':''));button.onclick=()=>{documentTab=key;resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));};tabs.append(button);
  });
  const list=$('#task-list');list.replaceChildren();
  documents.forEach(doc=>{const row=el('button',undefined,'document-row');const main=el('div');main.append(el('div',doc.title,'document-title'),el('div',`${doc.task_id||doc.project_id} · ${doc.kind||workTypes[doc.work_type]||'Document'} · Revision ${doc.revision}`,'document-subtitle'));row.append(main,el('span',documentStates[doc.status],'document-status '+doc.status),el('span',date(doc.updated_at),'updated'));row.onclick=()=>openDocument(doc.id);list.append(row);});
  if(!documents.length)list.append(empty('Nothing here yet',documentTab==='in_review'?'Documents submitted by your agents will appear here for your review.':'Documents stay attached to their tasks, with every revision and decision preserved.'));
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${documents.length} documents shown${more?' · Load more available':''}`;
}
let reviewConfirmation='';const reviewContentCache=new Map();
function renderReviewQueue(){
  const controls=$('#review-controls'),list=$('#task-list');controls.replaceChildren();list.replaceChildren();
  const kind=el('select');kind.setAttribute('aria-label','Filter review type');[['all','All reviews'],['tasks','Tasks'],['documents','Documents']].forEach(([value,label])=>{const option=el('option',label);option.value=value;kind.append(option);});kind.value=reviewFilter;kind.onchange=()=>{reviewFilter=kind.value;reviewIndex=0;reviewKey='';writeRoute('push');renderReviewQueue();};
  const project=el('select');project.setAttribute('aria-label','Filter reviews by project');const all=el('option','All projects');all.value='';project.append(all);projects.forEach(item=>{const option=el('option',item.name);option.value=item.id;project.append(option);});project.value=selected||'';project.onchange=()=>{selected=project.value||null;reviewIndex=0;reviewKey='';writeRoute('push');load(true).catch(error=>toast(error.message));};
  controls.append(kind,project);
  reviewEntries=[];
  reviewItems.forEach(group=>{
    if(reviewFilter!=='tasks')group.documents.forEach(doc=>reviewEntries.push({key:doc.id,type:'document',group,document:doc,task:group.task,project_name:group.project_name}));
    if(group.task&&reviewFilter!=='documents')reviewEntries.push({key:group.task.id,type:'task',group,task:group.task,project_name:group.project_name,documents:group.documents});
  });
  if(reviewKey){const found=reviewEntries.findIndex(item=>item.key===reviewKey);if(found>=0)reviewIndex=found;else reviewKey='';}
  reviewIndex=reviewEntries.length?Math.max(0,Math.min(reviewIndex,reviewEntries.length-1)):0;
  const selectedKey=reviewEntries[reviewIndex]?.key||'';if(selectedKey!==reviewKey){reviewKey=selectedKey;writeRoute('replace');}
  const previous=el('button','← Previous','secondary');previous.disabled=reviewIndex<=0;previous.onclick=()=>selectReview(reviewIndex-1,'push');
  const next=el('button','Next →','secondary');next.disabled=reviewIndex>=reviewEntries.length-1;next.onclick=()=>selectReview(reviewIndex+1,'push');
  const progress=el('strong',reviewEntries.length?`Review ${reviewIndex+1} of ${reviewEntries.length}`:'Review 0 of 0','review-progress');progress.setAttribute('aria-label',reviewEntries.length?`Review ${reviewIndex+1} of ${reviewEntries.length}`:'No pending reviews');
  controls.append(previous,progress,next);
  if(reviewConfirmation){const done=el('p',reviewConfirmation,'review-confirmation');done.setAttribute('role','status');list.append(done);reviewConfirmation='';}
  if(!reviewEntries.length){list.append(empty('Nothing awaiting review','Submitted task work and documents will appear here when they are ready for your decision.'));return;}
  const queue=el('nav',undefined,'review-queue-list');queue.setAttribute('aria-label','Items awaiting your review');const queueList=el('ol');
  reviewEntries.forEach((entry,index)=>{const li=el('li');const jump=el('button',undefined,'review-queue-item'+(index===reviewIndex?' current':''));jump.type='button';if(index===reviewIndex)jump.setAttribute('aria-current','true');jump.append(el('span',entry.type==='task'?'Task':'Document','review-queue-kind'),el('span',entry.type==='task'?entry.task.title:entry.document.title,'review-queue-title'),el('span',entry.project_name||'','review-queue-project'));jump.onclick=()=>selectReview(index,'push');li.append(jump);queueList.append(li);});
  queue.append(queueList);list.append(queue);
  const item=reviewEntries[reviewIndex];if(!item)return;
  const card=el('article',undefined,'review-card');card.setAttribute('aria-label',`${item.type==='document'?'Document review':'Task review'} for ${item.task?.id||item.document?.id}`);
  const box=el('section',undefined,'review-subject');
  if(item.type==='task'){
    const task=item.task;
    box.append(el('p',`Task review · ${item.project_name||task.project_id}`,'review-kind-line'),el('h2',task.title));
    box.append(el('p',`Submitted by ${task.claim_owner||task.created_by} · ${time(task.updated_at)}`,'review-who'));
    box.append(el('p',`${task.id} · ${workTypes[task.work_type||'planned']}`,'review-meta'));
    if(task.result){box.append(el('h3','What was done','review-section-title'));box.append(collapsible(markdown(task.result),task.result.length,'task:'+task.id));}
    if(task.acceptance){box.append(el('h3','Acceptance criteria','review-section-title'));box.append(el('div',task.acceptance,'review-acceptance'));}
    if(task.description){const details=el('details','','review-description');details.append(el('summary','Task description'),el('div',task.description,'review-copy'));box.append(details);}
    if(item.documents.length){box.append(el('p','Decide the attached documents first; they are in this queue.','review-notice'));item.documents.forEach(doc=>{const link=el('button',`${doc.title} · revision ${doc.revision}`,'task-document');link.onclick=()=>{const index=reviewEntries.findIndex(entry=>entry.key===doc.id);if(index>=0)selectReview(index,'push');else{documentRevision=doc.revision;openDocument(doc.id);}};box.append(link);});}
    box.append(reviewDecisionForm({kind:'task',task,blocked:item.documents.length>0}));
    const open=el('button','Open full task details','text-button');open.onclick=()=>openTask(task.id);box.append(open);
  }else{
    const doc=item.document;
    box.append(el('p',`${documentKindLabel(doc.kind)} review · ${item.project_name}`,'review-kind-line'),el('h2',doc.title));
    box.append(el('p',`Submitted by ${doc.created_by} · ${time(doc.updated_at)}`,'review-who'));
    box.append(el('p',`${doc.id} · revision ${doc.revision}${item.task?` · task ${item.task.id}`:''}`,'review-meta'));
    if(item.task){const taskLink=el('button',`Part of ${item.task.id}: ${item.task.title}`,'text-button');taskLink.onclick=()=>openTask(item.task.id);box.append(taskLink);}
    const content=el('div',undefined,'review-document-content');content.append(el('p','Loading document…','muted'));box.append(content);loadReviewContent(doc,content);
    box.append(reviewDecisionForm({kind:'document',document:doc}));
    const openDoc=el('button',`Open revision history`,'text-button');openDoc.onclick=()=>{documentRevision=doc.revision;openDocument(doc.id);};box.append(openDoc);
  }
  card.append(box);list.append(card);
}
function documentKindLabel(kind){return {proposal:'Proposal',research:'Research',decision:'Decision',memory:'Project memory'}[kind]||'Document';}
// Review text the reader expanded, by key, so the 15-second refresh redraw keeps it open.
const expandedReviewText=new Set();
function showCollapsed(box,toggle,collapsed){
  box.classList.toggle('collapsed',collapsed);toggle.setAttribute('aria-expanded',String(!collapsed));toggle.textContent=collapsed?'Show the full text':'Show less';
}
function collapsible(node,length,key){
  const box=el('div',undefined,'review-content');box.append(node);if(length<1200)return box;
  const wrap=el('div');const toggle=el('button','Show the full text','secondary review-expand');toggle.type='button';
  showCollapsed(box,toggle,!expandedReviewText.has(key));
  toggle.onclick=()=>{const collapsed=!box.classList.contains('collapsed');showCollapsed(box,toggle,collapsed);if(collapsed)expandedReviewText.delete(key);else expandedReviewText.add(key);};
  wrap.append(box,toggle);return wrap;
}
async function loadReviewContent(doc,host){
  // Show the exact submitted revision the decision is bound to, not whatever is newest.
  const key=doc.id+'@'+doc.revision;
  try{
    if(!reviewContentCache.has(key)){const full=await api('/documents/'+encodeURIComponent(doc.id));const revision=full.revisions.find(r=>r.revision===doc.revision);if(!revision)throw Error('Submitted revision is no longer available; refresh the queue.');reviewContentCache.set(key,revision.content);}
    const text=reviewContentCache.get(key);host.replaceChildren(collapsible(markdown(text),text.length,'document:'+key));
  }catch(error){host.replaceChildren(el('p',error.message,'review-notice'));}
}
function reviewDecisionForm({kind,task,document:doc,blocked=false}){
  const item=kind==='task'?{kind,task}:{kind,document:doc},title=kind==='task'?task.title:doc.title;
  return WorkbenchReview.form(document,{effects:WorkbenchReview.effects(item),request:kind==='document'?doc.review_request:null,disabled:blocked,notice:blocked?'Resolve the attached submitted documents before deciding this task.':'',onDecide:async(action,feedback,answers)=>{
    try{
      if(kind==='task')await api('/tasks/'+encodeURIComponent(task.id)+'/review','POST',{action,feedback,version:task.version});
      else await api('/documents/'+encodeURIComponent(doc.id)+'/reviews','POST',{action,feedback,answers,version:doc.version,revision:doc.revision});
    }catch(error){toast(error.message);throw error;}
    const verb={approve:'Approved',answer:'Answered',request_changes:'Changes requested on',reject:'Rejected'}[action];
    const index=reviewIndex;reviewKey='';reviewIndex=index;await load(true).catch(error=>toast(error.message));
    reviewConfirmation=`✓ ${verb} “${title}”.${reviewEntries.length?' Showing the next item.':''}`;
    const nextItem=reviewEntries[Math.min(index,reviewEntries.length-1)];reviewKey=nextItem?.key||'';writeRoute('replace');renderReviewQueue();toast(`${verb} “${title}”.`);
  }});
}
function selectReview(index,mode='push'){
  if(index<0||index>=reviewEntries.length)return;reviewIndex=index;reviewKey=reviewEntries[index]?.key||'';writeRoute(mode);renderReviewQueue();window.scrollTo?.({top:0});
}
function taskDocuments(task){
  const box=el('section',undefined,'detail-section');box.append(el('h3','Documents & decisions'));
  (task.documents||[]).forEach(doc=>{const button=el('button',undefined,'task-document');button.append(el('span',doc.title),el('span',`${documentStates[doc.status]} · r${doc.revision}`,'muted'));button.onclick=()=>openDocument(doc.id);box.append(button);if(doc.answers)box.append(answerList(doc.review_request,doc.answers));});
  if(!(task.documents||[]).length)box.append(el('p',`${workTypes[task.work_type||'planned']} work can include a proposal, research report, or experiment findings.`,'muted'));
  const create=el('button','+ Write document','secondary');create.disabled=task.claim_active||['done','cancelled'].includes(task.status);create.onclick=()=>editDocument(null,task.id);box.append(create);return box;
}
function isHttpUrl(text){
  try{
    return ['http:','https:'].includes(new URL(text).protocol);
  }catch{
    return false;
  }
}
function inlineMarkdown(node,text){
  const pattern=/(\[([^\]]+)\]\(([^\s)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*)/g;
  let end=0,match;
  while((match=pattern.exec(text))){node.append(document.createTextNode(text.slice(end,match.index)));if(match[2]){if(isHttpUrl(match[3])){const link=el('a',match[2]);link.href=match[3];link.target='_blank';link.rel='noreferrer noopener';node.append(link);}else if(!/^[a-z][a-z0-9+.-]*:/i.test(match[3])&&currentDocument?.source?.path){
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
async function openDocument(id,{writeHistory=true}={}){
  try{if(writeHistory&&resource!==id){resource=id;documentRevision=null;writeRoute('push');}else resource=id;currentDocument=await api('/documents/'+encodeURIComponent(id));const revision=currentDocument.revisions.some(item=>item.revision===documentRevision)?documentRevision:currentDocument.revision;renderDocument(revision);if(!$('#document-dialog').open)$('#document-dialog').showModal();}catch(error){toast(error.message);}
}
function renderDocument(revisionNumber){
  const doc=currentDocument,root=$('#document-detail');root.replaceChildren();const revision=doc.revisions.find(r=>r.revision===revisionNumber);const latest=revisionNumber===doc.revision;
  const head=el('div',undefined,'dialog-heading');head.append(el('span',`${doc.task_id||doc.project_id} / ${doc.kind||'document'} / ${doc.id}`,'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close document');close.onclick=()=>$('#document-dialog').close();head.append(close);root.append(head,el('h1',revision.title));
  const meta=el('div',undefined,'document-toolbar');meta.append(el('span',latest?documentStates[doc.status]:'Historical revision','document-status '+(latest?doc.status:'draft')));const select=el('select');select.setAttribute('aria-label','Document revision');doc.revisions.forEach(r=>{const option=el('option',`Revision ${r.revision} · ${r.actor} · ${date(r.created_at)}`);option.value=r.revision;select.append(option);});select.value=revisionNumber;select.onchange=()=>{documentRevision=Number(select.value);writeRoute('push');renderDocument(documentRevision);};meta.append(select);const task=el('button','Open '+doc.task_id,'secondary');task.onclick=()=>{$('#document-dialog').close();openTask(doc.task_id);};if(doc.task_id)meta.append(task);const refresh=el('button','Refresh','secondary');refresh.onclick=()=>openDocument(doc.id);meta.append(refresh);root.append(meta);
  if(!latest)root.append(el('p','This is a historical revision. Review decisions apply only to the latest submitted revision.','review-notice'));
  if(revision.source?.path||doc.source?.path){const source=revision.source?.path?revision.source:doc.source;root.append(el('p',`Imported from ${source.path}${source.git_revision?' · Git '+source.git_revision.slice(0,12):''}${source.working_tree_modified?' · working copy had changes':''}. Historical context; verify before acting.`,'review-notice'));}
  if(revisionNumber>1){const toggle=el('button','Show changes from revision '+(revisionNumber-1),'secondary');toggle.setAttribute('aria-expanded','false');const diffHost=el('div');toggle.onclick=async()=>{if(diffHost.childNodes.length){diffHost.replaceChildren();toggle.setAttribute('aria-expanded','false');toggle.textContent='Show changes from revision '+(revisionNumber-1);return;}try{const diff=await api('/documents/'+encodeURIComponent(doc.id)+'/diff?from_revision='+(revisionNumber-1)+'&to_revision='+revisionNumber);diffHost.append(WorkbenchDiff.render(document,diff));toggle.setAttribute('aria-expanded','true');toggle.textContent='Hide changes';}catch(error){toast(error.message);}};root.append(toggle,diffHost);}
  root.append(markdown(revision.content));
  const reviews=doc.reviews.filter(review=>review.revision===revisionNumber);const decisions=el('section',undefined,'detail-section');decisions.append(el('h3','Review history · revision '+revisionNumber));reviews.forEach(review=>{const entry=el('div',undefined,'event');entry.append(el('div',`${review.actor} · ${review.action.replaceAll('_',' ')} · ${time(review.created_at)}`,'event-header'));if(review.feedback)entry.append(el('div',review.feedback,'prose'));if(review.answers)entry.append(answerList(askedBefore(doc.reviews,review),review.answers));decisions.append(entry);});if(!reviews.length)decisions.append(el('p','No review decisions on this revision.','muted'));root.append(decisions);
  if(!latest)return;
  const closed=['done','cancelled'].includes(doc.task_status),busy=doc.task_status==='in_progress';
  if(busy)root.append(el('p','An agent is working on this task. Ask it to submit its documents before editing or reviewing here. Requeue the task first if its claim has expired.','review-notice'));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Write a new revision','secondary');edit.disabled=closed||busy;edit.onclick=()=>editDocument(doc);actions.append(edit);
  if(['draft','changes_requested','published'].includes(doc.status)&&!closed){const submit=el('button','Submit for review ↗','primary');submit.disabled=busy;submit.onclick=()=>documentDecision('submit');actions.append(submit);}
  if(!doc.task_id&&['draft','changes_requested'].includes(doc.status)&&!['proposal','research'].includes(doc.kind)){const publish=el('button','Publish document','primary');publish.onclick=()=>documentDecision('publish');actions.append(publish);}
  root.append(actions);
  if(doc.status==='in_review'&&!closed){
    root.append(WorkbenchReview.form(document,{effects:WorkbenchReview.effects({kind:'document',document:doc}),request:doc.review_request,disabled:busy,onDecide:(action,feedback,answers)=>documentDecision(action,feedback,answers)}));
  }
  if(doc.task_id&&['approved','answered'].includes(doc.status)&&!closed){
    if(doc.task_status==='review'){
      const review=el('button','Review task in queue','primary');review.onclick=()=>{resource='';selected=doc.project_id;view='reviews';reviewFilter='all';reviewIndex=0;reviewKey=doc.task_id;writeRoute('push');$('#document-dialog').close();closeOpenResource();load(true).catch(error=>toast(error.message));};
      root.append(el('p',`This document is ${documentStates[doc.status].toLowerCase()}. The task still needs its own explicit review decision.`,'review-notice'),review);
    }else{
      const complete=el('button','Complete this task','primary');complete.disabled=busy;complete.onclick=async()=>{complete.disabled=true;try{const task=await api('/tasks/'+doc.task_id);await api('/tasks/'+doc.task_id,'PATCH',{version:task.version,status:'done',result:`Reviewed and approved ${doc.id} revision ${doc.revision}: ${doc.title}`});await refreshDocument();toast('Task completed.');}catch(error){toast(error.message);complete.disabled=false;}};root.append(el('p',`This document is ${documentStates[doc.status].toLowerCase()}. You can complete the task after all its documents have been reviewed.`,'review-notice'),complete);
    }
  }
}
async function refreshDocument(){
  currentDocument=await api('/documents/'+currentDocument.id);documentRevision=null;writeRoute('replace');renderDocument(currentDocument.revision);await load();if($('#task-dialog').open&&detail?.id===currentDocument.task_id){detail=await api('/tasks/'+detail.id);renderDetail();}
}
// BENCH-94: answers are shown as plain text alongside the question that asked for them.
function askedBefore(reviews,review){return reviews.filter(item=>item.action==='submit'&&item.revision===review.revision&&item.id<review.id).pop()?.request||null;}
function answerList(request,answers){
  const list=el('dl',undefined,'review-answers');
  WorkbenchReview.describeAnswers(request,answers).forEach(answer=>{list.append(el('dt',answer.prompt),el('dd',answer.choices.join(', ')||'No option chosen'));if(answer.note)list.append(el('dd',`Note: ${answer.note}`,'muted'));});
  return list;
}
async function documentDecision(action,feedback='',answers){
  const buttons=Array.from($('#document-detail').querySelectorAll('button')).map(button=>[button,button.disabled]);buttons.forEach(([button])=>button.disabled=true);
  try{await api('/documents/'+currentDocument.id+'/reviews','POST',{action,feedback,answers,version:currentDocument.version,revision:currentDocument.revision});await refreshDocument();toast(action==='request_changes'?(currentDocument.task_id?'Changes requested. The task is ready for an agent.':'Changes requested on this project document.'):action==='submit'?'Submitted for human review.':action==='publish'?'Project knowledge published.':'Decision recorded.');}catch(error){toast(error.message);buttons.forEach(([button,disabled])=>button.disabled=disabled);}
}
const proposalPlaceholder='# Executive summary\n- Recommended approach: ...\n- Main benefit: ...\n- Main risk: ...\n\n# Key decision summary\n- Decision needed: ...\n- Recommendation: ...\n- Key tradeoff: ...\n\n# Supporting detail\n## Context\n- ...\n\n## Alternatives\n- ...\n\n## Risks and open questions\n- ...\n\n## Proposed next steps\n- ...';
function updateDocumentAuthoringGuidance(){
  const proposal=$('#document-form').elements.kind.value==='proposal';
  $('#document-authoring-hint').hidden=!proposal;
  $('#document-form').elements.content.placeholder=proposal?proposalPlaceholder:'# Recommendation\n\nContext, options, tradeoffs, evidence, and proposed next steps…';
}
$('#document-form').elements.kind.addEventListener('change',updateDocumentAuthoringGuidance);
function editDocument(doc=null,taskId=''){
  const form=$('#document-form');form.reset();const projectSelect=form.elements.project_id;projectSelect.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;projectSelect.append(option);});projectSelect.value=doc?.project_id||(taskId?detail?.project_id:null)||selected||projects[0]?.id||'';projectSelect.disabled=Boolean(doc);form.elements.kind.value=doc?.kind||docKind||(taskId&&detail?.work_type==='proposal'?'proposal':'document');form.dataset.id=doc?.id||'';form.dataset.version=doc?.version||'';form.elements.task_id.value=doc?.task_id||taskId;form.elements.task_id.readOnly=Boolean(doc||taskId);form.elements.title.value=doc?.title||'';form.elements.content.value=doc?.content||'';updateDocumentAuthoringGuidance();$('#document-editor-title').textContent=doc?'Write a new revision':'Write document';$('#document-editor').showModal();
}
$('#document-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form);button.disabled=true;const body=Object.fromEntries(new FormData(form));const id=form.dataset.id;if(id){body.version=Number(form.dataset.version);delete body.task_id;}
  try{const doc=await api('/documents'+(id?'/'+id:''),id?'PATCH':'POST',body);$('#document-editor').close();await openDocument(doc.id);await load();}catch(error){toast(error.message);}finally{button.disabled=false;}
};
$('#document-dialog').addEventListener('close',()=>{if(!restoringLocation&&resource&&resource===currentDocument?.id)leaveResourceRoute();if(!restoringLocation)load().catch(()=>{});});
$('#tasks-view').onclick=()=>navigateView('tasks');
$('#review-view').onclick=event=>{if(event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){event.preventDefault();navigateView('reviews');}};
$('#documents-view').onclick=()=>{documentTab='in_review';docKind='';navigateView('documents');};
$('#work-type-filter').onchange=()=>{workType=$('#work-type-filter').value;updateFilterDropdownUI();resource='';writeRoute('replace');closeOpenResource();load(true).catch(e=>toast(e.message));};
$('#memories-view').onclick=()=>{docKind='memory';documentTab='all';workType='';$('#work-type-filter').value='';updateFilterDropdownUI();navigateView('memories');};
$('#artifacts-view').onclick=()=>navigateView('artifacts');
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
  milestones.filter(m=>((!m.project_id||(m.project_ids||[m.project_id]).includes(projectId))&&!['done','cancelled'].includes(m.status))||m.id===value).forEach(m=>{const option=el('option',m.id+' · '+m.title);option.value=m.id;select.append(option);});select.value=value||'';
}
function openTaskForm({projectId=selected,parent=null,milestoneId=null}={}){
  if(!projects.length){toast('Add a project first.');return;}
  const form=$('#create-form');form.reset();const select=form.elements.project_id;select.replaceChildren();projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});select.value=projectId||projects[0].id;select.disabled=Boolean(parent);form.elements.parent_id.value=parent?.id||'';if(workType)form.elements.work_type.value=workType;
  fillMilestoneOptions(form.elements.milestone_id,select.value,milestoneId);select.onchange=()=>fillMilestoneOptions(form.elements.milestone_id,select.value);
  form.querySelector('.blocker-fields')?.remove();const blockFields=blockerFields(form,form.elements.status,{});form.insertBefore(blockFields,form.querySelector('.form-actions'));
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
  const filtered=milestones.filter(m=>(!selected||(m.project_ids||[m.project_id]).includes(selected))&&(!search||[m.title,m.description,m.id].some(text=>text.toLowerCase().includes(search.toLowerCase()))));
  filtered.forEach(m=>{const card=el('button',undefined,'milestone-card');const head=el('div',undefined,'milestone-card-heading');head.append(el('span',m.id,'ticket-key'),el('span',milestoneNames[m.status],'pill'));card.append(head,el('p',(m.project_id?'':'Workspace initiative'+((m.projects||[]).length?' · ':''))+((m.projects||[]).map(p=>p.name).join(' · ')||(m.project_id?m.project_name||m.project_id:'')),'project-context-repo'),el('h2',m.title),el('p',m.outcome||m.description,'muted'));const bar=el('progress');bar.max=100;bar.value=m.progress.percent;card.append(bar,el('div',`${m.progress.done}/${m.progress.work_items} work items complete · ${m.progress.total_tickets} tickets${m.target_date?' · Target '+m.target_date:''}`,'document-subtitle'));card.onclick=()=>openMilestone(m.id);list.append(card);});
  if(!filtered.length)list.append(empty('Plan the bigger picture','Create a milestone for a feature or outcome, then organize its tickets and subtickets.'));
  $('#load-more').hidden=true;$('#list-summary').textContent=`${filtered.length} milestones shown`;
}
async function openMilestone(id,{writeHistory=true}={}){try{if(writeHistory&&resource!==id){resource=id;writeRoute('push');}else resource=id;currentMilestone=await api('/milestones/'+encodeURIComponent(id));renderMilestone();if(!$('#milestone-dialog').open)$('#milestone-dialog').showModal();}catch(error){toast(error.message);}}
function renderMilestone(){
  const m=currentMilestone,root=$('#milestone-detail');root.replaceChildren();const head=el('div',undefined,'dialog-heading');head.append(el('span',m.id+' / '+(m.project_id?'':'Workspace initiative'+((m.projects||[]).length?' · ':''))+((m.projects||[]).map(p=>p.name).join(' · ')||m.project_id||''),'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close milestone');close.onclick=()=>$('#milestone-dialog').close();head.append(close);root.append(head,el('h1',m.title),el('span',milestoneNames[m.status],'pill'));
  if(m.target_date)root.append(section('Target date',m.target_date));root.append(section('Description',m.description),section('Desired outcome',m.outcome));const bar=el('progress');bar.max=100;bar.value=m.progress.percent;root.append(bar,el('p',`${m.progress.done}/${m.progress.work_items} work items complete · ${m.progress.percent}% · ${m.progress.total_tickets} total tickets`,'muted'));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Edit milestone','secondary');edit.onclick=()=>editMilestone(m);const add=el('button','+ Add ticket','primary');add.disabled=['done','cancelled'].includes(m.status);add.onclick=()=>openTaskForm({projectId:m.project_id||selected||(m.project_ids||[])[0]||projects[0]?.id,milestoneId:m.id});actions.append(edit,add);root.append(actions);
  const sectionBox=el('section',undefined,'detail-section');sectionBox.append(el('h3','Tickets in this milestone'));(m.tasks||[]).forEach(task=>{const button=el('button',undefined,'task-document');button.append(el('span',`${task.parent_id?'↳ ':''}${task.id} · ${task.title}`),el('span',names[task.status],'muted'));button.onclick=()=>{closeOpenResource();openTask(task.id);};sectionBox.append(button);});if(!(m.tasks||[]).length)sectionBox.append(el('p','No tickets yet. Add a ticket or assign existing work from its editor.','muted'));root.append(sectionBox);
}
function editMilestone(m=null){
  if(!projects.length){toast('Add a project first.');return;}
  const form=$('#milestone-form');form.reset();const select=form.elements.project_id;select.replaceChildren();const workspaceOption=el('option','No project — workspace initiative');workspaceOption.value='';select.append(workspaceOption);projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});select.value=m?(m.project_id||''):(selected||projects[0].id);select.disabled=Boolean(m);const scope=$('#milestone-project-scope');scope.replaceChildren(el('legend','Projects in this milestone'));const chosen=m?.project_ids||(select.value?[select.value]:[]);projects.forEach(project=>{const label=el('label',undefined,'milestone-project-option'),check=el('input');check.type='checkbox';check.name='project_scope';check.value=project.id;check.checked=chosen.includes(project.id);if(select.value&&project.id===select.value)check.disabled=true;label.append(check,document.createTextNode(project.name));scope.append(label);});form.dataset.id=m?.id||'';form.dataset.version=m?.version||'';for(const name of ['title','description','outcome','target_date'])form.elements[name].value=m?.[name]||'';form.elements.status.value=m?.status||'planned';$('#milestone-editor-title').textContent=m?'Edit '+m.id:'Create milestone';$('#milestone-editor').showModal();
}
$('#milestone-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form),body=Object.fromEntries(new FormData(form));body.project_id=form.elements.project_id.value;body.project_ids=[...(body.project_id?[body.project_id]:[]),...Array.from(form.querySelectorAll('input[name=project_scope]:checked')).map(input=>input.value)];if(!body.project_id)delete body.project_id;body.target_date=body.target_date||null;const id=form.dataset.id;if(id)body.version=Number(form.dataset.version);button.disabled=true;
  try{const m=await api('/milestones'+(id?'/'+id:''),id?'PATCH':'POST',body);$('#milestone-editor').close();await load();await openMilestone(m.id);}catch(error){toast(error.message);}finally{button.disabled=false;}
};
$('#milestones-view').onclick=()=>navigateView('milestones');
$('#schedules-view')?.addEventListener('click',()=>navigateView('schedules'));
function formatScheduleNextRun(sched){
  if(!sched.enabled||!sched.next_run_at)return 'Paused';
  const diff=sched.next_run_at-(Date.now()/1000);
  if(diff<=0)return `Due now · ${time(sched.next_run_at)}`;
  if(diff<3600)return `in ${Math.max(1,Math.ceil(diff/60))}m · ${time(sched.next_run_at)}`;
  if(diff<86400)return `in ${Math.floor(diff/3600)}h ${Math.floor((diff%3600)/60)}m · ${time(sched.next_run_at)}`;
  return `in ${Math.floor(diff/86400)}d ${Math.floor((diff%86400)/3600)}h · ${time(sched.next_run_at)}`;
}
function renderScheduleList(){
  const tabs=$('#tabs');tabs.replaceChildren();
  [['all','All schedules'],['enabled','Active'],['paused','Paused']].forEach(([key,name])=>{
    const button=el('button',name,'tab'+(scheduleTab===key?' active':''));
    button.type='button';
    button.onclick=()=>{scheduleTab=key;renderScheduleList();};
    tabs.append(button);
  });
  const list=$('#task-list');list.replaceChildren();
  const filtered=schedules.filter(s=>(!selected||s.project_id===selected)&&(!workType||s.work_type===workType)&&(scheduleTab==='all'||s.status===scheduleTab)&&(!search||[s.title,s.description,s.id,s.recurrence_label].some(text=>(text||'').toLowerCase().includes(search.toLowerCase()))));
  filtered.forEach(sched=>{
    const card=el('article',undefined,'schedule-row '+(sched.enabled?'enabled':'paused'));
    card.setAttribute('aria-label',`${sched.id}: ${sched.title} (${sched.enabled?'Active':'Paused'})`);
    const main=el('div',undefined,'schedule-main');
    const top=el('div',undefined,'schedule-heading');
    top.append(
      el('span',sched.id,'ticket-key'),
      el('span',sched.enabled?'Active':'Paused','schedule-status '+(sched.enabled?'enabled':'paused')),
      el('span',sched.project_name||sched.project_id,'schedule-project'),
      el('span',workTypes[sched.work_type||'planned'],'work-type-badge '+(sched.work_type||'planned')),
      el('span',(sched.priority<2?'▴ ':'≡ ')+priorities[sched.priority],'priority '+priorities[sched.priority].toLowerCase())
    );
    if(sched.complexity!==null&&sched.complexity!==undefined)top.append(el('span',`[C: ${sched.complexity}]`,'complexity-badge'));
    const title=el('h2',sched.title,'schedule-title');
    main.append(top,title);
    if(sched.description)main.append(el('p',sched.description,'schedule-description muted'));
    const runInfo=el('div',undefined,'schedule-run-info');
    const ruleText=sched.recurrence_label||sched.recurrence?.label||(sched.recurrence?.kind==='daily'?`Daily at ${sched.recurrence.time}`:sched.recurrence?.kind==='interval'?`Every ${sched.recurrence.hours||1}h`:`Cron (${sched.recurrence?.cron||''})`);
    runInfo.append(el('span','⟳ '+ruleText,'schedule-recurrence'),el('span','Next run: '+formatScheduleNextRun(sched),'schedule-next-run'));
    const lastWrap=el('span',undefined,'schedule-last-run');
    if(sched.last_task_id){
      lastWrap.append(document.createTextNode('Last run: '));
      const taskLink=el('button',sched.last_task_id+(sched.last_task?.status?` (${names[sched.last_task.status]||sched.last_task.status})`:''),'schedule-task-link');
      taskLink.type='button';
      taskLink.onclick=()=>openTask(sched.last_task_id);
      lastWrap.append(taskLink);
      if(sched.last_run_at)lastWrap.append(document.createTextNode(' · '+date(sched.last_run_at)));
    }else{
      lastWrap.textContent='Last run: Never triggered';
    }
    runInfo.append(lastWrap);
    main.append(runInfo);
    const actions=el('div',undefined,'schedule-actions');
    const toggleBtn=el('button',sched.enabled?'Pause':'Resume','secondary schedule-toggle-btn');
    toggleBtn.type='button';
    toggleBtn.onclick=async()=>{
      toggleBtn.disabled=true;
      try{
        await api('/schedules/'+encodeURIComponent(sched.id),'PATCH',{version:sched.version,enabled:!sched.enabled});
        await load();
        toast(sched.enabled?'Schedule paused.':'Schedule resumed.');
      }catch(error){
        toggleBtn.disabled=false;
        toast(error.message);
      }
    };
    const triggerBtn=el('button','Trigger now','secondary schedule-trigger-btn');
    triggerBtn.type='button';
    triggerBtn.onclick=async()=>{
      triggerBtn.disabled=true;
      try{
        const res=await api('/schedules/'+encodeURIComponent(sched.id)+'/trigger','POST',{});
        await load();
        toast(`Triggered task ${res.task?.id||''}.`.trim());
      }catch(error){
        toast(error.message);
      }finally{
        triggerBtn.disabled=false;
      }
    };
    const editBtn=el('button','Edit','secondary schedule-edit-btn');
    editBtn.type='button';
    editBtn.onclick=()=>editSchedule(sched);
    actions.append(toggleBtn,triggerBtn,editBtn);
    card.append(main,actions);
    list.append(card);
  });
  if(!filtered.length){
    list.append(empty(search?'No matching schedules':'Automate recurring work','Create a schedule template to spawn ready tasks automatically on an interval, daily time, or cron rule.'));
  }
  $('#load-more').hidden=true;
  $('#list-summary').textContent=`${filtered.length} schedules shown`;
}
function syncScheduleRecurrenceFields(){
  const kind=$('#schedule-recurrence-kind')?.value||'daily';
  const dailyField=$('#schedule-daily-field'),intervalField=$('#schedule-interval-field'),cronField=$('#schedule-cron-field');
  if(dailyField)dailyField.hidden=kind!=='daily';
  if(intervalField)intervalField.hidden=kind!=='interval';
  if(cronField)cronField.hidden=kind!=='cron';
}
$('#schedule-recurrence-kind')?.addEventListener('change',syncScheduleRecurrenceFields);
function editSchedule(sched=null){
  if(!projects.length){toast('Add a project first.');return;}
  const form=$('#schedule-form');if(!form)return;
  form.reset();
  const projectSelect=form.elements.project_id;
  projectSelect.replaceChildren();
  projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;projectSelect.append(option);});
  projectSelect.value=sched?.project_id||selected||projects[0].id;
  projectSelect.disabled=Boolean(sched);
  form.dataset.id=sched?.id||'';
  form.dataset.version=sched?.version||'';
  form.elements.work_type.value=sched?.work_type||workType||'planned';
  form.elements.priority.value=String(sched?.priority||2);
  form.elements.title.value=sched?.title||'';
  form.elements.description.value=sched?.description||'';
  form.elements.acceptance.value=sched?.acceptance||'';
  form.elements.status.value=sched?(sched.enabled?'enabled':'paused'):'enabled';
  form.elements.complexity.value=sched?.complexity??'';
  form.elements.labels.value=(sched?.labels||[]).join(', ');
  const rec=sched?.recurrence||{kind:'daily',time:'02:00'};
  const kind=rec.kind||'daily';
  form.elements.recurrence_kind.value=kind;
  form.elements.daily_time.value=rec.time||'02:00';
  form.elements.interval_hours.value=rec.hours||(rec.minutes?Math.max(1,Math.round(rec.minutes/60)):24);
  form.elements.cron.value=rec.cron||rec.expression||'0 2 * * *';
  syncScheduleRecurrenceFields();
  $('#schedule-editor-title').textContent=sched?'Edit '+sched.id:'New schedule';
  $('#schedule-editor').showModal();
}
$('#schedule-form')?.addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.target,button=$('.primary',form),raw=Object.fromEntries(new FormData(form));
  const kind=raw.recurrence_kind||'daily';
  const recurrence=kind==='daily'?{kind:'daily',time:(raw.daily_time||'02:00').trim()}:kind==='interval'?{kind:'interval',hours:Number(raw.interval_hours||24)}:{kind:'cron',cron:(raw.cron||'').trim()};
  const body={
    project_id:form.elements.project_id.value,
    work_type:raw.work_type||'planned',
    priority:Number(raw.priority||2),
    title:(raw.title||'').trim(),
    description:raw.description||'',
    acceptance:raw.acceptance||'',
    recurrence,
    status:raw.status||'enabled',
    enabled:(raw.status||'enabled')==='enabled',
    complexity:(raw.complexity||'').trim()===''?null:Number(raw.complexity),
    labels:split(raw.labels||'')
  };
  const id=form.dataset.id;
  if(id){body.version=Number(form.dataset.version);delete body.project_id;}
  button.disabled=true;
  try{
    await api('/schedules'+(id?'/'+encodeURIComponent(id):''),id?'PATCH':'POST',body);
    $('#schedule-editor').close();
    await load(true);
    toast(id?'Schedule updated.':'Schedule created.');
  }catch(error){
    toast(error.message);
  }finally{
    button.disabled=false;
  }
});
$('#milestone-filter').onchange=()=>{milestoneFilter=$('#milestone-filter').value;updateFilterDropdownUI();resource='';writeRoute('replace');closeOpenResource();load(true).catch(e=>toast(e.message));};
bindFilterMenuKeys('work-type-trigger','work-type-menu');
bindFilterMenuKeys('milestone-trigger','milestone-menu');
document.addEventListener('click',event=>{if(!event.target.closest?.('.filter-dropdown'))closeFilterMenus();});
document.addEventListener('keydown',event=>{if(event.key==='Escape')closeFilterMenus();});
$('#milestone-dialog').addEventListener('close',()=>{if(!restoringLocation&&resource&&resource===currentMilestone?.id)leaveResourceRoute();if(!restoringLocation)load().catch(()=>{});});

function duration(seconds){if(seconds===null)return 'duration unavailable';if(seconds<60)return Math.round(seconds)+'s';if(seconds<3600)return Math.floor(seconds/60)+'m';return Math.floor(seconds/3600)+'h '+Math.floor(seconds%3600/60)+'m';}
function auditQuery(before=null){const query=new URLSearchParams({limit:'50'});if(selected)query.set('project_id',selected);if(auditType)query.set('event_type',auditType);if(before)query.set('before',String(before));return query;}
async function changeAuditType(value){auditType=value;resource='';writeRoute('push');closeOpenResource();await load(true);$('#audit-event-type')?.focus();}
function renderAudit(){
  const root=$('#task-list');root.replaceChildren();$('#load-more').hidden=true;
  const controls=el('div',undefined,'audit-controls'),refresh=el('button','Refresh log','secondary');
  const label=el('label','Activity type'),select=el('select');select.id='audit-event-type';select.setAttribute('aria-label','Filter audit activity type');for(const [value,text] of auditTypes){const option=el('option',text);option.value=value;select.append(option);}select.value=auditType;select.onchange=()=>changeAuditType(select.value).catch(e=>toast(e.message));label.append(select);controls.append(label);
  refresh.onclick=()=>load(true).catch(e=>toast(e.message));controls.append(el('p','Newest first · times shown in your timezone. Durations measure the latest recorded claim through completion.','muted'),refresh);root.append(controls);
  if(!auditItems.length){root.append(empty(auditType?'No matching activity':'No activity yet',auditType?'Try another activity type or project.':'Dispatches, starts and task outcomes will appear here.'));return;}
  const list=el('ol',undefined,'audit-list');
  auditItems.forEach(event=>{
    const item=el('li',undefined,'audit-entry'),meta=event.metadata,title=el('div',undefined,'audit-title');
    const link=el('a',event.task_id);link.href='/#'+encodeURIComponent(event.task_id);link.onclick=e=>{if(e.button===0&&!e.metaKey&&!e.ctrlKey&&!e.shiftKey){e.preventDefault();openTask(event.task_id);}};
    if(event.kind==='dispatch')title.append(document.createTextNode(meta.machine+' · '+meta.coordinator+' dispatched '+meta.model+(meta.phase?' for '+meta.phase:'')+' on '),link);
    else if(event.kind==='slate'){
      const hours = meta.time_budget_hours ? `${meta.time_budget_hours}h` : '3h';
      title.append(document.createTextNode(`${event.actor} announced a ${meta.total_complexity ?? '?'}-point slate (${hours}): `));
      const taskIds = Array.isArray(meta.task_ids) ? meta.task_ids : (event.task_id ? [event.task_id] : []);
      taskIds.forEach((tid, idx)=>{
        if(idx > 0) title.append(document.createTextNode(', '));
        const tlink = el('a', tid);
        tlink.href = '/#' + encodeURIComponent(tid);
        tlink.onclick = e => {
          if(e.button===0&&!e.metaKey&&!e.ctrlKey&&!e.shiftKey){
            e.preventDefault();
            openTask(tid);
          }
        };
        title.append(tlink);
      });
    }
    else if(event.kind.startsWith('document_')){title.append(link);title.append(document.createTextNode(' · document '+(meta.document_id||'')+' '+({document_approve:'approved',document_answer:'answered',document_reject:'rejected',document_request_changes:'changes requested'}[event.kind]||event.kind)));}
    else if(event.kind==='review_decided'){title.append(link);title.append(document.createTextNode(` ${meta.action==='approve'?'approved':meta.action==='reject'?'rejected':'requested changes for'} · moved to ${names[meta.to]||meta.to}`));}
    else if(event.kind==='task_delivered'){title.append(link);title.append(document.createTextNode(` · delivered commit ${meta.commit_sha?.slice(0,7)||'commit'}${meta.live_url?' to '+meta.live_url:''}`));}
    else if(event.kind==='schedule_triggered'){title.append(document.createTextNode(`Schedule ${meta.schedule_id||'schedule'} triggered `),link,document.createTextNode(meta.trigger==='manual'?' (manual)':' (scheduled)'));}
    else {const cancelOutcome=meta.status==='cancelled'&&meta.cancellation?.resolution?` (${cancellationResolutions[meta.cancellation.resolution]||meta.cancellation.resolution})`:'';title.append(link);title.append(document.createTextNode(event.kind==='claim'?' started':event.kind==='release'?' returned to ready':event.kind==='created'?' created':meta.status==='done'?(event.elapsed_seconds===null?' completed · duration unavailable':' completed in '+duration(event.elapsed_seconds)):' moved to '+(names[meta.status]||meta.status)+cancelOutcome));}
    const stamp=el('time',time(event.created_at));stamp.dateTime=new Date(event.created_at*1000).toISOString();
    const detail=el('div',undefined,'audit-meta');detail.append(stamp,el('span',event.actor),el('span',(event.project_id||'all')+' · #'+event.id));
    item.append(title,el('div',event.task_title||(event.kind==='slate'?'Work slate announcement':''),'audit-task-title'),detail);
    if(event.kind==='slate'&&meta.rationale)item.append(el('p','Rationale: '+meta.rationale,'audit-note'));
    if(event.kind==='claim')item.append(el('p','Model and originating machine were not recorded for this start. See any separate dispatch entry.','audit-note'));
    if(meta.effort)item.append(el('p','Reasoning effort: '+meta.effort,'audit-note'));
    if(meta.cancellation?.reason)item.append(el('p',`${cancellationResolutions[meta.cancellation.resolution]||'Cancelled'}: ${meta.cancellation.reason}`,'audit-note'));
    if(event.kind==='review_decided'&&meta.feedback)item.append(el('p',meta.feedback,'audit-note'));
    if(meta.status==='done'){const result=el('a','View result & evidence →');result.href=link.href;result.onclick=async e=>{if(e.button===0&&!e.metaKey&&!e.ctrlKey&&!e.shiftKey){e.preventDefault();await openTask(event.task_id);$('#task-result')?.scrollIntoView({block:'start'});}};item.append(result);}
    list.append(item);
  });root.append(list);
  if(auditBefore){const older=el('button','Load older entries','secondary');older.onclick=async()=>{older.disabled=true;try{const sequence=loadSequence,query=auditQuery(auditBefore);const result=await api('/audit?'+query);if(sequence!==loadSequence||view!=='audit')return;auditItems.push(...result.items);auditBefore=result.next_before;renderAudit();}catch(e){toast(e.message);older.disabled=false;}};root.append(older);}
}

$('#stats-view-link')?.addEventListener('click',event=>{
  if(event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){
    event.preventDefault();
    navigateView('stats');
  }
});

const blockerCauseNames={
  dependency:'Dependency',
  task_dependency:'Waiting on task dependency',
  external_system:'External system',
  access_environment:'Access or environment',
  user_input:'User input or decision',
  verification:'Verification',
  missing_information:'Missing information',
  resource:'Resource constraint',
  custom:'Custom blocker',
  unspecified:'Unspecified blocker'
};

function renderStatsBreakdownList(entries,total,emptyText){
  const list=el('div',undefined,'stats-breakdown-list');
  if(!entries.length){
    list.append(el('p',emptyText,'muted'));
    return list;
  }
  entries.forEach(([label,count,colorClass])=>{
    const pct=total>0?Math.round((count/total)*100):0;
    const row=el('div',undefined,'stats-breakdown-row');
    const head=el('div',undefined,'stats-breakdown-head');
    head.append(el('span',label,'stats-breakdown-label'),el('span',`${count} (${pct}%)`,'stats-breakdown-value'));
    const track=el('div',undefined,'stats-bar-track');
    const fill=el('div',undefined,'stats-bar-fill'+(colorClass?' '+colorClass:''));
    fill.style.width=`${Math.max(count>0?4:0,pct)}%`;
    track.append(fill);
    row.append(head,track);
    list.append(row);
  });
  return list;
}

function renderStatsDashboard(){
  const root=$('#task-list');root.replaceChildren();$('#load-more').hidden=true;
  const data=statsData||{total_tasks:0,completed_tasks:0,active_tasks:0,cancelled_tasks:0,completion_percent:0,by_status:{},by_priority:{},by_work_type:{},turnaround:{},blockers:{total_blocked:0,by_cause:{}},dispatches:{total_dispatches:0,by_model:{},by_coordinator:{},by_phase:{}}};
  const wrap=el('div',undefined,'stats-dashboard');

  const controls=el('div',undefined,'stats-controls');
  const scopeLabel=el('label','Project scope');
  const scopeSelect=el('select');
  scopeSelect.id='stats-project-scope';
  scopeSelect.setAttribute('aria-label','Filter statistics by project');
  const allOpt=el('option','All projects (workspace-wide)');allOpt.value='';scopeSelect.append(allOpt);
  projects.forEach(p=>{const opt=el('option',p.name);opt.value=p.id;scopeSelect.append(opt);});
  scopeSelect.value=selected||'';
  scopeSelect.onchange=()=>{
    selected=scopeSelect.value||null;
    resource='';
    writeRoute('push');
    closeOpenResource();
    load(true).catch(e=>toast(e.message));
  };
  scopeLabel.append(scopeSelect);
  const refresh=el('button','Refresh metrics','secondary');
  refresh.type='button';
  refresh.onclick=()=>load(true).catch(e=>toast(e.message));
  controls.append(scopeLabel,refresh);
  wrap.append(controls);

  const summaryGrid=el('div',undefined,'stats-summary-grid');
  const avgSec=data.turnaround?.average_seconds;
  const avgText=avgSec!==null&&avgSec!==undefined?duration(avgSec):'—';
  const medSec=data.turnaround?.median_seconds;
  const medCaption=medSec!==null&&medSec!==undefined?`Median: ${duration(medSec)} (${data.turnaround?.completed_with_duration||0} measured)`:'No completed claim cycles yet';
  const cards=[
    ['Total tasks',String(data.total_tasks||0),`${data.active_tasks||0} active · ${data.cancelled_tasks||0} cancelled`],
    ['Completion rate',`${data.completion_percent??0}%`,`${data.completed_tasks||0} done · ${data.turnaround?.completed_last_7d||0} in last 7d`],
    ['Avg turnaround',avgText,medCaption],
    ['Blocked tasks',String(data.blockers?.total_blocked||0),`${Object.keys(data.blockers?.by_cause||{}).length} blocker cause categories`],
    ['Agent dispatches',String(data.dispatches?.total_dispatches||0),`${Object.keys(data.dispatches?.by_model||{}).length} models · ${Object.keys(data.dispatches?.by_coordinator||{}).length} coordinators`]
  ];
  cards.forEach(([title,value,sub])=>{
    const card=el('article',undefined,'stats-kpi-card');
    card.append(el('div',title,'stats-kpi-label'),el('div',value,'stats-kpi-value'),el('div',sub,'stats-kpi-sub'));
    summaryGrid.append(card);
  });
  wrap.append(summaryGrid);

  const panels=el('div',undefined,'stats-panels-grid');

  // Panel 1: Tasks by Status
  const statusPanel=el('section',undefined,'stats-panel');
  statusPanel.append(el('h2','Tasks by status'));
  const statusEntries=states.map(st=>[names[st]||st,data.by_status?.[st]||0,'status-'+st]);
  statusPanel.append(renderStatsBreakdownList(statusEntries,data.total_tasks||0,'No tasks recorded yet.'));
  panels.append(statusPanel);

  // Panel 2: Priority Distribution (P0-P3) & Work Type
  const priorityPanel=el('section',undefined,'stats-panel');
  priorityPanel.append(el('h2','Priority distribution (P0–P3)'));
  const priorityEntries=priorities.map((p,idx)=>[`${p} · ${priorityHelp[idx]}`,data.by_priority?.[p]||0,'priority-'+p.toLowerCase()]);
  priorityPanel.append(renderStatsBreakdownList(priorityEntries,data.total_tasks||0,'No tasks recorded yet.'));
  if(data.by_work_type){
    priorityPanel.append(el('h3','By work type','stats-subpanel-heading'));
    const wtEntries=Object.entries(workTypes).map(([k,label])=>[label,data.by_work_type?.[k]||0,'worktype-'+k]);
    priorityPanel.append(renderStatsBreakdownList(wtEntries,data.total_tasks||0,'No work types recorded.'));
  }
  panels.append(priorityPanel);

  // Panel 3: Blocker Breakdown by Cause Category
  const blockerPanel=el('section',undefined,'stats-panel');
  blockerPanel.append(el('h2','Blocker breakdown by cause'));
  const causeEntries=Object.entries(data.blockers?.by_cause||{})
    .sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]))
    .map(([cause,count])=>[blockerCauseNames[cause]||cause,count,'blocker']);
  blockerPanel.append(renderStatsBreakdownList(causeEntries,data.blockers?.total_blocked||0,'No blocked tasks in this scope.'));
  panels.append(blockerPanel);

  // Panel 4: Agent & Model Dispatch Breakdown
  const dispatchPanel=el('section',undefined,'stats-panel');
  dispatchPanel.append(el('h2','Agent & model dispatch breakdown'));
  const modelEntries=Object.entries(data.dispatches?.by_model||{})
    .sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]))
    .map(([model,count])=>[model,count,'dispatch']);
  dispatchPanel.append(renderStatsBreakdownList(modelEntries,data.dispatches?.total_dispatches||0,'No model dispatches recorded in this scope.'));
  const coordEntries=Object.entries(data.dispatches?.by_coordinator||{})
    .sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]))
    .map(([coord,count])=>[coord,count,'coordinator']);
  if(coordEntries.length){
    dispatchPanel.append(el('h3','By coordinator','stats-subpanel-heading'));
    dispatchPanel.append(renderStatsBreakdownList(coordEntries,data.dispatches?.total_dispatches||0,'No coordinator dispatches recorded.'));
  }
  panels.append(dispatchPanel);

  wrap.append(panels);
  root.append(wrap);
}

let omniboxInvoker=null,omniboxNavigating=false,omniboxIndex=0,omniboxResults=[],omniboxRemoteTasks=[],omniboxRemoteDocs=[],omniboxTimer=null,omniboxSeq=0;
const omniboxViews=[
  ['tasks','Tasks','All tasks across projects'],
  ['reviews','Review queue','Human review inbox'],
  ['milestones','Milestones','Larger project outcomes'],
  ['schedules','Schedules','Recurring and scheduled task templates'],
  ['stats','Stats','Workspace metrics and distribution breakdowns'],
  ['documents','Documents & reviews','Proposals, research, decisions, and docs'],
  ['memories','Memories','Durable project context'],
  ['artifacts','Artifacts','Saved project files and outputs'],
  ['audit','Audit log','Agent dispatches and task outcomes']
];
const OMNIBOX_RECENT_KEY='workbench.omnibox.recent';
const OMNIBOX_RECENT_MAX=10;
const omniboxStatusAliases={
  blocked:'blocked',
  review:'review',
  reviews:'review',
  in_review:'review',
  attention:'review',
  ready:'ready',
  in_progress:'in_progress',
  active:'in_progress',
  claimed:'in_progress',
  needs_spec:'needs_spec',
  backlog:'needs_spec',
  done:'done',
  completed:'done',
  cancelled:'cancelled',
  canceled:'cancelled',
  wont_do:'cancelled'
};
function defaultOmniboxStorage(){
  try{return typeof localStorage!=='undefined'&&localStorage?localStorage:null;}catch{return null;}
}
function loadOmniboxRecent(storage=defaultOmniboxStorage()){
  try{
    if(!storage||typeof storage.getItem!=='function')return [];
    const raw=storage.getItem(OMNIBOX_RECENT_KEY);
    if(!raw)return [];
    const parsed=JSON.parse(raw);
    if(!Array.isArray(parsed))return [];
    return parsed.filter(item=>item&&typeof item==='object'&&item.targetType&&item.targetId&&item.title).slice(0,OMNIBOX_RECENT_MAX).map(item=>({
      id:item.id||`${item.targetType}:${item.targetId}`,
      kind:item.kind||(item.targetType==='project'?'Project':item.targetType==='task'?'Ticket':item.targetType==='document'?'Document':item.targetType==='milestone'?'Milestone':'View'),
      code:item.code||item.targetId,
      title:item.title,
      status:item.status||'',
      context:item.context||'',
      targetType:item.targetType,
      targetId:item.targetId,
      visitedAt:Number(item.visitedAt)||0
    }));
  }catch{return [];}
}
function recordOmniboxRecent(item,storage=defaultOmniboxStorage()){
  try{
    if(!item||!item.targetType||!item.targetId)return [];
    const normalized={
      id:item.id||`${item.targetType}:${item.targetId}`,
      kind:item.kind||(item.targetType==='project'?'Project':item.targetType==='task'?'Ticket':item.targetType==='document'?'Document':item.targetType==='milestone'?'Milestone':'View'),
      code:item.code||item.targetId,
      title:item.title||item.targetId,
      status:item.status||'',
      context:String(item.context||'').replace(/^Recent\s*·\s*/i,''),
      targetType:item.targetType,
      targetId:item.targetId,
      visitedAt:Number.isFinite(item.visitedAt)?item.visitedAt:Date.now()
    };
    const next=[normalized,...loadOmniboxRecent(storage).filter(entry=>entry.id!==normalized.id)].slice(0,OMNIBOX_RECENT_MAX);
    if(storage&&typeof storage.setItem==='function')storage.setItem(OMNIBOX_RECENT_KEY,JSON.stringify(next));
    return next;
  }catch{return [];}
}
function parseOmniboxQuery(rawQuery){
  const tokens=String(rawQuery||'').trim().split(/\s+/).filter(Boolean);
  const statuses=[],priorities=[],labels=[],textParts=[];
  for(const token of tokens){
    const lower=token.toLowerCase();
    if(lower.startsWith(':')&&lower.length>1){
      const status=omniboxStatusAliases[lower.slice(1)];
      if(status){if(!statuses.includes(status))statuses.push(status);continue;}
    }
    if(lower.startsWith('#')&&lower.length>1){
      const tag=lower.slice(1);
      if(/^p[0-3]$/.test(tag)){
        const prio=Number(tag.slice(1));
        if(!priorities.includes(prio))priorities.push(prio);
        continue;
      }
      if(!labels.includes(tag))labels.push(tag);
      continue;
    }
    textParts.push(lower);
  }
  return {
    statuses,
    priorities,
    labels,
    text:textParts.join(' '),
    hasTaskFilters:Boolean(statuses.length||priorities.length||labels.length)
  };
}
function isOmniboxShortcut(event,platform){
  if(!event||event.defaultPrevented||event.altKey||event.shiftKey||event.isComposing||(event.metaKey&&event.ctrlKey))return false;
  if((event.key||'').toLowerCase()!=='k')return false;
  if($('#workspace')?.hidden)return false;
  const target=event.target,tag=target?.tagName?.toUpperCase();
  if(tag==='SELECT')return false;
  const isMac=/Mac|iPhone|iPad|iPod/i.test(platform??(typeof navigator!=='undefined'?navigator.platform||navigator.userAgent||'':''));
  if(isMac){
    if(event.metaKey)return true;
    if(event.ctrlKey&&(tag==='INPUT'||tag==='TEXTAREA'||target?.isContentEditable))return false;
    return Boolean(event.ctrlKey);
  }
  return Boolean(event.ctrlKey||event.metaKey);
}
function mergeUniqueById(...lists){
  const seen=new Set(),merged=[];
  for(const list of lists)for(const item of (list||[]))if(item?.id&&!seen.has(item.id)){seen.add(item.id);merged.push(item);}
  return merged;
}
function scoreOmniboxMatch(q,code,title,...extra){
  if(!q)return 1;
  const lcCode=(code||'').toLowerCase(),lcTitle=(title||'').toLowerCase();
  if(lcCode===q)return 0;
  if(lcCode.startsWith(q))return 1;
  if(lcTitle.startsWith(q))return 2;
  if(lcCode.includes(q)||lcTitle.includes(q))return 3;
  if(extra.some(text=>(text||'').toLowerCase().includes(q)))return 4;
  return -1;
}
function buildOmniboxResults(query,source={}){
  const parsed=parseOmniboxQuery(query),q=parsed.text,matches=[];
  (source.tasks||[]).forEach(task=>{
    if(parsed.statuses.length&&!parsed.statuses.includes(task.status))return;
    if(parsed.priorities.length&&!parsed.priorities.includes(Number(task.priority)))return;
    if(parsed.labels.length&&!parsed.labels.every(lbl=>(task.labels||[]).some(t=>String(t).toLowerCase()===lbl)))return;
    const statusLabel=task.status==='cancelled'?cancellationLabel(task):(names[task.status]||task.status);
    const score=scoreOmniboxMatch(q,task.id,task.title,task.description,(task.labels||[]).join(' '),task.project_id,statusLabel,task.cancellation?.reason);
    if(score>=0)matches.push({score,order:parsed.hasTaskFilters?(task.priority??2):(q?0:1),priority:task.priority??2,id:'task:'+task.id,kind:'Ticket',code:task.id,title:task.title,status:statusLabel,context:`${task.project_id} · ${priorities[task.priority]||'P2'} · ${statusLabel}`,targetType:'task',targetId:task.id});
  });
  if(parsed.hasTaskFilters){
    matches.sort((a,b)=>a.score-b.score||a.order-b.order||a.code.localeCompare(b.code));
    return matches.slice(0,30);
  }
  (source.projects||[]).forEach(project=>{
    const score=scoreOmniboxMatch(q,project.id,project.name,project.description,project.repo_url);
    if(score>=0)matches.push({score,order:q?1:0,id:'project:'+project.id,kind:'Project',code:project.id,title:project.name,status:'Project',context:project.description||project.repo_url||'Project workspace',targetType:'project',targetId:project.id});
  });
  (source.documents||[]).forEach(doc=>{
    const statusLabel=documentStates[doc.status]||doc.status;
    const score=scoreOmniboxMatch(q,doc.id,doc.title,doc.task_id,doc.project_id,doc.kind,statusLabel);
    if(score>=0)matches.push({score,order:2,id:'document:'+doc.id,kind:'Document',code:doc.id,title:doc.title,status:statusLabel,context:`${doc.task_id||doc.project_id} · ${doc.kind||'document'} · r${doc.revision}`,targetType:'document',targetId:doc.id});
  });
  (source.milestones||[]).forEach(m=>{
    const statusLabel=milestoneNames[m.status]||m.status;
    const score=scoreOmniboxMatch(q,m.id,m.title,m.description,m.outcome,m.project_id,statusLabel);
    if(score>=0)matches.push({score,order:3,id:'milestone:'+m.id,kind:'Milestone',code:m.id,title:m.title,status:statusLabel,context:`${m.project_id||'Workspace initiative'} · ${statusLabel}${m.progress?` · ${m.progress.done}/${m.progress.work_items} done`:''}`,targetType:'milestone',targetId:m.id});
  });
  omniboxViews.forEach(([key,label,desc])=>{
    const score=scoreOmniboxMatch(q,key,label,desc);
    if(score>=0)matches.push({score,order:4,id:'view:'+key,kind:'View',code:'View',title:label,status:'Jump',context:desc,targetType:'view',targetId:key});
  });
  matches.sort((a,b)=>a.score-b.score||a.order-b.order||a.code.localeCompare(b.code));
  if(!q){
    const recentItems=Array.isArray(source.recent)?source.recent:loadOmniboxRecent(source.storage);
    if(recentItems.length){
      const byId=new Map(matches.map(item=>[item.id,item]));
      const recentMatches=[],seenRecent=new Set();
      recentItems.forEach((rec,idx)=>{
        const id=rec.id||`${rec.targetType}:${rec.targetId}`;
        if(!id||seenRecent.has(id))return;
        seenRecent.add(id);
        const live=byId.get(id);
        const base=live||rec;
        const baseContext=String(base.context||'').replace(/^Recent\s*·\s*/i,'');
        recentMatches.push({
          ...base,
          id,
          score:-1,
          order:idx,
          recent:true,
          context:baseContext?`Recent · ${baseContext}`:'Recent'
        });
      });
      const rest=matches.filter(item=>!seenRecent.has(item.id));
      return [...recentMatches,...rest].slice(0,30);
    }
  }
  return matches.slice(0,30);
}
function renderOmniboxResults(){
  const list=$('#omnibox-results'),input=$('#omnibox-input');if(!list||!input)return;
  list.replaceChildren();
  const query=input.value||'';
  omniboxResults=buildOmniboxResults(query,{
    projects,
    tasks:mergeUniqueById(tasks,omniboxRemoteTasks),
    documents:mergeUniqueById(documents,omniboxRemoteDocs),
    milestones
  });
  if(!omniboxResults.length){
    input.removeAttribute('aria-activedescendant');
    const none=el('div',undefined,'omnibox-empty');
    none.append(el('p','No matching tickets, projects, documents, or milestones.'),el('p','Try a ticket ID (like BENCH-28), quick filter (:blocked, :review, :ready, #p0), project key, or document title.','muted'));
    list.append(none);
    return;
  }
  omniboxIndex=Math.max(0,Math.min(omniboxIndex,omniboxResults.length-1));
  omniboxResults.forEach((item,index)=>{
    const option=el('button',undefined,'omnibox-item'+(index===omniboxIndex?' active':'')+(item.recent?' recent':''));
    option.type='button';option.id='omnibox-option-'+index;option.setAttribute('role','option');
    option.setAttribute('aria-selected',String(index===omniboxIndex));
    option.setAttribute('aria-label',`${item.kind}: ${item.code} ${item.title} (${item.context})`);
    const left=el('span',undefined,'omnibox-item-main');
    left.append(el('span',item.kind,'omnibox-kind '+item.targetType),el('span',item.code,'omnibox-code'),el('span',item.title,'omnibox-title'));
    const right=el('span',item.context,'omnibox-context');
    option.append(left,right);
    option.onclick=()=>selectOmniboxItem(item);
    list.append(option);
  });
  input.setAttribute('aria-activedescendant','omnibox-option-'+omniboxIndex);
  $('#omnibox-option-'+omniboxIndex)?.scrollIntoView?.({block:'nearest'});
}
async function selectOmniboxItem(item){
  if(!item)return;
  recordOmniboxRecent(item);
  omniboxNavigating=true;
  $('#omnibox-dialog')?.close();
  if(item.targetType==='task')await openTask(item.targetId);
  else if(item.targetType==='document')await openDocument(item.targetId);
  else if(item.targetType==='milestone')await openMilestone(item.targetId);
  else if(item.targetType==='project'){
    selected=item.targetId;view='tasks';milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';
    writeRoute('push');closeOpenResource();await load(true);
  }else if(item.targetType==='view')navigateView(item.targetId);
}
function openOmnibox(invoker=document.activeElement){
  const dialog=$('#omnibox-dialog'),input=$('#omnibox-input'),status=$('#omnibox-status');
  if(!dialog||!input)return;
  if(!dialog.open){omniboxInvoker=invoker;omniboxNavigating=false;dialog.showModal();}
  input.value='';omniboxIndex=0;status.hidden=true;status.textContent='';
  renderOmniboxResults();
  input.focus();input.select?.();
  if(!omniboxRemoteDocs.length||!omniboxRemoteTasks.length){
    const seq=++omniboxSeq;
    Promise.all([api('/tasks?status=all&limit=100'),api('/documents?limit=100')]).then(([t,d])=>{
      if(seq!==omniboxSeq)return;
      omniboxRemoteTasks=t.items||[];omniboxRemoteDocs=d.items||[];
      if(dialog.open)renderOmniboxResults();
    }).catch(()=>{});
  }
}
$('#omnibox-trigger')?.addEventListener('click',e=>openOmnibox(e.currentTarget));
$('#omnibox-input')?.addEventListener('input',()=>{
  omniboxIndex=0;renderOmniboxResults();
  clearTimeout(omniboxTimer);
  const raw=($('#omnibox-input').value||'').trim(),status=$('#omnibox-status');
  if(!raw){status.hidden=true;status.textContent='';return;}
  const parsed=parseOmniboxQuery(raw);
  omniboxTimer=setTimeout(async()=>{
    const seq=++omniboxSeq;
    status.textContent='Searching…';status.hidden=false;
    try{
      const taskParams=new URLSearchParams({
        status:parsed.statuses.length===1?parsed.statuses[0]:'all',
        limit:'50'
      });
      if(parsed.text)taskParams.set('q',parsed.text);
      const requests=[api('/tasks?'+taskParams)];
      if(!parsed.hasTaskFilters)requests.push(api('/documents?'+new URLSearchParams({q:parsed.text||raw,limit:'15'})));
      const [t,d]=await Promise.all(requests);
      if(seq!==omniboxSeq)return;
      omniboxRemoteTasks=mergeUniqueById(t.items||[],omniboxRemoteTasks);
      if(d)omniboxRemoteDocs=mergeUniqueById(d.items||[],omniboxRemoteDocs);
      status.hidden=true;status.textContent='';
      if($('#omnibox-dialog')?.open)renderOmniboxResults();
    }catch(error){
      if(seq!==omniboxSeq)return;
      status.textContent=error.message||'Search failed';status.hidden=false;
    }
  },140);
});
$('#omnibox-input')?.addEventListener('keydown',event=>{
  if(event.key==='ArrowDown'){
    event.preventDefault();
    if(omniboxResults.length){omniboxIndex=(omniboxIndex+1)%omniboxResults.length;renderOmniboxResults();}
  }else if(event.key==='ArrowUp'){
    event.preventDefault();
    if(omniboxResults.length){omniboxIndex=(omniboxIndex-1+omniboxResults.length)%omniboxResults.length;renderOmniboxResults();}
  }else if(event.key==='Enter'){
    if(omniboxResults[omniboxIndex]){event.preventDefault();selectOmniboxItem(omniboxResults[omniboxIndex]).catch(e=>toast(e.message));}
  }else if(event.key==='Escape'){
    event.preventDefault();
    $('#omnibox-dialog')?.close();
  }
});
$('#omnibox-dialog')?.addEventListener('close',()=>{
  clearTimeout(omniboxTimer);
  const target=omniboxInvoker;omniboxInvoker=null;
  if(!omniboxNavigating&&target&&typeof target.focus==='function')target.focus();
});
window.addEventListener('keydown',event=>{
  if(!isOmniboxShortcut(event))return;
  event.preventDefault();
  const dialog=$('#omnibox-dialog');
  if(dialog?.open)dialog.close();
  else openOmnibox(document.activeElement);
});
