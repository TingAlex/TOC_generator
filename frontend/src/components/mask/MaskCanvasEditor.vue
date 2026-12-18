<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m}=useWorkbench()
import {computed,ref,shallowRef,onMounted,onUnmounted,watch,watchPostEffect} from 'vue'
import type {Geometry,Guide,PageItem,PatchHit,Pointer,Rect,Selection} from '../../lib/types'
import type {Picture} from '../../composables/useImageCache'
import {round4,clamp,cloneData,letter,blocks,guides,hitGuide,hitPatch,patchLabel,moveGuideInGeometry,movePatchInGeometry,addCutToGeometry,isVerticalGuide as vertical,sameGuide} from '../../lib/geometry'
import {ensureInk,extractInkData,snapCut,snapPatchBox} from '../../lib/snap'
import {paintGuides} from './paint'
const props=defineProps<{page?:PageItem;image?:Picture;error:string}>()
const emit=defineEmits<{draft:[geometry?:Geometry]}>()
const hostEl=ref<HTMLElement>(),stageEl=ref<HTMLElement>(),canvasEl=ref<HTMLCanvasElement>()
const widthPx=ref(1),heightPx=ref(1),size=ref(0)
const frame=computed(()=>m.mode==='frame'),patch=computed(()=>m.mode==='patch')
const lines=computed(()=>props.page?guides(props.page.geometry,frame.value,props.page.landscape):[])
const hover=ref<Guide|PatchHit|null>()
const target=computed(()=>hover.value||m.selected)
const deletion=computed(()=>{
const t=target.value
if(!t||m.dragging)return
if(t.kind==='p'){
const r=props.page?.geometry.patches[t.i]?.rect
if(r)return {left:clamp(r[2],.02,.98)*100+'%',top:clamp(r[1],.02,.98)*100+'%'}
}
const l=lines.value.find(x=>sameGuide(x,t))
if(l&&['h','v'].includes(l.kind))return {left:(vertical(l)?l.v:l.b)*100+'%',top:(vertical(l)?l.b:l.v)*100+'%'}
})
const cursor=computed(()=>{
const h=hover.value
return h?.kind==='p'?patch.value?h.handle?h.handle+'-resize':'move':'pointer':h?vertical(h)?'ew-resize':'ns-resize':'crosshair'
})
const label=computed(()=>patch.value?'补丁模式 · 拖拽框选（自动吸附空白缝，按住 Alt 自由框选），拖边角调整，点标签切换 公共/章节/全盖':frame.value?'保留区模式 · 拖动虚线框调整页眉/页脚/侧栏保留范围，按 F 或 Esc 退出':'原页 · 点击加横线，Shift+点击分栏，点击标签切换归属')
const ink=computed(()=>{
const img=props.image
return ensureInk(()=>{
if(!img)return null
const c=document.createElement('canvas');c.width=img.width;c.height=img.height
const ctx=c.getContext('2d',{willReadFrequently:true})
if(!ctx)return null
ctx.drawImage(img,0,0)
return extractInkData(c.width,c.height,ctx.getImageData(0,0,c.width,c.height).data)
})
})
type Drag={start:Pointer;x:number;y:number;geometry:Geometry;moved:boolean;line?:Guide;patch?:PatchHit;original?:Rect}
let drag:Drag|undefined
const rect=shallowRef<Rect>()
function pointer(e:PointerEvent){
const r=stageEl.value!.getBoundingClientRect()
return {x:(e.clientX-r.left)/r.width,y:(e.clientY-r.top)/r.height,w:r.width,h:r.height}
}
function down(e:PointerEvent){
const page=props.page
if(!page||!props.image||drag||e.button!==0)return
const p=pointer(e),g=page.geometry
const l=patch.value?undefined:hitGuide(p,lines.value)
const h=frame.value||l?undefined:hitPatch(g,p,patch.value)??undefined
hover.value=null;m.selected=l??h??null
if(!patch.value&&!l){
if(!h)m.mutate(d=>{m.selected=addCutToGeometry(d,p,e.shiftKey,page.sections.length,(v,axis,col)=>e.altKey?v:snapCut(ink.value(),d,v,axis,col,page.landscape))??null})
return
}
drag={start:p,x:e.clientX,y:e.clientY,geometry:cloneData(g),moved:false,line:l,patch:h,original:h?g.patches[h.i].rect:undefined}
m.dragging=true;stageEl.value?.setPointerCapture?.(e.pointerId)
}
function move(e:PointerEvent){
if(!props.page||!props.image)return
const p=pointer(e),d=drag
if(!d){hover.value=(!frame.value&&hitPatch(props.page.geometry,p))||(patch.value?null:hitGuide(p,lines.value));return}
if(!d.moved&&Math.hypot(e.clientX-d.x,e.clientY-d.y)<=2)return
d.moved=true
if(d.line)moveGuideInGeometry(d.geometry,d.line,p)
else if(d.patch)movePatchInGeometry(d.geometry,p,{patch:d.patch,start:d.start,original:d.original!})
else {
rect.value=[Math.min(p.x,d.start.x),Math.min(p.y,d.start.y),Math.max(p.x,d.start.x),Math.max(p.y,d.start.y)].map(x=>round4(clamp(x,0,1))) as Rect
return
}
emit('draft',cloneData(d.geometry))
}
function end(e?:PointerEvent){
const d=drag,r=rect.value
if(!d)return
drag=undefined;rect.value=undefined;m.dragging=false;emit('draft')
if(!e){m.selected=null;return}
if(!d.moved)return
const snap=(box:Rect)=>snapPatchBox(e.altKey?null:ink.value(),box,e.altKey)
if(r){
if(round4(r[2]-r[0])<.008||round4(r[3]-r[1])<.008)return
d.geometry.patches.push({role:'common',rect:snap(r)})
m.selected={kind:'p',i:d.geometry.patches.length-1}
}else if(d.patch?.handle){
const q=d.geometry.patches[d.patch.i];q.rect=snap(q.rect)
}
m.commit(d.geometry)
}
function cycle(i:number){
m.mutate(g=>{
const q=g.patches[i]
q.role=q.role==='common'?0:q.role==='none'?'common':q.role===props.page!.sections.length-1?'none':q.role+1
})
m.selected={kind:'p',i};hover.value=null
}
function cancel(e:KeyboardEvent){if(e.key==='Escape')end()}
let observer:ResizeObserver|undefined
onMounted(()=>{
if(typeof ResizeObserver!=='undefined'){observer=new ResizeObserver(()=>size.value++);observer.observe(hostEl.value!)}
document.addEventListener('keydown',cancel,true)
})
onUnmounted(()=>{observer?.disconnect();document.removeEventListener('keydown',cancel,true)})
watch(()=>m.mode,()=>hover.value=null)
watchPostEffect(()=>{
const canvas=canvasEl.value,host=hostEl.value,stage=stageEl.value,page=props.page,image=props.image
size.value
if(!canvas||!host||!stage||!page||!image)return
  const width = Math.max(
      1,
      Math.min(
        host.clientWidth - 16,
        ((host.clientHeight - 16) * page.page_width) / page.page_height,
      ),
    ),
    height = (width * page.page_height) / page.page_width;

widthPx.value=width;heightPx.value=height
  stage.style.width = width + "px";
  stage.style.height = height + "px";
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx=canvas.getContext("2d");if(!ctx)return
  ctx.scale(dpr, dpr);
  ctx.drawImage(image, 0, 0, width, height);

paintGuides(ctx,page,width,height,frame.value,false,patch.value?m.selected:null)
if(rect.value){
    ctx.strokeStyle="#34d399";ctx.fillStyle="rgba(52, 211, 153, 0.10)";
    ctx.lineWidth=1.5;ctx.setLineDash([6,4]);
    const [a,b,c,d]=rect.value;
    ctx.fillRect(a*width,b*height,(c-a)*width,(d-b)*height);
    ctx.strokeRect(a*width,b*height,(c-a)*width,(d-b)*height);ctx.setLineDash([]);
  }

const selected=m.selected
  if (selected) {
    const l = lines.value.find((x) => sameGuide(x, selected));
    if (l) {
      ctx.strokeStyle =
        l.kind === "h" || l.kind === "v" ? "#ef404e" : "#5a789e";
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(
        (vertical(l) ? l.v : l.a) * width,
        (vertical(l) ? l.a : l.v) * height,
      );
      ctx.lineTo(
        (vertical(l) ? l.v : l.b) * width,
        (vertical(l) ? l.b : l.v) * height,
      );
      ctx.stroke();
    }
  }
  if (frame.value) {
    ctx.fillStyle = "#a2b7d4";
    for (const l of lines.value.filter(
      (l) => !["h", "v"].includes(l.kind),
    )) {
      const x = (vertical(l) ? l.v : (l.a + l.b) / 2) * width,
        y = (vertical(l) ? (l.a + l.b) / 2 : l.v) * height;
      ctx.fillRect(x - 4, y - 4, 8, 8);
    }
  }

})
</script>
<template>
<section id="editorPane"><div class="pane-label">{{label}}</div><div id="editorHost" ref="hostEl">{{error}}
<div id="stage" ref="stageEl" v-show="page&&image" :style="{cursor}" @pointerdown.prevent="down" @pointermove="move" @pointerup="end" @pointercancel="end()" @pointerleave="hover=null">
<canvas id="editor" ref="canvasEl"/>
<div id="chips" v-if="page">
<button v-for="b in blocks(page.geometry,page)" :key="b.i" class="chip" :style="{left:(b.x0+b.x1)*50+'%',top:(b.y0+b.y1)*50+'%',maxWidth:Math.max(30,(b.x1-b.x0)*widthPx-8)+'px'}" :title="letter(b.owner)+' '+page.sections[b.owner]" @pointerdown.stop @click.stop="m.mutate(g=>g.owners[b.i]=(b.owner+1)%page!.sections.length)"><b>{{letter(b.owner)}}</b>{{page.sections[b.owner]}}</button>
<button v-for="(q,i) in page.geometry.patches" :key="'p'+i" class="chip patch" :class="'patch-'+(typeof q.role==='number'?'owner':q.role)" :style="{left:clamp(q.rect[0]+.01,0,Math.max(0,1-65/widthPx))*100+'%',top:clamp(q.rect[1]+.01,0,Math.max(0,1-25/heightPx))*100+'%'}" title="点击切换：公共 → 章节 → 全盖" @pointerdown.stop @pointerenter="hover={kind:'p',i,handle:''}" @click.stop="cycle(i)">{{patchLabel(q.role)}}</button>
</div>
<button id="deleteLine" :hidden="!deletion" :style="deletion" title="删除剪刀线" @pointerdown.stop @pointermove.stop @click.stop="m.remove(target);hover=null">×</button>
</div></div></section>
</template>
