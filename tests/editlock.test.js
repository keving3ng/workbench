const test=require('node:test');const assert=require('node:assert/strict');
const Lock=require('../workbench/static/editlock.js');
const button=()=>({attrs:{},setAttribute(k,v){this.attrs[k]=v;}});
const doc={createElement:tag=>({tagName:tag})};
test('bench_257 a claimed task explains its disabled Edit button in visible linked text',()=>{
  for(const [claimed,disabled] of [[true,true],[false,false]]){
    const edit=button(),note=Lock.apply(doc,edit,{id:'APP-1',claim_active:claimed});
    assert.equal(edit.disabled,disabled);
    if(!claimed){assert.equal(note,null);assert.equal(edit.attrs['aria-describedby'],undefined);continue;}
    assert.ok(note.textContent);assert.equal(note.tagName,'p');assert.equal(edit.attrs['aria-describedby'],note.id);assert.equal('title' in edit,false);
  }
});
