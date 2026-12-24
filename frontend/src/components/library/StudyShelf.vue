<script setup lang="ts">
import {libraryApi} from '../../lib/libraryApi'
import {lessonWindow,sendLesson} from '../../lib/sendLesson'
import {backup,restore} from '../../lib/studyBackup'
import {computed, ref} from 'vue'
import {kinds,type StudyItems,type Part,type StudyItem} from '../../composables/useStudyItems'
const props=defineProps<{store:StudyItems}>()
const emit=defineEmits<{jump:[part:Part]; edit:[]}>()
const restoring=ref<HTMLInputElement>(),busy=ref(false)
const readyLink=ref('')
async function sendToLesson(){
  const item=props.store.active
  if(!item||busy.value)return
  busy.value=true
  readyLink.value=''
  props.store.error=''
  const dest=lessonWindow()
  try{
    readyLink.value=await sendLesson(item,dest)
    props.store.message='此版本已送到教学库，可在讲义中核对。'
  }catch(e){
    dest?.close()
    props.store.error='送入讲义失败，收藏已保留。'+String(e)
  }finally{busy.value=false}
}
function exportItems(){
  try{
    const a=document.createElement('a')
    a.download='教辅收藏-'+Date.now()+'.json'
    a.href=URL.createObjectURL(new Blob([backup()],{type:'application/json'}))
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),30000)
    props.store.error=''
    props.store.message='已生成本地备份'
  }catch(e){props.store.error=String(e)}
}
async function restoreItems(){
  const input=restoring.value
  const file=input?.files?.[0]
  if(!input||!file)return
  busy.value=true
  try{
    const {inserted,skipped}=restore(await file.text())
    props.store.error=''
    props.store.message='恢复 '+inserted+' 条，跳过已有 '+skipped+' 条'
  }catch(e){props.store.error=String(e)}
  finally{props.store.reload();input.value='';busy.value=false}
}
const skippedTitles=ref<string[]>([])
async function publish(){
  skippedTitles.value=[]
  busy.value=true
  props.store.error=''
  let added=0,skipped=0,failed=0
  const items=props.store.items.slice()
  try{
    for(const item of items){
      props.store.message='同步中 '+(added+skipped+failed+1)+' / '+items.length
      try{
        const r=await libraryApi.publishStudy([item])
        added+=r.inserted
        skipped+=r.skipped
        if(r.skipped)skippedTitles.value.push(item.title)
      }catch(e){
        failed++
        props.store.error=item.title+' · '+String(e)
        if(String(e).includes('8791'))break
      }
    }
    const msg='新增 '+added+' 条，跳过已有 '+skipped+' 条，未同步 '+(items.length-added-skipped)+' 条'
    if(failed)props.store.error=msg+'。'+props.store.error
    else props.store.message=msg
  }finally{busy.value=false}
}
const filter=ref(''), category=ref(''), confirmId=ref('')
const visible=computed(()=>props.store.items.filter(i=>
  (!category.value||i.kind===category.value) && [i.title,i.note,i.parts[0].block.book_key]
  .join(' ').toLowerCase().includes(filter.value.trim().toLowerCase())))
function open(item:StudyItem){
  props.store.editing=false
  props.store.current=item.id
  props.store.message=''
  props.store.error=''
  confirmId.value=''
  emit('jump',item.parts[0])
}
function divide(index:number){
  const item=props.store.active
  if(!item)return
  const parts=item.parts.slice(), part=parts[index], b=part.box
  if(!b || b.h<.025)return
  const h=b.h/2
  parts.splice(index,1,{...part,box:{...b,h}},{...part,box:{...b,y:b.y+h,h}})
  if(props.store.change({parts}))props.store.message='已上下分框，拖动四角调整分界。'
}
function merge(item:StudyItem){
  const a=props.store.active
  if(a && props.store.change({parts:[...a.parts,...item.parts]}))props.store.message='已合并选区，原收藏仍保留'
}
</script>
<template>
  <section class="saved-list lib-scroll">
    <strong>我的收藏 · {{store.items.length}}</strong>
    <details class="manage"><summary>备份与批量同步</summary><div class="line">
      <button @click="exportItems">导出备份</button>
      <input hidden type="file" ref="restoring" accept=".json" @change="restoreItems" />
      <button :disabled="busy" @click="restoring?.click()">恢复备份</button>
      <button :disabled="busy||!store.items.length" @click="publish">同步到教学库</button>
    </div>
    <details v-if="skippedTitles.length"><summary>已跳过 {{skippedTitles.length}} 条，展开查看未更新的收藏</summary><div v-for="(t,i) in skippedTitles" :key="i">{{t}}</div></details>
    <small>恢复和同步仅新增，已有同 ID 收藏不会被覆盖。</small></details>
    <p v-if="!store.items.length">保存在本浏览器的当前工作台。点页码旁的 ☆ 收藏整页，点「框选」摘录局部。</p>
    <div v-if="store.error" role="alert">{{store.error}}</div>
    <div v-else role="status">{{store.message}}</div>
    <button v-if="store.deleted" @click="store.undo">撤销移除</button>
    <article v-if="store.active" :key="store.active.id">
      <div class="send-row">
        <button class="active" :disabled="busy" @click="sendToLesson">用于讲义 ↗</button>
        <span>题干 {{store.active.parts.length}} 段 · {{store.active.answers?.length?'带解析':'未配答'}}</span>
      </div>
      <a v-if="readyLink.endsWith(store.active.id+'_v'+store.active.updated)" :href="readyLink" target="_blank" rel="noopener">打开讲义核对</a>
      <small>{{store.active.parts[0].block.book_key}}</small>
      <input aria-label="收藏标题" :value="store.active.title" maxlength="180" @change="store.change({title:($event.target as HTMLInputElement).value.trim()||store.active.title})" />
      <select aria-label="收藏分类" :value="store.active.kind" @change="store.change({kind:($event.target as HTMLSelectElement).value})">
        <option v-for="k in kinds" :key="k">{{k}}</option>
      </select>
      <textarea placeholder="记下解法、用途或备课思路" aria-label="收藏笔记" :value="store.active.note" maxlength="3000" @change="store.change({note:($event.target as HTMLTextAreaElement).value})"></textarea>
      <div v-for="(part,index) in store.active.parts" :key="index" class="line">
        <button @click="emit('jump',part)">{{index+1}} · p.{{part.printed}} {{part.box?'选区':'整页'}}</button>
        <button v-if="store.editing && part.box && part.box.h>=.025" @click="divide(index)">上下分框</button>
        <template v-if="store.active.parts.length>1">
          <button @click="store.split(index)">拆出</button>
          <button @click="store.change({parts:store.active.parts.filter((_,i)=>i!==index)})">移除</button>
        </template>
        <button v-else-if="part.box" @click="store.change({parts:[{...part,box:undefined}]})">还原整页</button>
      </div>
      <div v-if="store.active.answers?.length" class="line">
        <button v-for="(part,idx) in store.active.answers" :key="idx" @click="emit('jump',part)">答案 · p.{{part.printed}}</button>
        <button @click="store.change({answers:[]})">解除配答</button>
      </div>
      <p v-if="store.editing">拖动边框或四角微调。在空白处继续画框，可跨页补充。每次松手自动保存。</p>
      <div class="line">
        <button class="active" @click="store.editing?store.editing=false:emit('edit')">{{store.editing?'完成编辑':'精修选区'}}</button>
        <button v-if="confirmId!==store.active.id" @click="confirmId=store.active.id">删除收藏</button>
        <template v-else><button @click="store.remove">确认删除</button><button @click="confirmId=''">取消</button></template>
      </div>
    </article>
    <div class="line">
      <input v-model="filter" placeholder="搜标题、书名、笔记" aria-label="搜索收藏" />
      <select v-model="category" aria-label="筛选分类"><option value="">全部分类</option><option v-for="k in kinds" :key="k">{{k}}</option></select>
    </div>
    <div v-for="item in visible" :key="item.id" class="entry">
      <button :class="{active:store.current===item.id}" @click="open(item)">
        <strong>{{item.title}}</strong>
        <small>{{item.kind}} · p.{{item.parts[0].printed}} · {{item.parts.length}} 处</small>
        <small>{{item.parts[0].block.book_title}}</small>
      </button>
      <button v-if="store.active && item.id!==store.current && !store.active.answers?.length" @click="store.change({answers:item.parts})">将此条配为当前收藏的答案</button>
      <button v-if="store.editing && store.active && item.id!==store.current && item.parts[0].block.book_key===store.active.parts[0].block.book_key" @click="merge(item)">合并到当前收藏</button>
    </div>
  </section>
</template>
<style scoped>
.saved-list{padding:12px;overflow-wrap:anywhere}
article{background:#1c2b3f;border:1px solid #3c6084;border-radius:10px;padding:10px;margin:10px 0}
p,small{display:block;color:#adc0d3;line-height:1.6;margin:6px 0}
.line{display:flex;gap:5px;align-items:center;margin:7px 0;flex-wrap:wrap}
input,textarea,select{min-width:0;width:100%;font:inherit;background:#101822;border:1px solid #3c536b;border-radius:6px;padding:7px;color:white;margin:3px 0}
.line input{flex:1}.line select{width:auto}
textarea{resize:vertical;min-height:66px}
button{font-size:13px;padding:6px 8px}
.entry{margin-top:8px}
.entry button:first-child{white-space:normal;text-align:left;width:100%;padding:9px}
[role=status]{color:#89dbc0}[role=alert]{color:#ffab98}
.send-row{display:flex;align-items:center;gap:10px;font-size:13px;color:#b7d4f2;margin-bottom:10px}
.send-row button.active{background:#3171ca;color:white;padding:9px 14px}
.manage{margin:10px 0;color:#b8cde9;font-size:13px}
.manage summary{cursor:pointer}
a{display:block;color:#90c7ff}
</style>
