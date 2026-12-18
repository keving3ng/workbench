(function(root){
  // Shared human review decision form (BENCH-93): used by the review queue and the document page.
  // Shows only the decision buttons; Request changes / Reject open a focused text box with Send and Cancel.
  // Approve needs no text; "Add a note" optionally opens the box for an approval note.
  // BENCH-94: a submitted document may choose its buttons and ask single-choice or multi-select questions.
  // Agent-written question text is set as plain text; nothing is preselected and a recommendation is only labelled.
  const labels={approve:'Approve',answer:'Send answers',request_changes:'Request changes',reject:'Reject'};
  const prompts={approve:'Note for the record (optional)',answer:'Note for the record (optional)',request_changes:'What should change?',reject:'Why are you rejecting this?'};
  const sends={approve:'Approve with note',answer:'Send answers with note',request_changes:'Send: request changes',reject:'Send: reject'};
  const DEFAULT=['approve','request_changes','reject'];
  // BENCH-106: what a reader has typed or chosen, kept by item key so a redraw puts it back.
  const drafts=new Map();
  // Buttons a submitted revision offers; mirrors allowed_actions in workbench/documents.py.
  function actionsFor(request){
    if(!request)return DEFAULT;
    const list=DEFAULT.filter(action=>request.actions.includes(action));
    if(request.questions.length&&!list.includes('approve'))list.unshift('answer');
    return list;
  }
  // Readable lines for stored answers: [{prompt, choices:[labels], note}].
  function describeAnswers(request,answers){
    const questions=new Map((request?.questions||[]).map(question=>[question.id,question]));
    return (answers||[]).map(answer=>{
      const question=questions.get(answer.question_id),labelOf=id=>question?.options.find(option=>option.id===id)?.label||id;
      return {prompt:question?.prompt||answer.question_id,choices:answer.option_ids.map(labelOf),note:answer.note||''};
    });
  }

  // Plain-language outcome of each decision. item: {kind:'task',task} or {kind:'document',document}.
  function effects(item){
    if(item.kind==='task'){
      const id=item.task?.id||'this task';
      return {approve:`Approve marks ${id} done and closes it.`,request_changes:`Request changes sends ${id} back to Ready so an agent can revise it.`,reject:`Reject cancels ${id}.`};
    }
    const doc=item.document||{},rev=`revision ${doc.revision}`;
    // BENCH-184: a decision leaves a cancelled task, or one an agent is working on, as it is.
    const task=doc.task_id,keeps=`The agent working on ${task} keeps it`;
    if(task&&doc.task_status==='cancelled')return {
      approve:`Approve records your approval of ${rev}. ${task} stays cancelled.`,
      request_changes:`Request changes marks ${rev} for revision. ${task} stays cancelled until you reopen it.`,
      reject:`Reject records that ${rev} is rejected. ${task} stays cancelled.`};
    if(task&&doc.task_status==='in_progress')return {
      approve:`Approve records your approval of ${rev}. ${keeps}.`,
      request_changes:`Request changes marks ${rev} for revision. ${keeps} and reads your feedback.`,
      reject:`Reject records that ${rev} is rejected. ${keeps}.`};
    if(doc.task_id)return {approve:`Approve records your approval of ${rev}. It starts no work; ${doc.task_id} still needs its own decision.`,request_changes:`Request changes sends ${doc.task_id} back to Ready so an agent can write a new revision.`,reject:`Reject records that ${rev} is rejected. ${doc.task_id} stays in review for your decision.`};
    return {approve:`Approve records your approval of ${rev}. It starts no work; implementation needs its own planned task.`,request_changes:`Request changes marks ${rev} for revision.`,reject:`Reject records that ${rev} is rejected.`};
  }
  function withAnswer(outcome,item){
    const doc=item.document||{};
    return {...outcome,answer:`Send answers records your choices on revision ${doc.revision}. It starts no work${doc.task_id?`; ${doc.task_id} still needs its own decision`:''}.`};
  }

  // onDecide(action,feedback,answers) must return a promise; buttons stay disabled while it runs.
  // request is the document's review_request (null for the default three buttons).
  function form(doc,{effects:outcome,onDecide,disabled=false,notice='',request=null,draftKey=''}){
    const make=(tag,text,className)=>{const node=doc.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;};
    const button=(text,className)=>{const node=make('button',text,className);node.type='button';return node;};
    const box=make('div',undefined,'review-decision-form');
    const offered=actionsFor(request),positive=offered.find(action=>action==='approve'||action==='answer');
    const questions=(request?.questions||[]).map((question,index)=>{
      const set=make('fieldset',undefined,'review-question');set.append(make('legend',question.prompt));
      if(question.type==='multiple')set.append(make('p','Choose any that apply.','review-question-hint'));
      const inputs=question.options.map(option=>{
        const label=make('label',undefined,'review-option'),input=make('input');
        input.type=question.type==='multiple'?'checkbox':'radio';input.name=`review-q${index}-${question.id}`;input.value=option.id;input.checked=false;
        const text=make('span',undefined,'review-option-text');text.append(make('span',option.label,'review-option-label'));
        if(option.id===question.recommended)text.append(make('span','Recommended','review-recommended'));
        if(option.description)text.append(make('span',option.description,'review-option-description'));
        label.append(input,text);set.append(label);input.onchange=()=>{error.hidden=true;saveDraft();};return input;
      });
      const note=make('input',undefined,'review-question-note');note.type='text';note.setAttribute('aria-label',`Note on: ${question.prompt}`);note.placeholder='Note (optional)';note.maxLength=2000;note.oninput=()=>saveDraft();set.append(note);
      return {question,set,inputs,note};
    });
    const answers=()=>questions.map(({question,inputs,note})=>({question_id:question.id,option_ids:inputs.filter(input=>input.checked).map(input=>input.value),note:note.value.trim()}))
      .filter(answer=>answer.option_ids.length||answer.note).map(answer=>answer.note?answer:{question_id:answer.question_id,option_ids:answer.option_ids});
    const unanswered=()=>questions.filter(({inputs})=>!inputs.some(input=>input.checked)).map(({question})=>question.prompt);
    const actions=make('div',undefined,'review-actions');
    const buttons=Object.fromEntries(offered.map(action=>[action,button(labels[action],action===positive?'primary':'secondary')]));
    const note=button('Add a note','text-button review-add-note');
    actions.append(...offered.map(action=>buttons[action]));if(positive)actions.append(note);
    const effect=make('p',outcome[offered[0]],'review-effect');
    const panel=make('div',undefined,'review-feedback');panel.hidden=true;
    const label=make('label');const caption=make('span','');const feedback=make('textarea');feedback.rows=4;label.append(caption,feedback);
    const panelError=make('p','','review-error');panelError.hidden=true;panelError.setAttribute('role','alert');
    const panelEffect=make('p','','review-effect');
    const panelActions=make('div',undefined,'review-actions');const send=button('','primary'),cancel=button('Cancel','secondary');panelActions.append(send,cancel);
    panel.append(label,panelError,panelEffect,panelActions);
    const error=make('p','','review-error');error.hidden=true;error.setAttribute('role','alert');
    box.append(...questions.map(({set})=>set),actions,error,effect,panel);
    if(notice)box.append(make('p',notice,'review-notice'));
    const all=[...Object.values(buttons),note,send,cancel,...questions.flatMap(({inputs,note:field})=>[...inputs,field])];
    let mode=null,busy=false;
    const hasDraft=()=>Boolean(mode)||questions.some(({inputs,note:field})=>field.value.trim()||inputs.some(input=>input.checked));
    function saveDraft(){
      if(!draftKey)return;
      if(!hasDraft()){
        drafts.delete(draftKey);
        return;
      }
      const chosen=questions.map(({inputs,note:field})=>({checked:inputs.map(input=>input.checked),note:field.value}));
      drafts.set(draftKey,{mode,text:feedback.value,questions:chosen});
    }
    const sync=()=>{all.forEach(node=>node.disabled=busy||disabled);actions.hidden=Boolean(mode);effect.hidden=Boolean(mode);panel.hidden=!mode;};
    const complete=action=>action==='approve'||action==='answer';
    const open=action=>{mode=action;saveDraft();caption.textContent=prompts[action];send.textContent=sends[action];panelEffect.textContent=outcome[action];feedback.setAttribute('aria-required',complete(action)?'false':'true');panelError.hidden=true;error.hidden=true;sync();feedback.focus();};
    const close=()=>{mode=null;feedback.value='';panelError.hidden=true;sync();saveDraft();};
    const decide=async(action,text)=>{
      const missing=complete(action)?unanswered():[];
      if(missing.length){mode=null;sync();error.textContent=`Answer every question first: ${missing.join('; ')}`;error.hidden=false;questions.find(({inputs})=>!inputs.some(input=>input.checked))?.inputs[0].focus();return;}
      if(!complete(action)&&!text.trim()){panelError.textContent=action==='reject'?'Say why you are rejecting this before sending.':'Say what should change before sending.';panelError.hidden=false;feedback.setAttribute('aria-invalid','true');feedback.focus();return;}
      feedback.removeAttribute?.('aria-invalid');error.hidden=true;busy=true;sync();
      try{
        await (questions.length?onDecide(action,text,answers()):onDecide(action,text));
        if(draftKey)drafts.delete(draftKey);
      }catch(failure){
        error.textContent=failure.message||'The decision was not saved.';
        error.hidden=false;
      }finally{
        busy=false;
        sync();
      }
    };
    function restoreDraft(){
      const saved=draftKey&&drafts.get(draftKey);
      if(!saved)return;
      saved.questions.forEach((answer,index)=>{
        const field=questions[index];
        if(!field)return;
        field.inputs.forEach((input,position)=>{input.checked=Boolean(answer.checked[position]);});
        field.note.value=answer.note;
      });
      if(!saved.mode||!offered.includes(saved.mode))return;
      open(saved.mode);
      feedback.value=saved.text;
      feedback.setAttribute('data-restore-focus','true');
    }
    offered.forEach(action=>{buttons[action].onclick=complete(action)?()=>decide(action,''):()=>open(action);});
    note.onclick=()=>open(positive);
    send.onclick=()=>decide(mode,feedback.value);
    cancel.onclick=close;
    feedback.oninput=()=>{
      panelError.hidden=true;
      saveDraft();
    };
    sync();
    restoreDraft();
    return box;
  }
  const api={effects:item=>withAnswer(effects(item),item),form,actionsFor,describeAnswers};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.WorkbenchReview=api;
})(globalThis);
