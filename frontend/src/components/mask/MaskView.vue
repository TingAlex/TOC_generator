<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m,books,cache}=useWorkbench()
import {ref,computed,watch} from 'vue'
import PageStrip from './PageStrip.vue'
import MaskCanvasEditor from './MaskCanvasEditor.vue'
import ResultPreviews from './ResultPreviews.vue'
import MaskFooter from './MaskFooter.vue'
import {usePicture} from '../../composables/useImageCache'
import type {Geometry} from '../../lib/types'
const draft=ref<Geometry>()
watch(()=>m.page,()=>draft.value=undefined)
const current=computed(()=>m.page&&draft.value?{...m.page,geometry:draft.value}:m.page)
const {image,error}=usePicture(cache,()=>books.active,()=>m.page?.pdf_page??0,d=>[d,2*d,3*d,-d].map(i=>m.pages[m.index+i]?.pdf_page).filter(Boolean))
</script>
<template>
<PageStrip/><div id="workspace"><MaskCanvasEditor :key="books.active+'|'+m.index" :page="current" :image="image" :error="error" @draft="draft=$event"/><ResultPreviews :page="current" :image="image"/></div><MaskFooter/>
</template>
