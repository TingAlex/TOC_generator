<script setup lang="ts">
import { computed, watch, onMounted, onUnmounted, ref } from 'vue'
import { libraryApi } from '../../lib/libraryApi'
import { useWorkbench } from '../../composables/workbench'
import { toBasketItem } from '../../composables/useLibrary'
import PrepBasket from './PrepBasket.vue'

defineProps<{sideOnly?:boolean}>()
const app = useWorkbench()
const lib = app.library
const original=ref(false)
function windowReport(){window.dispatchEvent(new Event('report-page'))}
function copyBlock(){
  const b=lib.selected
  if(!b)return
  void app.copy([b.book_title,'['+b.block_id+'] '+b.title,b.toc_path.join(' / '),
    '印刷 p'+b.printed_start+'–'+b.printed_end+'（共 '+b.page_count+' 页） · 当前 p'+currentPrintedPage.value,
    b.block_uid].join('\n'),b.block_uid)
}
const locate = ref(true)
const region = computed(() => (app.view === 'toc-search' || lib.subView==='book') && lib.selected
  ? lib.tocResults?.hits.find(h=>h.block_uid===lib.selected?.block_uid && h.book_key===lib.selected?.book_key)
    ?.locations?.find(l=>l.rel_page===lib.previewPage)?.box : null)
const inlineImage = ref<HTMLImageElement>()
const modalImage = ref<HTMLImageElement>()
function outline(img:typeof inlineImage) {
  const size = ref(0)
  watch(img,(el,_,cleanup)=>{
    if(!el || typeof ResizeObserver==='undefined') return
    const observer = new ResizeObserver(()=>size.value++)
    observer.observe(el)
    if(el.parentElement) observer.observe(el.parentElement)
    cleanup(()=>observer.disconnect())
  },{flush:'post'})
  return computed(()=>{
    void size.value
    const el=img.value, box=region.value
    if(!el || !box || !locate.value) return {display:'none'}
    const [x,y,x2,y2]=box as [number,number,number,number]
    return {left:el.offsetLeft+x*el.clientWidth+'px',top:el.offsetTop+y*el.clientHeight+'px',
      width:(x2-x)*el.clientWidth+'px',height:(y2-y)*el.clientHeight+'px'}
  })
}
const inlineBox=outline(inlineImage), modalBox=outline(modalImage)
const showOcrText = ref(false)
const inlineMode = ref<'fit' | 'width'>('fit')
const modalOpen = ref(false)
const modalZoom = ref<'fit' | 'width' | '135'>('fit')

const previewUrl = computed(() => {
  const sel = lib.selected
  if (!sel) return ''
  return libraryApi.blockPageUrl(sel.book_key, sel.block_uid || sel.block_id, lib.previewPage, 180) + (original.value ? '&original=1' : '')
})

const modalPreviewUrl = computed(() => {
  const sel = lib.selected
  if (!sel) return ''
  return libraryApi.blockPageUrl(sel.book_key, sel.block_uid || sel.block_id, lib.previewPage, 200) + (original.value ? '&original=1' : '')
})

const currentPrintedPage = computed(() =>
  lib.selected ? lib.selected.printed_start + lib.previewPage - 1 : 0,
)

const inBasketNow = computed(() =>
  lib.selected ? lib.inBasket(lib.selected.book_key, lib.selected.block_uid) : false,
)

defineExpose({ original, locate, modalOpen, enlarge(page:number) {
  lib.stepPreviewPage(page-lib.previewPage,original.value)
  modalZoom.value='fit'
  modalOpen.value=true
}})
function onModalKey(e: KeyboardEvent) {
  if (!modalOpen.value || e.defaultPrevented || (e.target instanceof Element && e.target.closest('textarea,input,select'))) return
  if (e.key === 'Escape') {
    e.preventDefault()
    modalOpen.value = false
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    lib.stepPreviewPage(-1,original.value)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    lib.stepPreviewPage(1,original.value)
  }
}

onMounted(() => window.addEventListener('keydown', onModalKey))
onUnmounted(() => window.removeEventListener('keydown', onModalKey))
</script>
<template>
  <aside id="libraryInspector">
    <div class="inspector-tabs">
      <button
        type="button"
        data-inspector="detail"
        :class="{ active: lib.inspectorTab === 'detail' }"
        @click="lib.inspectorTab = 'detail'"
      >
        章节信息
      </button>
      <button
        type="button"
        data-inspector="basket"
        :class="{ active: lib.inspectorTab === 'basket' }"
        @click="lib.inspectorTab = 'basket'"
      >
        备课篮 ({{ lib.basket.length }})
      </button>
    </div>

    <PrepBasket v-if="lib.inspectorTab === 'basket'" />

    <div v-else class="inspector-body">
      <div v-if="!lib.selected" class="lib-empty-hint">
        搜索知识点或打开书目，选中章节后在这里阅读。
      </div>
      <template v-else>
        <div class="inspector-head">
          <div class="inspector-title">
            <strong>[{{ lib.selected.block_id }}] {{ lib.selected.title }}</strong>
            <span class="uid-chip" :title="lib.selected.block_uid">{{ lib.selected.block_uid }}</span>
          </div>
          <div class="inspector-sub">
            {{ lib.selected.book_title }} · 印刷 p{{ lib.selected.printed_start }}–{{ lib.selected.printed_end }}
            （共 {{ lib.selected.page_count }} 页）
          </div>
          <div class="inspector-actions">
            <button class="mini-btn" @click="copyBlock">复制章节信息</button>
            <button class="mini-btn" @click="original=!original">{{original?'切回章节净读':'查看完整原页'}}</button>
            <button class="mini-btn" @click="windowReport">本页报错</button>
            <button
              type="button"
              class="mini-btn"
              :class="{ active: inBasketNow }"
              @click="
                inBasketNow
                  ? lib.removeFromBasket(lib.selected.book_key, lib.selected.block_uid)
                  : lib.addToBasket(toBasketItem(lib.selected))
              "
            >
              {{ inBasketNow ? '✓ 移出备课篮' : '+ 加入备课篮' }}
            </button>
            <button type="button" class="mini-btn" :disabled="lib.busy" @click="lib.exportSelectedBlock()">
              导出单块 PDF
            </button>
            <button
              type="button"
              class="mini-btn active"
              :disabled="lib.busy"
              @click="lib.bindOrOpenSelected()"
            >
              {{ lib.selected.binding ? '打开 OneNote' : '绑定并打开 OneNote' }}
            </button>
            <button
              v-if="lib.selected.binding"
              type="button"
              class="mini-btn"
              :disabled="lib.busy"
              @click="lib.unbindBlock(lib.selected.book_key, lib.selected.block_uid)"
            >
              解绑
            </button>
          </div>
        </div>

        <template v-if="!sideOnly">
        <div class="block-preview-bar">
          <div class="preview-pager-group">
            <button type="button" :disabled="!lib.relativePage(-1,original)" @click="lib.stepPreviewPage(-1,original)">◀</button>
            <span>块内第 {{ lib.previewPage }} / {{ lib.selected.page_count }} 页（印刷 p.{{ currentPrintedPage }}）</span>
            <button
              type="button"
              :disabled="!lib.relativePage(1,original)"
              @click="lib.stepPreviewPage(1,original)"
            >
              ▶
            </button>
          </div>
          <div class="preview-mode-group">
              <button v-if="region" @click="locate=!locate">{{ locate?'隐藏定位框':'显示定位框' }}</button>
            <button
              type="button"
              class="mini-btn"
              :class="{ active: inlineMode === 'fit' }"
              @click="inlineMode = inlineMode === 'fit' ? 'width' : 'fit'"
            >
              {{ inlineMode === 'fit' ? '适宽' : '整页' }}
            </button>
            <button
              id="libA4ModalBtn"
              type="button"
              class="mini-btn active"
              @click="modalOpen = true"
            >
              ⛶ A4 大窗
            </button>
          </div>
        </div>

        <div class="block-preview-frame" :class="`mode-${inlineMode}`">
          <img
            v-if="previewUrl"
            ref="inlineImage" id="libBlockPreviewImg"
            :src="previewUrl"
            :alt="`${lib.selected.title} 第 ${lib.previewPage} 页`"
           
            @click="modalOpen = true"
          /><span class="study-outline" :style="inlineBox"></span>
        </div>

        </template>
        <div v-if="lib.loadingExpert" class="expert-card muted-text">正在加载专家知识卡与题答关联…</div>
        <div v-else-if="lib.expertDetail?.card" class="expert-card">
          <div class="expert-card-title">
            <strong>专家精炼卡片</strong>
            <span class="badge-expert">{{ lib.expertDetail.card.topic }}</span>
          </div>
          <p v-if="lib.expertDetail.card.summary" class="expert-summary">{{ lib.expertDetail.card.summary }}</p>
          <div v-if="lib.expertDetail.card.core_concepts.length" class="expert-tags">
            <span>核心概念：</span>
            <em v-for="c in lib.expertDetail.card.core_concepts" :key="c" class="tag">{{ c }}</em>
          </div>
          <div v-if="lib.expertDetail.card.methods.length" class="expert-tags">
            <span>常用通法：</span>
            <em v-for="m in lib.expertDetail.card.methods" :key="m" class="tag muted">{{ m }}</em>
          </div>
          <div v-if="lib.expertDetail.card.pitfall_notes" class="expert-pitfall">
            易错提醒：{{ lib.expertDetail.card.pitfall_notes }}
          </div>
        </div>

        <div v-if="lib.expertDetail?.qa_links.length" class="expert-card">
          <strong>配套答案定位（{{ lib.expertDetail.qa_links.length }} 条）</strong>
          <div v-for="(qa, idx) in lib.expertDetail.qa_links.slice(0, 6)" :key="idx" class="qa-row">
            <span>{{ qa.q_label || '题' }} (p{{ qa.q_page }}) → {{ qa.ans_book_title }} p{{ qa.ans_page }}</span>
          </div>
        </div>

        <div v-if="lib.expertDetail?.ocr" class="expert-card">
          <button type="button" class="mini-btn" @click="showOcrText = !showOcrText">
            {{ showOcrText ? '收起 OCR 文本' : `查看 OCR 识别文本 (${lib.expertDetail.ocr.done_pages} 页)` }}
          </button>
          <pre v-if="showOcrText" class="ocr-text">{{ lib.expertDetail.ocr.md_text }}</pre>
        </div>
      </template>
    </div>

    <Teleport to="body">
      <div
        v-if="modalOpen && lib.selected"
        id="a4PreviewModal"
        role="dialog"
        aria-modal="true"
        :aria-label="`${lib.selected.book_title} ${lib.selected.title} A4 预览`"
        @click.self="modalOpen = false"
      >
        <div class="a4-modal-dialog">
          <div class="a4-modal-head">
            <div class="a4-modal-meta">
              <strong>{{ lib.selected.book_title }}</strong>
              <span>[{{ lib.selected.block_id }}] {{ lib.selected.title }}</span>
              <span class="block-pages">印刷 p.{{ currentPrintedPage }} · 块内 {{ lib.previewPage }} / {{ lib.selected.page_count }} 页</span>
            </div>
            <div class="a4-modal-controls">
              <button type="button" class="mini-btn" :disabled="!lib.relativePage(-1,original)" @click="lib.stepPreviewPage(-1,original)">
                ◀ 上一页
              </button>
              <button
                type="button"
                class="mini-btn"
                :disabled="!lib.relativePage(1,original)"
                @click="lib.stepPreviewPage(1,original)"
              >
                下一页 ▶
              </button>
              <span class="a4-sep" />
              <button type="button" class="mini-btn" :class="{ active: modalZoom === 'fit' }" @click="modalZoom = 'fit'">
                整页 A4
              </button>
              <button type="button" class="mini-btn" :class="{ active: modalZoom === 'width' }" @click="modalZoom = 'width'">
                适宽
              </button>
              <button type="button" class="mini-btn" :class="{ active: modalZoom === '135' }" @click="modalZoom = '135'">
                135%
              </button>
              <span class="a4-sep" />
              <button type="button" class="mini-btn" @click="modalOpen = false">
                ✕ 关闭 (Esc)
              </button>
            </div>
          </div>
          <div class="a4-modal-body" :class="`zoom-${modalZoom}`">
            <img
              ref="modalImage" id="a4ModalImg"
              :src="modalPreviewUrl"
              :alt="`${lib.selected.title} 印刷 p.${currentPrintedPage}`"
            /><span class="study-outline" :style="modalBox"></span>
          </div>
        </div>
      </div>
    </Teleport>
  </aside>
</template>
