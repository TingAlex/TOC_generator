import {it,expect} from 'vitest'
import {geometry,page} from '../fixtures'
import {addCutToGeometry as add,deleteSelectedFromGeometry as remove,moveGuideInGeometry,movePatchInGeometry,blocks,compilePage,nonmonotone,applyAllNext,applyAllPrev,isAllPrev,isRemovedPrev,guides,hitGuide,hitPatch,round4} from './geometry'
it('splits both axes, removes columns, normalizes only structural edits',()=>{
const g=geometry()
for(const y of [.4,.7])add(g,{x:.2,y},false,3)
expect(g.owners).toEqual([0,1,2])
const line=add(g,{x:.5,y:.6},true,3)
expect(g.hcuts).toHaveLength(4)
expect(g.owners).toEqual([0,1,2,2,2,2])
expect(blocks(g,{landscape:true})[3].x0).toBe(.504)
remove(g,line)
expect(g.hcuts).toHaveLength(2)
remove(g,{kind:'h',i:0})
expect(g.owners).toEqual([0,2])
g.owners=[2,0];expect(nonmonotone(g)).toBe(true)
add(g,{x:.2,y:.8},false,3)
expect(g.owners).toEqual([2,2,2])
expect(add(g,{x:.2,y:.801},false,3)).toBeUndefined()
})
it('hit tests and constrains frame and cut drags',()=>{
const g=page().geometry,lines=guides(g,true)
const l=hitGuide({x:.45,y:.5,w:500,h:800},lines)!
moveGuideInGeometry(g,l,{x:0,y:1});expect(g.hcuts[0].y).toBe(.8969)
moveGuideInGeometry(g,lines.find(x=>x.kind==='top')!,{x:0,y:1});expect(g.cols[0].top).toBe(.8938)
expect(round4(.03125)).toBe(.0312);expect(round4(.09375)).toBe(.0938)
})
it('merges vertically then horizontally, later layers win',()=>{
const g=page().geometry
expect(compilePage(g,1)).toEqual([{pdf1_last:[[0,.5,1,.9]],pdf2_first:[[0,.1,1,.5]]}])
g.patches.push({rect:[.2,.6,.8,.8],role:'common'})
expect(compilePage(g,1)[0].pdf1_last).toEqual([[0,.5,.2,.9],[.2,.5,.8,.6],[.2,.8,.8,.9],[.8,.5,1,.9]])
g.patches.push({rect:[0,.1,1,.9],role:'none'})
expect(compilePage(g,1)).toEqual([{pdf1_last:[[0,.1,1,.9]],pdf2_first:[[0,.1,1,.9]]}])
g.patches.push({rect:[0,.1,1,.9],role:0})
expect(isAllPrev(g)).toBe(true);expect(isAllPrev(g,2)).toBe(false)
})
it('keeps multi-section cuts and detects effective removals',()=>{
const p=page(),g=p.geometry
g.owners=[0,1,2];g.hcuts.push({col:0,y:.7})
g.patches=[{rect:[0,0,.5,.5],role:0},{rect:[.1,.1,.2,.2],role:'common'}]
applyAllNext(g,3)
expect(g.owners).toEqual([1,1,2]);expect(g.patches).toHaveLength(1)
expect(isRemovedPrev(p)).toBe(true)
applyAllPrev(g);expect(isAllPrev(g)).toBe(true)
applyAllNext(g);expect(g).toEqual({...geometry(),owners:[1]})
p.boundaries[0].same_page=true;expect(isRemovedPrev(p)).toBe(false)
})
it('hits all eight handles and constrains box movement and size',()=>{
const g=geometry()
g.patches.push({rect:[.2,.2,.6,.5],role:'common'})
for(const [x,y,handle] of [[.2,.2,'nw'],[.6,.2,'ne'],[.2,.5,'sw'],[.6,.5,'se'],
  [.4,.2,'n'],[.4,.5,'s'],[.2,.35,'w'],[.6,.35,'e']] as const)
  expect(hitPatch(g,{x,y,w:500,h:800})?.handle).toBe(handle)
const d={original:g.patches[0].rect,patch:hitPatch(g,{x:.4,y:.35,w:500,h:800})!,start:{x:.4,y:.35}}
movePatchInGeometry(g,{x:1.2,y:1.2},d);expect(g.patches[0].rect).toEqual([.6,.7,1,1])
d.patch.handle='se';movePatchInGeometry(g,{x:.1,y:.1},d)
expect(g.patches[0].rect).toEqual([.2,.2,.208,.208])
remove(g,d.patch);expect(g.patches).toHaveLength(0)
})
