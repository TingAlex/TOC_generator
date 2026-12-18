<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {plan:p,books,cache}=useWorkbench()
import {usePicture} from '../../composables/useImageCache'
import {ref,watchEffect} from 'vue'
const canvas=ref<HTMLCanvasElement>()
const {image,error}=usePicture(cache,()=>books.active,()=>p.preview,d=>[d,-d,2*d,-2*d].map(i=>p.preview+i).filter(n=>n>0&&n<=p.plan!.total_pages))
watchEffect(()=>{
const c=canvas.value,img=image.value
if(c&&img){c.width=img.width;c.height=img.height;c.getContext('2d')?.drawImage(img,0,0)}
})
</script>
<template>
<section id="planPreviewPane" v-if="p.plan">
<div class="plan-preview-bar"><span id="planPreviewLabel">原页速览 · PDF p{{p.preview}} (印刷 p{{p.preview-p.plan.offset}})</span>
<button id="planPreviewPrev" :disabled="p.preview<=1" aria-label="上一页" @click="p.offset(-1)">◀</button>
<button id="planPreviewNext" :disabled="p.preview>=p.plan.total_pages" aria-label="下一页" @click="p.offset(1)">▶</button></div>
<div id="planPreviewHost">{{error}}<canvas ref="canvas" v-show="image" id="planPreviewImg" aria-label="目录条目所在原页"/></div></section>
</template>
