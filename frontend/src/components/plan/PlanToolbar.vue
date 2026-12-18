<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {plan:p}=useWorkbench()
function pattern(e:Event){const el=e.target as HTMLSelectElement;p.pattern(el.value);el.value='';document.getElementById('planList')?.focus({preventScroll:true})}
</script>
<template>
<div id="planToolbar">
<span>基准拆到</span><button v-for="n in 4" :key="n" :data-base="n" :class="{active:p.plan?.base_level===n}" @click="p.base(n)">L{{n}}</button>
<button id="planClearOverrides" v-show="p.items.some(e=>e.override!==null)" @click="p.clear">清空例外</button>
<select id="planPatternSelect" aria-label="按编号选同类" @change="pattern"><option value="">按编号选同类…</option><option v-for="[key,n] in p.patterns" :key="key" :value="key">{{key}} ({{n}}条)</option></select>
      <button id="planFold1" @click="p.fold(1)">并入 ≤1页</button><button id="planFold2" @click="p.fold(2)">并入 ≤2页</button>
      <button id="planOutdent" @click="p.indent(-1)" title="升级 / 减少缩进 (Shift+Tab)">← 升级</button>
      <button id="planIndent" @click="p.indent(1)" title="缩进并入上节 (Tab)">缩进 →</button>
      <button id="planPageDec" @click="p.shiftPage(-1)" title="所选条目起始页码减 1（章扉页/思维导图页）([)">页码 -1</button>
      <button id="planPageInc" @click="p.shiftPage(1)" title="所选条目起始页码加 1 (])">页码 +1</button>
      <button id="planToggleSplit" @click="p.toggle" title="单独切换拆分/并入 (Space)">✂ 拆/并</button>
      <button id="planSplitOnly" :aria-pressed="p.splitOnly" :class="{active:p.splitOnly}" @click="p.splitOnly=!p.splitOnly" title="折叠被并入子目，仅看最终拆出的 PDF 卡片">仅看拆分结果</button>

<span id="planStats" v-if="p.stats">预计 {{p.stats.pdfCount}} 个 PDF · 均 {{Number(p.stats.averagePages.toFixed(1))}} 页 · 待审边界 {{p.stats.boundaryPages}} 页</span></div>
</template>
