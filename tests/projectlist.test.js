const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const P=require('../workbench/static/projectlist.js');
class Node{constructor(tag,text,className){this.tag=tag;this.textContent=text||'';this.className=className||'';this.children=[];}append(...n){this.children.push(...n);}}
test('BENCH-150: paused and archived projects move to collapsed groups at the end; active rows carry no status',()=>{
  const items=[{id:'a',name:'keg-watchdog',status:'paused'},{id:'b',name:'workbench',status:'active'},{id:'c',name:'old',status:'archived'},{id:'d',name:'claude-plugins',status:'paused'},{id:'e',name:'keg'}];
  const nav=new Node('nav'),opened=[];
  P.render(nav,items,{el:(t,x,c)=>new Node(t,x,c),row:p=>new Node('button',p.name,'nav-item'),isOpen:g=>g.items.some(p=>p.id==='d'),setOpen:(s,o)=>opened.push([s,o])});
  assert.deepEqual(nav.children.map(n=>n.textContent||n.children[0].textContent),['workbench','keg','Paused (2)','Archived (1)']);
  const [paused,archived]=nav.children.slice(2);
  assert.deepEqual(paused.children.slice(1).map(n=>n.textContent),['keg-watchdog','claude-plugins']);
  assert.deepEqual([paused.open,archived.open],[true,false]);
  archived.open=true;archived.ontoggle();assert.deepEqual(opened,[['archived',true]]);
  assert.deepEqual(P.split(items.filter(p=>p.status!=='archived')).groups.map(g=>g.status),['paused']);
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/projectlist\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/projectlist\.js'/);
});
test('bench_257 the project sort button names its order in visible text it is described by',()=>{
  const button={attrs:{},setAttribute(k,v){this.attrs[k]=v;}},hint={id:'project-sort-hint'};
  let key='updated';
  for(const mode of P.SORTS){
    P.showSort(button,hint,key);
    assert.equal(key,mode.key);
    assert.equal(button.attrs['aria-describedby'],hint.id);
    assert.ok(hint.textContent.includes(mode.description));
    assert.equal(button.textContent,mode.symbol);
    key=P.nextSort(key);
  }
  assert.equal(key,'updated');
});
