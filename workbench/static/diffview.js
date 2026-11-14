(function(root){
  // Classify unified-diff lines for rendering; content is always set via textContent by callers.
  function classify(line){
    if(line.startsWith('@@'))return 'hunk';
    if(line.startsWith('+++')||line.startsWith('---'))return 'file';
    if(line.startsWith('+'))return 'add';
    if(line.startsWith('-'))return 'del';
    return 'ctx';
  }
  function summary(diff){
    if(!diff.changed)return `No changes between revision ${diff.from_revision} and ${diff.to_revision}.`;
    const s=diff.stats;return `+${s.added} added · −${s.removed} removed · ${s.modified} modified`;
  }
  function render(doc,diff){
    const box=doc.createElement('section');box.className='diff-view';
    const head=doc.createElement('p');head.className='diff-summary';head.textContent=`Revision ${diff.from_revision} → ${diff.to_revision}: ${summary(diff)}`;box.append(head);
    if(diff.title.changed){const t=doc.createElement('p');t.className='diff-title';t.textContent=`Title: “${diff.title.from}” → “${diff.title.to}”`;box.append(t);}
    if(diff.metadata.source.changed){const m=doc.createElement('p');m.className='diff-title';m.textContent='Source metadata changed';box.append(m);}
    const pre=doc.createElement('pre');pre.className='diff-lines';pre.setAttribute('aria-label','Revision diff');
    diff.lines.forEach(line=>{const row=doc.createElement('div');row.className='diff-line diff-'+classify(line);row.textContent=line||' ';pre.append(row);});
    box.append(pre);return box;
  }
  const api={classify,summary,render};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.WorkbenchDiff=api;
})(globalThis);
