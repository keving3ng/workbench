const test=require('node:test');const assert=require('node:assert/strict');
const C=require('../workbench/static/closedone.js');
class Node{constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.value='';}append(...n){this.children.push(...n);}setAttribute(k,v){this.attrs[k]=v;}}
const doc={createElement:t=>new Node(t)};
const ready={id:'APP-1',status:'ready',version:3,claim_active:false};
test('BENCH-160: close as done shows only on unclaimed ready or blocked tickets',()=>{
  for(const status of ['ready','blocked'])assert.ok(C.form(doc,{...ready,status},()=>{}),status);
  for(const status of ['needs_spec','in_progress','review','done','cancelled'])assert.equal(C.form(doc,{...ready,status},()=>{}),null,status);
  assert.equal(C.form(doc,{...ready,claim_active:true},()=>{}),null);
});
test('BENCH-160, BENCH-424: one tap sends done with the optional note as the result and clears the blocker',async()=>{
  const sent=[],done={version:3,status:'done',blocker:null};
  for(const note of ['','  Shipped already  ']){
    const form=C.form(doc,{...ready,status:'blocked'},change=>sent.push(change));
    assert.equal(form.children[1].textContent,'Close as done');
    form.children[0].value=note;
    await form.onsubmit({preventDefault(){}});
  }
  assert.deepEqual(sent,[{...done,result:C.RESULT},{...done,result:C.RESULT+' Shipped already'}]);
  const shown={id:'DOC-1',revision:2,title:'Plan',task_id:'APP-1',task_version:7};
  assert.deepEqual(C.documentChange({...shown,task_has_result:true}),{version:7,status:'done'});
  assert.deepEqual(C.documentChange({...shown,task_has_result:false}),{version:7,status:'done',result:'Reviewed and approved DOC-1 revision 2: Plan'});
});
