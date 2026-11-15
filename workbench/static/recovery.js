(function(root){
  const LABEL='Agent stalled / lease expired';
  // A claimed in-progress ticket whose lease lapsed, or one the server flagged as a stalled P0/P1 claim.
  function stalled(task){
    if(!task||task.status!=='in_progress')return null;
    if(task.interruption_reason==='priority_stalled')return {reason:'priority_stalled',label:'Agent stalled / no recent activity'};
    if(!task.claim_active)return {reason:'lease_expired',label:LABEL};
    return null;
  }
  function badge(doc,task){
    const info=stalled(task);if(!info)return null;
    const node=doc.createElement('span');node.className='stalled-badge';node.textContent='⚠ '+info.label;
    node.title=(task.claim_owner||'The previous agent')+' stopped renewing this claim. A successor can resume it or a human can re-queue it.';
    node.setAttribute('role','status');return node;
  }
  const FIELDS=[['Worktree','worktree_path'],['Branch','git_branch'],['Last commit','last_commit_sha'],['Progress','progress_summary'],['Next step','step']];
  function panel(doc,task){
    const cp=task&&task.checkpoint;if(!cp||!FIELDS.some(([,key])=>cp[key]))return null;
    const box=doc.createElement('section');box.className='detail-section recovery-panel';box.setAttribute('aria-label','Recovery checkpoint');
    const heading=doc.createElement('h3');heading.textContent='Recovery checkpoint';box.append(heading);
    const note=doc.createElement('p');note.className='recovery-note';
    note.textContent=stalled(task)?'The previous agent stopped here. Inspect the worktree and resume from this point instead of starting over.':'Where the previous agent left off. A successor claim receives this checkpoint.';box.append(note);
    const grid=doc.createElement('dl');grid.className='recovery-grid';
    FIELDS.forEach(([label,key])=>{if(!cp[key])return;const dt=doc.createElement('dt');dt.textContent=label;const dd=doc.createElement('dd');dd.textContent=key==='last_commit_sha'?String(cp[key]):cp[key];if(key!=='progress_summary'&&key!=='step')dd.className='mono';grid.append(dt,dd);});
    box.append(grid);return box;
  }
  function requeueButton(doc,task,onRequeue){
    if(!stalled(task))return null;
    const button=doc.createElement('button');button.className='primary';button.textContent='Resume / Re-queue task';
    button.title='Clear the expired claim and return this task to ready so the next agent resumes from its checkpoint.';
    button.onclick=()=>{button.disabled=true;return onRequeue(task);};return button;
  }
  const api={LABEL,stalled,badge,panel,requeueButton};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.WorkbenchRecovery=api;
})(globalThis);
