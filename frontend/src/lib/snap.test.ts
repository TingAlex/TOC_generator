import {it,expect,vi} from 'vitest'
import {geometry} from '../fixtures'
import type {Rect} from './types'
import {snapCut,snapPatchBox,extractInkData,ensureInk} from './snap'
it.each([true,false])('lazy ink and blank channel vertical=%s',vertical=>{
const bytes=new Uint8ClampedArray(40000)
for(let y=48;y<=50;y++)for(let x=0;x<100;x++){const i=(vertical?x*100+y:y*100+x)*4;bytes.fill(255,i,i+3)}
const read=vi.fn(()=>extractInkData(100,100,bytes)),get=ensureInk(read)
expect(read).not.toHaveBeenCalled()
for(let i=0;i<2;i++)expect(snapCut(get(),geometry(),.5,vertical,0)).toBe(.49)
expect(read).toHaveBeenCalledTimes(1)
expect(snapCut(null,geometry(),.5,vertical,0)).toBe(.5)
})
it('snaps all four edges within the box span only, unless Alt bypasses',()=>{
const ink={width:1000,height:1000,data:new Float32Array(1e6).fill(1)}
const r:Rect=[.2,.3,.8,.7]
for(const y of [307,689])for(let i=y;i<=y+4;i++)ink.data.fill(0,i*1000+200,i*1000+800)
expect(snapPatchBox(ink,r,true)).toEqual(r)
expect(snapPatchBox(ink,r)).toEqual([.2,.309,.8,.691])
ink.data.fill(1)
for(let i=300;i<700;i++)for(const x of [207,789])ink.data.fill(0,i*1000+x,i*1000+x+5)
expect(snapPatchBox(ink,r)).toEqual([.209,.3,.791,.7])
expect(snapPatchBox(null,r)).toEqual(r)
})
