import {assert,it,expect} from 'vitest'
import {classifyHeadingPattern,computePlanCards,computePlanStats,indentPlanRows,shiftPlanPages,togglePlanSplit,changePlan,planOverlapAt,foldShortCards,recomputePlanSplits} from './splitPlan'
import {cloneData as clone} from './geometry'
import {plan} from '../fixtures'
it('classifies heading numbering in priority order',()=>{
for(const [title,expected] of [
 ['知识点一','知识点X'],['第1章 集合','第X章'],['一、集合','一、二、三、'],
 ['题型一','题型/考点/储备/方法'],['1. 集合','1. 2. 3.'],['2. 集合','1. 2. 3.'],
 ['3. 集合','1. 2. 3.'],['1.1 集合','1.1'],['1.1.1 集合','1.1.1'],
 ['第2课时','第X课时'],['第 2 课时','第X课时'],['第十二节','第X节/讲/课/§'],
 ['§ 2','第X节/讲/课/§'],['微专题','专题/重难点/微专题'],
 ['（1）','(1) (2) / ① ②'],['① 集合','(1) (2) / ① ②'],['附录','其他']])
 assert.equal(classifyHeadingPattern(title),expected,title);
})
it('tracks the next candidate even across suppressed parents and honours explicit overrides',()=>{
let seed=53
const random=(n:number)=>(seed=seed*16807%2147483647)%n
for(let i=0;i<100;i++){
const base=random(4)+1
const raw=Array.from({length:32},(_,j)=>({level:random(6)+1,title:String(j),page:j>>2,override:[null,true,false,null][random(4)]}))
const candidate=(e:typeof raw[number])=>e.override??e.level<=base
for(const skip of [true,false]){
const result=recomputePlanSplits(raw,base,skip)
raw.forEach((e,j)=>{
const next=raw.slice(j+1).find(candidate)
expect(result[j].split).toBe(candidate(e)&&!(e.override===null&&skip&&next?.page===e.page&&next.level>e.level))
})
}
}
})
it('builds cards and statistics and folds only eligible short sections',()=>{
const p={...plan(),total_pages:10,offset:2,overlap_keys:[[3,'父标题'],[6,'E']] as [number,string][],items:recomputePlanSplits([
{level:1,title:'前言',page:1,override:false},{level:2,title:'A',page:2},{level:1,title:'父标题',page:3},{level:2,title:'B',page:3},{level:3,title:'别名',page:3,override:false},{level:2,title:'C',page:4},{level:2,title:'D',page:4},{level:2,title:'E',page:6}],2)}
const expected=[[2,3,2],[3,3,1],[4,4,1],[4,6,3],[6,8,3]]
const cards=computePlanCards(p);
assert.equal(cards[0].frontmatter,true);assert.deepEqual(cards[0].indices,[0]);
assert.deepEqual(cards[1].indices,[1]);assert.equal(cards[1].splitIndex,1);
assert.deepEqual(cards[2].parentIndices,[2]);assert.equal(cards[2].splitIndex,3);assert.deepEqual(cards[2].indices,[2,3,4]);
assert.deepEqual(cards.filter(c=>!c.frontmatter).map(c=>[c.startPage,c.endPage,c.pages]),expected);
assert.deepEqual(computePlanStats(p),{pdfCount:5,averagePages:1.6,boundaryPages:3});
const before=clone(p);
assert.equal(foldShortCards(p,1),true);
assert.equal(p.items[1].split,true); // First emitted card is always kept.
assert.equal(p.items[3].override,false);assert.equal(p.items[5].override,false);
assert.equal(p.items[6].split,true); // Shared next boundary extends this card to 3 pages.
assert.equal(before.items[3].override,null);
const one={...plan(),base_level:1,total_pages:2,offset:0,items:[{orig_level:1,level:1,title:'唯一',page:1,override:null,split:true}]};
assert.equal(foldShortCards(one,2),false);assert.equal(togglePlanSplit(one,[0]),false);
assert.equal(indentPlanRows(one,[0],1),false);assert.equal(one.items[0].level,1);
assert.equal(computePlanStats({...one,items:[]}).averagePages,0);
})
it('requires strictly decreasing same-page parent levels',()=>{
const cross={...plan(),base_level:3,total_pages:20,offset:0,overlap_keys:[[12,'3. 交比的概念及性质']] as [number,string][],items:recomputePlanSplits([
 {level:1,title:'第5章',page:10,override:null,split:false},
 {level:2,title:'第一节',page:10,override:null,split:false},
 {level:3,title:'一、单比与交比',page:10,override:null,split:true},
 {level:3,title:'3. 交比的概念及性质',page:12,override:false,split:false},
 {level:4,title:'4. 交比的射影不变性',page:12,override:false,split:false},
 {level:3,title:'二、调和点列与极点极线',page:12,override:null,split:true}],3)};
const crossCards=computePlanCards(cross);
assert.equal(crossCards.length,2);
assert.deepEqual(crossCards[0].parentIndices,[0,1]);
assert.deepEqual(crossCards[0].childIndices,[3,4]);
assert.deepEqual(crossCards[1].parentIndices,[]);
assert.deepEqual(crossCards[1].indices,[5]);
assert.equal(planOverlapAt(cross,5),false);
assert.equal(crossCards[0].endPage,11);
})
it('respects level clamps, overrides and minimum split count',()=>{
const p=plan()
p.items[2].level=4;p.items[2].override=true
expect(indentPlanRows(p,[1,2],1)).toBe(true)
expect(p.items[1]).toMatchObject({level:3,split:false,orig_level:2})
expect(p.items[2].override).toBe(true)
expect(indentPlanRows(p,[0],-1)).toBe(false)
changePlan(p,d=>d.base_level=1)
expect(togglePlanSplit(p,[0,2])).toBe(false)
expect(togglePlanSplit(p,[0,1])).toBe(true)
expect(p.items[1].override).toBe(true)
})
it('shifts pages -1/+1 safely, splits unmasked same-page parents and clears orig_page on restore',()=>{
const p={...plan(),base_level:3,offset:2,total_pages:12,items:recomputePlanSplits([
 {level:3,title:'6.3',page:2},{level:2,title:'第七章',page:4},{level:3,title:'7.1',page:4}],3)}
p.items.forEach(e=>e.pdf_page=e.page+p.offset)
expect(p.items[1].split).toBe(false)
// Shift L2 chapter -1 to claim printed p3 mind-map -> now emitted as 1-page section.
expect(shiftPlanPages(p,[1],-1)).toBe(true)
expect(p.items[1]).toMatchObject({page:3,orig_page:4,pdf_page:5,split:true})
const cards=computePlanCards(p)
expect(cards.map(c=>[p.items[c.splitIndex!].title,c.startPage,c.endPage])).toEqual([
 ['6.3',2,2],['第七章',3,3],['7.1',4,10]])
// Clamps against preceding entry page and PDF bounds.
expect(shiftPlanPages(p,[1],-1)).toBe(true) // p3 -> p2 equals 6.3 p2
expect(shiftPlanPages(p,[1],-1)).toBe(false) // blocked by 6.3 p2? Wait: p2 < p2 false, p1 < p2 blocked!
expect(p.items[1].page).toBe(2)
expect(shiftPlanPages(p,[0],-1)).toBe(true) // printed p1 (PDF p3)
expect(shiftPlanPages(p,[0],-1)).toBe(true) // printed p0 (PDF p2)
expect(shiftPlanPages(p,[0],-1)).toBe(true) // printed p-1 (PDF p1)
expect(shiftPlanPages(p,[0],-1)).toBe(false) // PDF p0 < 1 blocked
expect(shiftPlanPages(p,[2],1)).toBe(true)
// Multi-row batch shift +1 moves contiguous selection cleanly and clears orig_page when restored.
const batch={...plan(),base_level:3,offset:0,total_pages:10,items:recomputePlanSplits([
 {level:2,title:'第七章',page:5},{level:3,title:'7.1',page:5}],3)}
expect(shiftPlanPages(batch,[0,1],-1)).toBe(true)
expect(batch.items.map(e=>[e.page,e.orig_page])).toEqual([[4,5],[4,5]])
expect(shiftPlanPages(batch,[0,1],1)).toBe(true)
expect(batch.items.map(e=>[e.page,e.orig_page])).toEqual([[5,undefined],[5,undefined]])
})
