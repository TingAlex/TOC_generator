<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { libraryApi } from '../../lib/libraryApi'
import StudyOverlay from './StudyOverlay.vue'
import {samePage,type SourcePage,type StudyItems} from '../../composables/useStudyItems'
import type BlockInspector from './BlockInspector.vue'

const props = defineProps<{returnPage?:boolean;showSaved:boolean;store:StudyItems;collapsed:boolean; inspector?:InstanceType<typeof BlockInspector>}>()
const emit = defineEmits<{back:[];answers:[];saved:[];toggle:[];search:[]}>()
const { library:lib }=useWorkbench()
function preference(key:string, max:number){
  const value=Number(localStorage.getItem(key))
  const setting=ref(Number.isInteger(value)&&value>=1&&value<=max?value:1)
  watch(setting,v=>localStorage.setItem(key,String(v)))
  return setting
}
const columns=preference('study.columns',3)
const step=preference('study.step',2)
const pages=computed(()=>{
  const b=lib.selected
  if(!b) return []
  return Array.from({length:columns.value},(_,i)=>i).flatMap(offset=>{
    const target=lib.relativePage(offset,props.inspector?.original)
    if(!target)return []
    const {block:b,page:n}=target
    const locations=lib.tocResults?.hits.find(h=>h.book_key===b.book_key && h.block_uid===b.block_uid)?.locations
    const box=locations?.find(l=>l.rel_page===n)?.box
    const [x=0,y=0,right=0,bottom=0]=box||[]
    const pct=(v:number)=>100*v+'%'
    return {n,offset,block:b, printed:b.printed_start+n-1,
      url:libraryApi.blockPageUrl(b.book_key,b.block_uid||b.block_id,n,180)+(props.inspector?.original?'&original=1':''),
      outline:box?{left:pct(x),top:pct(y),width:pct(right-x),height:pct(bottom-y)}:null}
  })
})
function star(page:SourcePage){
  props.store.editing=false
  props.store.create(page)
  emit('saved')
}
function outlines(page:SourcePage){
  return [...(props.store.active?.parts||[]),...(props.store.active?.answers||[])].flatMap(part=>{
    const b=part.box
    if(!b||!samePage(part,page))return []
    return [{left:b.x*100+'%',top:b.y*100+'%',width:b.w*100+'%',height:b.h*100+'%'}]
  })||[]
}
function saved(page:SourcePage){
  return props.store.items.some(item=>item.parts.length===1&&!item.parts[0].box&&samePage(item.parts[0],page))
}
function toggleDraw(){
  if(props.store.editing){props.store.editing=false;return}
  props.store.current=''
  props.store.message=''
  if(props.inspector)props.inspector.original=true
  props.store.editing=true
}
function loaded(e:Event){
  const img=e.currentTarget as HTMLImageElement
  img.dataset.ready='yes'
}
function move(direction:number){lib.stepPreviewPage(direction*step.value,props.inspector?.original)}
function key(e:KeyboardEvent){
  if(e.defaultPrevented||e.isComposing||e.ctrlKey||e.altKey||e.metaKey||props.inspector?.modalOpen||
    (e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable=true]')))return
  if(e.key.toLowerCase()==='s') emit('toggle')
  else if(e.key==='Escape' && props.store.editing)props.store.editing=false
  else if(!lib.selected)return
  else if(e.key.toLowerCase()==='a')emit('answers')
  else if(['ArrowRight','PageDown'].includes(e.key))move(1)
  else if(['ArrowLeft','PageUp'].includes(e.key))move(-1)
  else if(['1','2','3'].includes(e.key))columns.value=Number(e.key)
  else return
  e.preventDefault()
}
onMounted(()=>window.addEventListener('keydown',key))
onUnmounted(()=>window.removeEventListener('keydown',key))
</script>
<template>
  <section class="reading-area" aria-label="整页阅读">
    <nav class="read-rail">
      <button :aria-expanded="!collapsed" @click="emit('toggle')" title="切换侧栏 (S)">{{collapsed?'展开':'收起'}}</button>
      <template v-if="lib.selected">
        <button v-if="returnPage" class="active" @click="emit('back')">回题</button>
        <button v-else title="查看本页题目和对应答案 (A)" @click="emit('answers')">题答</button>
        <button :disabled="lib.busy" title="用 OneNote 研读该章节" @click="lib.bindOrOpenSelected()">{{lib.selected.binding?'续写':'手写'}}</button>
        <span>并排</span>
        <button v-for="n in 3" :key="n" :aria-pressed="columns===n" :class="{active:columns===n}" @click="columns=n">{{n}}页</button>
        <span>每次翻</span>
        <button v-for="n in 2" :key="n" :aria-label="'每次翻'+n+'页'" :aria-pressed="step===n" :class="{active:step===n}" @click="step=n">{{n}}页</button>
        <span>节内页</span>
        <button title="上一组 (←)" aria-label="上一组" :disabled="!lib.relativePage(-1,inspector?.original)" @click="move(-1)">◀</button>
        <small aria-live="polite">{{lib.previewPage}}/{{lib.selected.page_count}}</small>
        <button title="下一组 (→)" aria-label="下一组" :disabled="!lib.relativePage(1,inspector?.original)" @click="move(1)">▶</button>
        <button :class="{active:store.editing}" @click="toggleDraw">{{store.editing?'完成':'框选'}}</button>
        <button v-if="store.editing && store.active"  @click="store.current='';store.message=''">新建</button>
        <button v-if="!store.editing" id="libA4ModalBtn" @click="inspector?.enlarge(lib.previewPage)">放大</button>
        <button v-if="inspector && !store.editing" :title="inspector.original?'切回章节净读':'查看完整原页'" @click="inspector.original=!inspector.original">{{inspector.original?'净读':'原页'}}</button>
        <button v-if="!showSaved && !store.editing && inspector && pages.some(p=>p.outline)" @click="inspector.locate=!inspector.locate">{{inspector.locate?'隐框':'显框'}}</button>
      </template>
    </nav>
    <div v-if="store.error && collapsed" role="alert" class="save-warning">{{store.error}}</div>
    <div v-if="lib.selected" class="spread" :style="{'--count':pages.length}">
      <figure v-for="(p,i) in pages" :key="p.url">
        <div class="leaf">
          <img :id="i===0?'libBlockPreviewImg':undefined" :src="p.url" @load="loaded" @error="loaded" :data-printed="p.printed" :data-module="p.block.title"
            :alt="p.block.title+' 印刷 p.'+p.printed"
            @click="inspector?.enlarge(lib.previewPage+p.offset)" />
          <StudyOverlay v-if="store.editing" :page="p" :store="store" @saved="emit('saved')" />
          <template v-if="showSaved && !store.editing">
            <span v-for="(box,j) in outlines(p)" :key="j" class="study-outline" :style="box"></span>
          </template>
          <span v-else-if="!store.editing && inspector?.locate && p.outline" class="study-outline" :style="p.outline"></span>
        </div>
        <figcaption>p.{{p.printed}} <button v-if="!store.editing" :aria-label="'收藏第'+p.printed+'页'" @click="star(p)">{{saved(p)?'★':'☆'}}</button></figcaption>
      </figure>
    </div>
    <div v-else class="reading-empty">
      <h2>{{lib.tocSearching?'正在检索教辅…':'搜索知识点，或从目录打开一节'}}</h2>
      <p>按 1、2、3 切换并排页数，← → 翻页，S 收起侧栏。</p>
      <button v-if="collapsed" @click="emit('search')">打开检索</button>
    </div>
  </section>
</template>
<style scoped>
.save-warning{position:absolute;bottom:4px;left:58px;background:#551c22;color:white;z-index:5;padding:6px}
.reading-area{display:flex;min-width:0;min-height:0;background:#0c1119}
.read-rail{width:54px;flex:none;display:flex;flex-direction:column;align-items:center;gap:5px;padding:6px 0 55px;background:#161e2b;overflow:auto;scrollbar-width:thin}
.read-rail span,.read-rail small{font-size:11px;color:#abbdd3;margin:5px 0 0}
.read-rail button{padding:7px 0;width:42px;font-size:13px}
.read-rail button.active{color:#bbdeff;background:#223e61;border-color:#5997d4}
.spread{flex:1;display:flex;align-items:center;justify-content:center;min-width:0;gap:6px;padding:4px;container-type:size}
figure{display:grid;place-items:center;position:relative;margin:0;padding-bottom:18px;min-width:0;flex:0 1 auto}
.leaf{position:relative}
.leaf img{display:block;max-width:calc((100cqw - (var(--count) - 1)*6px)/var(--count));max-height:calc(100cqh - 18px);cursor:default;background:white;color:#263247}
.leaf img:not([data-ready]){width:calc((100cqw - (var(--count) - 1)*6px)/var(--count));max-width:min(calc((100cqw - (var(--count) - 1)*6px)/var(--count)),calc((100cqh - 18px)*0.72));aspect-ratio:0.72;background:#19202c;color:#a9bad2}
figcaption button{vertical-align:top;line-height:17px;padding:0 6px;border:0;background:none;color:#ffd889;font-size:16px}
figcaption{position:absolute;bottom:0;font-size:11px;line-height:18px;color:#9db0ca}
.reading-empty{margin:auto;text-align:center;color:#abbdd3;padding:12px}
@media(max-height:650px){.read-rail{gap:2px}.read-rail button{padding:4px 0}}
</style>
