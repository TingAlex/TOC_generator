<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {mask:m,books}=useWorkbench()
import {ref,computed} from 'vue'
import NeighborPage from './NeighborPage.vue'
const range=ref(1)
try{const n=Number(localStorage.getItem('tocgen_adj_range'));if([1,2,3].includes(n))range.value=n}catch{}
function set(n:number){range.value=n;try{localStorage.setItem('tocgen_adj_range',String(n))}catch{}}
const pages=computed(()=>Array.from({length:range.value*2+1},(_,i)=>m.page!.pdf_page-range.value+i).filter(n=>n>=1&&n<=books.detail!.total_pages))
</script>
<template>
<div id="adjacentModal" role="dialog" aria-label="相邻页" @click.self="m.adjacent=false"><div class="modal">
<div class="modal-bar"><strong>相邻页</strong><div id="adjRangeTabs"><button v-for="n in 3" :key="n" :data-range="n" :class="{active:range===n}" @click="set(n)">±{{n}} 页</button></div>
<button id="closeAdjacent" @click="m.adjacent=false">关闭 Esc</button></div>
<div id="adjacentPages"><NeighborPage v-for="n in pages" :key="n" :num="n"/></div></div></div>
</template>
