<script setup lang="ts">
import {computed,ref} from 'vue'
import type {NormBox} from '../../lib/chunkBoxGeometry'
import {samePage,type SourcePage,type StudyItems} from '../../composables/useStudyItems'

const props=defineProps<{store:StudyItems;page:SourcePage}>()
const emit=defineEmits<{saved:[]}>()
const canvas=ref<HTMLElement>()
const drag=ref<{id:number;x:number;y:number;index:number;edge:string;start:NormBox;box:NormBox;item:string}>()
const boxes=computed(()=>props.store.active?.parts.flatMap((p,index)=>
  p.box && samePage(props.page,p)?[{index,box:p.box}]:[])||[])
const style=(b:NormBox)=>({left:b.x*100+'%',top:b.y*100+'%',width:b.w*100+'%',height:b.h*100+'%'})
const clamp=(v:number,min=0,max=1)=>Math.min(max,Math.max(min,v))
function coords(e:PointerEvent){
  const r=canvas.value!.getBoundingClientRect()
  return {x:clamp((e.clientX-r.left)/r.width),y:clamp((e.clientY-r.top)/r.height)}
}
function down(e:PointerEvent,index=-1,edge='',start?:NormBox){
  if(e.button!==0||drag.value)return
  const {x,y}=coords(e)
  const box=start||{x,y,w:0,h:0}
  drag.value={id:e.pointerId,x,y,index,edge,start:box,box,item:props.store.current}
  canvas.value!.setPointerCapture(e.pointerId)
}
function move(e:PointerEvent){
  const d=drag.value
  if(!d||e.pointerId!==d.id)return
  const {x,y}=coords(e)
  const b=d.start
  if(d.index<0)d.box={x:Math.min(x,d.x),y:Math.min(y,d.y),w:Math.abs(x-d.x),h:Math.abs(y-d.y)}
  else if(!d.edge)d.box={...b,x:clamp(b.x+x-d.x,0,1-b.w),y:clamp(b.y+y-d.y,0,1-b.h)}
  else{
    const left=d.edge.includes('w')?clamp(x,0,b.x+b.w-.01):b.x
    const top=d.edge.includes('n')?clamp(y,0,b.y+b.h-.01):b.y
    const right=d.edge.includes('e')?clamp(x,b.x+.01):b.x+b.w
    const bottom=d.edge.includes('s')?clamp(y,b.y+.01):b.y+b.h
    d.box={x:left,y:top,w:right-left,h:bottom-top}
  }
}
function up(e:PointerEvent){
  const d=drag.value
  if(!d||d.id!==e.pointerId)return
  move(e)
  drag.value=undefined
  if(d.item===props.store.current && d.box.w>=.01 && d.box.h>=.01 && props.store.draw(props.page,d.box,d.index))emit('saved')
}
</script>
<template>
  <div ref="canvas" class="draw-layer" @pointerdown.prevent="down($event)" @pointermove="move" @pointerup="up" @pointercancel="drag=undefined" @lostpointercapture="drag=undefined">
    <template v-for="r in boxes" :key="r.index">
      <div v-if="drag?.index!==r.index" class="part-outline" :style="style(r.box)" @pointerdown.stop.prevent="down($event,r.index,'',r.box)">
        <i v-for="edge in ['nw','ne','sw','se']" :key="edge" :class="edge" @pointerdown.stop.prevent="down($event,r.index,edge,r.box)"></i>
      </div>
    </template>
    <div v-if="drag" class="part-outline pending" :style="style(drag.box)"></div>
  </div>
</template>
<style scoped>
.draw-layer{position:absolute;inset:0;touch-action:none;cursor:crosshair;user-select:none}
.part-outline{position:absolute;outline:2px solid #1179dd;cursor:move}
.part-outline.pending{outline-color:#ed7b10;pointer-events:none}
i{position:absolute;width:10px;height:10px;background:white;border:2px solid #1179dd}
.nw,.ne{top:-5px}.se,.sw{bottom:-5px}.nw,.sw{left:-5px}.ne,.se{right:-5px}
.nw,.se{cursor:nwse-resize}.ne,.sw{cursor:nesw-resize}
</style>
