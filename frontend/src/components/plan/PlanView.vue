<script setup lang="ts">
import {useWorkbench} from '../../composables/workbench'
const {plan:p,mask,navigate,switchView}=useWorkbench()
import PlanToolbar from './PlanToolbar.vue'
import PlanCardList from './PlanCardList.vue'
import PlanPreview from './PlanPreview.vue'
</script>
<template>
<div id="planView">
<PlanToolbar/><div id="planWorkspace"><PlanCardList/><PlanPreview/></div>
<footer id="planFooter"><button id="planUndo" :disabled="!p.canUndo" @click="p.undo()">撤销 Ctrl+Z</button>
<button id="planReset" @click="navigate(p.reset)">恢复原始目录</button>
<span id="planStatus" role="status" :title="p.message" :class="{warning:p.warning}">{{p.message}}</span>
<button id="planGoMask" class="active" @click="switchView('mask')">{{mask.pages.length?'完成目录，去审边界 →':'无边界页，去标记本书完成 →'}}</button></footer></div>
</template>
