'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require.resolve('../workbench/static/app.js'),'utf8');
class Node {
  constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.attrs={};const classes=new Set();
    this.classList={add:c=>classes.add(c),contains:c=>classes.has(c),toggle:(c,force)=>{const on=force===undefined?!classes.has(c):force;if(on)classes.add(c);else classes.delete(c);return on;}};}
  append(...nodes){this.children.push(...nodes);}
  setAttribute(name,value){this.attrs[name]=value;}
}
function load(){
  const context={el:(tag,text)=>new Node(tag,text)};
  vm.createContext(context);
  const start=source.indexOf('// Review text the reader expanded');
  vm.runInContext(source.slice(start,source.indexOf('async function loadReviewContent(')),context);
  return context;
}
const LONG=2000;
test('expanded review text survives the refresh redraw; collapse, other documents and short text behave',()=>{
  const c=load(),open=key=>c.collapsible(new Node('p'),LONG,key);
  const first=open('document:DOC-1@2');
  assert.equal(first.children[0].classList.contains('collapsed'),true);
  first.children[1].onclick();
  const redrawn=open('document:DOC-1@2');
  assert.equal(redrawn.children[0].classList.contains('collapsed'),false);
  assert.equal(redrawn.children[1].attrs['aria-expanded'],'true');
  assert.equal(open('document:DOC-2@1').children[0].classList.contains('collapsed'),true);
  redrawn.children[1].onclick();
  assert.equal(open('document:DOC-1@2').children[0].classList.contains('collapsed'),true);
  assert.equal(c.collapsible(new Node('p'),100,'task:X-1').classList.contains('collapsed'),false);
  assert.match(source,/document\.querySelector\('dialog\[open\]'\)\|\|isWritingReview\(\)\)updateReviewBadge\(\)/);
});
