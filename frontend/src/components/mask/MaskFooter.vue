<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m,books,status,navigate,adjacent}=useWorkbench()
import {computed} from 'vue'
const archived=computed(()=>books.detail?.status==='archived')
const reopen=computed(()=>['done','recheck'].includes(books.detail?.status??''))
const need=computed(()=>m.pages.length-m.confirmed)
const doneTitle=computed(()=>archived.value?'已归档书籍不可标完成':reopen.value?'点击可重新打开审核':need.value?'还有 '+need.value+' 页未确认（点击顶部「未确认」筛选或按 N 跳转）':m.pages.length?'所有页面已确认，点击标记本书完成':'本书无共享边界页，确认目录无误后可直接标记完成')
function blur(e:Event){(e.target as HTMLInputElement).blur()}
function save(){void m.save().catch(()=>{})}
</script>
<template>
<footer id="footer" :title="'数据目录：'+books.dataDir">
<input id="note" placeholder="页备注…" aria-label="页备注" :disabled="!m.page" :class="{'has-note':m.page?.note.trim()}" :value="m.page?.note??''" @input="m.note(($event.target as HTMLInputElement).value)" @blur="save" @keydown.enter.prevent.stop="blur" @keydown.esc.prevent.stop="blur"/>
<button id="clearNote" v-show="m.page?.note.trim()" title="清空本页备注" @pointerdown.prevent @click="m.clearNote">×</button>
<button id="adjacent" :disabled="!m.page" @click="adjacent">相邻页 P</button>
<button id="frameToggle" :class="{active:m.mode==='frame'}" @click="m.toggle('frame')">保留区 F</button>
<button id="patchToggle" :class="{active:m.mode==='patch'}" title="绘制/调整局部补丁框（公共保留 / 指定章节 / 全部盖掉）" @click="m.toggle('patch')">补丁框 B</button>
<button id="allPrevBtn" :disabled="!m.page?.can_exclude_next" :title="m.page?.can_exclude_next?'本页无下一节内容，整页归 A 并移出 B（B 从下一页开始）(Z)':(m.page?.sections.length??0)>2?'本页含多个分节，无法整页归 A':'B 仅含本页，无法整页归 A 移出 B'" @click="m.whole(true)">整页归A Z</button>
<button id="allNextBtn" :disabled="!m.page||m.page.boundaries[0]?.same_page" title="本页无上一节内容，整页归 B 并移出上一节 (X)" @click="m.whole(false)">整页归B X</button>
<button id="reset" :disabled="!m.page||m.page.unsplit" @click="navigate(m.reset)">重置 R</button>
<span id="status" role="status" :class="{warning:m.warning||m.failed}" :title="m.status" @click="m.failed&&navigate(()=>{})">{{m.status}}</span>
<span id="bookProgress">本书 {{m.confirmed}}/{{m.pages.length}}</span>
<button id="bookArchive" :disabled="!books.active" :title="archived?'恢复为活跃书籍':'标记为不用再拆并归档'" @click="status(archived?'unarchive':'archive')">{{archived?'取消归档':'归档'}}</button>
<button id="bookDone" :disabled="!books.active||archived||(!reopen&&need>0)" :title="doneTitle" @click="status(reopen?'reopen':'done')">{{archived?'已归档':reopen?'已完成 · 重新打开':'本书完成'}}</button>
<button id="confirmNext" :disabled="!m.page" @click="m.advance">{{m.page?.unsplit?'下一未拆起点 ⏎':'确认并下一页 ⏎'}}</button>
<button id="helpToggle" aria-label="快捷键" @click="m.help=!m.help">?</button></footer>
</template>
