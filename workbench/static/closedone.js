(function(root){
  const STATES=['ready','blocked'];
  const RESULT='Closed as done from the ticket page.';
  function eligible(task){
    return Boolean(task)&&!task.claim_active&&STATES.includes(task.status);
  }
  function change(task,note){
    const text=String(note||'').trim();
    return {
      version:task.version,
      status:'done',
      result:text?`${RESULT} ${text}`:RESULT,
      blocker:null,
    };
  }
  function documentChange(doc){
    const change={version:doc.task_version,status:'done'};
    if(!doc.task_has_result)change.result=`Reviewed and approved ${doc.id} revision ${doc.revision}: ${doc.title}`;
    return change;
  }
  function form(doc,task,onClose){
    if(!eligible(task))return null;
    const box=doc.createElement('form');
    box.className='close-done';
    const note=doc.createElement('input');
    note.type='text';
    note.name='close_note';
    note.maxLength=200;
    note.placeholder='Optional note';
    note.setAttribute('aria-label','Optional note for closing this ticket');
    const button=doc.createElement('button');
    button.type='submit';
    button.className='primary';
    button.textContent='Close as done';
    button.title='Mark this ticket done now. Your note, if any, is saved as the result.';
    box.append(note,button);
    box.onsubmit=async event=>{
      if(event)event.preventDefault();
      button.disabled=true;
      try{
        await onClose(change(task,note.value));
      }finally{
        button.disabled=false;
      }
    };
    return box;
  }
  const api={STATES,RESULT,eligible,change,documentChange,form};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.WorkbenchCloseDone=api;
})(globalThis);
