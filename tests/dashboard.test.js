const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const D=require('../workbench/static/dashboard.js');
const days=['2026-12-14','2026-12-15'];
const data={
  wip:{counts:{in_progress:3,blocked:2,review:1,ready:4},blocked_by_owner:{user:1,agent:1,other:0}},
  throughput:{days,series:[{key:'app',counts:[1,2],total:3},{key:'other',counts:[0,1],total:1}]},
  flow:{days,created:[2,1],done:[1,3],net:-1},
  cycle_time:{weeks:[{start:'2026-12-01',count:0,median_seconds:null,p90_seconds:null},{start:'2026-12-08',count:2,median_seconds:5400,p90_seconds:90000}],
    distribution:[{label:'< 1h',count:0},{label:'1–4h',count:2}]},
  projects:[{project_id:'app',name:'<App>',done:3,events:9}],
  agents:{days,series:[{key:'claude-mac',counts:[1,0],total:1}]},
  heatmap:{start:'2026-12-14',counts:[0,4]},
};
test('BENCH-151: homepage dashboard renders every chart from the aggregate, escaped and linked',()=>{
  const html=D.render(data,id=>id==='app'?'App & co':id);
  assert.equal((html.match(/class="dash-svg/g)||[]).length,5);
  assert.match(html,/App &amp; co/);
  assert.match(html,/&lt;App&gt;/);
  assert.doesNotMatch(html,/<App>/);
  assert.match(html,/class="dash-fill other"/);
  assert.match(html,/href="\/\?status=blocked" data-state="blocked"/);
  assert.match(html,/1 on you · 1 on agents/);
  assert.match(html,/href="\/\?project=app"/);
  assert.match(html,/Backlog shrank by 1/);
  assert.match(html,/median 1\.5h, p90 1\.0d/);
  assert.match(html,/2026-12-15: 4 done/);
  assert.doesNotMatch(html,/style=/,'the CSP blocks inline styles');
  const empty=D.render({},id=>id);
  assert.equal((empty.match(/class="dash-empty"/g)||[]).length,6);
  assert.deepEqual([0,1,3,5,30].map(D.heatLevel),[0,1,2,3,4]);
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/dashboard\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/dashboard\.js'/);
});
