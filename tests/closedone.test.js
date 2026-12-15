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
test('BENCH-160: one tap sends done with the optional note as the result and clears the blocker',async()=>{
  const sent=[];
  for(const note of ['','  Shipped already  ']){
    const form=C.form(doc,{...ready,status:'blocked'},change=>sent.push(change));
    const [input,button]=form.children;
    assert.equal(button.textContent,'Close as done');
    input.value=note;
    await form.onsubmit({preventDefault(){}});
  }
  assert.deepEqual(sent,[
    {version:3,status:'done',result:C.RESULT,blocker:null},
    {version:3,status:'done',result:C.RESULT+' Shipped already',blocker:null},
  ]);
});
