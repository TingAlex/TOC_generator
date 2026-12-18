<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m}=useWorkbench()
import {ref,watchPostEffect} from 'vue'
const strip=ref<HTMLElement>()
watchPostEffect(()=>{
const root=strip.value
if(!root)return
const sel=root.querySelector<HTMLElement>('[data-index="'+m.index+'"]')
if(m.visible.length&&sel)root.scrollLeft=sel.offsetLeft
})
</script>
<template>
<div id="stripRow"><div id="pageFilters"><button v-for="f in m.counts" :key="f.key" :data-filter="f.key" :class="{active:m.filter===f.key}" @click="m.filter=f.key">{{f.label}} ({{f.count}})</button></div>
<div id="pageStrip" ref="strip"><button v-for="{p,i} in m.visible" :key="p.pdf_page" :data-index="i" class="pill" :class="{active:i===m.index,noted:p.note,low:p.low_confidence&&!p.confirmed}" :title="p.sections.join(' → ')+(p.note?'\n'+p.note:'')" @click="m.flipPage(i)">{{p.confirmed?'✓ ':''}}{{p.note?'? ':''}}{{p.is_new?'★ ':''}}p{{p.pdf_page}}</button><div class="strip-spacer"/></div></div>
</template>
