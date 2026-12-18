const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const R=require('../workbench/static/reviewdecision.js');
// BENCH-93: the review decision form shows only buttons until feedback is asked for.
let focused=null;
class Node{constructor(tag){this.tag=tag;this.children=[];this.className='';this.textContent='';this.attrs={};this.hidden=false;this.value='';}append(...n){this.children.push(...n);}setAttribute(k,v){this.attrs[k]=v;}removeAttribute(k){delete this.attrs[k];}focus(){focused=this;}}
const doc={createElement:t=>new Node(t)};
const all=n=>[n,...n.children.flatMap(all)];
const visible=n=>n.hidden?[]:[n,...n.children.flatMap(visible)];
const button=(root,text)=>visible(root).find(n=>n.tag==='button'&&n.textContent===text);
const textarea=root=>visible(root).find(n=>n.tag==='textarea');
const text=root=>visible(root).map(n=>n.textContent).join('|');
function setup(){const calls=[];const form=R.form(doc,{effects:R.effects({kind:'task',task:{id:'APP-1'}}),onDecide:async(action,feedback)=>{calls.push([action,feedback]);}});return {form,calls};}
test('BENCH-93: approve needs no text and no text box shows until asked; each item says what approve does',async()=>{
  const {form,calls}=setup();
  assert.equal(textarea(form),undefined);
  assert.match(text(form),/Approve marks APP-1 done/);
  await button(form,'Approve').onclick();
  assert.deepEqual(calls,[['approve','']]);
  assert.match(R.effects({kind:'document',document:{revision:2,task_id:'APP-1'}}).approve,/revision 2\. It starts no work; APP-1 still needs its own decision/);
  assert.match(R.effects({kind:'document',document:{revision:1}}).approve,/starts no work/);
  // BENCH-184: a decision on a cancelled or claimed task's document leaves the task as it is.
  assert.match(R.effects({kind:'document',document:{revision:1,task_id:'APP-1',task_status:'cancelled'}}).request_changes,/APP-1 stays cancelled/);
  assert.match(R.effects({kind:'document',document:{revision:1,task_id:'APP-1',task_status:'in_progress'}}).reject,/agent working on APP-1 keeps it/);
});
test('BENCH-93: request changes and reject open a focused box that requires text; cancel closes it',async()=>{
  for(const [name,action] of [['Request changes','request_changes'],['Reject','reject']]){
    const {form,calls}=setup();
    button(form,name).onclick();
    const box=textarea(form);assert.ok(box,name);assert.equal(focused,box);
    assert.equal(button(form,'Approve'),undefined,'decision buttons give way to Send and Cancel');
    const send=visible(form).find(n=>n.tag==='button'&&n.textContent.startsWith('Send'));
    await send.onclick();assert.deepEqual(calls,[]);assert.ok(visible(form).some(n=>n.attrs.role==='alert'),'empty feedback is refused');
    box.value='Needs tests';await send.onclick();assert.deepEqual(calls,[[action,'Needs tests']]);
    button(form,'Cancel').onclick();assert.equal(textarea(form),undefined);assert.ok(button(form,'Approve'));
  }
});
test('BENCH-93: add a note approves with optional text; buttons are disabled while a decision is pending',async()=>{
  const {form,calls}=setup();
  button(form,'Add a note').onclick();textarea(form).value='Looks good';
  await button(form,'Approve with note').onclick();
  assert.deepEqual(calls,[['approve','Looks good']]);
  let release;const pending=R.form(doc,{effects:R.effects({kind:'task',task:{id:'APP-1'}}),onDecide:()=>new Promise(resolve=>release=resolve)});
  const run=button(pending,'Approve').onclick();
  assert.ok(all(pending).filter(n=>n.tag==='button').every(n=>n.disabled));
  release();await run;assert.equal(button(pending,'Approve').disabled,false);
});
test('BENCH-93: review queue and document page share the decision form; script is served',()=>{
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/reviewdecision\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/reviewdecision.js': 'reviewdecision.js'/);
});
test('BENCH-94: a document chooses its buttons and asks single and multi-select questions as plain text, none preselected',async()=>{
  const request={actions:['approve','request_changes'],questions:[
    {id:'transport',prompt:'Transport?',type:'single',options:[{id:'poll',label:'<b>Poll</b>'},{id:'hook',label:'Webhook',description:'Needs a URL'}],recommended:'poll'},
    {id:'alerts',prompt:'Alerts?',type:'multiple',options:[{id:'review',label:'Reviews'},{id:'done',label:'Done'}]}]};
  const calls=[];const form=R.form(doc,{effects:R.effects({kind:'document',document:{revision:1}}),request,onDecide:async(...args)=>{calls.push(args);}});
  const inputs=visible(form).filter(n=>n.tag==='input'&&n.type!=='text');
  assert.deepEqual(inputs.map(n=>[n.type,n.checked]),[['radio',false],['radio',false],['checkbox',false],['checkbox',false]]);
  assert.ok(all(form).some(n=>n.textContent==='<b>Poll</b>'),'option text is set as text');
  assert.ok(all(form).some(n=>n.textContent==='Recommended'));
  assert.equal(button(form,'Reject'),undefined);
  await button(form,'Approve').onclick();
  assert.deepEqual(calls,[]);assert.match(text(form),/Answer every question first: Transport\?; Alerts\?/);
  inputs[1].checked=true;inputs[2].checked=inputs[3].checked=true;
  await button(form,'Approve').onclick();
  assert.deepEqual(calls,[['approve','',[{question_id:'transport',option_ids:['hook']},{question_id:'alerts',option_ids:['review','done']}]]]);
  assert.deepEqual(R.describeAnswers(request,calls[0][2]),[{prompt:'Transport?',choices:['Webhook'],note:''},{prompt:'Alerts?',choices:['Reviews','Done'],note:''}]);
  const asked=R.form(doc,{effects:R.effects({kind:'document',document:{revision:1}}),request:{actions:['request_changes'],questions:request.questions.slice(0,1)},onDecide:async(...args)=>{calls.push(args);}});
  assert.deepEqual(visible(asked).filter(n=>n.tag==='button'&&!n.className.includes('text-button')).map(n=>n.textContent),['Send answers','Request changes']);
  button(asked,'Request changes').onclick();textarea(asked).value='Neither';
  await visible(asked).find(n=>n.textContent==='Send: request changes').onclick();
  assert.deepEqual(calls.at(-1),['request_changes','Neither',[]],'request changes never forces a listed option');
});
test('BENCH-106: typed feedback and chosen answers survive a redraw; sending or cancelling clears them',async()=>{
  const request={actions:['approve','request_changes'],questions:[{id:'transport',prompt:'Transport?',type:'single',options:[{id:'poll',label:'Poll'},{id:'hook',label:'Webhook'}]}]};
  const calls=[];
  const build=key=>R.form(doc,{effects:R.effects({kind:'document',document:{revision:1}}),request,draftKey:key,onDecide:async(...args)=>{calls.push(args);}});
  const choices=form=>visible(form).filter(n=>n.tag==='input'&&n.type!=='text');
  const first=build('document:DOC-1@1');
  button(first,'Request changes').onclick();
  textarea(first).value='half typed';textarea(first).oninput();
  const radios=choices(first);radios[1].checked=true;radios[1].onchange();
  const redrawn=build('document:DOC-1@1');
  assert.equal(textarea(redrawn).value,'half typed');
  assert.equal(textarea(redrawn).attrs['data-restore-focus'],'true');
  assert.deepEqual(choices(redrawn).map(n=>n.checked),[false,true]);
  assert.equal(textarea(build('document:DOC-2@1')),undefined,'another item gets no draft');
  button(redrawn,'Cancel').onclick();
  assert.equal(textarea(build('document:DOC-1@1')),undefined,'cancel drops the typed text');
  assert.deepEqual(choices(build('document:DOC-1@1')).map(n=>n.checked),[false,true],'chosen answers stay until sent');
  const sending=build('document:DOC-1@1');
  button(sending,'Request changes').onclick();textarea(sending).value='Please add tests';
  await visible(sending).find(n=>n.tag==='button'&&n.textContent.startsWith('Send')).onclick();
  assert.equal(calls.length,1);
  assert.deepEqual(choices(build('document:DOC-1@1')).map(n=>n.checked),[false,false],'a sent decision clears its draft');
});
