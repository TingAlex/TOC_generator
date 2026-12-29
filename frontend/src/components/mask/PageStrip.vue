<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m,openScan}=useWorkbench()
import {ref,watchPostEffect} from 'vue'
const strip=ref<HTMLElement>()
watchPostEffect(()=>{
const root=strip.value
if(!root)return
const sel=m.activeUnsplit!==null
  ? root.querySelector<HTMLElement>('[data-unsplit="'+m.activeUnsplit+'"]')
  : root.querySelector<HTMLElement>('[data-index="'+m.index+'"]')
if(sel)root.scrollLeft=sel.offsetLeft
})
</script>
<template>
<div id="stripRow"><div id="pageFiltersRow"><div id="pageFilters"><button v-for="f in m.counts" :key="f.key" :data-filter="f.key" :class="{active:m.filter===f.key}" @click="m.setFilter(f.key)">{{f.label}} ({{f.count}})</button><button v-if="m.unsplitPages.length" data-filter="unsplit" class="filter-unsplit" :class="{active:m.filter==='unsplit'}" title="查看本书未标共享的章节起始页，点击可直接拉切线补拆" @click="m.setFilter('unsplit')">未拆起点 ({{m.unsplitPages.length}})</button></div>
<button v-if="m.unsplitPages.length" id="scanStartsBtn" type="button" title="以页顶缩略图网格快扫全部未拆章节起点，一键勾选漏拆页加入待审" @click="openScan()">🔍 漏拆快扫 ({{m.unsplitPages.length}})</button></div>
<div id="pageStrip" ref="strip"><template v-if="m.filter==='unsplit'"><button v-for="p in m.unsplitPages" :key="'u'+p.pdf_page" :data-unsplit="p.pdf_page" class="pill unsplit" :class="{active:m.activeUnsplit===p.pdf_page}" :title="p.sections.join(' → ')+'（未拆分，点击拉切线可转为共享拆分）'" @click="m.selectUnsplit(p.pdf_page)">○ p{{p.pdf_page}}</button></template><template v-else><button v-for="{p,i} in m.visible" :key="p.pdf_page" :data-index="i" class="pill" :class="{active:m.activeUnsplit===null&&i===m.index,noted:p.note,low:p.low_confidence&&!p.confirmed}" :title="p.sections.join(' → ')+(p.note?'\n'+p.note:'')" @click="m.flipPage(i)">{{p.confirmed?'✓ ':''}}{{p.note?'? ':''}}{{p.is_new?'★ ':''}}p{{p.pdf_page}}</button></template><div class="strip-spacer"/></div></div>
</template>
