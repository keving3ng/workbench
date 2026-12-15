const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');
const P=require('../workbench/static/pictures.js');
class Node{constructor(tag){this.tag=tag;this.children=[];}append(...n){this.children.push(...n);}}
const doc={createElement:t=>new Node(t),createTextNode:t=>({text:t})};
const images=n=>(n.tag==='img'?[n]:[]).concat(...(n.children||[]).map(images));
test('BENCH-152: artifact pictures show and open full size; other addresses never load',()=>{
  const shown=P.picture(doc,'Hero',`artifact:art-0123456789ab`);
  assert.equal(shown.tag,'a');assert.equal(shown.href,'/api/artifacts/ART-0123456789AB/view');assert.equal(shown.target,'_blank');
  assert.deepEqual(images(shown).map(i=>[i.src,i.alt]),[['/api/artifacts/ART-0123456789AB/view','Hero']]);
  assert.equal(images(P.picture(doc,'',`/api/artifacts/ART-0123456789AB/download`)).length,1);
  for(const source of ['https://evil.example/x.png','//evil.example/x.png','http://localhost/api/artifacts/ART-0123456789AB/view','data:image/png;base64,AAAA','artifact:ART-1'])
    assert.equal(images(P.picture(doc,'x',source)).length,0,source);
  const link=P.picture(doc,'Mock',`https://evil.example/x.png`);assert.equal([link.tag,link.href,link.textContent].join(' '),'a https://evil.example/x.png Mock');
  assert.match(fs.readFileSync('workbench/static/index.html','utf8'),/pictures\.js.*app\.js/);
  assert.match(fs.readFileSync('workbench/server.py','utf8'),/'\/pictures.js': 'pictures.js'/);
});
