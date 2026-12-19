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
  assert.equal((html.match(/class="dash-svg/g)||[]).length,6);
  assert.match(html,/App &amp; co/);
  assert.match(html,/&lt;App&gt;/);
  assert.doesNotMatch(html,/<App>/);
  assert.match(html,/class="dash-fill other"/);
  assert.match(html,/href="\/\?status=blocked" data-state="blocked"/);
  assert.match(html,/1 on you · 1 on agents/);
  assert.match(html,/href="\/\?project=app"/);
  assert.match(html,/Backlog shrank by 1/);
  assert.match(html,/typical 1\.5h, slowest 10% 1\.0d/);
  assert.match(html,/data-tip="Tue Dec 15: 4 tickets done"/);
  assert.doesNotMatch(html,/style=/,'the CSP blocks inline styles');
  const empty=D.render({},id=>id);
  assert.equal((empty.match(/class="dash-empty"/g)||[]).length,10);
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/dashboard\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/dashboard\.js'/);
});
test('BENCH-164, BENCH-203: one headline day and date per queue, urgent first, growing without a date, P3 count, measured error, record days named',()=>{
  const empty={state:'empty',tickets:0,points:0,estimated:0};
  const burndown={
    speed:{points_per_day:2.5,arrivals_per_day:1,tickets_per_day:1,history_days:42,active_days:30,
      outlier_days:[{day:'2026-12-09',tickets:150},{day:'2026-12-10',tickets:200}]},
    queues:{
      urgent:{state:'ok',tickets:2,points:5,estimated:0,days:2,date:'2026-12-17',safe_days:3,safe_date:'2026-12-18',error_days:1.4},
      ready:{state:'growing',tickets:4,points:10,estimated:1,days:4,points_per_day:2.5,arrivals_per_day:3.25,error_days:null},
      blocked:empty,blocked_user:empty,blocked_other:empty,
      all:{state:'ok',tickets:4,points:10,estimated:1,days:4,date:'2026-12-18',safe_days:null,safe_date:null},
    },
    left_out:{p3:3,person:1,date:0},
    done:[{key:'today',tickets:2,points:5,previous_tickets:3,previous_points:6},{key:'all',tickets:40,points:90,previous_tickets:30,previous_points:70}],
    fun:[{key:'slowest',value:90000,detail:'<b>Big</b>',task_id:'APP-1'},{key:'hot_project',value:3,detail:'app'},{key:'unknown',value:1}],
    method:{outlier_multiple:3,half_life_days:14,history_days:42,replay_days:30,runs:500,bulk_size:5,excluded:{bulk:5,cancelled:0},estimated_open:1,inactive_projects_left_out:true},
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
  assert.match(html,/record days, over 3× a usual busy day: Dec 9 \(150 tickets\), Dec 10 \(200 tickets\)/);
  assert.equal((html.match(/class="dash-fun"><li>/g)||[]).length,1);
  assert.equal((html.match(/<li><span class="dash-tile-label">/g)||[]).length,2);
  assert.deepEqual([{days:1,date:'2026-12-16'},{days:null},{days:3}].map(D.headline),['about 1 day, Dec 16','More than a year','about 3 days']);
});
test('BENCH-202: sizes read in the chosen unit and the note names each unit\'s replay error',()=>{
  const queue={state:'ok',tickets:1,points:40,estimated:0,days:2,date:'2026-12-17'};
  const method={unit:'usage',unit_errors:{complexity:2,usage:1,count:null},usage_tickets:3,excluded:{}};
  const html=D.render({burndown:{speed:{points_per_day:20},queues:{ready:queue},method}},id=>id);
  assert.match(html,/1 ticket · 40 turns/);
  assert.match(html,/complexity off by 2 days, agent usage off by 1 day, ticket count not measured/);
  assert.doesNotMatch(D.render({burndown:{queues:{ready:queue},method:{}}},id=>id),/\d turns|Unit:|Record days:|as record days/);
});
test('BENCH-165: tight round scales, short dates, labelled six-month grid with a spread key, agent families, tap readout',()=>{
  for(const peak of [1,2,3,4,5,7,9,13,26,49,51,99,101,267,499,999,0.4,2.6,26.5]){
    const sc=D.scale(peak,Number.isInteger(peak));
    assert.ok(sc.max>=peak&&peak/sc.max>2/3,`peak ${peak} on 0–${sc.max}`);
  }
  assert.deepEqual([267,26].map(v=>D.scale(v).max),[300,30]);
  const counts=Array(182).fill(0);[40,41,42,43,44,45,46,47].forEach((d,i)=>{counts[d]=i+1;});counts[181]=20;
  assert.deepEqual(D.heatSteps(counts).map(s=>[s.level,s.from,s.to]),[[0,0,0],[1,1,3],[2,4,5],[3,6,7],[4,8,20]]);
  const agents={days,series:[{key:'other',counts:[3,3],total:6},{key:'bullpen',counts:[1,0],total:1},{key:'codex',counts:[0,1],total:1}]};
  const html=D.render({...data,agents,heatmap:{start:'2026-06-17',counts},cycle_time:{...data.cycle_time,weeks:[
    {start:'2026-12-01',count:3,median_seconds:600,p90_seconds:93600},{start:'2026-12-08',count:2,median_seconds:900,p90_seconds:7200}]}},id=>id);
  assert.doesNotMatch(html,/\d{4}-\d\d-\d\d|\d\d\/\d\d|p90|median/,'dates read "Jun 17" and times "typical"/"slowest 10%"');
  assert.match(html,/since Jun 17\./);
  for(const label of ['>Jul<','>Aug<','>Dec<','>Mon<','>Wed<','>Fri<'])assert.ok(html.includes(label),label);
  assert.match(html,/dash-heat-key[^]*>Less<[^]*dash-swatch h4"><\/span>8–20<\/li><li>More</);
  assert.match(html,/>15m<[^]*>30h</,'each cycle chart has its own unit and scale');
  const key=html.match(/aria-label="Agent runs per day by agent family"[^]*?<ul class="dash-legend">(.*?)<\/ul>/)[1];
  assert.deepEqual([...key.matchAll(/<\/span>([^<]*) <b>/g)].map(m=>m[1]),['Bullpen','Codex','Other']);
  assert.match(key,/^<li><span class="dash-swatch s1">.*<li><span class="dash-swatch other">/);
  const slot=(keys,k)=>D.render({throughput:{days,series:keys.map(key=>({key,counts:[1,0],total:1}))}},id=>id)
    .match(new RegExp(`dash-swatch (\\w+)"></span>${k} `))[1];
  assert.equal(slot(['app','ops','web'],'ops'),slot(['web','ops','app','other'],'ops'),'a project keeps its colour');
  const listeners={};
  const readout={textContent:''};
  const item={getAttribute:()=>'Tue Dec 15: 4 tickets done',classList:{add(){}},closest:()=>panel};
  const panel={querySelector:q=>(q==='.dash-readout'?readout:null)};
  D.attach({addEventListener:(type,fn)=>{listeners[type]=fn;}});
  listeners.click({target:{closest:()=>item}});
  assert.equal(readout.textContent,'Tue Dec 15: 4 tickets done','a tap shows the day');
});
