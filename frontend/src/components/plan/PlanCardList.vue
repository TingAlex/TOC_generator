<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {plan:p}=useWorkbench()
import {onUnmounted,ref,watch} from 'vue'
const list=ref<HTMLElement>(),host=ref<HTMLElement>()
const box=ref<Record<string,string>>()
let frame=0
function start(e:PointerEvent){
if(e.button!==0||p.dragging||(e.target as Element).closest('button'))return
const el=list.value!,r=el.getBoundingClientRect()
el.focus({preventScroll:true})
el.setPointerCapture?.(e.pointerId)
p.dragging=true;e.preventDefault()
return {x:e.clientX-r.left,y:e.clientY-r.top,event:e,row:(e.target as Element).closest<HTMLElement>('.plan-row'),initial:new Set(p.selected),cursor:p.cursor,anchor:p.anchor}
}
let drag:ReturnType<typeof start>
function down(e:PointerEvent){if(!drag)drag=start(e)}
function move(e:PointerEvent){
if(!drag||!list.value||!host.value)return
const d=drag,container=host.value,bounds=container.getBoundingClientRect()
if(!box.value&&Math.hypot(d.event.clientX-e.clientX,d.event.clientY-e.clientY)<=5)return
cancelAnimationFrame(frame)
const delta=e.clientY<bounds.top+24?-16:e.clientY>bounds.bottom-24?16:0
if(delta){container.scrollTop+=delta;frame=requestAnimationFrame(()=>move(e))}
const r=list.value.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top
const left=Math.min(x,d.x),top=Math.min(y,d.y),right=Math.max(x,d.x),bottom=Math.max(y,d.y)
box.value={left:left+'px',top:top+'px',width:right-left+'px',height:bottom-top+'px'}
const next=d.event.shiftKey?new Set(d.initial):new Set<number>()
let first:number|undefined
for(const row of list.value.querySelectorAll<HTMLElement>('.plan-row')){
const b=row.getBoundingClientRect()
if(b.right>=left+r.left&&b.left<=right+r.left&&b.bottom>=top+r.top&&b.top<=bottom+r.top){
const i=Number(row.dataset.index);next.add(i);first??=i
}}
p.selected=next
if(first!==undefined)p.cursor=p.anchor=first
}
function end(e?:PointerEvent){
if(!drag)return
cancelAnimationFrame(frame)
if(!e){p.selected=drag.initial;p.cursor=drag.cursor;p.anchor=drag.anchor}
else if(box.value)p.show(p.cursor)
else if(drag.row)p.select(Number(drag.row.dataset.index),e)
p.dragging=false;drag=undefined;box.value=undefined
}
onUnmounted(()=>end())
watch(()=>p.cursor,i=>{if(!p.dragging)list.value?.querySelector('[data-index="'+i+'"]')?.scrollIntoView?.({block:'nearest'})},{flush:'post'})
</script>
<template>
<div id="planListHost" ref="host"><div id="planList" ref="list" role="listbox" aria-label="目录条目" aria-multiselectable="true" tabindex="0" @pointerdown="down" @pointermove="move" @pointerup="end" @pointercancel="end()">
<div v-for="card in p.cards" :key="card.splitIndex??-1" class="pdf-card" :class="{frontmatter:card.frontmatter,'split-only':p.splitOnly}">
<div class="pdf-card-header"><span class="card-title">{{card.splitIndex===null?'000 · 前言 / 前置页':'📄 '+String(card.number).padStart(3,'0')+' · '+p.items[card.splitIndex].title}}</span>
<span class="card-subs" v-if="!card.frontmatter&&card.childIndices.length">含 {{card.childIndices.length}} 个并入子目</span>
<span class="card-range" :class="{short:!card.frontmatter&&card.pages<=1,long:!card.frontmatter&&card.pages>20}">p{{card.startPage}}–{{card.endPage}} · {{card.pages}}页</span></div>
<div v-for="i in card.indices" :key="i" class="plan-row" :class="{'parent-context':card.parentIndices.includes(i),cursor:p.cursor===i,selected:p.selected.has(i)}" :style="{paddingLeft:8+(p.items[i].level-1)*18+'px'}" role="option" :aria-selected="p.selected.has(i)" :data-index="i">
<button class="row-split" :class="{override:p.items[i].override!==null}" :title="(p.items[i].split?'并入上节':'单独拆分')+(p.items[i].override!==null?'（手动例外）':'')" @click.stop="p.select(i);p.toggle()">{{p.items[i].split?'✂':'↳'}}</button>
<span class="row-level">L{{p.items[i].level}}</span><span v-if="card.parentIndices.includes(i)" class="row-tag">同页上级</span>
<span class="row-title">{{p.items[i].title}}</span><span class="row-page-wrap"><button class="row-page-btn" title="页码减 1 ([)" @pointerdown.stop @click.stop="p.select(i);p.shiftPage(-1,[i])">-</button><span class="row-page" :class="{modified:p.items[i].orig_page!==undefined&&p.items[i].orig_page!==p.items[i].page}" :title="p.items[i].orig_page!==undefined&&p.items[i].orig_page!==p.items[i].page?'原目录页码 p'+p.items[i].orig_page:''">p{{p.items[i].page}}{{p.items[i].orig_page!==undefined&&p.items[i].orig_page!==p.items[i].page?'*':''}}</span><button class="row-page-btn" title="页码加 1 (])" @pointerdown.stop @click.stop="p.select(i);p.shiftPage(1,[i])">+</button></span></div></div>
<div id="planMarquee" :hidden="!box" :style="box"/></div></div>
</template>
