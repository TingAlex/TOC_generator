<script setup lang="ts">
import {computed,ref,watchPostEffect} from 'vue'
import type {PageItem} from '../../lib/types'
import type {Picture} from '../../composables/useImageCache'
import {letter,compilePage,isAllPrev,isRemovedPrev} from '../../lib/geometry'
const props=defineProps<{page?:PageItem;image?:Picture}>()
const root=ref<HTMLElement>()
const results=computed(()=>{
const page=props.page
if(!page)return []
const a=isRemovedPrev(page),b=page.can_exclude_next&&isAllPrev(page.geometry,page.boundaries.length,page.landscape)
return page.sections.map((title,o)=>{
const removed=(o===0&&a)||(o===1&&b)
const suffix=removed?'已移出，不含本页':o===0?'末页':o===page.sections.length-1?'首页':'唯一页'
return {removed,title:letter(o)+' '+title+'（'+suffix+'）'}
})
})
watchPostEffect(()=>{
const page=props.page,image=props.image
if(!root.value||!page||!image)return
const specs=compilePage(page.geometry,page.boundaries.length,page.landscape)
for(const c of root.value.querySelectorAll('canvas')){
const o=Number(c.dataset.index)
      c.width = image.width;
      c.height = image.height;
      const ctx = c.getContext("2d");if(!ctx)continue
      ctx.drawImage(image, 0, 0);
      ctx.fillStyle = "white";
      const masks = [...(o > 0 ? specs[o-1].pdf2_first : []),
        ...(o < specs.length ? specs[o].pdf1_last : [])];
      for (const [bx0,by0,bx1,by1] of masks) {
        const px = (2 / page.page_width) * c.width,
          py = (2 / page.page_height) * c.height;
        const x0 = bx0 * c.width - (bx0 <= 0.005 ? px : 0),
          y0 = by0 * c.height - (by0 <= 0.005 ? py : 0),
          x1 = bx1 * c.width + (bx1 >= 0.995 ? px : 0),
          y1 = by1 * c.height + (by1 >= 0.995 ? py : 0);
        ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
      }

}
})
</script>
<template>
<section id="resultsPane"><div class="pane-label">拆分结果 · 每节保留自己的内容</div>
<div id="resultPreviews" ref="root"><div class="preview" v-for="(r,i) in results" :key="i"><h3 :title="r.title">{{r.title}}</h3><div class="preview-body">
<div class="removed-banner" v-if="r.removed">{{i===0?'✓ 本页已移出 A（不拆分，整页归后续章节）':'✓ 本页已移出 B（不拆分，整页归 A，B 从下一页开始）'}}</div>
<canvas v-else-if="image" :data-index="i"/></div></div></div></section>
</template>
