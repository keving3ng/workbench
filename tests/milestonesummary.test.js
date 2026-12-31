'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const Summary=require('../workbench/static/milestonesummary.js');
const base={done:12,counted:28,cancelled:1,percent:43,open:16,overlapping:2,decisions_for_kevin:1,actions_for_kevin:0,
  states:{running:1,executable:1,waiting_on_dependencies:12,blocked:0,awaiting_human:1,unknown:1},
  external_blockers:[{id:'OPS-1'}],cycles:[],partial:false,missing:[],hidden_actions:0,
  next_action:{id:'APP-3',title:'Pick a design',action:'decide',urgency:1,impact:4}};
test('BENCH-241: milestone summary lines show done over non-cancelled, states, real decisions and the next step',()=>{
  const card=Summary.lines(base,false),detail=Summary.lines(base,true);
  assert.equal(card[0],'12/28 done · 43% · 1 cancelled · 16 open');
  assert.ok(card[1].includes('1 can start now')&&card[1].includes('12 waiting on other tickets')&&!card[1].includes('blocked'));
  assert.equal(card[2],'1 decision for you');
  assert.equal(card[3],'Next: Decide APP-3 · Pick a design (P1 · frees 4 more)');
  assert.equal(card.length,4);
  assert.ok(detail.some(line=>line.includes('OPS-1'))&&detail.some(line=>line.includes('2 open tickets')));
  const idle=Summary.lines({...base,open:0,decisions_for_kevin:0,next_action:null,overlapping:0,external_blockers:[],
    states:{running:0,executable:0,waiting_on_dependencies:0,blocked:0,awaiting_human:0,unknown:0}},true);
  assert.deepEqual(idle.slice(1),['Nothing open']);
  assert.deepEqual(Summary.lines(undefined,true),[]);
  const shipping=Summary.lines({...base,next_action:null,states:{...base.states,awaiting_release:1}},false);
  assert.equal(shipping[3],'Next: waiting for a release','BENCH-441');
});
