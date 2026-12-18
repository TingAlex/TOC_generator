import type {Geometry,Rect} from './types.ts'
import {blocks,round4,clamp} from './geometry.ts'
export interface Ink {width:number;height:number;data:Float32Array}
export function extractInkData(width:number,height:number,rgba:ArrayLike<number>):Ink{
const data=new Float32Array(width*height)
for(let i=0;i<data.length;i++){const j=i*4;data[i]=1-(rgba[j]+rgba[j+1]+rgba[j+2])/765}
return {width,height,data}
}
export function ensureInk(read:()=>Ink|null){
let ink:Ink|null=null
return ()=>ink??=read()
}
type Band={a:number;b:number;sum:number}
function channel(ink:Ink,value:number,verticalAxis:boolean,a:number,b:number,radius:number,edge=false){
    const len = verticalAxis ? ink.width : ink.height,
      other = verticalAxis ? ink.height : ink.width,
      lo = Math.max(0,(edge?Math.ceil:Math.floor)((value-radius)*len)),
      hi = Math.min(len-1,(edge?Math.floor:Math.ceil)((value+radius)*len)),
      start = Math.max(0,Math.floor(a*other)), end = Math.min(other,Math.ceil(b*other)),
      scores = [];
    for (let v=lo;v<=hi;v++) {
      let total=0;
      for (let k=start;k<end;k++) {
        const x=verticalAxis?v:k,y=verticalAxis?k:v,i=y*ink.width+x;
        total+=ink.data[i];
      }
      scores.push(total/Math.max(1,end-start));
    }
    if (!scores.length) return value;
    const min=Math.min(...scores);
    if (min>.12) return value;
    const threshold=Math.min(.12,min+.012), bands:Band[]=[];
    let run:Band|null=null;
    for(const [i,score] of scores.entries()){
      if (score<=threshold) {
        if (!run) run={a:i,b:i,sum:0};
        run.b=i;run.sum+=score;
      } else if (run) {bands.push(run);run=null;}
    }
    if(run) bands.push(run);
    bands.sort((a,b)=>a.sum/(a.b-a.a+1)-b.sum/(b.b-b.a+1) ||
      Math.abs(lo+(a.a+a.b)/2-value*len)-Math.abs(lo+(b.a+b.b)/2-value*len));
    // An entirely blank search window already has a safe edge.
    return edge && bands.length===1 && bands[0].a===0 && bands[0].b===scores.length-1 ? value :
      (lo+(bands[0].a+bands[0].b)/2)/len;

}
export function snapCut(ink:Ink|null,g:Geometry,value:number,vertical:boolean,col:number,landscape=false){
if(!ink)return value
const bounds=blocks(g,{landscape}).find(b=>b.c===col)
if(!bounds)return value
return round4(channel(ink,value,vertical,vertical?g.cols[col].top:bounds.x0,vertical?g.cols[col].bottom:bounds.x1,vertical?.04:.03))
}
export function snapPatchBox(ink:Ink|null,rect:Rect,free=false):Rect{
const original=rect.map(round4) as Rect
if(!ink||free)return original
const out=[...rect]
const edge=(v:number,vertical:boolean,a:number,b:number)=>channel(ink,v,vertical,a,b,.02,true)
  out[1]=edge(out[1],false,out[0],out[2]);
  out[3]=edge(out[3],false,out[0],out[2]);
  out[0]=edge(out[0],true,out[1],out[3]);
  out[2]=edge(out[2],true,out[1],out[3]);
  const snapped=out.map(v=>round4(clamp(v,0,1)));
  return round4(snapped[2]-snapped[0])>=.008 && round4(snapped[3]-snapped[1])>=.008 ? snapped as Rect : original;
}
