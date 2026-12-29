<script setup lang="ts">
import {useWorkbench} from '../composables/workbench'
const {books:b,copy,choose}=useWorkbench()
function toggle(key:string){b.collapsed.has(key)?b.collapsed.delete(key):b.collapsed.add(key)}
</script>
<template>
<aside><h1>教辅书架</h1>
<div style="display:flex;gap:4px;margin-bottom:6px">
  <input id="search" v-model="b.search" placeholder="搜索书名" aria-label="搜索书名" style="flex:1;min-width:0;margin-bottom:0"/>
  <button type="button" class="mini-btn" :class="{active:b.onlyStarred}" title="仅看星标主力书" @click="b.onlyStarred=!b.onlyStarred">⭐</button>
</div>
<div id="books">
<template v-for="group in b.groups" :key="group.key">
<button class="group-title" :aria-expanded="!(!b.search && b.collapsed.has(group.key))" @click="toggle(group.key)">{{group.label}} ({{group.books.length}}) {{(!b.search && b.collapsed.has(group.key))?'▸':'▾'}}</button>
<template v-if="!(!b.search && b.collapsed.has(group.key))">
<div v-for="item in group.books" :key="item.book" role="button" tabindex="0" class="book" :class="{current:item.book===b.active}" @click="choose(item.book)" @keydown.enter.self.prevent.stop="choose(item.book)" @keydown.space.self.prevent.stop="choose(item.book)">
<div class="book-head">
  <div class="book-name">{{item.book}}</div>
  <button class="book-star" :title="b.shelfMeta[item.book]?.starred?'取消星标':'星标为主力书'" @click.stop="b.toggleStar(item.book)" @keydown.stop>{{b.shelfMeta[item.book]?.starred?'⭐':'☆'}}</button>
  <button class="book-copy" title="一键复制书目名称" :aria-label="'复制书目名称 '+item.book" @click.stop="copy(item.book,'row:'+item.book)" @keydown.stop>{{b.copied==='row:'+item.book?'✓ 已复制':'📋'}}</button>
</div>
<div class="book-meta"><span>{{item.confirmed}}/{{item.pages}}</span><span class="book-badges"><span v-if="item.has_plan" class="badge plan-badge">目录已改</span><span v-if="item.noted" class="badge">注 {{item.noted}}</span></span></div>
<div v-if="b.shelfMeta[item.book]?.companions?.length" style="display:flex;flex-wrap:wrap;gap:4px;margin-top:4px">
  <button
    v-for="comp in b.shelfMeta[item.book].companions"
    :key="comp.book_key"
    type="button"
    class="badge"
    style="cursor:pointer;border:1px solid #334155;background:#172033;color:#93c5fd"
    :class="{active:comp.book_key===b.active}"
    :title="'切换到附属册：'+comp.title"
    @click.stop="choose(comp.book_key)"
  >
    {{comp.kind==='answer'?'📗':'📘'}} {{comp.label}}
  </button>
</div>
<div class="progress"><i :style="{width:(item.pages?100*item.confirmed/item.pages:item.status==='done'?100:0)+'%'}"/></div>
</div></template></template></div></aside>
</template>
