<script setup lang="ts">
import { libraryApi } from "../../lib/libraryApi"
import { nextTick, computed, onMounted, toRef, ref, watch } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { fromVirtualBlock, fromTocHit, toBasketItem } from '../../composables/useLibrary'
import type { TocMatchKind, TocSearchHit } from '../../lib/libraryTypes'
import BookBlocksPane from './BookBlocksPane.vue'
import SidebarBooks from '../SidebarBooks.vue'
import StudyAnswers from './StudyAnswers.vue'
import StudyShelf from './StudyShelf.vue'
import {useStudyItems,type Part} from '../../composables/useStudyItems'
import StudyReader from './StudyReader.vue'
import BlockInspector from './BlockInspector.vue'

const app = useWorkbench()
const { library: lib, books } = app

const inspector = ref<InstanceType<typeof BlockInspector>>()
const panel = ref<typeof panels[number]>(app.view==='library'?'目录':'搜索')
const collapsed = ref(false)
const panels = ['搜索','书架','目录','收藏','题答','章节工具'] as const
const store=useStudyItems()
function revealShelf(){
  panel.value='收藏'
  if(window.innerWidth>=900)collapsed.value=false
}
const returnPage=ref<Part>()
function openAnswer(part:Part){
  if(lib.selected) returnPage.value={block:lib.selected,n:lib.previewPage,printed:lib.selected.printed_start+lib.previewPage-1}
  jumpSaved(part)
}
function backToQuestion(){
  if(!returnPage.value)return
  jumpSaved(returnPage.value)
  returnPage.value=undefined
  panel.value='题答'
}
function jumpSaved(part:Part){
  if(inspector.value)inspector.value.original=true
  void lib.selectBlock(part.block,part.n)
  afterPick()
}
function editSaved(){
  if(!store.active)return
  store.editing=true
  jumpSaved(store.active.parts[0])
}
watch(()=>app.view, view=>{
  if(view==='toc-search') panel.value='搜索'
  if(view==='library' && lib.subView==='book')panel.value='目录'
})
watch(()=>lib.selected?.book_key, key=>{
  if(key && lib.currentBookDetail?.book_key!==key && (app.view==='toc-search'||!lib.loadingBook))
    void lib.openBook(key,false,true)
},{immediate:true})
function showPanel(item:typeof panels[number]){
  choosing.value=false
  if(item!=='收藏')store.editing=false
  if(item==='搜索' && app.view==='library')void app.switchView('toc-search')
  if(item==='目录'){
    const key=lib.selected?.book_key || books.active
    if(key && !lib.loadingBook && (!lib.selected || lib.currentBookDetail?.book_key!==key))
      void lib.openBook(key,false)
  }
  panel.value=item
}
function afterPick(){
  if(window.innerWidth<900)collapsed.value=true
}
function toggleSidebar(){
  collapsed.value=!collapsed.value
}
watch(()=>lib.selected, s=>{
  if(s && panel.value==='搜索' && window.innerWidth<900) collapsed.value=true
  if(!s) collapsed.value=false
})
function read(hit:TocSearchHit){
  if(hit.has_source_pdf && window.innerWidth<900) collapsed.value=true
  void lib.selectTocHit(hit)
}
watch(()=>lib.tocResults,results=>{
  if(!results||lib.tocSearching&&results.query!==lib.tocQuery.trim()||panel.value!=='搜索'||window.innerWidth<900)return
  const hit=visible.value.find(h=>h.has_source_pdf&&h.block_uid)
  if(hit)read(hit)
},{flush:'post'})
const quickQueries = ['极点极线', '两切点所在直线怎么求？', '三次韦达', '端点效应', '外接球']
const filter = toRef(lib,'studyFilter')
onMounted(async()=>{
  const url=new URL(location.href)
  const params=url.searchParams
  const id=params.get('clip')?.replace(/^clip_/,'')
  const book=params.get('book'), block=params.get('block')
  if(id || (book&&block)){
    const item=store.items.find(i=>i.id===id||i.id+'_v'+i.updated===id)
    if(item){
      panel.value='收藏'
      store.current=item.id
      jumpSaved(item.parts[0])
    }else if(book&&block){
      panel.value='目录'
      await lib.openBook(book,false,true)
      const detail=lib.currentBookDetail
      const b=detail?.blocks.find(b=>b.block_id===block||b.block_uid===block)
      if(b && detail?.book_key===book){
        const n=Math.min(b.page_count,Math.max(1,parseInt(params.get('page')||'1')||1))
        jumpSaved({block:fromVirtualBlock(b,book,detail.title),n,printed:b.printed_start+n-1})
      }else lib.bookError='回链无法定位，请检查书名和章节'
    }else{
      panel.value='收藏'
      store.error='当前浏览器未找到该收藏，请先恢复备份。'
    }
    for(const k of ['clip','book','block','page'])url.searchParams.delete(k)
    history.replaceState(history.state,'',url)
  }
  const el=document.getElementById('tocSearchResults')
  if (el) el.scrollTop=lib.resultScroll
})
const visible = computed(() => (lib.tocResults?.hits || []).flatMap(h => {
  if (filter.value === '全部') return [h]
  const accept = (kind?:string) => filter.value === '讲解优先' ? kind !== '练习与答案' : kind === filter.value
  const locations = h.locations?.filter(l=>accept(l.kind))
  if (accept(h.kind)) return [{...h,locations}]
  const first = locations?.[0]
  return first ? [{...h, locations, kind:first.kind, rel_page:first.rel_page,
    printed_page:h.printed_start+first.rel_page-1}] : []
}))
function jump(hit: TocSearchHit, page:number) {
  if(window.innerWidth<900) collapsed.value=true
  void lib.selectBlock(fromTocHit(hit), page)
  lib.activeTocHitKey = hitKey(hit)
}

const matchKindLabel: Record<TocMatchKind, string> = {
  exact: '精确',
  tokens: '分词',
  split: '拆词',
  subseq: '模糊',
}

function hitKey(hit: TocSearchHit) {
  return `${hit.book_key}:${hit.printed_page}:${hit.title}`
}

function escapeRegExp(s: string) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function highlightSegments(text: string, terms: string[]): { text: string; hit: boolean }[] {
  const unique = Array.from(new Set(terms.map((t) => t.trim()).filter(Boolean))).sort(
    (a, b) => b.length - a.length,
  )
  if (!unique.length || !text) return [{ text, hit: false }]
  const rx = new RegExp(`(${unique.map(escapeRegExp).join('|')})`, 'gi')
  const parts = text.split(rx)
  const termSet = new Set(unique.map((t) => t.toLowerCase()))
  return parts
    .filter((p) => p.length > 0)
    .map((p) => ({ text: p, hit: termSet.has(p.toLowerCase()) }))
}

function pickQuick(term: string) {
  choosing.value=false
  lib.tocQuery = term
  void lib.searchToc(term, lib.tocBookFilter)
}

const choosing=ref(false)
const bookQuery=ref('')
const bookInput=ref<HTMLInputElement>()
const catalog=ref<Awaited<ReturnType<typeof libraryApi.searchBooks>>['books']>()
const matchingBooks=computed(()=>{
  const all=catalog.value ?? books.list.filter(b=>b.status!=='archived').map(b=>({
    book_key:b.book,title:b.book,has_source_pdf:true,unavailable_reason:''
  }))
  const words=bookQuery.value.trim().toLowerCase().split(/\s+/)
  return all.filter(b=>words.every(w=>(b.book_key+' '+b.title).toLowerCase().includes(w)))
})
async function togglePicker(){
  choosing.value=!choosing.value
  if(!choosing.value)return
  bookQuery.value=''
  await nextTick()
  bookInput.value?.focus()
  if(!catalog.value){
    try{catalog.value=(await libraryApi.searchBooks()).books}
    catch{lib.notify('完整书目暂时不可用，已显示书架列表',true)}
  }
}
function setScope(bookKey:string){
  choosing.value=false
  panel.value='搜索'
  if(app.view==='library')void app.switchView('toc-search')
  if(lib.tocBookFilter===bookKey)return
  lib.tocBookFilter=bookKey
  if(lib.tocQuery.trim())void lib.searchToc(lib.tocQuery,bookKey)
  else {
    lib.clearTocResults()
    nextTick(()=>document.getElementById('tocSearchInput')?.focus())
  }
}
function submit(){
  choosing.value=false
  void lib.searchToc()
}

function openFullBook(hit: TocSearchHit) {
  if(!hit.has_source_pdf || !hit.block_uid){lib.notify('缺少源 PDF，暂无法打开目录',true);return}
  if(lib.selected?.book_key!==hit.book_key || lib.selected?.block_uid!==hit.block_uid)
    void lib.selectTocHit(hit)
  panel.value='目录'
  collapsed.value=false
  if(lib.bookError && !lib.loadingBook)void lib.openBook(hit.book_key,false,true)
}

function toggleInspectorBasket() {
  panel.value='章节工具'
  lib.inspectorTab = lib.inspectorTab === 'basket' ? 'detail' : 'basket'
}
</script>
<template>
  <div id="tocSearchView" :class="{'reader-focus':collapsed}">
    <section v-show="!collapsed" class="study-sidebar">
      <nav class="study-tabs">
        <button v-for="item in panels" :key="item" :class="{active:panel===item}" @click="showPanel(item)">{{item}}</button>

      </nav>
      <button v-if="returnPage" class="answer-back" @click="backToQuestion">← 回到题目 · 第 {{returnPage.printed}} 页</button>
      <StudyAnswers v-if="panel==='题答'" :store="store" @jump="openAnswer"  @saved="revealShelf" />
      <StudyShelf v-if="panel==='收藏'" :store="store" @jump="jumpSaved" @edit="editSaved"/>
      <SidebarBooks v-show="panel==='书架'" />
      <BookBlocksPane v-if="panel==='目录' && !collapsed" @picked="afterPick" />
      <BlockInspector v-show="panel==='章节工具'" ref="inspector" side-only />
      <div v-show="panel==='搜索'" class="study-search">
    <div id="tocSearchToolbar">
      <form class="lib-search-form" @submit.prevent="submit">
        <input
          id="tocSearchInput"
          v-model="lib.tocQuery"
          placeholder="输入知识点，或描述你想解决的问题…"
          aria-label="全书库知识检索"
        />
        <div class="scope-row">
          <button type="button" id="scopePicker" aria-label="选择搜索范围" :aria-expanded="choosing"
            :title="lib.tocBookFilter || '选择一本教辅'" @click="togglePicker">
            <span>{{ lib.tocBookFilter || '全部书库 · 选书' }}</span> ▾
          </button>
          <button v-if="lib.tocBookFilter" type="button" class="mini-btn" @click="setScope('')">恢复全库</button>
        </div>
        <button id="tocSearchBtn" type="submit" class="active" :disabled="lib.tocSearching">
          {{ lib.tocSearching ? '搜索中…' : '搜索' }}
        </button>
      </form>

      <div v-show="!choosing" class="lib-quick-row">
        <div class="lib-chips">
          <button @click="lib.subView='search';app.switchView('library')">专题备课</button>
          
          <button v-if="lib.selected && lib.selected.book_key!==lib.tocBookFilter" class="read-scope"
            :title="lib.selected.book_key" @click="setScope(lib.selected.book_key)">只搜正在读的《{{lib.selected.book_title}}》</button>
          <button
            v-for="q in (lib.tocResults||lib.tocSearching?[]:quickQueries)"
            :key="q"
            type="button"
            class="chip-btn"
            :class="{ active: lib.tocQuery === q }"
            @click="pickQuick(q)"
          >
            {{ q }}
          </button>
        </div>
        <div v-if="!lib.tocResults" class="lib-pills">
          <span v-if="lib.health" class="status-pill live">{{ lib.health.book_count }} 本教辅 · 目录与已有 OCR</span>
        </div>
      </div>
    </div>

    <section v-if="choosing" class="book-picker" @keydown.esc.stop="choosing=false">
      <input ref="bookInput" v-model="bookQuery" aria-label="筛选书名" placeholder="输入书名或系列，如源哥、圆锥曲线"
        @keydown.enter.prevent="matchingBooks.length===1 && setScope(matchingBooks[0]!.book_key)" />
      <button :class="{active:!lib.tocBookFilter}" @click="setScope('')">全部书库</button>
      <button v-if="lib.selected" @click="setScope(lib.selected.book_key)">正在读 · {{lib.selected.book_key}}</button>
      <small>{{matchingBooks.length}} 本匹配</small>
      <div class="book-options">
        <button v-for="b in matchingBooks" :key="b.book_key" :class="{active:b.book_key===lib.tocBookFilter}" @click="setScope(b.book_key)">
          {{b.book_key}} <small v-if="b.unavailable_reason">{{b.has_source_pdf?'暂不能预览':'仅目录'}}</small>
        </button>
        <p v-if="!matchingBooks.length">没有匹配的书，试试缩短书名。</p>
      </div>
    </section>
    <div v-show="!choosing" id="libraryWorkspace">
      <div id="libraryMainPane">
        <div id="tocSearchResults" class="lib-scroll">
          <div v-if="lib.tocSearching" class="lib-empty-hint">正在检索 {{lib.tocBookFilter || '全部书库'}}…</div>
          <div v-else-if="!lib.tocResults && !lib.tocSearchError" class="lib-empty-hint">
            可以直接搜「极点极线」，也可以问「两切点所在直线怎么求？」。点结果读原页，同一章节的命中页会合并显示。
          </div>

          <div v-else-if="lib.tocSearchError" class="lib-error-box">{{ lib.tocSearchError }}</div>

          <template v-else-if="lib.tocResults">
            <div class="study-tools">
              <span>检索词 · {{ lib.tocResults.terms?.join(' / ') || lib.tocResults.query }}</span>
              <button v-for="f in ['讲解优先','典型例题','练习与答案','全部']" :key="f" :class="{active:filter===f}" @click="filter=f">{{ f }}</button>
            </div>
            <p v-if="!visible.length && lib.tocResults.hits.length">当前筛选没有结果，请选择「全部」。</p>
            <div class="shelf-summary-bar">
              <span>
                共找到 <strong>{{ lib.tocResults.total }}</strong> 条（已扫 {{ lib.tocResults.book_count }} 本书）
              </span>
              <span v-if="lib.tocResults.truncated" class="tag muted">
                已显示前 {{ lib.tocResults.hits.length }} 条，可加空格关键词进一步缩小范围
              </span>
            </div>

            <div v-if="!lib.tocResults.hits.length" class="lib-empty-hint">
              未在目录或正文中找到匹配「{{ lib.tocResults.query }}」的条目，可尝试拆开关键词或缩短词长。
            </div>

            <div
              v-for="hit in visible"
              :key="hitKey(hit)"
              class="toc-hit-row"
              :class="{ active: lib.selected?.book_key===hit.book_key && lib.selected?.block_uid===hit.block_uid, disabled: !hit.has_source_pdf }"
              @click="read(hit)"
            >
              <div class="toc-hit-main">
                <div class="toc-hit-meta">
                  <span v-if="hit.kind" class="study-kind">{{ hit.kind }}</span>
                  <span class="stage-pill">{{ hit.stage_label }}</span>
                  <strong class="toc-hit-book">{{ hit.book_title }}</strong>
                  <span class="block-pages">印刷 p.{{ hit.printed_page }}</span>
                  <span class="badge-match" :class="`kind-${hit.match_kind}`">
                    {{ matchKindLabel[hit.match_kind] }}
                  </span>
                  <span v-if="!hit.has_source_pdf" class="badge-warn">暂不可预览</span>
                  <span v-if="hit.binding" class="badge-onenote">OneNote 已绑</span>
                </div>
                <div class="toc-hit-title">
                  <template v-for="(seg, idx) in highlightSegments(hit.title, hit.matched_terms)" :key="idx">
                    <mark v-if="seg.hit">{{ seg.text }}</mark>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </div>
                <div v-if="hit.locations?.length" class="study-excerpt">
                  {{ hit.locations.find(l=>l.snippet)?.snippet }}
                  <div v-if="hit.block_uid && hit.locations.length>1" class="study-tools">
                    <button v-for="loc in hit.locations" :key="loc.rel_page" :title="loc.snippet || loc.kind"
                      @click.stop="jump(hit,loc.rel_page)">p.{{ hit.printed_start+loc.rel_page-1 }}</button>
                  </div>
                </div>
                <div class="toc-hit-path" :title="hit.toc_path.join(' / ')">
                  <span v-if="hit.toc_path.length > 1">{{ hit.toc_path.slice(0, -1).join(' / ') }} · </span>
                  <template v-if="hit.block_id">
                    所属块 [{{ hit.block_id }}] {{ hit.block_title }} · 块内第 {{ hit.rel_page }}/{{ hit.page_count }} 页
                  </template>
                  <template v-else>暂未关联可预览块</template>
                </div>
              </div>
              <div class="block-row-actions" @click.stop>
                <button
                  type="button"
                  class="mini-btn active"
                  :disabled="!hit.has_source_pdf || !hit.block_id"
                  @click="read(hit)"
                >
                  预览本页
                </button>
                <button v-if="!lib.tocBookFilter" type="button" class="mini-btn scope-hit" @click="setScope(hit.book_key)">只搜这本</button>
                <button type="button" class="mini-btn" :disabled="!hit.has_source_pdf" @click="openFullBook(hit)">
                  全书目录
                </button>
                <button
                  v-if="hit.has_source_pdf && hit.block_uid"
                  type="button"
                  class="mini-btn"
                  :class="{ active: lib.inBasket(hit.book_key, hit.block_uid) }"
                  @click="
                    lib.inBasket(hit.book_key, hit.block_uid)
                      ? lib.removeFromBasket(hit.book_key, hit.block_uid)
                      : lib.addToBasket(toBasketItem(fromTocHit(hit)))
                  "
                >
                  {{ lib.inBasket(hit.book_key, hit.block_uid) ? '✓ 在篮中' : '+ 备课篮' }}
                </button>
              </div>
            </div>

            <div v-if="lib.tocResults.unavailable_books.length" class="unavailable-box">
              以下书籍可搜目录，暂不能预览原页
              <span v-for="u in lib.tocResults.unavailable_books" :key="u.book_key" class="tag muted">
                {{ u.book_key }} · {{ u.error }}
              </span>
            </div>
          </template>
        </div>
      </div>

    </div>

    <footer v-show="!choosing" id="libraryFooter" :title="books.dataDir ? '数据目录：' + books.dataDir : ''">
      <span id="libraryStatus" role="status" :class="{ warning: lib.warning }">
        {{ lib.message }}
      </span>
      <span v-if="lib.fallbackPdfPath" class="fallback-path" :title="lib.fallbackPdfPath">
        PDF 路径：{{ lib.fallbackPdfPath }}
      </span>
      <button id="libraryBasketToggle" @click="toggleInspectorBasket">
        {{ lib.inspectorTab === 'basket' ? '返回块预览' : `备课篮 (${lib.basket.length})` }}
      </button>
    </footer>
      </div>
    </section>
    <StudyReader :return-page="!!returnPage" @back="backToQuestion" @answers="collapsed=false;showPanel('题答')" :show-saved="panel==='收藏'" :store="store" @saved="revealShelf" :collapsed="collapsed" :inspector="inspector" @toggle="toggleSidebar"
      @search="panel='搜索';collapsed=false" />

  </div>
</template>

<style scoped>
.study-tabs{display:grid;grid-template-columns:repeat(5,minmax(0,1fr)) 1.55fr;gap:3px;padding:8px}
.study-tabs button{border:0;background:transparent;padding:8px 0;color:#b6c6dc;border-radius:7px}
.study-tabs button.active,.study-tabs button:hover,.answer-back{background:#233d60;color:#edf5ff}
#tocSearchView .toc-hit-path{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.75}
#tocSearchView .toc-hit-row{padding:12px;border-radius:10px}
#tocSearchView .toc-hit-row.active{background:#1a304e;border-color:#719adb;box-shadow:inset 3px 0 #79b4ff}
#tocSearchView .study-excerpt{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
#tocSearchView .toc-hit-row.active .study-excerpt{display:block}
</style>
