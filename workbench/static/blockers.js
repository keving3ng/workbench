(function(root){
  const causes={dependency:'Prerequisite task',external_system:'External system or service',access_environment:'Access or environment',user_input:'User decision or input',verification:'Failed verification',missing_information:'Missing information or scope',resource:'Resource or availability',release:'Waiting for a release',custom:'Custom reason'};
  const owners={agent:'Agent',user:'You',dependency_owner:'Dependency owner',external_party:'External party',shared:'You and another owner'};
  function describe(task){
    if(task.status!=='blocked')return null;
    const b=task.blocker,r=b?.resolution;
    return {cause:b?causes[b.cause]:'Block reason not recorded',reason:b?.reason||'Add a cause and resolution so this ticket can move forward.',owner:r?owners[r.owner]:'Not recorded',action:r?.action||'Next action not recorded.',userAction:r?(r.owner==='user'?`You need to: ${r.user_action||r.action}`:r.owner==='shared'?`You need to: ${r.user_action}`:'No action needed from you.'):'Action required from you has not been recorded.',taskIds:[...new Set([...(task.blocked_by||[]),...(r?.task_id?[r.task_id]:[])])],url:r?.url||'',recorded:Boolean(b)};
  }
  function panel(doc,task,onEdit,onTask,onDone){
    const model=describe(task);if(!model)return null;
    const node=(tag,text,className)=>{const n=doc.createElement(tag);if(text)n.textContent=text;if(className)n.className=className;return n;};
    const box=node('section',null,'blocker-panel');box.setAttribute('aria-label','Why it’s blocked');box.append(node('h3','Why it’s blocked'),node('p',model.cause,'blocker-cause'),node('p',model.reason,'prose'),node('p',`Who can unblock: ${model.owner}`),node('p',`Next action: ${model.action}`,'prose'),node('p',model.userAction,'blocker-user-action prose'));
    for(const id of model.taskIds){const link=node('button',id+' · prerequisite','secondary');link.type='button';link.onclick=()=>onTask(id);box.append(link);}
    if(model.url){const link=node('a','Open resolution reference');link.href=model.url;link.target='_blank';link.rel='noopener noreferrer';box.append(link);}
    if(onDone){
      const done=node('button','Done: hand back to the agent','primary');
      done.type='button';
      done.onclick=()=>onDone(done);
      box.append(done);
    }
    const edit=node('button',model.recorded?'Edit block details':'Add block details','secondary');edit.type='button';edit.disabled=Boolean(task.claim_active);edit.onclick=onEdit;box.append(edit);return box;
  }
  function badges(doc,task,onTask,options={}){
    if(!task||task.status!=='blocked')return null;
    const r=task.blocker?.resolution;
    const ids=[...new Set([...(task.blocked_by||[]),...(r?.task_id?[r.task_id]:[])].filter(Boolean))];
    if(task.dependencies_resolved&&!(task.blocked_by||[]).length){
      const flag=doc.createElement('span');
      flag.textContent='Dependencies resolved';
      flag.className='dependency-badge dependencies-resolved';
      flag.title='Every prerequisite is finished; this task is held for another reason';
      return flag;
    }
    if(!ids.length)return null;
    const compact=Boolean(options.compact),maxVisible=options.maxVisible||(compact?2:ids.length);
    const buildHref=options.buildHref||(id=>'#'+encodeURIComponent(id));
    const node=(tag,text,className)=>{const n=doc.createElement(tag);if(text)n.textContent=text;if(className)n.className=className;return n;};
    const wrap=node('span',null,'dependency-badges'+(compact?' compact':' detail-dependency-badges'));
    wrap.setAttribute('role','group');
    wrap.setAttribute('aria-label',`Blocked by ${ids.join(', ')}`);
    if(!compact)wrap.append(node('span','Blocked by','dependency-badges-label'));
    ids.slice(0,maxVisible).forEach((id,index)=>{
      const badge=node('a',compact&&index===0?`Blocked by ${id}`:id,'dependency-badge');
      badge.href=buildHref(id);
      badge.setAttribute('data-blocker-id',id);
      badge.setAttribute('aria-label',`Blocked by ${id}; open prerequisite task ${id}`);
      badge.title=`Blocked by ${id} — open prerequisite ticket`;
      badge.onclick=event=>{
        if(event&&(event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||(event.button!==undefined&&event.button!==0))){event.stopPropagation?.();return;}
        event?.preventDefault?.();event?.stopPropagation?.();onTask(id);
      };
      wrap.append(badge);
    });
    if(ids.length>maxVisible){
      const hidden=ids.slice(maxVisible);
      const overflow=node('button',`+${hidden.length}`,'dependency-badge dependency-badge-overflow');
      overflow.type='button';
      overflow.title=`Also blocked by ${hidden.join(', ')}`;
      overflow.setAttribute('aria-label',`${hidden.length} more blocker${hidden.length===1?'':'s'}: ${hidden.join(', ')}. Open ${task.id||'task'} for all ${ids.length} blockers`);
      overflow.onclick=event=>{event?.preventDefault?.();event?.stopPropagation?.();onTask(task.id||hidden[0]);};
      wrap.append(overflow);
    }
    return wrap;
  }
  const api={causes,owners,describe,panel,badges};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.WorkbenchBlockers=api;
})(globalThis);
