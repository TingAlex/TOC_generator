import {cloneData} from '../lib/geometry'
export function history<T>(){
 const past:T[]=[],future:T[]=[]
 function record(before:T){past.push(cloneData(before));if(past.length>100)past.shift();future.length=0}
 function step(current:T,redo=false){
 const [from,to]=redo?[future,past]:[past,future]
 if(!from.length)return
 to.push(cloneData(current));return from.pop()
 }
 return {past,record,step}
}
