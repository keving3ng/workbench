const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Node {
  constructor(tag,text='',className=''){this.tagName=tag;this.textContent=text;this.className=className;this.children=[];this.attrs={};}
  append(...nodes){for(const node of nodes){if(typeof node==='string'){this.children.push(new Node('text',node));}else if(node){node.parent=this;this.children.push(node);}}}
  setAttribute(key,value){this.attrs[key]=value;}
}

test('task list delivery disclosure links to commit and live release',()=>{
  const source=fs.readFileSync('workbench/static/app.js','utf8');
  const el=(tag,text='',className='')=>new Node(tag,text,className);
  const context={el,dot:()=>el('span'),cancellationLabel:()=>'',names:{ready:'Ready'},workTypes:{planned:'Planned'},
    priorities:['P0','P1','P2','P3'],priorityHelp:['Critical','High','Normal','Low'],date:()=>'',time:()=>'',tab:'ready',
    WorkbenchBlockers:{badges:()=>null},routeState:()=>({}),WorkbenchNavigation:{build:()=>''},location:{pathname:'/'},projects:[{id:'app',repo_url:'https://github.com/acme/app'}],
    document:{createTextNode:text=>text}};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function taskRow('),source.indexOf('function projectTimestamp(')),context);
  const row=context.taskRow({id:'APP-1',title:'Release feature',status:'ready',priority:1,complexity:3,work_type:'planned',labels:[],depends_on:[],blocked_by:[],
    project_id:'app',delivery_receipt:{commit_sha:'abc123',branch:'main',release_id:'r-42',live_url:'https://app.example',health_status:'healthy'}});
  const disclosure=row.children.find(child=>child.className==='delivery-list-popover');
  assert.ok(disclosure);
  assert.equal(disclosure.children[0].textContent,'Delivery · healthy');
  const links=disclosure.children[1].children.filter(child=>child.tagName==='a');
  assert.deepEqual(links.map(link=>link.href),['https://github.com/acme/app/commit/abc123','https://app.example']);
});

test('task detail includes the structured Delivery & Release disclosure',()=>{
  const source=fs.readFileSync('workbench/static/app.js','utf8');
  assert.match(source,/Delivery & Release · '\+receipt\.health_status/);
  assert.match(source,/View commit ↗/);
  assert.match(source,/Open live release ↗/);
});
