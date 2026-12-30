'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const el = (tag, text, cls) => { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node; };
const {states,names,cancellationResolutions,cancellationChoices,cancellationLabel}=WorkbenchLabels;
const {workTypes,workCategories,categoryNote,documentStates,milestoneNames,priorities,priorityHelp}=WorkbenchLabels;
const storage=WorkbenchConnection.safeStorage(()=>localStorage);
let loadSequence=0;
let drawnRoute=null;
let started=false;
let openerPlace=null;
let createKey='';
const initialRoute=WorkbenchNavigation.parse(location.href);
const initialNavigationType=performance.getEntriesByType?.('navigation')[0]?.type;
let homeTab=WorkbenchNavigation.homeTab(location.href,initialNavigationType,storage.getItem('workbench-home-tab'));
let view=initialRoute.view==='memories'?'documents':initialRoute.view,workType=initialRoute.workType,documentTab=initialRoute.documentStatus,documentRevision=initialRoute.documentRevision,documents=[],currentDocument=null,docKind=initialRoute.view==='memories'?'memory':'',artifacts=[],reviewItems=[],reviewAutoDone=[],reviewClosedOnDone=[],reviewWaiting=[],reviewFilter=initialRoute.reviewFilter||'all',reviewIndex=initialRoute.reviewIndex||0,reviewKey=initialRoute.reviewKey||'',reviewEntries=[];
let reviewLoad=null,yourActions={items:[],count:0};
const projectTabs={};
let droppedFilters=initialRoute.droppedFilters||[];
let milestones=[],milestoneFilter=initialRoute.milestone,currentMilestone=null,schedules=[],scheduleTab='all',statsData=null,dashboardData=null;
const noTicketFilters={query:'',project:'',state:''};
const noMilestoneListFilters={scope:'',lifecycle:'',attention:''};
let milestoneListFilters=initialRoute.milestoneListFilters||noMilestoneListFilters,milestoneHistoryOpen=false;
let milestonePage=initialRoute.milestonePage||'',milestoneTab=initialRoute.milestoneTab||'overview',ticketFilters=initialRoute.ticketFilters||noTicketFilters;
let missingRow='',pendingPlace=null;
let dependencyFocus=initialRoute.dependencyFocus||'',dependencyFrom=initialRoute.dependencyFrom||'';
let projects=[], tasks=[], finishedTasks=[], reviewTasks=[], taskCounts={}, selected=initialRoute.project||null, tab=initialRoute.status, search=initialRoute.query, page=0, more=false, detail=null, detailTab='overview', replyTo=null, refreshTimer;
let resource=initialRoute.resource, resourceHistory=Boolean(history.state?.workbenchResource), restoringLocation=false;
let taskSort=initialRoute.taskSort||'',taskDirection=initialRoute.taskDirection||'';
const validProjectSorts=new Set(WorkbenchProjectList.SORTS.map(m=>m.key));
let projectSort=initialRoute.sort||(validProjectSorts.has(storage.getItem('workbench-project-sort'))?storage.getItem('workbench-project-sort'):'updated');
const colors=['#8fa68b','#c3a889','#93a6b9','#afa1b5','#b5b889','#9bb7aa'];
const toast = message => { const dialog=Array.from(document.querySelectorAll('dialog[open]')).at(-1); if(dialog){let note=$('.error-banner',dialog);if(!note){note=el('div',undefined,'error-banner');note.setAttribute('role','status');dialog.append(note);}note.textContent=message;setTimeout(()=>note.remove(),6000);return;} $('#toast').textContent=message; $('#toast').hidden=false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('#toast').hidden=true,6000); };
const date = value => new Date(value*1000).toLocaleDateString(undefined,{month:'short',day:'numeric'});
const time = value => new Date(value*1000).toLocaleString();
async function api(path,method='GET',body) {
  const headers={'Content-Type':'application/json','X-Workbench-Request':'1'};
  const payload=body===undefined?undefined:JSON.stringify(body);
  const signal=AbortSignal.timeout(WorkbenchConnection.timeoutFor(method,payload?.length));
  const {response,result}=await WorkbenchConnection.exchange(()=>fetch('/api'+path,{method,headers,body:payload,signal}));
  if(response.ok)return result;
  if(response.status===401&&result.code==='login_required')openLogin();
  throw WorkbenchConnection.refusal(response,result);
}
const audit=WorkbenchAudit.create({$,el,empty,api,toast,document,labels:WorkbenchLabels,time,duration,load,openTask,
  selectedProject:()=>selected,currentSequence:()=>loadSequence,currentView:()=>view,onTypeChange:reloadAuditType});
audit.state.type=initialRoute.auditType||'';
const tokenView=WorkbenchTokenStatus.create({el,time,empty});
let tokenStatus={items:[],unauthenticated_writes:[]};
async function refreshAuth(){const button=$('#auth-button');try{const state=await api('/auth/session');button.hidden=!state.login_configured;button.textContent=state.signed_in?'Sign out':'Sign in';button.dataset.signedIn=state.signed_in?'1':'';$('#tokens-view-link').hidden=WorkbenchTokenStatus.linkHidden(state);}catch{button.hidden=true;$('#tokens-view-link').hidden=true;}}
function openLogin(){const dialog=$('#login-dialog');if(!dialog.open)dialog.showModal();$('#login-password').focus();}
const refresher=WorkbenchRefresh.createRefresher({
  fetchMarker:async()=>(await api('/change-marker')).marker,
  redraw:()=>load(),
  pageHidden:()=>document.hidden,
  onFailure:(error,first)=>{showConnectionProblem(true,error.message);if(first)toast('Refresh failed: '+error.message);},
  onRecovered:()=>showConnectionProblem(false),
});
function focusTaskList(){
  const list=$('#task-list');
  const head=$('.table-head');
  const target=list.querySelector('.group-title')||list;
  target.tabIndex=-1;
  (head.hidden?target:head).scrollIntoView({block:'start'});
  target.focus({preventScroll:true});
}
function showWorkspace(){ $('#boot-message').hidden=!$('#boot-message').dataset.failed; $('#workspace').hidden=false; clearInterval(refreshTimer); refreshTimer=setInterval(()=>refresher.tick(),15000); }
function showConnectionProblem(failed,message){
  const banner=$('#connection-banner');
  banner.textContent=failed?message+'. Retrying every 15 seconds.':'';
  banner.hidden=!failed;
}
function refreshWorkspace(){load().catch(error=>showConnectionProblem(true,error.message));}
async function updateReviewBadge(){const badge=$('#review-badge'),count=$('#review-count');try{const result=await api('/review-count');const value=Number(result.count);if(!Number.isSafeInteger(value)||value<0)throw Error('Invalid review count');count.textContent=String(value);badge.setAttribute('aria-label',`${value} review item${value===1?'':'s'} awaiting your decision`);badge.title=`Open ${value} review item${value===1?'':'s'} awaiting your decision`;badge.hidden=value===0;}catch{badge.hidden=true;}}
function routeState(){return {view:view==='documents'&&docKind==='memory'?'memories':view,project:selected||'',status:tab,sort:projectSort,taskSort,taskDirection,milestone:milestoneFilter,workType,query:search,documentStatus:documentTab,documentRevision,auditType:audit.state.type,reviewFilter,reviewIndex,reviewKey,resource,milestonePage,milestoneTab,ticketFilters,milestoneListFilters,dependencyFocus,dependencyFrom};}
function writeRoute(mode='push'){
  droppedFilters=[];
  if(!resource)milestonePage='';
  const depth=mode==='replace'&&milestonePage?history.state?.milestoneDepth:0;
  WorkbenchNavigation.commit(history,routeState(),mode,location.pathname);
  if(depth)markHistory({milestoneDepth:depth});
  resourceHistory=Boolean(resource);
}
function closeOpenResource(){const wasRestoring=restoringLocation;restoringLocation=true;for(const id of ['task-dialog','document-dialog']){const dialog=$('#'+id);if(dialog.open)dialog.close();}detail=null;currentDocument=null;restoringLocation=wasRestoring;}
function applyLocation(){const route=WorkbenchNavigation.parse(location.href);audit.state.type=route.auditType||'';view=route.view==='memories'?'documents':route.view;selected=route.project||null;tab=route.status;taskSort=route.taskSort||'';taskDirection=route.taskDirection||'';milestoneFilter=route.milestone;workType=route.workType;droppedFilters=route.droppedFilters||[];search=route.query;documentTab=route.documentStatus;documentRevision=route.documentRevision;reviewFilter=route.reviewFilter||'all';reviewIndex=route.reviewIndex||0;reviewKey=route.reviewKey||'';docKind=route.view==='memories'?'memory':'';resource=route.resource;milestonePage=route.milestonePage||'';milestoneTab=route.milestoneTab||'overview';ticketFilters=route.ticketFilters||noTicketFilters;milestoneListFilters=route.milestoneListFilters||noMilestoneListFilters;dependencyFocus=route.dependencyFocus||'';dependencyFrom=route.dependencyFrom||'';missingRow='';resourceHistory=Boolean(history.state?.workbenchResource);projectSort=route.sort||(validProjectSorts.has(storage.getItem('workbench-project-sort'))?storage.getItem('workbench-project-sort'):'updated');storage.setItem('workbench-project-sort',projectSort);updateProjectSortUI();$('#search').value=search;$('#work-type-filter').value=workType;restoringLocation=true;closeOpenResource();restoringLocation=false;pendingPlace=history.state?.place||null;load(true).then(()=>openRouteResource()).catch(error=>toast(error.message));}
async function openRouteResource(){if(!resource)return;const id=resource;if(id.startsWith('DOC-'))await openDocument(id,{writeHistory:false});else if(WorkbenchNavigation.isMilestone(id)){if(!milestonePage)await openMilestone(id,'replace');}else await openTask(id,{writeHistory:false});}
window.addEventListener('popstate',()=>{
  const open=['task-dialog','document-dialog'].map(id=>$('#'+id)).filter(dialog=>dialog.open);
  if(open.every(WorkbenchDialogs.mayClose))applyLocation();
  else writeRoute('push');
});
window.addEventListener('hashchange',()=>{if(WorkbenchNavigation.parse(location.href).resource!==resource)applyLocation();});
function resourceHref(id){return WorkbenchNavigation.build({...routeState(),resource:id},location.pathname);}
function leaveResourceRoute(){if(resourceHistory){resourceHistory=false;history.back();return;}resource=milestonePage;writeRoute('replace');}
function markHistory(extra){history.replaceState({...history.state,...extra},'');}
function restoreHistoryPlace(){
  const place=pendingPlace;
  pendingPlace=null;
  window.scrollTo(0,place.scrollY||0);
  const key=CSS.escape(place.focus||'');
  const target=$(`#task-list a[data-ticket="${key}"],#task-list [data-milestone-id="${key}"]`);
  if(target||!milestonePage){target?.focus({preventScroll:true});return;}
  missingRow=place.focus;
  render();
  $('#milestone-panel')?.focus({preventScroll:true});
}
function navigateView(next){view=next==='memories'?'documents':next;if(next==='memories')docKind='memory';else if(next!=='documents')docKind='';if(next==='reviews'){reviewIndex=0;reviewKey='';}resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));}
function waitingPanel(wait){
  const box=el('section',undefined,'detail-section');
  const due=new Date(wait.check_after*1000).toLocaleString();
  box.append(el('h3','Waiting for results'),el('p',`Check after ${due}: read ${wait.metric}`,'prose'),el('p',wait.reason,'muted'));
  if(wait.closes_when)box.append(el('p','Closes when: '+wait.closes_when,'muted'));
  return box;
}
function dot(state){const node=el('span','','status-dot '+state);node.title=names[state]||state;return node;}
async function updateActionsCount(){
  const count=$('#actions-count');
  try{
    const result=await api('/your-actions');
    count.textContent=String(result.count);
  }catch{
    count.textContent='';
  }
}
function hideChromeForActions(){
  ['#new-task','.kind-filter','.toolbar','.list-footer','#tabs'].forEach(selector=>{
    $(selector).hidden=true;
  });
}
function empty(title,text){const box=el('div',undefined,'empty');box.append(el('div','▤','empty-icon'),el('h3',title),el('p',text));return box;}
async function fetchMilestonePage(id){
  try{
    return await api('/milestones/'+encodeURIComponent(id));
  }catch(error){
    if(error.status===404)return {id,missing:true};
    throw error;
  }
}
async function fetchMilestones(){
  const found=[];
  for(let offset=0;;offset+=500){
    const batch=(await api('/milestones?'+new URLSearchParams({limit:'500',offset:String(offset)}))).items;
    found.push(...batch);
    if(batch.length<500)return found;
  }
}
async function settleAll(requests){
  await Promise.allSettled(requests);
  return Promise.all(requests);
}
function drawingRoute(){return WorkbenchNavigation.build({...routeState(),resource:''},'/');}
function showUnavailable(error){
  tasks=[];
  documents=[];
  dashboardData=null;
  render();
  ['#stats','.table-head','.toolbar','.list-footer','#home-dashboard'].forEach(selector=>{
    $(selector).hidden=true;
  });
  $('#task-list').hidden=false;
  $('#task-list').replaceChildren(empty('This page could not load',error.message+'. Trying again every 15 seconds.'));
  $('#list-summary').textContent='';
}
async function load(reset=false){
  const sequence=++loadSequence;
  const optional=WorkbenchConnection.createOptionalReads();
  try{
    const drawRest=await loadView(sequence,reset,optional);
    if(sequence===loadSequence&&drawRest){
      drawnRoute=drawingRoute();
      finishStart();
      await drawRest();
    }
  }catch(error){
    if(sequence!==loadSequence)return;
    refresher.remember(null);
    if(WorkbenchNavigation.unknownProject(selected,error,projects)){
      toast(`There is no project called “${selected}”. Showing all projects.`);
      selected=null;
      writeRoute('replace');
      await load(true);
      return;
    }
    showConnectionProblem(true,error.message);
    if(drawnRoute!==drawingRoute())showUnavailable(error);
    throw error;
  }
  if(sequence!==loadSequence)return;
  drawnRoute=drawingRoute();
  finishStart();
  if(pendingPlace)restoreHistoryPlace();
  const missing=optional.firstFailure();
  if(missing){
    refresher.remember(null);
    throw Error('Some of this page could not load: '+missing.message);
  }
  showConnectionProblem(false);
}
async function dropMissingMilestone(sequence){
  const found=await fetchMilestonePage(milestoneFilter);
  if(sequence!==loadSequence||!found.missing)return;
  droppedFilters=[...droppedFilters,{name:'milestone',value:milestoneFilter}];
  milestoneFilter='';
}
async function loadView(sequence,reset,optional){
  const seenMarker=(await api('/change-marker')).marker;
  if(reset){page=0;audit.reset();}
  updateReviewBadge();
  updateActionsCount();
  if(view==='audit'&&!audit.state.items.length){const result=await api('/audit?'+audit.query());if(sequence!==loadSequence)return;audit.receive(result);}
  if(view==='tasks'&&milestoneFilter)await dropMissingMilestone(sequence);
  if(sequence!==loadSequence)return;
  const query=new URLSearchParams({limit:String((page+1)*100)});
  if(selected)query.set('project_id',selected);
  if(search)query.set('q',search);
  if(workType)query.set('work_type',workType);
  if(view==='tasks'&&milestoneFilter)query.set('milestone_id',milestoneFilter);
  if(view==='tasks'){query.set('status',tab==='attention'?'review':tab);const order=taskOrder();if(order.column){query.set('sort_by',order.column);query.set('sort_direction',order.direction);}}
  const countQuery=new URLSearchParams(query);countQuery.delete('limit');countQuery.delete('offset');countQuery.delete('status');
  const dashboardQuery=new URLSearchParams({tz:String(-new Date().getTimezoneOffset())});
  if(selected)dashboardQuery.set('project_id',selected);
  const dashboardRequest=view==='tasks'?optional.read(api('/dashboard?'+dashboardQuery),null):Promise.resolve(null);
  const projectsRequest=optional.read(api('/projects').then(found=>{projects=found.items;return found;}),{items:projects});
  const countsRequest=optional.read(api('/task-counts?'+countQuery),{});
  const [p,t,counts,reviews]=await settleAll([projectsRequest,WorkbenchTaskGroups.fetchPage(api,droppedFilters.length?'':view,query,(page+1)*100),countsRequest,view==='reviews'?api('/reviews'+(selected?'?'+new URLSearchParams({project_id:selected}):'')):Promise.resolve(null)]);
  if(sequence!==loadSequence)return;
  taskCounts=counts.counts||{};
  if(view!=='tasks'||dashboardData?.project_id!==(selected||null))dashboardData=null;
  projects=p.items;tasks=t.items;
  reviewItems=reviews?.items||[];
  reviewAutoDone=reviews?.recently_auto_done||[];
  reviewClosedOnDone=reviews?.closed_on_your_done||[];
  reviewWaiting=reviews?.waiting||[];
  reviewLoad=reviews?.review_load||null;
  if(view==='actions')yourActions=await api('/your-actions'+(selected?'?'+new URLSearchParams({project_id:selected}):''));
  reviewTasks=(view==='tasks'&&(tab==='review'||tab==='attention'))?tasks:[];
  const finishedQuery=selected?'?'+new URLSearchParams({project_id:selected}):'';
  const showFinished=view==='tasks'&&tab==='blocked'&&!search&&!droppedFilters.length;
  finishedTasks=showFinished?(await api('/tasks/probably-finished'+finishedQuery)).items:[];
  const milestonesRequest=fetchMilestones();
  const lateMilestones=view==='milestones'?milestonesRequest:optional.read(milestonesRequest,milestones);
  if(view==='milestones')milestones=await milestonesRequest;
  if(view==='milestones'&&milestonePage)currentMilestone=await fetchMilestonePage(milestonePage);
  if(view==='documents'){if(documentTab!=='all')query.set('status',documentTab);if(docKind)query.set('kind',docKind);documents=droppedFilters.length?[]:(await api('/documents?'+query)).items;}
  if(view==='artifacts')artifacts=(await api('/artifacts?'+query)).items;
  if(view==='schedules'){const schedQuery=new URLSearchParams({limit:'500'});if(selected)schedQuery.set('project_id',selected);if(search)schedQuery.set('q',search);schedules=(await api('/schedules?'+schedQuery)).items;}
  if(view==='tokens')tokenStatus=await WorkbenchTokenStatus.fetchStatus(api);
  if(view==='stats'){const statsQuery=new URLSearchParams();if(selected)statsQuery.set('project_id',selected);statsData=await api('/stats'+(statsQuery.toString()?'?'+statsQuery:''));}
  if(sequence!==loadSequence)return;
  const listFirst=view==='tasks'&&!milestoneFilter&&WorkbenchNavigation.pageTab(selected,homeTab,projectTabs)==='tasks';
  const takeRest=async()=>{
    const [dash,found]=await settleAll([dashboardRequest,lateMilestones]);
    if(sequence!==loadSequence)return false;
    dashboardData=dash;
    milestones=found;
    return true;
  };
  if(!listFirst&&!await takeRest())return;
  more=view==='tasks'?t.more:(view==='schedules'||view==='stats'||view==='tokens')?false:(view==='documents'?documents:view==='artifacts'?artifacts:view==='milestones'?milestones:view==='tasks'&&(tab==='review'||tab==='attention')?reviewTasks:tasks).length===(page+1)*100;render();
  if(!listFirst){
    refresher.remember(seenMarker);
    return;
  }
  return async()=>{
    if(!await takeRest())return;
    render();
    refresher.remember(seenMarker);
  };
}
function taskOrder(){return {column:taskSort||(tab==='done'?'completed':''),direction:taskDirection||(taskSort&& !['updated','completed'].includes(taskSort)?'asc':'desc')};}
function changeTaskTab(next){tab=next;taskSort='';taskDirection='';resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));}
function renderTaskHeaders(){
  const head=$('.table-head'),order=taskOrder();head.replaceChildren();head.setAttribute('aria-label','Sort tasks by column');
  const dateColumn=tab==='done'?'completed':'updated';
  [['task','Task'],['priority','Priority'],['agent','Agent'],[dateColumn,tab==='done'?'Completed':'Updated']].forEach(([column,label])=>{
    const active=order.column===column,wrap=el('span'),button=el('button',label+(active?(order.direction==='asc'?' ↑':' ↓'):' ↕'),'task-sort-button');button.type='button';button.dataset.sort=column;button.setAttribute('aria-pressed',String(active));button.setAttribute('aria-label',`${label}${active?', sorted '+(order.direction==='asc'?'ascending':'descending'):''}. Sort ${active&&order.direction==='asc'?'descending':'ascending'}`);
    button.onclick=async()=>{taskSort=column;taskDirection=active&&order.direction==='asc'?'desc':'asc';resource='';writeRoute('push');try{await load(true);$(`.task-sort-button[data-sort="${column}"]`)?.focus();}catch(error){toast(error.message);}};wrap.append(button);head.append(wrap);
  });
}
const {taskRow}=WorkbenchTaskRow.create({document,el,dot,date,time,labels:WorkbenchLabels,blockers:WorkbenchBlockers,recovery:WorkbenchRecovery,
  openTask,taskHref:resourceHref,isDoneTab:()=>tab==='done',findProject:id=>projects.find(item=>item.id===id)});
function projectTimestamp(project){const raw=project.last_activity_at??project.updated_at;if(raw===null||raw===undefined||raw==='')return null;const value=Number(raw);return Number.isFinite(value)&&value>0?value:null;}
function projectCreatedTimestamp(project){if(project.created_at===null||project.created_at===undefined||project.created_at==='')return null;const value=Number(project.created_at);return Number.isFinite(value)&&value>0?value:null;}
function projectAgeSeconds(project){const timestamp=projectTimestamp(project);return timestamp===null?Infinity:Math.max(0,Date.now()/1000-timestamp);}
function projectAgeLabel(project){const age=projectAgeSeconds(project);if(!Number.isFinite(age))return 'never';if(age<60)return 'just now';if(age<3600)return `${Math.floor(age/60)}m`;if(age<86400)return `${Math.floor(age/3600)}h`;if(age<7*86400)return `${Math.floor(age/86400)}d`;if(age<30*86400)return `${Math.floor(age/(7*86400))}w`;if(age<183*86400)return `${Math.floor(age/(30*86400))}mo`;return '6mo+';}
function statusLabel(status){return status==='paused'?'Paused':'Archived';}
function projectStatusBanner(project){
  const reason=project.status_reason?' '+project.status_reason:'';
  const resume=project.resume_on?' Resumes '+project.resume_on+'.':'';
  const banner=el('p',`${statusLabel(project.status)}: agents and dispatch skip this project.${reason}${resume}`,'project-status-banner');
  banner.setAttribute('role','status');
  return banner;
}
async function toggleProjectPause(button){
  const project=projects.find(p=>p.id===selected);
  if(!project)return;
  const pausing=project.status!=='paused';
  const reason=pausing?prompt('Why pause this project? Agents will see this.',''):'';
  if(reason===null)return;
  button.disabled=true;
  try{
    await api('/projects/'+encodeURIComponent(project.id),'PATCH',pausing?{status:'paused',status_reason:reason}:{status:'active'});
    await load(true);
    toast(pausing?'Project paused.':'Project resumed.');
  }catch(error){toast(error.message);}
  finally{button.disabled=false;}
}
const openProjectGroups=new Set();
function appendProjectList(parent,items){
  WorkbenchProjectList.render(parent,items,{el,row:projectNavRow,
    isOpen:group=>openProjectGroups.has(group.status)||group.items.some(p=>p.id===selected),
    setOpen:(status,open)=>openProjectGroups[open?'add':'delete'](status)});
}
function projectNavRow(p){
    const button=el('button',undefined,'nav-item'+(selected===p.id?' active':''));
    button.append(el('span','','project-mark'),el('span',p.name,'project-nav-name'));
    if(projectSort==='updated')button.append(el('span',projectAgeLabel(p),'project-age'));
    else if(projectSort==='active')button.append(el('span',`${p.active_tasks??0} active`,'project-age'));
    else if(projectSort==='created'&&p.created_at)button.append(el('span',date(p.created_at),'project-age'));
    button.style.setProperty('--project-color',colors[projects.indexOf(p)%colors.length]);
    button.onclick=()=>{selected=p.id;milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';recordOmniboxRecent({id:'project:'+p.id,kind:'Project',code:p.id,title:p.name,status:'Project',context:p.description||p.repo_url||'Project workspace',targetType:'project',targetId:p.id});writeRoute('push');closeOpenResource();load(true).catch(error=>toast(error.message));};
    return button;
}
function updateProjectSortUI(){
  const btn=$('#project-sort'),hint=$('#project-sort-hint');
  if(!btn||!hint)return;
  WorkbenchProjectList.showSort(btn,hint,projectSort);
  btn.dataset.sort=projectSort;
  btn.classList.toggle('active',projectSort!=='updated');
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
function renderHomeTabs(){
  const onTasks=view==='tasks';
  const current=WorkbenchNavigation.pageTab(selected,homeTab,projectTabs);
  $('.content').dataset.homeTab=onTasks?current:'';
  $('#home-tabs').hidden=!onTasks;
  $('#home-tabs').setAttribute('aria-label',selected?'Project':'Homepage');
  [['stats',$('#home-tab-stats')],['tasks',$('#home-tab-tasks')]].forEach(([name,button])=>{
    button.classList.toggle('active',current===name);
    button.setAttribute('aria-selected',String(current===name));
  });
}
function chooseHomeTab(next){
  if(selected)projectTabs[selected]=next;
  else{
    homeTab=next;
    storage.setItem('workbench-home-tab',next);
  }
  renderHomeTabs();
}
function renderHomeDashboard(){
  const home=$('#home-dashboard');
  home.hidden=!dashboardData;
  if(!dashboardData)return;
  const nameOf=id=>projects.find(p=>p.id===id)?.name||id;
  home.innerHTML=WorkbenchDashboard.render(dashboardData,nameOf);
}
function render(){WorkbenchRefresh.keepingPlace(document,drawPage);}
function drawPage(){
  const project=projects.find(p=>p.id===selected);
  $('#home-dashboard').hidden=true;
  $('.content').toggleAttribute('data-milestone-page',view==='milestones'&&Boolean(milestonePage));
  $('#load-more').hidden=true;
  renderHomeTabs();
  $('#audit-view').classList.toggle('active',view==='audit');$('#audit-view').removeAttribute('aria-current');$('#review-view').classList.toggle('active',view==='reviews');$('#stats-view-link')?.classList.toggle('active',view==='stats');$('#stats-view-link')?.removeAttribute('aria-current');
  $('#tokens-view-link').classList.toggle('active',view==='tokens');
  $('#tokens-view-link').removeAttribute('aria-current');
  const plainView=['audit','reviews','stats','tokens'].includes(view);
  $('#new-task').hidden=plainView;
  $('.kind-filter').hidden=plainView;
  $('.toolbar').hidden=plainView;
  $('.list-footer').hidden=plainView;
  $('#boardroom-view').classList.toggle('active',view==='boardroom');
  $('#tasks-view').classList.toggle('active',view==='tasks');$('#milestones-view').classList.toggle('active',view==='milestones');$('#schedules-view')?.classList.toggle('active',view==='schedules');
  $('#milestone-task-filter').hidden=view!=='tasks';updateFilterDropdownUI();$('#documents-view').classList.toggle('active',view==='documents'&&!docKind);$('#memories-view').classList.toggle('active',view==='documents'&&docKind==='memory');$('#artifacts-view').classList.toggle('active',view==='artifacts');
  $('#new-task').textContent=view==='milestones'?'+ New milestone':view==='schedules'?'+ New schedule':view==='artifacts'?'+ Save artifact':view==='documents'?(docKind==='memory'?'+ New memory':'+ New document'):'+ New task';
  $('#stats').hidden=view!=='tasks';$('#tabs').hidden=view==='tasks';$('.table-head').hidden=view!=='tasks';$('#review-controls').hidden=view!=='reviews';$('#milestone-task-filter').hidden=view!=='tasks';
  $('#breadcrumb-project').textContent=project?.name||'All projects';
  $('#actions-view').classList.toggle('active',view==='actions');
  if(view==='actions')hideChromeForActions();
  const titleText=view==='reviews'?'Review queue':view==='actions'?'Your actions':(project?.name||(view==='milestones'?'Milestones':view==='schedules'?'Schedules':view==='stats'?'Stats':view==='artifacts'?'Artifacts':view==='documents'?(docKind==='memory'?'Project memories':'Documents & reviews'):'Dashboard'));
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
  appendProjectList(nav,orderedProjects);
  updateProjectSortUI();
  const editProjectBtn=$('#edit-project');if(editProjectBtn)editProjectBtn.hidden=!project;
  const pauseBtn=$('#toggle-project-pause');
  if(pauseBtn){
    pauseBtn.hidden=!project||project.status==='archived';
    pauseBtn.textContent=project?.status==='paused'?'Resume project':'Pause project';
  }
  const context=$('#project-context');context.hidden=!project;
  if(project){
    context.replaceChildren();
    if(project.status&&project.status!=='active')context.append(projectStatusBanner(project));
    const details=el('details',undefined,'agent-project-details');
    const summary=el('summary','Technical details & repository','project-tech-summary');
    const body=el('div',undefined,'project-tech-body');
    const locations=el('div',undefined,'project-context-locations');
    if(project.repo_url){
      const top=el('div',undefined,'project-context-top'),repo=el('a',project.repo_url,'project-context-repo');
      repo.href=WorkbenchLinks.repoWebUrl(project.repo_url)||'#';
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
  if(view==='audit'){$('#audit-view').setAttribute('aria-current','page');$('#page-title')?.replaceChildren(document.createTextNode('Audit log'),el('span','.','title-dot'));audit.render();return;}
  if(view==='stats'){$('#stats-view-link')?.setAttribute('aria-current','page');$('#page-title')?.replaceChildren(document.createTextNode(project?`${project.name} · Stats`:'Workspace stats'),el('span','.','title-dot'));renderStatsDashboard();return;}
  if(view==='tokens'){renderTokenStatus();return;}
  if(view==='reviews'){renderReviewQueue();return;}
  if(view==='actions'){
    renderYourActions();
    return;
  }
  if(view==='milestones'&&milestonePage){renderMilestonePage();return;}
  if(view==='milestones'){renderMilestoneList();return;}
  if(view==='schedules'){renderScheduleList();return;}
  if(view==='boardroom'){
    renderBoardroomView();
    return;
  }
  if(view==='documents'){renderDocumentList();return;}
  if(view==='artifacts'){renderArtifactList();return;}
  renderHomeDashboard();
  const stats=$('#stats');stats.replaceChildren();
  const totalTasks=Object.values(taskCounts).reduce((sum,c)=>sum+c,0);
  [['All','all','All tasks'],['Needs spec','needs_spec','What to build or what done looks like is unclear'],['Ready','ready','Available for agents'],['In progress','in_progress','Work in motion'],['Blocked','blocked','Waiting on tasks or prerequisites'],['Needs attention (reviews)','review','Waiting for your review'],['Completed','done','Done']].forEach(([name,state,tooltip])=>{const count=state==='all'?totalTasks:(taskCounts[state]||0),active=tab===state||(state==='review'&&tab==='attention');const box=el('button',undefined,'stat'+(active?' active':''));box.type='button';box.dataset.state=state;box.setAttribute('aria-pressed',String(active));box.setAttribute('aria-label',`${name}: ${count} tasks`);box.title=tooltip;const label=el('div',undefined,'stat-label');label.append(dot(state),el('span',name,'stat-name'));box.append(label,el('span',String(count),'stat-value'));box.onclick=()=>{changeTaskTab(state);$('#task-list')?.scrollIntoView({block:'nearest'});};stats.append(box);});
  const tabs=$('#tabs');tabs.replaceChildren();
  const filtered=(tab==='review'||tab==='attention')?reviewTasks:tasks.filter(t=>tab==='active'?!['done','cancelled'].includes(t.status):tab==='all'||t.status===tab);
  const list=$('#task-list');list.replaceChildren();
  renderTaskHeaders();
  if(taskSort||tab==='done')filtered.forEach(task=>list.append(taskRow(task)));
  else if(tab==='blocked'){
    list.append(...WorkbenchBlockedSections.render({el,dot,names,taskRow,nowSeconds:Date.now()/1000},filtered));
    list.append(...WorkbenchBlockedSections.renderFinished({el,dot,names},finishedTasks));
  }
  else ['in_progress','waiting_for_results','ready','blocked','review','needs_spec','done','cancelled'].forEach(state=>{
    const rows=filtered.filter(t=>t.status===state);if(!rows.length)return;
    const heading=el('div',undefined,'group-title');heading.append(dot(state),document.createTextNode(state==='review'?'Needs attention (reviews)':names[state]),el('span',String(WorkbenchTaskGroups.headingCount(state,rows,taskCounts)),'count'));list.append(heading);
    rows.forEach(task=>list.append(taskRow(task)));
  });
  if(droppedFilters.length)list.append(empty('Nothing to show',WorkbenchNavigation.droppedNote(droppedFilters)));
  else if(!filtered.length&&!(tab==='blocked'&&finishedTasks.length)){const emptyCopy=tab==='blocked'?['No blocked tasks','Tasks waiting on another task or prerequisite will appear here.']:tab==='review'||tab==='attention'?['Nothing awaiting your review','When an agent submits work for review, it will appear here.']:['Room for your next idea','Create a task, give it context, and let an agent take it from here.'];list.append(empty(search?'No matching tasks':emptyCopy[0],search?'Try another search or project.':emptyCopy[1]));}
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${filtered.length} tasks shown${more?' · Load more for remaining tasks':''}${search?' · Search results':''}`;
}
async function openTask(id,{writeHistory=true}={}){
  try{const dialog=$('#task-dialog'),previousId=detail?.id;if(writeHistory&&resource!==id){resource=id;writeRoute('push');}else resource=id;
    const found=await api('/tasks/'+encodeURIComponent(id)+'?events=full');
    if(resource!==id)return;
    detail=found;
    const opening=!dialog.open;
    if(opening)openerPlace=WorkbenchRefresh.capturePlace(document);
    const statusLabel=detail.status==='cancelled'?cancellationLabel(detail):(names[detail.status]||detail.status);recordOmniboxRecent({id:'task:'+detail.id,kind:'Ticket',code:detail.id,title:detail.title,status:statusLabel,context:`${detail.project_id} · ${priorities[detail.priority]||'P2'} · ${statusLabel}`,targetType:'task',targetId:detail.id});if(opening||previousId!==detail.id)detailTab='overview';replyTo=null;renderDetail();if(opening)dialog.showModal();if(opening||previousId!==detail.id){dialog.scrollTop=0;$('#task-dialog-title').focus({preventScroll:true});}}catch(error){toast(error.message);}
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
        detail=await api('/tasks/'+encodeURIComponent(task.id)+'?events=full');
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
function commentSender(task){
  const path='/tasks/'+task.id;
  const lastSeen=Math.max(0,...task.events.map(event=>event.id));
  return WorkbenchConnection.createOnceSender({
    send:text=>api(path+'/comments','POST',{body:text,reply_to:replyTo}),
    findSaved:async text=>{
      const latest=await api(path+'?events=full');
      return latest.events.find(event=>event.id>lastSeen&&event.kind==='comment'&&event.body.trim()===text.trim());
    }
  });
}
function decisionsPanel(task){
  if(!task.decisions||task.decisions.length===0){
    return null;
  }
  const box=el('section',undefined,'detail-section decisions-panel');
  box.append(el('h3',"Kevin's decisions"));
  task.decisions.forEach(decision=>{
    const line=el('div',decision.what+' → '+decision.outcome,'decision-entry');
    const by=el('div',decision.created_by+' · '+time(decision.created_at),'activity-note');
    box.append(line,by);
  });
  return box;
}

function renderDetail(){
  const task=detail,modalRoot=$('#task-detail');modalRoot.replaceChildren();
  const heading=el('div',undefined,'dialog-heading task-modal-heading');heading.append(el('span',task.project.name+' / '+task.id,'eyebrow'));const controls=el('div',undefined,'task-modal-controls');const open=el('a','Open in new tab ↗','secondary');open.href=WorkbenchNavigation.build({...routeState(),resource:task.id},location.pathname);open.target='_blank';open.rel='noopener';const close=el('button','×','icon-button');close.setAttribute('aria-label','Close task');close.onclick=()=>WorkbenchDialogs.requestClose($('#task-dialog'));controls.append(open,close);heading.append(controls);const title=el('h2',task.title,'detail-title');title.id='task-dialog-title';title.tabIndex=-1;modalRoot.append(heading,title);
  const meta=el('div',undefined,'detail-meta');const status=el('span',undefined,'pill'+(task.status==='cancelled'?' cancellation-pill '+(task.cancellation?.resolution||'cancelled'):''));status.append(dot(task.status),document.createTextNode(task.status==='cancelled'?cancellationLabel(task):names[task.status]));meta.append(el('span',workTypes[task.work_type||'planned'],'pill'),status,priorityActions(task));
  if(task.complexity!==null&&task.complexity!==undefined)meta.append(el('span',`[C: ${task.complexity}]`,'pill complexity-pill'));
  const blockerBadges=WorkbenchBlockers.badges(document,task,id=>openTask(id),{compact:false,buildHref:id=>WorkbenchNavigation.build({...routeState(),resource:id},location.pathname)});if(blockerBadges)meta.append(blockerBadges);
  task.labels.forEach(label=>meta.append(el('span',label,'pill')));modalRoot.append(meta);
  const decisions=decisionsPanel(task);
  if(decisions){
    modalRoot.append(decisions);
  }
  const cancelBox=cancellationPanel(task);if(cancelBox)modalRoot.append(cancelBox);
  const blockedPanel=WorkbenchBlockers.panel(document,task,()=>renderEdit(),id=>openTask(id));if(blockedPanel)modalRoot.append(blockedPanel);
  if(task.status==='waiting_for_results'&&task.waiting)modalRoot.append(waitingPanel(task.waiting));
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
  const recoveryPanel=WorkbenchRecovery.panel(document,task);if(recoveryPanel)root.append(recoveryPanel);if(task.dispatch_hold)root.append(section('Dispatch hold',`${task.dispatch_hold.reason}. ${task.dispatch_hold.remedy}.`));if(task.effective_category)root.append(section('Work category',categoryNote(task)));
  root.append(taskHierarchy(task));
  root.append(section('Description',task.description),section('Acceptance criteria',task.acceptance));
  if(task.depends_on.length){const box=section('Dependencies','');const content=$('.prose',box);content.replaceChildren();task.depends_on.forEach(id=>{const button=el('button',id+(task.blocked_by.includes(id)?' · unfinished':' · done'),'secondary');button.onclick=()=>openTask(id);content.append(button,document.createTextNode(' '));});root.append(box);}
  if(task.result){const result=section('Result & evidence','');result.id='task-result';$('.prose',result).replaceChildren(markdown(task.result));root.append(result);}
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Edit task','secondary');const editLock=WorkbenchEditLock.apply(document,edit,task);edit.onclick=()=>renderEdit();actions.append(edit);if(task.status==='needs_spec'){const ready=el('button','Make ready for agents ↗','primary');ready.onclick=async()=>{try{await api('/tasks/'+task.id,'PATCH',{version:task.version,status:'ready'});await openTask(task.id);await load();}catch(e){toast(e.message);}};actions.append(ready);}root.append(actions);if(editLock)root.append(editLock);
  const closeDone=WorkbenchCloseDone.form(document,task,closeAsDone);
  if(closeDone)root.append(closeDone);
  root.append(taskDocuments(task));
  const activity=el('section',undefined,'detail-section');activity.append(el('h3','Conversation & activity'));
  task.events.forEach(event=>{const entry=el('div',undefined,'event '+event.kind);const header=el('div',undefined,'event-header');header.append(el('span',event.actor+(event.reply_to?' · reply to #'+event.reply_to:'')),el('span',time(event.created_at)));entry.append(header);if(event.kind==='comment'){entry.append(el('div',event.body,'prose'));const reply=el('button','Reply','reply-link');reply.setAttribute('aria-label',`Reply to ${event.actor}, comment #${event.id}`);reply.onclick=()=>{replyTo=event.id;$('#reply-context').hidden=false;$('#reply-context').textContent='Replying to '+event.actor+' · #'+event.id+' (click to cancel)';$('#comment-body').focus();};entry.append(reply);}else{let text=event.kind.replaceAll('_',' ');try{const change=JSON.parse(event.body);text+=' · '+Object.entries(change).map(([key,value])=>formatEventChange(key,value)).join(' · ');}catch{if(event.body!==event.kind)text+=' · '+event.body;}entry.append(el('div',text,'activity-note'));}activity.append(entry);});
  const postComment=commentSender(task);
  const form=el('form');const reply=el('button','','reply-context');reply.id='reply-context';reply.type='button';reply.hidden=true;reply.onclick=()=>{replyTo=null;reply.hidden=true;input.focus();};const input=el('textarea');input.id='comment-body';input.rows=3;input.placeholder='Add context, ask an agent, or leave a handoff…';input.required=true;input.setAttribute('aria-label','Comment');const submit=el('button','Post comment ↗','primary');submit.type='submit';form.append(reply,input,el('div',undefined,'form-actions'));$('.form-actions',form).append(submit);form.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await postComment(input.value);await openTask(task.id);}catch(error){toast(error.message);submit.disabled=false;}};activity.append(form);root.append(activity);

  if(task.claim_active)techPanel.append(section('Agent',`${task.claim_owner} · Lease ends ${time(task.claim_until)}`));
  else if(task.claim_owner)techPanel.append(task.status==='done'?section('Last assigned agent',task.claim_owner):section('Expired claim',`${task.claim_owner} has stopped renewing. An agent can reclaim this task.`));
  else techPanel.append(section('Agent','Unassigned — no active agent claim'));
  if(task.delivery_receipt){
    const receipt=task.delivery_receipt,box=el('details',undefined,'detail-section delivery-receipt');box.open=true;box.append(el('summary','Delivery & Release · '+receipt.health_status));
    const lines=el('dl',undefined,'delivery-receipt-grid');[['Commit',receipt.commit_sha],['Branch',receipt.branch],['Worktree',receipt.worktree],['Keg job',receipt.keg_job_id],['Release',receipt.release_id],['Health',receipt.health_status],['Summary',receipt.summary],['Evidence',receipt.evidence]].filter(([,v])=>v).forEach(([label,value])=>lines.append(el('dt',label),el('dd',value)));
    const commitLink=WorkbenchLinks.commitUrl(task.project.repo_url,receipt.commit_sha);if(commitLink){const link=el('a','View commit ↗');link.href=commitLink;link.target='_blank';link.rel='noreferrer';lines.append(el('dt',''),el('dd').appendChild(link).parentElement);}
    if(receipt.live_url){const link=el('a','Open live release ↗');link.href=receipt.live_url;link.target='_blank';link.rel='noreferrer';lines.append(el('dt','Live URL'),el('dd').appendChild(link).parentElement);}
    box.append(lines);techPanel.append(box);
  }
  const execBox=agentExecution(task);execBox.open=true;techPanel.append(execBox);
  const sysBox=el('section',undefined,'detail-section technical-metadata');sysBox.append(el('h3','Repository & system metadata'));
  const sysGrid=el('dl',undefined,'agent-execution-grid');
  sysGrid.append(el('dt','Task ID'),el('dd',task.id),el('dt','Project'),el('dd',`${task.project.name} (${task.project_id})`),el('dt','Version'),el('dd',`v${task.version}`),el('dt','Created'),el('dd',`${time(task.created_at)} by ${task.created_by}`),el('dt','Updated'),el('dd',time(task.updated_at)));
  if(task.project.repo_url){
    const repoLink=el('a',task.project.repo_url,'project-context-repo');
    repoLink.href=WorkbenchLinks.repoWebUrl(task.project.repo_url)||'#';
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
const {field,blockerFields,readBlocker,cancellationFields,readCancellation}=WorkbenchTaskForms.create({el,labels:WorkbenchLabels,blockers:WorkbenchBlockers});
async function closeAsDone(change){
  const key=detail.id;
  try{
    await api('/tasks/'+key,'PATCH',change);
    toast('Ticket closed as done.');
    await openTask(key);
    await load();
  }catch(error){
    toast(error.message);
  }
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
  const task=detail,root=$('#task-detail');root.replaceChildren();const head=el('div',undefined,'dialog-heading');const title=el('h2','Edit '+task.id);title.id='task-dialog-title';head.append(title);const cancel=el('button','Cancel','text-button');cancel.onclick=renderDetail;head.append(cancel);root.append(head);const form=el('form',undefined,'edit-form');field(form,'Title','title',task.title).required=true;const kind=field(form,'Work type','work_type','','select');Object.entries(workTypes).forEach(([key,name])=>{const option=el('option',name);option.value=key;kind.append(option);});kind.value=task.work_type||'planned';const category=field(form,'Work category','work_category','','select');[['','Inherit from milestone or project'],...Object.entries(workCategories)].forEach(([key,name])=>{const option=el('option',name);option.value=key;category.append(option);});category.value=task.work_category||'';field(form,'Parent ticket (optional)','parent_id',task.parent_id||'');const milestoneSelect=field(form,'Milestone (optional)','milestone_id','','select');fillMilestoneOptions(milestoneSelect,task.project_id,task.milestone_id);field(form,'Description','description',task.description,'textarea');field(form,'Acceptance criteria','acceptance',task.acceptance,'textarea');const state=field(form,'Status','status','','select');states.filter(s=>s!=='in_progress'&&(s!=='waiting_for_results'||task.status===s)).forEach(s=>{const option=el('option',names[s]);option.value=s;state.append(option);});state.value=task.status==='in_progress'?'ready':task.status;const priority=field(form,'Priority','priority','','select');priorities.forEach((name,i)=>{const option=el('option',name+' — '+priorityHelp[i]);option.value=i;priority.append(option);});priority.value=task.priority;const complexity=field(form,'Complexity (1–10, optional)','complexity',task.complexity??'');complexity.type='number';complexity.min='1';complexity.max='10';complexity.placeholder='1–10';field(form,'Dependencies (comma separated)','depends_on',task.depends_on.join(', '));field(form,'Labels (comma separated)','labels',task.labels.join(', '));field(form,'Result & evidence (required to mark done)','result',task.result,'textarea');const blockFields=blockerFields(form,state,task),cancelFields=cancellationFields(form,state,task);form.append(blockFields,cancelFields,modelSelectionFields(task));const button=el('button','Save changes ↗','primary');button.type='submit';form.append(button);form.onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(form));data.version=task.version;data.work_category=data.work_category||null;data.priority=Number(data.priority);if('complexity' in data)data.complexity=data.complexity.trim()===''?null:Number(data.complexity);data.depends_on=split(data.depends_on);data.labels=split(data.labels);readBlocker(form,data);readCancellation(form,data);readModelSelection(form,data);button.disabled=true;try{await api('/tasks/'+task.id,'PATCH',data);await openTask(task.id);await load();}catch(error){toast(error.message);button.disabled=false;}};root.append(form);
}
function split(value){return value.split(',').map(v=>v.trim()).filter(Boolean);}
function editProject(project){const form=$('#project-form');form.reset();form.dataset.id=project.id;$('h2',form).textContent='Edit project';for(const name of ['name','id','description','repo_url','instructions'])form.elements[name].value=project[name];form.elements.id.disabled=true;const [machine,path]=Object.entries(project.locations)[0]||['mac',''];form.elements.machine.value=machine;form.elements.path.value=path;form.dataset.locations=JSON.stringify(project.locations);$('.primary',form).textContent='Save project ↗';$('#project-dialog').showModal();}
const projectSortBtn=$('#project-sort');
if(projectSortBtn){
  projectSortBtn.onclick=()=>{
    projectSort=WorkbenchProjectList.nextSort(projectSort);
    storage.setItem('workbench-project-sort',projectSort);
    writeRoute('push');
    render();
  };
}
const allProjectsBtn=$('#all-projects');if(allProjectsBtn)allProjectsBtn.onclick=()=>{selected=null;milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));};
$('#review-badge').addEventListener('click',event=>{if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;event.preventDefault();selected=null;view='reviews';reviewFilter='all';reviewIndex=0;reviewKey='';navigateView('reviews');});
const pauseProjectBtn=$('#toggle-project-pause');
if(pauseProjectBtn)pauseProjectBtn.onclick=()=>toggleProjectPause(pauseProjectBtn);
const editProjectBtn=$('#edit-project');if(editProjectBtn)editProjectBtn.onclick=()=>{const project=projects.find(p=>p.id===selected);if(project)editProject(project);};
$('#new-task').onclick=()=>{if(view==='milestones'){editMilestone();return;}if(view==='schedules'){editSchedule();return;}if(view==='artifacts'){openArtifactForm();return;}if(view==='documents'){editDocument();return;}openTaskForm();};
document.querySelectorAll('.close-dialog').forEach(button=>button.onclick=()=>WorkbenchDialogs.requestClose(button.closest('dialog')));
$('#auth-button').onclick=async()=>{if($('#auth-button').dataset.signedIn){await api('/auth/logout','POST',{}).catch(error=>toast(error.message));await refreshAuth();return;}openLogin();};
$('#login-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;try{await api('/auth/login','POST',{password:form.elements.password.value});form.reset();$('#login-dialog').close();await refreshAuth();refreshWorkspace();toast('Signed in');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#create-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.project_id=form.elements.project_id.value;data.priority=Number(data.priority);if('complexity' in data)data.complexity=data.complexity.trim()===''?null:Number(data.complexity);data.labels=split(data.labels);data.depends_on=split(data.depends_on);readBlocker(form,data);
  data.idempotency_key=createKey+':'+data.project_id;
  try{
    const task=await api('/tasks','POST',data);
    $('#create-dialog').close();
    await load(true).catch(error=>showConnectionProblem(true,error.message));
    await openTask(task.id);
    const asTyped=task.title===data.title.trim()&&task.description.trim()===data.description.trim();
    toast(asTyped?'Task created.':'Your first try had already created this ticket. Add your later changes with Edit.');
  }catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#project-form').onsubmit=async e=>{e.preventDefault();const form=e.target,button=$('.primary',form);button.disabled=true;const data=Object.fromEntries(new FormData(form));data.locations={...JSON.parse(form.dataset.locations||'{}'),[data.machine]:data.path};delete data.machine;delete data.path;const id=form.dataset.id;try{const project=await api(id?'/projects/'+id:'/projects',id?'PATCH':'POST',data);selected=project.id;resource='';writeRoute('push');$('#project-dialog').close();await load(true);toast('Project saved.');}catch(error){toast(error.message);}finally{button.disabled=false;}};
$('#task-dialog').addEventListener('close',()=>{
  WorkbenchRefresh.returnToRow(document,openerPlace,detail?.id);
  openerPlace=null;
  if(restoringLocation)return;
  if(resource&&resource===detail?.id)leaveResourceRoute();
  refreshWorkspace();
});
document.querySelectorAll('dialog').forEach(WorkbenchDialogs.bindBackdropClose);
document.querySelectorAll('dialog:not(#omnibox-dialog):not(#login-dialog)').forEach(dialog=>WorkbenchDialogs.guardTypedText(dialog,message=>confirm(message)));
let searchTimer;
$('#search').value=search;
$('#search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{search=$('#search').value;resource='';writeRoute('replace');load(true).catch(e=>toast(e.message));},220);};
$('#load-more').onclick=()=>{page++;load().catch(e=>toast(e.message));};
function finishStart(){
  if(started)return;
  started=true;
  if(WorkbenchNavigation.opensAtList(location.href,initialNavigationType))focusTaskList();
  if(!new URLSearchParams(location.search).has('sort')&&projectSort==='name'){
    history.replaceState({workbenchResource:false},'',WorkbenchNavigation.build(routeState(),location.pathname));
    resourceHistory=false;
  }
  openRouteResource().catch(error=>toast(error.message));
}
$('#task-list').replaceChildren(empty('Loading…','Getting your work.'));
showWorkspace();
refreshAuth();
refreshWorkspace();

function renderDocumentList(){
  const tabs=$('#tabs');tabs.replaceChildren();
  [['in_review','Awaiting review'],['published','Published'],['changes_requested','Changes requested'],['draft','Drafts'],['approved','Approved'],['answered','Answered'],['all','All docs']].forEach(([key,name])=>{
    const button=el('button',name,'tab'+(documentTab===key?' active':''));button.onclick=()=>{documentTab=key;resource='';writeRoute('push');closeOpenResource();load(true).catch(e=>toast(e.message));};tabs.append(button);
  });
  const list=$('#task-list');list.replaceChildren();
  documents.forEach(doc=>{const row=el('button',undefined,'document-row');const main=el('div');main.append(el('div',doc.title,'document-title'),el('div',`${doc.task_id||doc.project_id} · ${doc.kind||workTypes[doc.work_type]||'Document'} · Revision ${doc.revision}`,'document-subtitle'));row.append(main,el('span',documentStates[doc.status],'document-status '+doc.status),el('span',date(doc.updated_at),'updated'));row.onclick=()=>openDocument(doc.id);list.append(row);});
  if(droppedFilters.length)list.append(empty('Nothing to show',WorkbenchNavigation.droppedNote(droppedFilters)));
  else if(!documents.length)list.append(empty('Nothing here yet',documentTab==='in_review'?'Documents submitted by your agents will appear here for your review.':'Documents stay attached to their tasks, with every revision and decision preserved.'));
  $('#load-more').hidden=!more;$('#list-summary').textContent=`${documents.length} documents shown${more?' · Load more available':''}`;
}
let reviewConfirmation='';const reviewContentCache=new Map();
async function reopenAutoDone(entry){
  try {
    await api('/tasks/'+encodeURIComponent(entry.task_id),'PATCH',{version:entry.version,status:'ready'});
    await load(true);
  } catch (e) {
    toast(e.message);
  }
}
function autoDoneRow(entry){
  const li=el('li');
  const open=el('button',`${entry.task_id} · ${entry.title}`,'text-button');
  open.onclick=()=>openTask(entry.task_id);
  const note=el('span',` ${entry.note} · ${time(entry.auto_done_at)} `,'muted');
  const reopen=el('button','Reopen','secondary');
  reopen.title='Send this task back to ready';
  reopen.dataset.place='reopen:'+entry.task_id;
  reopen.onclick=()=>reopenAutoDone(entry);
  li.append(open,note,reopen);
  return li;
}
async function reopenHandStep(entry){
  try {
    await api('/tasks/'+encodeURIComponent(entry.task_id)+'/reopen-hand-step','POST',{version:entry.version});
    await load(true);
  } catch (e) {
    toast(e.message);
  }
}
function closedOnDoneRow(entry){
  const li=el('li');
  const open=el('button',`${entry.task_id} · ${entry.title}`,'text-button');
  open.onclick=()=>openTask(entry.task_id);
  const said=` You wrote "${entry.words}". Not checked: ${entry.not_verified} · ${time(entry.closed_at)} `;
  const reopen=el('button','Not done','secondary');
  reopen.title='Put this task back on your list';
  reopen.dataset.place='reopen-step:'+entry.task_id;
  reopen.onclick=()=>reopenHandStep(entry);
  li.append(open,el('span',said,'muted'),reopen);
  return li;
}
function buildClosedOnDone(){
  if(!reviewClosedOnDone.length)return null;
  const section=el('section',undefined,'review-auto-done');
  section.setAttribute('aria-label','Closed on your done');
  section.append(el('h3','Closed on your done','review-section-title'));
  const ul=el('ul');
  reviewClosedOnDone.forEach(entry=>ul.append(closedOnDoneRow(entry)));
  section.append(ul);
  return section;
}
function buildWaiting(){
  if(!reviewWaiting.length)return null;
  const section=el('details',undefined,'review-waiting');
  section.setAttribute('aria-label','Waiting on other work');
  section.append(el('summary',`Waiting on other work (${reviewWaiting.length}): not ready for your decision yet`));
  const ul=el('ul');
  reviewWaiting.forEach(entry=>{const li=el('li');const open=el('button',`${entry.task.id} · ${entry.task.title}`,'text-button');open.onclick=()=>openTask(entry.task.id);li.append(open,el('span',` ${entry.reason}`,'muted'));ul.append(li);});
  section.append(ul);
  return section;
}
function buildAutoDone(){
  if(!reviewAutoDone.length)return null;
  const section=el('section',undefined,'review-auto-done');
  section.setAttribute('aria-label','Recently auto-done');
  section.append(el('h3','Recently auto-done (verified by the server, no review needed)','review-section-title'));
  const ul=el('ul');
  reviewAutoDone.forEach(entry=>ul.append(autoDoneRow(entry)));
  section.append(ul);
  return section;
}
function renderReviewQueue(){WorkbenchRefresh.keepingPlace(document,drawReviewQueue);}
function drawReviewQueue(){
  const controls=$('#review-controls'),list=$('#task-list');controls.replaceChildren();list.replaceChildren();
  const kind=el('select');kind.setAttribute('aria-label','Filter review type');[['all','All reviews'],['tasks','Tasks'],['documents','Documents']].forEach(([value,label])=>{const option=el('option',label);option.value=value;kind.append(option);});kind.value=reviewFilter;kind.onchange=()=>{reviewFilter=kind.value;reviewIndex=0;reviewKey='';writeRoute('push');renderReviewQueue();};
  const project=el('select');project.setAttribute('aria-label','Filter reviews by project');const all=el('option','All projects');all.value='';project.append(all);projects.forEach(item=>{const option=el('option',item.name);option.value=item.id;project.append(option);});project.value=selected||'';project.onchange=()=>{selected=project.value||null;reviewIndex=0;reviewKey='';writeRoute('push');load(true).catch(error=>toast(error.message));};
  controls.append(kind,project);
  reviewEntries=WorkbenchReviewCard.buildEntries(reviewItems,reviewFilter);
  if(reviewKey){const found=reviewEntries.findIndex(item=>item.key===reviewKey);if(found>=0)reviewIndex=found;else reviewKey='';}
  reviewIndex=reviewEntries.length?Math.max(0,Math.min(reviewIndex,reviewEntries.length-1)):0;
  const selectedKey=reviewEntries[reviewIndex]?.key||'';if(selectedKey!==reviewKey){reviewKey=selectedKey;writeRoute('replace');}
  const previous=el('button','← Previous','secondary');previous.disabled=reviewIndex<=0;previous.onclick=()=>selectReview(reviewIndex-1,'push');
  const next=el('button','Next →','secondary');next.disabled=reviewIndex>=reviewEntries.length-1;next.onclick=()=>selectReview(reviewIndex+1,'push');
  const progress=el('strong',reviewEntries.length?`Review ${reviewIndex+1} of ${reviewEntries.length}`:'Review 0 of 0','review-progress');progress.setAttribute('aria-label',reviewEntries.length?`Review ${reviewIndex+1} of ${reviewEntries.length}`:'No pending reviews');
  controls.append(previous,progress,next);
  if(reviewLoad?.warning)list.append(el('p',reviewLoad.warning,'review-notice review-limit'));
  if(reviewConfirmation){const done=el('p',reviewConfirmation,'review-confirmation');done.setAttribute('role','status');list.append(done);reviewConfirmation='';}
  if(!reviewEntries.length){list.append(empty('Nothing awaiting review','Submitted task work and documents will appear here when they are ready for your decision.'));
    list.append(...WorkbenchReviewLayout.arrangePage({waiting:buildWaiting(),closedOnDone:buildClosedOnDone(),autoDone:buildAutoDone()}));
    return;
  }
  const queue=el('nav',undefined,'review-queue-list');queue.setAttribute('aria-label','Items awaiting your review');const queueList=el('ol');
  reviewEntries.forEach((entry,index)=>{const li=el('li');const jump=el('button',undefined,'review-queue-item'+(index===reviewIndex?' current':''));jump.type='button';if(index===reviewIndex)jump.setAttribute('aria-current','true');jump.append(el('span',entry.type==='task'?'Task':'Document','review-queue-kind'),el('span',WorkbenchReviewCard.entryTitle(entry),'review-queue-title'),el('span',entry.project_name||'','review-queue-project'));jump.onclick=()=>selectReview(index,'push');li.append(jump);queueList.append(li);});
  queue.append(queueList);
  const item=reviewEntries[reviewIndex];if(!item){list.append(...WorkbenchReviewLayout.arrangePage({queue,waiting:buildWaiting(),closedOnDone:buildClosedOnDone(),autoDone:buildAutoDone()}));return;}
  const card=el('article',undefined,'review-card');card.setAttribute('aria-label',`${item.type==='document'?'Document review':'Task review'} for ${item.task?.id||item.document?.id}`);
  const box=el('section',undefined,'review-subject');
  box.append(...reviewCard.cardContents(item));
  card.append(box);
  list.append(...WorkbenchReviewLayout.arrangePage({queue,card,waiting:buildWaiting(),closedOnDone:buildClosedOnDone(),autoDone:buildAutoDone()}));
  list.querySelector('[data-restore-focus]')?.focus();
}
const {collapsible}=WorkbenchReviewText.create({el});
async function submitDraftDocument(draft,button){
  button.disabled=true;
  try{
    await api('/documents/'+encodeURIComponent(draft.id)+'/reviews','POST',{action:'submit',version:draft.version,revision:draft.revision});
    toast('Submitted for review.');
    await load();
  }catch(error){
    toast(error.message);
    button.disabled=false;
  }
}
function selectReviewDocument(id){
  const index=reviewEntries.findIndex(entry=>entry.key===id);
  if(index<0)return false;
  selectReview(index,'push');
  return true;
}
const reviewCard=WorkbenchReviewCard.create({el,time,workTypes,markdown,collapsible,layout:WorkbenchReviewLayout,
  decisionForm:reviewDecisionForm,openTask,selectDocument:selectReviewDocument,submitDraft:submitDraftDocument,
  openDocument:doc=>{documentRevision=doc.revision;openDocument(doc.id);},loadContent:loadReviewContent});
async function loadReviewContent(doc,host){
  const key=doc.id+'@'+doc.revision;
  try{
    if(!reviewContentCache.has(key)){const full=await api('/documents/'+encodeURIComponent(doc.id));const revision=full.revisions.find(r=>r.revision===doc.revision);if(!revision)throw Error('Submitted revision is no longer available; refresh the queue.');reviewContentCache.set(key,revision.content);}
    const text=reviewContentCache.get(key);host.replaceChildren(collapsible(markdown(text),text.length,'document:'+key));
  }catch(error){host.replaceChildren(el('p',error.message,'review-notice'));}
}
function reviewDecisionForm({kind,task,document:doc,blocked=false}){
  const item=kind==='task'?{kind,task}:{kind,document:doc},title=kind==='task'?task.title:doc.title;
  const draftKey=kind==='task'?'task:'+task.id:'document:'+doc.id+'@'+doc.revision;
  return WorkbenchReview.form(document,{draftKey,effects:WorkbenchReview.effects(item),request:kind==='document'?doc.review_request:null,disabled:blocked,notice:blocked?'Resolve the attached submitted documents before deciding this task.':'',onDecide:async(action,feedback,answers)=>{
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
  const pattern=/(\[([^\]]+)\]\(([^\s)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|!\[([^\]]*)\]\(([^\s)]+)\))/g;
  let end=0,match;
  while((match=pattern.exec(text))){node.append(document.createTextNode(text.slice(end,match.index)));
    if(match[7]!==undefined){
      node.append(WorkbenchPictures.picture(document,match[6],match[7]));
      end=pattern.lastIndex;
      continue;
    }
    if(match[2]){if(isHttpUrl(match[3])){const link=el('a',match[2]);link.href=match[3];link.target='_blank';link.rel='noreferrer noopener';node.append(link);}else if(!/^[a-z][a-z0-9+.-]*:/i.test(match[3])&&currentDocument?.source?.path){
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
  const head=el('div',undefined,'dialog-heading');head.append(el('span',`${doc.task_id||doc.project_id} / ${doc.kind||'document'} / ${doc.id}`,'eyebrow'));const close=el('button','×','icon-button');close.setAttribute('aria-label','Close document');close.onclick=()=>WorkbenchDialogs.requestClose($('#document-dialog'));head.append(close);root.append(head,el('h1',revision.title));
  const meta=el('div',undefined,'document-toolbar');meta.append(el('span',latest?documentStates[doc.status]:'Historical revision','document-status '+(latest?doc.status:'draft')));const select=el('select');select.setAttribute('aria-label','Document revision');doc.revisions.forEach(r=>{const option=el('option',`Revision ${r.revision} · ${r.actor} · ${date(r.created_at)}`);option.value=r.revision;select.append(option);});select.value=revisionNumber;select.onchange=()=>{documentRevision=Number(select.value);writeRoute('push');renderDocument(documentRevision);};meta.append(select);const task=el('button','Open '+doc.task_id,'secondary');task.onclick=()=>{$('#document-dialog').close();openTask(doc.task_id);};if(doc.task_id)meta.append(task);const refresh=el('button','Refresh','secondary');refresh.onclick=()=>openDocument(doc.id);meta.append(refresh);root.append(meta);
  const closed=['done','cancelled'].includes(doc.task_status),busy=doc.task_status==='in_progress';
  if(latest&&doc.status==='in_review'){
    root.append(WorkbenchReview.form(document,{effects:WorkbenchReview.effects({kind:'document',document:doc}),request:doc.review_request,onDecide:(action,feedback,answers)=>documentDecision(action,feedback,answers)}));
  }
  if(!latest)root.append(el('p','This is a historical revision. Review decisions apply only to the latest submitted revision.','review-notice'));
  if(revision.source?.path||doc.source?.path){const source=revision.source?.path?revision.source:doc.source;root.append(el('p',`Imported from ${source.path}${source.git_revision?' · Git '+source.git_revision.slice(0,12):''}${source.working_tree_modified?' · working copy had changes':''}. Historical context; verify before acting.`,'review-notice'));}
  if(revisionNumber>1){const toggle=el('button','Show changes from revision '+(revisionNumber-1),'secondary');toggle.setAttribute('aria-expanded','false');const diffHost=el('div');toggle.onclick=async()=>{if(diffHost.childNodes.length){diffHost.replaceChildren();toggle.setAttribute('aria-expanded','false');toggle.textContent='Show changes from revision '+(revisionNumber-1);return;}try{const diff=await api('/documents/'+encodeURIComponent(doc.id)+'/diff?from_revision='+(revisionNumber-1)+'&to_revision='+revisionNumber);diffHost.append(WorkbenchDiff.render(document,diff));toggle.setAttribute('aria-expanded','true');toggle.textContent='Hide changes';}catch(error){toast(error.message);}};root.append(toggle,diffHost);}
  root.append(markdown(revision.content));
  const reviews=doc.reviews.filter(review=>review.revision===revisionNumber);const decisions=el('section',undefined,'detail-section');decisions.append(el('h3','Review history · revision '+revisionNumber));reviews.forEach(review=>{const entry=el('div',undefined,'event');entry.append(el('div',`${review.actor} · ${review.action.replaceAll('_',' ')} · ${time(review.created_at)}`,'event-header'));if(review.feedback)entry.append(el('div',review.feedback,'prose'));if(review.answers)entry.append(answerList(askedBefore(doc.reviews,review),review.answers));decisions.append(entry);});if(!reviews.length)decisions.append(el('p','No review decisions on this revision.','muted'));root.append(decisions);
  if(!latest)return;
  if(busy)root.append(el('p','An agent is working on this task. You can still decide on a submitted revision; the agent writes any new revision. Requeue the task first if its claim has expired.','review-notice'));
  const actions=el('div',undefined,'detail-actions');const edit=el('button','Write a new revision','secondary');edit.disabled=busy;edit.onclick=()=>editDocument(doc);actions.append(edit);
  if(['draft','changes_requested','published'].includes(doc.status)&&!closed){const submit=el('button','Submit for review ↗','primary');submit.disabled=busy;submit.onclick=()=>documentDecision('submit');actions.append(submit);}
  if(!doc.task_id&&['draft','changes_requested'].includes(doc.status)&&!['proposal','research'].includes(doc.kind)){const publish=el('button','Publish document','primary');publish.onclick=()=>documentDecision('publish');actions.append(publish);}
  root.append(actions);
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
  currentDocument=await api('/documents/'+currentDocument.id);documentRevision=null;writeRoute('replace');renderDocument(currentDocument.revision);await load();if($('#task-dialog').open&&detail?.id===currentDocument.task_id){detail=await api('/tasks/'+detail.id+'?events=full');renderDetail();}
}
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
$('#document-dialog').addEventListener('close',()=>{if(!restoringLocation&&resource&&resource===currentDocument?.id)leaveResourceRoute();if(!restoringLocation)refreshWorkspace();});
$('#tasks-view').onclick=()=>navigateView('tasks');
const yourActionsLane=WorkbenchYourActions.create({el,empty,openTask,markDone:markUserActionDone});
function renderYourActions(){
  yourActionsLane.render($('#task-list'),yourActions);
}
async function markUserActionDone(item,button){
  button.disabled=true;
  try{
    await api('/tasks/'+encodeURIComponent(item.id)+'/user-action-done','POST',{version:item.version});
    toast(`${item.id} is back with its agent.`);
    await load(true);
  }catch(error){
    toast(error.message);
    button.disabled=false;
  }
}
$('#actions-view').onclick=event=>{
  if(event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
  event.preventDefault();
  navigateView('actions');
};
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
  createKey=WorkbenchConnection.requestKey(crypto);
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
async function renderBoardroomView(){
  const list=$('#task-list');
  let summary;
  try {
    summary=await api('/boardroom/summary');
  } catch (error) {
    list.replaceChildren(empty('Boardroom unavailable',error.message));
    $('#list-summary').textContent='';
    return;
  }
  list.replaceChildren(boardroomSummaryPanel(summary));
  $('#list-summary').textContent=`${summary.initiatives.length} initiatives`;
}
function boardroomSummaryPanel(summary){
  const panel=el('div',undefined,'boardroom-summary');
  panel.append(el('p',`Unlinked tickets: ${summary.unlinked} · Hidden links: ${summary.hidden}`,'boardroom-counts'));
  if(!summary.initiatives.length){
    panel.append(empty('No initiatives yet','Link tickets to an initiative by id to see progress here.'));
    return panel;
  }
  summary.initiatives.forEach(item=>{
    panel.append(el('div',`${item.subject_key}: ${item.done} of ${item.linked} done, ${item.hidden} hidden links`,'boardroom-initiative'));
  });
  return panel;
}
function renderMilestoneList(){
  const tabs=$('#tabs');
  tabs.replaceChildren(WorkbenchMilestoneList.filterBar(document,milestoneListFilters,milestoneListHooks));
  const list=$('#task-list');
  list.replaceChildren();
  const arranged=WorkbenchMilestoneList.arrange(milestones,{...milestoneListFilters,query:search},selected||'');
  arranged.shown.forEach(m=>list.append(WorkbenchMilestoneList.card(document,m,milestoneListHooks)));
  const returning=arranged.history.some(m=>m.id===pendingPlace?.focus);
  if(arranged.history.length)list.append(WorkbenchMilestoneList.historySection(document,arranged.history,milestoneListHooks,milestoneHistoryOpen||returning));
  const filtering=Boolean(search||Object.values(milestoneListFilters).some(Boolean));
  const total=arranged.shown.length+arranged.history.length;
  if(!total&&filtering)list.append(WorkbenchMilestoneList.nothingMatches(document,milestoneListHooks));
  if(!total&&!filtering)list.append(empty('Plan the bigger picture','Create a milestone for a feature or outcome, then organize its tickets and subtickets.'));
  $('#list-summary').textContent=`${total} milestones shown`;
}
function milestoneHref(id,tab,state){
  const filters=state?{...noTicketFilters,state}:noTicketFilters;
  return WorkbenchNavigation.build({...routeState(),resource:id,milestonePage:id,milestoneTab:tab,ticketFilters:filters},location.pathname);
}
function changeMilestoneListFilters(next){
  const focused=document.activeElement?.name;
  milestoneListFilters=next;
  resource='';
  writeRoute('replace');
  render();
  if(focused)$(`#tabs select[name="${focused}"]`)?.focus();
}
function resetMilestoneListFilters(){
  search='';
  $('#search').value='';
  changeMilestoneListFilters(noMilestoneListFilters);
}
function openMilestoneListTicket(id){
  markHistory({place:{scrollY:window.scrollY,focus:id}});
  openTask(id);
}
const milestoneListHooks={
  summary:WorkbenchMilestoneSummary,
  lifecycle:milestoneNames,
  milestoneHref,
  ticketHref:id=>resourceHref(id),
  openMilestone:(id,tab,state)=>openMilestone(id,'push',{tab,state}),
  openTicket:openMilestoneListTicket,
  changeFilters:changeMilestoneListFilters,
  resetFilters:resetMilestoneListFilters,
  toggleHistory:open=>{milestoneHistoryOpen=open;}
};
async function openMilestone(id,mode='push',place={}){
  const key=id.toUpperCase(),fromList=view==='milestones'&&!milestonePage;
  if(fromList)markHistory({place:{scrollY:window.scrollY,focus:key}});
  closeOpenResource();
  view='milestones';
  docKind='';
  milestonePage=key;
  resource=key;
  milestoneTab=place.tab||'overview';
  ticketFilters=place.state?{...noTicketFilters,state:place.state}:noTicketFilters;
  dependencyFocus='';
  dependencyFrom='';
  missingRow='';
  writeRoute(mode);
  if(fromList)markHistory({milestoneDepth:1});
  try{
    await load(true);
  }catch(error){
    toast(error.message);
  }
  window.scrollTo(0,0);
  $('#milestone-page-title')?.focus({preventScroll:true});
}
function milestonePageRoute(changes){return WorkbenchNavigation.build({...routeState(),resource:milestonePage,...changes},location.pathname);}
function leaveMilestonePage(){
  const depth=history.state?.milestoneDepth;
  if(depth){
    history.go(-depth);
    return;
  }
  resource='';
  writeRoute('push');
  load(true).catch(error=>toast(error.message));
}
function selectMilestoneTab(next,focus){
  moveMilestoneView(next,'','',focus?'#milestone-tab-'+next:'');
}
function changeTicketFilters(next){
  ticketFilters=next;
  missingRow='';
  resource=milestonePage;
  writeRoute('replace');
  render();
}
function moveMilestoneView(tab,focus,from,target){
  const depth=history.state?.milestoneDepth;
  milestoneTab=tab;
  dependencyFocus=focus;
  dependencyFrom=from;
  missingRow='';
  resource=milestonePage;
  writeRoute('push');
  if(depth)markHistory({milestoneDepth:depth+1});
  render();
  if(target)$(target)?.focus();
}
function focusDependency(id,from){
  moveMilestoneView('dependencies',id,from,'#dependency-focus-title');
}
function leaveDependencyFocus(){
  const tab=dependencyFrom==='tickets'?'tickets':'dependencies';
  moveMilestoneView(tab,'','','#milestone-tab-'+tab);
}
function focusDependencyHref(id,from){
  return milestonePageRoute({milestoneTab:'dependencies',dependencyFocus:id,dependencyFrom:from});
}
function leaveDependencyHref(){
  if(dependencyFrom==='tickets')return milestonePageRoute({milestoneTab:'tickets',dependencyFocus:'',dependencyFrom:''});
  return milestonePageRoute({milestoneTab:'dependencies',dependencyFocus:'',dependencyFrom:''});
}
function openMilestoneTicket(id){
  markHistory({place:{scrollY:window.scrollY,focus:id}});
  openTask(id);
}
const milestonePageHooks={
  href:id=>resourceHref(id),
  tabHref:next=>milestonePageRoute({milestoneTab:next}),
  get listHref(){return WorkbenchNavigation.build({...routeState(),resource:'',milestonePage:''},location.pathname);},
  back:leaveMilestonePage,
  selectTab:selectMilestoneTab,
  changeFilters:changeTicketFilters,
  openTicket:openMilestoneTicket,
  edit:()=>editMilestone(currentMilestone),
  addTicket:()=>openTaskForm({projectId:currentMilestone.project_id||selected||(currentMilestone.project_ids||[])[0]||projects[0]?.id,milestoneId:currentMilestone.id}),
  lifecycle:milestoneNames,
  statusNames:names,
  summaryLines:(summary,full)=>WorkbenchMilestoneSummary.lines(summary,full),
  dependencyTree:WorkbenchDependencyTree,
  focusHref:focusDependencyHref,
  focusTicket:focusDependency,
  get unfocusHref(){return leaveDependencyHref();},
  unfocus:leaveDependencyFocus
};
function renderMilestonePage(){
  const list=$('#task-list');
  $('#load-more').hidden=true;
  $('#list-summary').textContent='';
  if(currentMilestone?.id!==milestonePage){
    list.replaceChildren(empty('Loading…','Getting this milestone.'));
    return;
  }
  if(currentMilestone.missing){
    list.replaceChildren(WorkbenchMilestonePage.missing(document,milestonePage,milestonePageHooks));
    return;
  }
  const state={tab:milestoneTab,filters:ticketFilters,missingRow,focus:dependencyFocus,focusFrom:dependencyFrom};
  list.replaceChildren(WorkbenchMilestonePage.render(document,currentMilestone,state,milestonePageHooks));
}
function editMilestone(m=null){
  if(!projects.length){toast('Add a project first.');return;}
  const form=$('#milestone-form');form.reset();const select=form.elements.project_id;select.replaceChildren();const workspaceOption=el('option','No project — workspace initiative');workspaceOption.value='';select.append(workspaceOption);projects.forEach(p=>{const option=el('option',p.name);option.value=p.id;select.append(option);});select.value=m?(m.project_id||''):(selected||projects[0].id);select.disabled=Boolean(m);const scope=$('#milestone-project-scope');scope.replaceChildren(el('legend','Projects in this milestone'));const chosen=m?.project_ids||(select.value?[select.value]:[]);projects.forEach(project=>{const label=el('label',undefined,'milestone-project-option'),check=el('input');check.type='checkbox';check.name='project_scope';check.value=project.id;check.checked=chosen.includes(project.id);if(select.value&&project.id===select.value)check.disabled=true;label.append(check,document.createTextNode(project.name));scope.append(label);});form.dataset.id=m?.id||'';form.dataset.version=m?.version||'';for(const name of ['title','description','outcome','target_date'])form.elements[name].value=m?.[name]||'';form.elements.status.value=m?.status||'planned';form.elements.dispatch_hold.checked=Boolean(m?.dispatch_hold);form.elements.work_category.value=m?.work_category||'';$('#milestone-editor-title').textContent=m?'Edit '+m.id:'Create milestone';$('#milestone-editor').showModal();
}
$('#milestone-form').onsubmit=async event=>{
  event.preventDefault();const form=event.target,button=$('.primary',form),body=Object.fromEntries(new FormData(form));body.project_id=form.elements.project_id.value;body.project_ids=[...(body.project_id?[body.project_id]:[]),...Array.from(form.querySelectorAll('input[name=project_scope]:checked')).map(input=>input.value)];if(!body.project_id)delete body.project_id;body.target_date=body.target_date||null;body.dispatch_hold=form.elements.dispatch_hold.checked;body.work_category=body.work_category||null;const id=form.dataset.id;if(id)body.version=Number(form.dataset.version);button.disabled=true;
  try{const m=await api('/milestones'+(id?'/'+id:''),id?'PATCH':'POST',body);$('#milestone-editor').close();if(milestonePage===m.id)await load();else await openMilestone(m.id);}catch(error){toast(error.message);}finally{button.disabled=false;}
};
$('#milestones-view').onclick=()=>navigateView('milestones');
$('#boardroom-view').onclick=()=>navigateView('boardroom');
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
    const ruleText=WorkbenchScheduleRule.ruleLabel(sched);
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
  form.elements.interval_minutes.value=WorkbenchScheduleRule.intervalMinutes(rec);
  form.elements.cron.value=rec.cron||rec.expression||'0 2 * * *';
  syncScheduleRecurrenceFields();
  $('#schedule-editor-title').textContent=sched?'Edit '+sched.id:'New schedule';
  $('#schedule-editor').showModal();
}
$('#schedule-form')?.addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.target,button=$('.primary',form),raw=Object.fromEntries(new FormData(form));
  const recurrence=WorkbenchScheduleRule.recurrenceFromForm(raw);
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

function duration(seconds){if(seconds===null)return 'duration unavailable';if(seconds<60)return Math.round(seconds)+'s';if(seconds<3600)return Math.floor(seconds/60)+'m';return Math.floor(seconds/3600)+'h '+Math.floor(seconds%3600/60)+'m';}
async function reloadAuditType(){resource='';writeRoute('push');closeOpenResource();await load(true);}
WorkbenchDashboard.attach($('#home-dashboard'));
$('#home-tab-stats').addEventListener('click',()=>chooseHomeTab('stats'));
$('#home-tab-tasks').addEventListener('click',()=>chooseHomeTab('tasks'));
$('#home-dashboard').addEventListener('click',event=>{
  const tile=event.target.closest('a[data-state]');
  if(!tile||event.metaKey||event.ctrlKey||event.shiftKey)return;
  event.preventDefault();
  chooseHomeTab('tasks');
  changeTaskTab(tile.dataset.state);
  $('#task-list')?.scrollIntoView({block:'nearest'});
});
function renderTokenStatus(){
  $('#tokens-view-link').setAttribute('aria-current','page');
  $('#page-title')?.replaceChildren(document.createTextNode('Token status'),el('span','.','title-dot'));
  $('#task-list').replaceChildren(...tokenView.render(tokenStatus));
}
$('#tokens-view-link').addEventListener('click',event=>{
  if(event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){
    event.preventDefault();
    navigateView('tokens');
  }
});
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
  release:'Waiting for a release',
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
  const root=$('#task-list');root.replaceChildren();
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

  const statusPanel=el('section',undefined,'stats-panel');
  statusPanel.append(el('h2','Tasks by status'));
  const statusEntries=states.map(st=>[names[st]||st,data.by_status?.[st]||0,'status-'+st]);
  statusPanel.append(renderStatsBreakdownList(statusEntries,data.total_tasks||0,'No tasks recorded yet.'));
  panels.append(statusPanel);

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

  const blockerPanel=el('section',undefined,'stats-panel');
  blockerPanel.append(el('h2','Blocker breakdown by cause'));
  const causeEntries=Object.entries(data.blockers?.by_cause||{})
    .sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]))
    .map(([cause,count])=>[blockerCauseNames[cause]||cause,count,'blocker']);
  blockerPanel.append(renderStatsBreakdownList(causeEntries,data.blockers?.total_blocked||0,'No blocked tasks in this scope.'));
  panels.append(blockerPanel);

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

function openProjectTasks(id){
  selected=id;view='tasks';milestoneFilter='';tab='active';taskSort='';taskDirection='';resource='';
  writeRoute('push');closeOpenResource();return load(true);
}
function recordOmniboxRecent(item){return WorkbenchOmnibox.recordRecent(item,storage);}
WorkbenchOmnibox.mount({$,el,api,toast,document,window,labels:WorkbenchLabels,storage:storage,
  platform:()=>navigator.platform||navigator.userAgent||'',sources:()=>({projects,tasks,documents,milestones}),
  openTask,openDocument,openMilestone,openProject:openProjectTasks,navigateView});
