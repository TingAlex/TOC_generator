import {onScopeDispose,shallowRef,watch,ref} from 'vue'
import {api} from '../lib/api'
export type Picture=ImageBitmap|HTMLImageElement
function release(img:Picture){if('close' in img)img.close()}
async function decode(blob:Blob,signal:AbortSignal):Promise<Picture>{
if(typeof createImageBitmap==='function'){
try{return await createImageBitmap(blob)}catch{signal.throwIfAborted()}
}
const objectURL=typeof URL.createObjectURL==='function'?URL.createObjectURL(blob):null
try{
 const img=new Image()
 const src=objectURL??await new Promise<string>((resolve,reject)=>{
 const reader=new FileReader()
 reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(reader.error);reader.readAsDataURL(blob)
 })
 signal.throwIfAborted()
 img.src=src
 await img.decode()
 return img
}finally{if(objectURL)URL.revokeObjectURL(objectURL)}
}
export function useImageCache(limit=80){
const cache=new Map<string,Picture>(),pending=new Map<string,{controller:AbortController;task:Promise<Picture>}>()
const key=(book:string,n:number)=>book+'|'+n
function get(book:string,n:number){
const k=key(book,n),hit=cache.get(k)
if(hit){cache.delete(k);cache.set(k,hit);return Promise.resolve(hit)}
const request=pending.get(k)
if(request)return request.task
const controller=new AbortController(),signal=controller.signal
const task=api.image(book,n,signal).then(blob=>decode(blob,signal)).then(img=>{
if(signal.aborted){release(img);signal.throwIfAborted()}
cache.set(k,img)
if(cache.size>limit){const [old,value]=cache.entries().next().value!;cache.delete(old);release(value)}
return img
}).finally(()=>{if(pending.get(k)?.controller===controller)pending.delete(k)})
pending.set(k,{task,controller})
return task
}
function focus(book:string,n:number,neighbors:number[]){
const wanted=new Set([n,...neighbors].map(p=>key(book,p)))
for(const [k,r] of pending)if(!wanted.has(k)){pending.delete(k);r.controller.abort()}
const current=get(book,n)
for(const p of neighbors)void get(book,p).catch(()=>{})
return current
}
function clear(){
for(const r of pending.values())r.controller.abort()
pending.clear();cache.forEach(release);cache.clear()
}
onScopeDispose(clear)
return {get,focus,clear}
}
export function usePicture(cache:ReturnType<typeof useImageCache>,book:()=>string,num:()=>number,nearby?:(direction:number)=>number[]){
const image=shallowRef<Picture>(),error=ref('')
watch([book,num],async([b,n],[,old],cleanup)=>{
let active=true;cleanup(()=>active=false)
image.value=undefined;error.value=''
if(!n)return
try{
const img=await (nearby?cache.focus(b,n,nearby(n<(old??0)?-1:1)):cache.get(b,n))
if(active)image.value=img
}catch(e){if(active)error.value='页面图像载入失败：'+e}
},{immediate:true})
return {image,error}
}
