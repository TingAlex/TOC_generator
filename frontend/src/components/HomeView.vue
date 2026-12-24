<script setup lang="ts">
import {hubUrl} from "../lib/hubUrl"

import { useWorkbench, type View } from '../composables/workbench'

const app = useWorkbench()
const mainWorkbenchBooksUrl = hubUrl('/books').href

const cards: { key: View; num: string; title: string; desc: string; tag: string }[] = [
  {
    key: 'plan',
    num: '①',
    title: '目录规划',
    desc: '查看与调整教辅目录层级，设置章节拆分节点与归并范围。',
    tag: '结构整理',
  },
  {
    key: 'mask',
    num: '②',
    title: '边界遮罩',
    desc: '审核章节共享边界页，用画帧/贴片精确隔绝上一节与下一节内容。',
    tag: '切分校准',
  },
  {
    key: 'toc-search',
    num: '③',
    title: '教辅知识库（兼容视图）',
    desc: '日常读教辅、搜概念、框选摘录与题答入库已统一至主工作台 (8790)，此处仅保留兼容回退视图。',
    tag: '已合并至 8790',
  },
  {
    key: 'chunks',
    num: '④',
    title: '逻辑组块',
    desc: '在原始教辅 PDF 上直接查看并拖拽微调 已有逻辑组块、合并拆分或手绘新框。',
    tag: 'PDF 直编',
  },
]


</script>

<template>
  <section id="homeView">
    <div class="home-inner">
      <div class="home-hero">
        <h1>教辅切块与遮罩工程台 (8771)</h1>
        <p>用于 PDF 目录规划、章节边界遮罩与逻辑组块审校；日常教辅阅读、搜索与摘录请前往主工作台</p>
        <div style="margin-top: 10px">
          <a
            :href="mainWorkbenchBooksUrl"
            style="display: inline-block; padding: 7px 14px; border-radius: 8px; background: #2563eb; color: #fff; text-decoration: none; font-size: 13px; font-weight: 600"
          >
            📚 前往主工作台 · 教辅研习室 (8790) →
          </a>
        </div>
      </div>

      <div class="home-grid">
        <button
          v-for="c in cards"
          :key="c.key"
          type="button"
          class="home-card"
          :class="{ 'is-featured': c.key === 'toc-search' }"
          :data-home-view="c.key"
          @click="app.switchView(c.key)"
        >
          <div class="home-card-head">
            <span class="home-card-num">{{ c.num }}</span>
            <span class="home-card-tag">{{ c.tag }}</span>
          </div>
          <strong class="home-card-title">{{ c.title }}</strong>
          <p class="home-card-desc">{{ c.desc }}</p>
          <div v-if="c.key === 'chunks' && app.chunks.overview" class="home-card-stat">
            已切 {{ app.chunks.overview.totals.chunked_blocks }} / {{ app.chunks.overview.totals.blocks }} 节 ·
            共 {{ app.chunks.overview.totals.chunks }} 组块
          </div>
          <div v-else class="home-card-enter">进入工作区 →</div>
        </button>
      </div>

      <div class="home-footer-info">
        <span>已加载书目：<strong>{{ app.books.list.length }}</strong> 本</span>
        <span v-if="app.books.active">当前默认书目：<strong>{{ app.books.active }}</strong></span>
        <span v-else>正在读取书目列表…</span>
      </div>
    </div>
  </section>
</template>
