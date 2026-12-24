<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useWorkbench } from '../composables/workbench'
import { libraryApi } from '../lib/libraryApi'

const app = useWorkbench()
const studyWalk=new URLSearchParams(location.search).get('walk')==='2'
const lessonWalk=new URLSearchParams(location.search).get('walk')==='3'
const steps = lessonWalk ? [
  ['核对第 947 题','点「题答」，在本节题目里选 947。对照题干和配套解析，检查分式上下是否完整，答案应为 2。'],
  ['收藏这一对','核对无误再点「确认匹配」，确认结果会保存到书库。已确认的题可直接进入下一步。'],
  ['带到讲义','在「题答」点「用于讲义 ↗」，会自动收藏。也可以在「收藏」选中第 947 题再点这个按钮。到新标签页点「整理为 LaTeX 标准题」，检查原图和预填文字。'],
  ['校对后入库','检查原题号、星级与来源已分开，核对「复数四则运算」和答案 2。按原图补全虚数单位 i 旁的括号。核对学生版和教师版公式，再点「保存到题库」。在「我的入库」可找回，点「加入」才会放进指定题集。'],
  ['检查打印预览','切换学生版、教师版，再切回学生版。只有教师版应显示答案和原书解析。可在教学工作台点「走查」，也可回这里写下意见。']
] : studyWalk ? [
  ['整页阅读','进入「教辅知识库」，搜「极点极线」。把鼠标放在原页上，检查是否为普通箭头、没有书名浮窗。'],
  ['收藏整页','点页码旁的 ☆，在「收藏」中给这页改标题、选分类、写笔记。点输入框外保存。窄窗口可点「展开」查看收藏。'],
  ['框选一道例题','点阅读工具栏「框选」，在题干外拖一个框。继续拖动框或四角微调。选区只显示边线。'],
  ['跨页补充','点 ▶ 翻到下一页，再框一处内容。两处会保存在同一条收藏里。点「完成」，再从收藏中点击对应页码跳回。'],
  ['整理素材','点「精修选区」，试试上下分框、拆出或合并。合并保留来源收藏。点「完成」后可按标题、书名、笔记和分类查找。'],
  ['留下反馈','点「标位置」再点问题所在处，或直接填写意见并保存。之后告诉我「看第二阶段反馈」。']
] : [
  ['复核边界','在《高中知识清单》印刷 346 页，检查上一节结尾与 2.4 圆的方程标题。已按 OCR 预填。分界正确按回车，偏了再拖。重点核对第 8、160、307 页。整页归新节按 X，归上节按 Z。'],
  ['核对章节','点「教辅知识库」，搜「圆的方程」。选《高中知识清单》，对比章节净读与完整原页。确认没有排列组合知识卡。'],
  ['返回结果','打开命中项的全书目录，选另一节，再点返回搜索结果。检查原页、筛选和列表位置。'],
  ['按知识点找讲解','点「极点极线」。看前几条是否适合学习，再切到「全部」查看练习。'],
  ['用问题找方法','点「两切点所在直线怎么求？」。检查检索词和结果是否指向切点弦。'],
  ['核对原页','选一条结果，点右侧原页放大。翻页检查上下文，有定位框时可切换为纯阅读。'],
  ['留下反馈','点「标位置」后点有问题的地方，或直接写意见。保存后可继续标记。完成后告诉我「看走查反馈」。']
]
const kind=ref(lessonWalk?'题答匹配':studyWalk?'收藏与精修':'章节边界')
const historyOpen=ref(false)
const reports=ref<{code:string;book?:string;module?:string;page?:number;kind?:string;note?:string;point?:{label?:string}}[]>([])
async function history(){
  historyOpen.value=!historyOpen.value
  if(historyOpen.value){
    try{ reports.value=(await libraryApi.feedbackList()).items }
    catch{status.value='问题记录加载失败'}
  }
}
function report(){open.value=true;historyOpen.value=false;status.value='可标位置或直接填写问题'}
onMounted(()=>window.addEventListener('report-page',report))
onUnmounted(()=>window.removeEventListener('report-page',report))
const open = ref(new URLSearchParams(location.search).has('walk'))
const index = ref(0), marking = ref(false), note = ref(''), status = ref(''), saving = ref(false)
const point = ref<ReturnType<typeof locate>>()
const left = ref(false)
function context() {
  const lib = app.library
  const reading = ['library','toc-search'].includes(app.view)
  return { kind:kind.value, uid:reading?lib.selected?.block_uid:undefined, block:reading?lib.selected?.block_id:undefined, view: app.view, book: reading ? lib.selected?.book_key : app.books.active,
    module: reading ? lib.selected?.title : undefined,
    page: reading && lib.selected ? lib.selected.printed_start + lib.previewPage - 1 : app.mask.page?.printed_page,
    query: app.view === 'toc-search' ? lib.tocResults?.query : undefined, step: index.value + 1 }
}
function locate(e: MouseEvent) {
  const x=e.clientX, y=e.clientY
  const el=document.elementsFromPoint(x,y).find(a=>!a.closest('.walk-shield,.walk-panel')) || document.body
  const r=el.getBoundingClientRect()
  const img=el.closest('.book-page-frame')?.querySelector('img') || el.closest('img')
  const frame=img?.getBoundingClientRect() || r
  return { x,y,width:innerWidth,height:innerHeight,rx:(x-frame.left)/Math.max(frame.width,1),
    ry:(y-frame.top)/Math.max(frame.height,1), target:el.tagName+'#'+el.id+'.'+el.classList.value,
    label:(el.closest('.toc-hit-row,button')?.textContent || el.textContent || '').trim().slice(0,200),
    image: img?.getAttribute('src')?.slice(0,500), ...context(), module: img?.getAttribute("data-module") || context().module, page: Number(img?.getAttribute('data-printed')) || context().page }
}
function mark(e: MouseEvent) {
  point.value=locate(e)
  left.value=e.clientX>innerWidth/2
  marking.value=false
  status.value='位置已记录，可补充说明'
}
async function save() {
  saving.value=true
  try {
    const res=await libraryApi.feedback({...context(),module:point.value?.module ?? context().module,page:point.value?.page ?? context().page,point:point.value,note:note.value.trim()})
    historyOpen.value=false
    status.value='已保存到本机 · '+res.code.slice(-8)
    note.value=''
    point.value=undefined
  } catch(e) { status.value='未保存，请重试 · '+String(e) }
  finally { saving.value=false }
}
</script>
<template>
  <div v-if="marking" class="walk-shield" @click.stop.prevent="mark" @contextmenu.prevent="marking=false">
    <strong>点击问题位置 · 右键取消</strong>
  </div>
  <aside v-else class="walk-panel" :class="{left}" @keydown.stop>
    <button v-if="!open" @click="open=true">走查与报错</button>
    <template v-else>
      <div><strong>{{index+1}} / {{steps.length}}　{{steps[index]?.[0]}}</strong>
        <button @click="left=!left">换边</button><button @click="open=false">收起</button></div>
      <p>{{steps[index]?.[1]}}</p>
      <div><button :disabled="!index" @click="index--">上一步</button>
        <button class="active" @click="index===steps.length-1 ? (open=false,index=0) : index++">{{ index===steps.length-1?'结束走查':'下一步' }}</button></div>
      <div><select v-model="kind" aria-label="问题类型"><option v-for="k in ['收藏与精修','章节边界','遮罩','OCR','知识卡','题答匹配','搜索结果','界面操作','其他']" :key="k">{{k}}</option></select>
      <button @click="history">{{historyOpen?'收起记录':'问题中心'}}</button></div>
      <section v-if="historyOpen" style="overflow:auto;max-height:25vh">
        <p v-if="!reports.length">暂无记录</p>
        <p v-for="r in reports" :key="r.code">{{r.kind}} · {{r.code.slice(-8)}}<br>{{r.book}} {{r.module}} {{r.page?'p'+r.page:''}}<br>{{r.note||r.point?.label||'位置标记'}}</p>
      </section>
      <textarea v-model="note" maxlength="2000" placeholder="直接写意见，或用系统语音输入" :disabled="saving"></textarea>
      <div><button :disabled="saving" @click="marking=true">{{point?'重新标记':'标位置'}}</button>
        <button v-if="point" @click="point=undefined;status=''">清除</button>
        <button class="active" :disabled="saving||(!point&&!note.trim())" @click="save">保存反馈</button></div>
      <small role="status">{{status}}</small>
    </template>
  </aside>
</template>
<style scoped>
.walk-panel{position:fixed;right:16px;bottom:38px;z-index:99999;color:#edf5ff;font-size:14px}
.walk-panel.left{right:auto;left:16px}
.walk-panel:has(textarea){max-height:85vh;overflow:auto;width:min(310px,90vw);background:#192536;border:1px solid #577494;padding:14px;border-radius:14px;box-shadow:0 8px 34px #0006}
.walk-panel div{display:flex;gap:6px;align-items:center;justify-content:space-between}
.walk-panel p{line-height:1.65;margin:12px 0;color:#c4d6eb}
.walk-panel textarea{display:block;width:100%;box-sizing:border-box;min-height:68px;margin:12px 0;padding:8px;background:#0e1723;color:white;border:1px solid #56718f;border-radius:6px}
.walk-panel small{display:block;color:#8cd9c7;margin-top:6px}
.walk-shield{position:fixed;inset:0;z-index:100000;cursor:crosshair;text-align:center;padding-top:20px}
.walk-shield strong{background:#10324d;color:white;padding:10px;border-radius:8px;pointer-events:none}
</style>
