<script setup lang="ts">
import {ref,watch,computed} from 'vue'
import {useWorkbench} from '../../composables/workbench'
import {fromVirtualBlock} from '../../composables/useLibrary'
import {lessonWindow,sendLesson} from '../../lib/sendLesson'
import {libraryApi} from '../../lib/libraryApi'
import type {QaReviewItem,QaReviewCandidate} from '../../lib/libraryTypes'
import type {StudyItems,Part} from '../../composables/useStudyItems'
const {library:lib}=useWorkbench()
const props=defineProps<{store:StudyItems}>()
const emit=defineEmits<{jump:[part:Part];saved:[]}>()
const items=ref<QaReviewItem[]>([]), candidates=ref<QaReviewCandidate[]>([])
const chosen=ref(''), filter=ref(''), message=ref(''), busy=ref(false)
const active=computed(()=>items.value.find(q=>q.unit_id===chosen.value))
const onPage=computed(()=>items.value.filter(q=>q.start_page<=lib.previewPage&&q.end_page>=lib.previewPage))
function choose(id:string){
  chosen.value=id
  candidates.value=[]
  message.value=''
  const q=active.value
  if(q&&!onPage.value.includes(q))lib.previewPage=q.start_page
}
const answer=computed(()=>active.value?.matched_answer)
const labels={confirmed:'已确认',manual:'人工配答',auto_ok:'自动匹配',unmatched:'未匹配',suspect:'待核对',rejected:'已驳回'}
let epoch=0
watch(()=>lib.selected,async b=>{
  const run=++epoch
  items.value=[];chosen.value='';candidates.value=[];message.value='';busy.value=false
  if(!b)return
  busy.value=true
  try{
    const data=await libraryApi.qaBook(b.book_key,'all',b.block_id,'',300)
    if(epoch!==run)return
    items.value=data.items
    chosen.value=onPage.value[0]?.unit_id||''
    if(!items.value.length)message.value='本节暂无题号索引。可分别框选题目和答案，在收藏中手动配答。'
  }catch(e){if(run===epoch)message.value=String(e)}
  finally{if(run===epoch)busy.value=false}
},{immediate:true})
watch(()=>lib.previewPage,()=>{
  if(active.value&&onPage.value.includes(active.value))return
  choose(onPage.value[0]?.unit_id||'')
})
async function action(fn:()=>Promise<void>){
  const run=epoch
  busy.value=true;message.value=''
  try{await fn()}catch(e){if(run===epoch)message.value=String(e)}
  finally{if(run===epoch)busy.value=false}
}
function search(){
  const q=active.value
  if(!q)return
  void action(async()=>{
    const result=await libraryApi.qaCandidates(q.unit_id,filter.value)
    if(active.value!==q)return
    candidates.value=result.candidates
    if(!candidates.value.length)message.value='未找到候选，可在收藏中手动配答。'
  })
}
function accept(candidate?:QaReviewCandidate){
  const q=active.value
  if(!q)return
  if(['manual','confirmed','rejected'].includes(q.review_status) && !confirm('已有人工审核记录，确认改配并保留备注？'))return
  void action(async()=>{
    const result=await libraryApi.qaSave({unit_id:q.unit_id,status:candidate?'manual':'confirmed',override_ans_unit_id:candidate?.unit_id,note:q.review_note})
    if(active.value!==q)return
    if(result.item)Object.assign(q,result.item)
    candidates.value=[]
    message.value='审核已保存'
  })
}
async function parts(book:string,bid:string,regions:QaReviewItem['regions'],page:number):Promise<Part[]>{
  const detail=lib.currentBookDetail?.book_key===book?lib.currentBookDetail:await libraryApi.book(book)
  const b=detail.blocks.find(b=>b.block_id===bid)
  if(!b)throw Error('章节已变化，请手动框选')
  const block=fromVirtualBlock(b,book,detail.title)
  if(!regions.length){
    if(page<1||page>b.page_count)throw Error('页码越界')
    return [{block,n:page,printed:b.printed_start+page-1}]
  }
  return regions.map(r=>{
    if(r.rel_page<1||r.rel_page>b.page_count||b.pdf_start+r.rel_page-1!==r.pdf_page)throw Error('OCR 页码和原页不一致，请重新核对')
    const [x,y,right,bottom]=r.bbox_norm
    return {block,n:r.rel_page,printed:b.printed_start+r.rel_page-1,box:{x,y,w:right-x,h:bottom-y}}
  })
}
const sent=ref<{unit:string;url:string}>()
function locate(save:boolean,send=false){
  const q=active.value,a=answer.value
  if(!q||!a||busy.value)return
  const tab=send?lessonWindow():null
  sent.value=undefined
  void action(async()=>{
    let opened=false
    try{
      const ans=await parts(a.ans_book_key,a.ans_block_id,a.ans_regions,a.ans_page)
      if(active.value!==q)return
      if(!save){emit('jump',ans[0]);return}
      const stem=await parts(q.book_key,q.block_id,q.regions,q.start_page)
      if(active.value!==q)return
      if(!props.store.pair(q.label+' · '+q.block_title,stem,ans,q.unit_id,a.ans_unit_id || undefined)){
        message.value=props.store.error
        return
      }
      const item=props.store.active
      if(!send||!item){emit('saved');return}
      const url=await sendLesson(item,tab)
      opened=true
      sent.value={unit:q.unit_id,url}
      if(active.value===q)message.value='已收藏，已送入讲义。'
    }finally{
      if(!opened)tab?.close()
    }
  })
}
</script>
<template>
<section class="qa-study lib-scroll">
  <p v-if="!lib.selected">先在搜索或目录中打开一个章节。</p>
  <template v-else>
    <strong>{{lib.selected.title}}</strong>
    <div class="questions" v-if="onPage.length">
      <button v-for="q in onPage" :key="q.unit_id" :disabled="busy" :class="{active:q.unit_id===chosen}" @click="choose(q.unit_id)">{{q.label}}</button>
    </div>
    <p v-else-if="items.length">本页没有已索引的题目，可从下方选择本节其他题目。</p>
    <small v-if="lib.warning">{{lib.message}}</small>
    <p v-if="busy">处理中…</p>
    <p v-if="message" role="status">{{message}}</p>
    <select v-if="items.length" :disabled="busy"  :value="chosen" aria-label="本节题目" @change="choose(($event.target as HTMLSelectElement).value)">
      <option value="" disabled>跳到本节其他题目</option>
      <option v-for="q in items" :key="q.unit_id" :value="q.unit_id">p.{{lib.selected.printed_start+q.start_page-1}} · {{q.label}} · {{labels[q.review_status]}}</option>
    </select>
    <template v-if="active">
      <details><summary>核对原题 · {{active.label}}</summary>
        <img v-if="active.regions.length" :src="libraryApi.unitImageUrl(active.unit_id)" alt="原题选区" />
        <p v-else>{{active.plain_text.slice(0,180)}}</p>
      </details>
      <template v-if="answer && active.review_status!=='rejected'">
        <p>{{answer.ans_book_title}} · {{answer.ans_block_title}} · 节内第 {{answer.ans_page}} 页</p>
        <img v-if="answer.ans_unit_id && answer.ans_regions.length" :src="libraryApi.unitImageUrl(answer.ans_unit_id)" alt="配套解析"/>
        <p v-else>{{answer.ans_snippet}}</p>
        <button :disabled="busy" @click="locate(false)">打开答案原页</button>
        <template v-if="['confirmed','manual'].includes(active.review_status)">
          <button :disabled="busy" @click="locate(true)">收藏题答</button>
          <button class="active" :disabled="busy" title="自动收藏并在教学工作台打开" @click="locate(true,true)">用于讲义 ↗</button>
          <a v-if="sent?.unit===active.unit_id" :href="sent.url" target="_blank" rel="noopener">打开已发送的讲义素材</a>
        </template>
        <button v-else :disabled="busy" @click="accept()">确认匹配</button>
      </template>
      <form @submit.prevent="search"><input v-model="filter" placeholder="题号或答案关键词" /><button :disabled="busy">查找其他答案</button></form>
      <article v-for="a in candidates" :key="a.unit_id">
        {{a.book_title}} · {{a.block_title}} · {{a.label}}
        <p>{{a.plain_text.slice(0,150)}}</p>
        <button :disabled="busy" @click="accept(a)">确认改配此答案</button>
      </article>
    </template>
  </template>
</section>
</template>
<style scoped>
.qa-study{padding:12px;overflow-wrap:anywhere;line-height:1.55}
img,select{width:100%}
select{background:#1e293b;color:white;padding:7px}
form,article{margin:12px 0;padding-top:10px;border-top:1px solid #44546b}
button,input{margin:3px 4px 3px 0}
small,[role=status]{color:#ffcd81}
details,.questions{margin:10px 0}summary{color:#adcaec;cursor:pointer}.questions button.active{background:#295086;color:white}
img{border-radius:6px;background:white}form{display:flex}form input{flex:1;min-width:0}
</style>
