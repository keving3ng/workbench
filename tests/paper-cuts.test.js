const test=require('node:test');const assert=require('node:assert/strict');
const Links=require('../workbench/static/links.js');
const Rule=require('../workbench/static/schedulerule.js');
const Connection=require('../workbench/static/connection.js');

test('BENCH-120: repo web URL converts git@ and ssh remotes and keeps http',()=>{
  assert.equal(Links.repoWebUrl('git@github.com:keving3ng/vball-tracker.git'),'https://github.com/keving3ng/vball-tracker');
  assert.equal(Links.repoWebUrl('ssh://git@github.com/keving3ng/jem.git'),'https://github.com/keving3ng/jem');
  assert.equal(Links.repoWebUrl('https://github.com/keving3ng/workbench'),'https://github.com/keving3ng/workbench');
  assert.equal(Links.repoWebUrl('/Users/kevin/code/local'),'');
  assert.equal(Links.repoWebUrl(''),'');
});

test('BENCH-120: commit URLs work for repo names containing dots',()=>{
  assert.equal(Links.commitUrl('https://github.com/keving3ng/kgeng.dev','abc123'),'https://github.com/keving3ng/kgeng.dev/commit/abc123');
  assert.equal(Links.commitUrl('git@github.com:keving3ng/kgeng.dev.git','abc123'),'https://github.com/keving3ng/kgeng.dev/commit/abc123');
  assert.equal(Links.commitUrl('git@gitlab.com:a/b.git','abc123'),'');
});

test('BENCH-120: non-JSON responses become a readable error instead of a parse error',async()=>{
  const html={ok:false,status:502,text:async()=>'<html>Bad gateway</html>'};
  await assert.rejects(Connection.readJson(html),error=>{assert.match(error.message,/reach Workbench/);assert.doesNotMatch(error.message,/Unexpected token/);assert.equal(error.unreachable,true);return true;});
  const json={ok:true,status:200,text:async()=>'{"a":1}'};
  assert.deepEqual(await Connection.readJson(json),{a:1});
  const apiError={ok:false,status:409,text:async()=>'{"error":"Stale"}'};
  assert.deepEqual(await Connection.readJson(apiError),{error:'Stale'});
});

test('BENCH-120: interval form keeps minutes and seconds-only rules intact',()=>{
  assert.equal(Rule.intervalMinutes({kind:'interval',seconds:1800,minutes:30}),30);
  assert.equal(Rule.intervalMinutes({kind:'interval',seconds:90}),1.5);
  assert.equal(Rule.intervalMinutes({kind:'interval',hours:6}),360);
  assert.equal(Rule.intervalMinutes({kind:'interval'}),1440);
  assert.deepEqual(Rule.recurrenceFromForm({recurrence_kind:'interval',interval_minutes:'30'}),{kind:'interval',minutes:30});
  assert.deepEqual(Rule.recurrenceFromForm({recurrence_kind:'daily',daily_time:' 03:15 '}),{kind:'daily',time:'03:15'});
});

test('BENCH-120: daily and cron labels say UTC',()=>{
  assert.equal(Rule.ruleLabel({recurrence_label:'Daily at 02:00',recurrence:{kind:'daily',time:'02:00'}}),'Daily at 02:00 UTC');
  assert.equal(Rule.ruleLabel({recurrence:{kind:'daily',time:'02:00',label:'Daily at 02:00 UTC'}}),'Daily at 02:00 UTC');
  assert.equal(Rule.ruleLabel({recurrence:{kind:'cron',cron:'0 2 * * *'}}),'Cron (0 2 * * *) UTC');
  assert.equal(Rule.ruleLabel({recurrence:{kind:'interval',minutes:30,label:'Every 30 minutes'}}),'Every 30 minutes');
});
