(function(root){
  // Shared human review decision form (BENCH-93): used by the review queue and the document page.
  // Shows only the decision buttons; Request changes / Reject open a focused text box with Send and Cancel.
  // Approve needs no text; "Add a note" optionally opens the box for an approval note.
  const labels={approve:'Approve',request_changes:'Request changes',reject:'Reject'};
  const prompts={approve:'Note for the record (optional)',request_changes:'What should change?',reject:'Why are you rejecting this?'};
  const sends={approve:'Approve with note',request_changes:'Send: request changes',reject:'Send: reject'};

  // Plain-language outcome of each decision. item: {kind:'task',task} or {kind:'document',document}.
  function effects(item){
    if(item.kind==='task'){
      const id=item.task?.id||'this task';
      return {approve:`Approve marks ${id} done and closes it.`,request_changes:`Request changes sends ${id} back to Ready so an agent can revise it.`,reject:`Reject cancels ${id}.`};
    }
    const doc=item.document||{},rev=`revision ${doc.revision}`;
    if(doc.task_id)return {approve:`Approve records your approval of ${rev}. It starts no work; ${doc.task_id} still needs its own decision.`,request_changes:`Request changes sends ${doc.task_id} back to Ready so an agent can write a new revision.`,reject:`Reject records that ${rev} is rejected. ${doc.task_id} stays in review for your decision.`};
    return {approve:`Approve records your approval of ${rev}. It starts no work; implementation needs its own planned task.`,request_changes:`Request changes marks ${rev} for revision.`,reject:`Reject records that ${rev} is rejected.`};
  }

  // onDecide(action,feedback) must return a promise; buttons stay disabled while it runs.
  function form(doc,{effects:outcome,onDecide,disabled=false,notice=''}){
    const make=(tag,text,className)=>{const node=doc.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;};
    const button=(text,className)=>{const node=make('button',text,className);node.type='button';return node;};
    const box=make('div',undefined,'review-decision-form');
    const actions=make('div',undefined,'review-actions');
    const approve=button(labels.approve,'primary'),changes=button(labels.request_changes,'secondary'),reject=button(labels.reject,'secondary'),note=button('Add a note','text-button review-add-note');
    actions.append(approve,changes,reject,note);
    const effect=make('p',outcome.approve,'review-effect');
    const panel=make('div',undefined,'review-feedback');panel.hidden=true;
    const label=make('label');const caption=make('span','');const feedback=make('textarea');feedback.rows=4;label.append(caption,feedback);
    const error=make('p','','review-error');error.hidden=true;error.setAttribute('role','alert');
    const panelEffect=make('p','','review-effect');
    const panelActions=make('div',undefined,'review-actions');const send=button('','primary'),cancel=button('Cancel','secondary');panelActions.append(send,cancel);
    panel.append(label,error,panelEffect,panelActions);
    box.append(actions,effect,panel);
    if(notice)box.append(make('p',notice,'review-notice'));
    const all=[approve,changes,reject,note,send,cancel];
    let mode=null,busy=false;
    const sync=()=>{all.forEach(node=>node.disabled=busy||disabled);actions.hidden=Boolean(mode);effect.hidden=Boolean(mode);panel.hidden=!mode;};
    const open=action=>{mode=action;caption.textContent=prompts[action];send.textContent=sends[action];panelEffect.textContent=outcome[action];feedback.setAttribute('aria-required',action==='approve'?'false':'true');error.hidden=true;sync();feedback.focus();};
    const close=()=>{mode=null;feedback.value='';error.hidden=true;sync();};
    const decide=async(action,text)=>{
      if(action!=='approve'&&!text.trim()){error.textContent=action==='reject'?'Say why you are rejecting this before sending.':'Say what should change before sending.';error.hidden=false;feedback.setAttribute('aria-invalid','true');feedback.focus();return;}
      feedback.removeAttribute?.('aria-invalid');busy=true;sync();
      try{await onDecide(action,text);}catch(_){/* caller reports the error */}finally{busy=false;sync();}
    };
    approve.onclick=()=>decide('approve','');
    changes.onclick=()=>open('request_changes');
    reject.onclick=()=>open('reject');
    note.onclick=()=>open('approve');
    send.onclick=()=>decide(mode,feedback.value);
    cancel.onclick=close;
    feedback.oninput=()=>{error.hidden=true;};
    sync();
    return box;
  }
  const api={effects,form};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.WorkbenchReview=api;
})(globalThis);
