<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m,books,cache}=useWorkbench()
import {computed,ref,watchPostEffect} from 'vue'
import {usePicture} from '../../composables/useImageCache'
import {paintGuides} from '../mask/paint'
const props=defineProps<{num:number}>()
const page=computed(()=>m.pages.find(p=>p.pdf_page===props.num))
const title=computed(()=>books.detail?.page_toc[props.num]?.join(' / '))
const canvas=ref<HTMLCanvasElement>()
const {image,error}=usePicture(cache,()=>books.active,()=>props.num)
watchPostEffect(()=>{
const img=image.value,c=canvas.value
if(!img||!c)return
c.width=img.width;c.height=img.height
const ctx=c.getContext('2d')
if(!ctx)return
ctx.drawImage(img,0,0)
if(page.value){
const scale=img.width/400;ctx.scale(scale,scale);paintGuides(ctx,page.value,400,img.height/scale)
}
})
</script>
<template>
<div class="neighbor"><h3>PDF p{{num}}{{num===m.page?.pdf_page?' · 当前页':''}}</h3>
<div class="image-wrap">{{error}}<canvas ref="canvas" v-show="image"/></div>
<div v-if="title&&!page" class="toc-tag" :title="'目录节首: '+title">目录节首: {{title}}</div></div>
</template>
