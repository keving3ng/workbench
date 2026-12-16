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
  assert.equal((empty.match(/class="dash-empty"/g)||[]).length,9);
  assert.deepEqual([0,1,3,5,30].map(D.heatLevel),[0,1,2,3,4]);
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/dashboard\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/dashboard\.js'/);
});
test('BENCH-164: one headline day and date per queue, urgent first, growing without a date, P3 count and measured error',()=>{
  const empty={state:'empty',tickets:0,points:0,estimated:0};
  const burndown={
    speed:{points_per_day:2.5,arrivals_per_day:1,tickets_per_day:1,history_days:42,active_days:30},
    queues:{
      urgent:{state:'ok',tickets:2,points:5,estimated:0,days:2,date:'2026-12-17',safe_days:3,safe_date:'2026-12-18',error_days:1.4},
      ready:{state:'growing',tickets:4,points:10,estimated:1,days:4,points_per_day:2.5,arrivals_per_day:3.25,error_days:null},
      blocked:empty,blocked_user:empty,blocked_other:empty,
      all:{state:'ok',tickets:4,points:10,estimated:1,days:4,date:'2026-12-18',safe_days:null,safe_date:null},
    },
    left_out:{p3:3,person:1,date:0},
    done:[{key:'today',tickets:2,points:5,previous_tickets:3,previous_points:6},{key:'all',tickets:40,points:90,previous_tickets:30,previous_points:70}],
    fun:[{key:'slowest',value:90000,detail:'<b>Big</b>',task_id:'APP-1'},{key:'hot_project',value:3,detail:'app'},{key:'unknown',value:1}],
    method:{half_life_days:14,history_days:42,replay_days:30,runs:500,bulk_size:5,excluded:{bulk:5,cancelled:0},estimated_open:1,inactive_projects_left_out:true},
  };
  const html=D.render({burndown},id=>id==='app'?'App':id);
  const values=[...html.matchAll(/dash-forecast"><span class="dash-tile-label">([^<]*)<\/span><span class="dash-tile-value">([^<]*)</g)].map(m=>[m[1],m[2]]);
  assert.deepEqual(values.map(v=>v[1]),['about 2 days, Dec 17','Growing','Nothing left','about 4 days, Dec 18']);
  assert.match(values[0][0],/P0 and P1/);
  assert.ok(!values.some(v=>/–/.test(v[1])),'no range in a headline');
  assert.match(html,/Later, safer date: Dec 18\./);
  assert.match(html,/safer date is more than a year out/);
  assert.match(html,/3\.3 pts a day in, 2\.5 done/);
  assert.match(html,/Left out of every queue: 3 P3 tickets \(wanted, not now\)\. Not work agents can start: 1 waiting on you\./);
  assert.match(html,/P0 and P1 work usually off by about 1 day; P0–P2 work not measured yet/);
  assert.match(html,/▼ 1 vs yesterday \(3\)/);
  assert.match(html,/\+10 in 30 days/);
  assert.match(html,/href="\/#APP-1">&lt;b&gt;Big&lt;\/b&gt;/);
  assert.match(html,/Project on a hot streak<\/span><b>App/);
  assert.match(html,/here: 5 bulk\)/);
  assert.equal((html.match(/class="dash-fun"><li>/g)||[]).length,1);
  assert.equal((html.match(/<li><span class="dash-tile-label">/g)||[]).length,2);
  assert.deepEqual([{days:1,date:'2026-12-16'},{days:null},{days:3}].map(D.headline),['about 1 day, Dec 16','More than a year','about 3 days']);
});
