<script setup lang="ts">
import {useWorkbench} from '../composables/workbench'
const {books:b,copy,choose}=useWorkbench()
function toggle(key:string){b.collapsed.has(key)?b.collapsed.delete(key):b.collapsed.add(key)}
</script>
<template>
<aside><h1>教辅书架</h1>
<input id="search" v-model="b.search" placeholder="搜索书名" aria-label="搜索书名"/>
<div id="books">
<template v-for="group in b.groups" :key="group.key">
<button class="group-title" :aria-expanded="!(!b.search && b.collapsed.has(group.key))" @click="toggle(group.key)">{{group.label}} ({{group.books.length}}) {{(!b.search && b.collapsed.has(group.key))?'▸':'▾'}}</button>
<template v-if="!(!b.search && b.collapsed.has(group.key))">
<div v-for="item in group.books" :key="item.book" role="button" tabindex="0" class="book" :class="{current:item.book===b.active}" @click="choose(item.book)" @keydown.enter.self.prevent.stop="choose(item.book)" @keydown.space.self.prevent.stop="choose(item.book)">
<div class="book-head"><div class="book-name">{{item.book}}</div><button class="book-copy" title="一键复制书目名称" :aria-label="'复制书目名称 '+item.book" @click.stop="copy(item.book,'row:'+item.book)" @keydown.stop>{{b.copied==='row:'+item.book?'✓ 已复制':'📋'}}</button></div>
<div class="book-meta"><span>{{item.confirmed}}/{{item.pages}}</span><span class="book-badges"><span v-if="item.has_plan" class="badge plan-badge">目录已改</span><span v-if="item.noted" class="badge">注 {{item.noted}}</span></span></div>
<div class="progress"><i :style="{width:(item.pages?100*item.confirmed/item.pages:item.status==='done'?100:0)+'%'}"/></div>
</div></template></template></div></aside>
</template>
