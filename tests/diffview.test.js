const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const D=require('../workbench/static/diffview.js');
class Node{constructor(tag){this.tag=tag;this.children=[];this.className='';this.textContent='';this.attrs={};}append(...n){this.children.push(...n);}setAttribute(k,v){this.attrs[k]=v;}}
const doc={createElement:t=>new Node(t)};
const texts=n=>[n.textContent,...n.children.map(texts)].join('|');
test('classify labels unified diff lines',()=>{assert.equal(D.classify('+a'),'add');assert.equal(D.classify('-a'),'del');assert.equal(D.classify('@@ -1 +1 @@'),'hunk');assert.equal(D.classify('--- revision 1'),'file');assert.equal(D.classify(' same'),'ctx');});
test('render shows counts, title change and safe text rows; empty diff says no changes',()=>{
  const diff={from_revision:1,to_revision:2,changed:true,stats:{added:2,removed:1,modified:1},lines:['--- revision 1','+++ revision 2','@@ -1 +1,2 @@','-old','+<b>new</b>','+more'],title:{from:'A',to:'B',changed:true},metadata:{source:{changed:false}}};
  const box=D.render(doc,diff);const t=texts(box);
  assert.match(t,/\+2 added · −1 removed · 1 modified/);assert.match(t,/“A” → “B”/);assert.match(t,/<b>new<\/b>/);
  const pre=box.children.find(c=>c.tag==='pre');assert.equal(pre.children.filter(c=>c.className.includes('diff-add')).length,2);
  assert.match(D.summary({changed:false,from_revision:1,to_revision:2}),/No changes/);
});
test('script and route are wired',()=>{assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/diffview\.js.*app\.js/);assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/diffview.js':'diffview.js'/);assert.match(fs.readFileSync('workbench/static/app.js','utf8'),/WorkbenchDiff\.render/);});
