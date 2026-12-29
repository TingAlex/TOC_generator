<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useWorkbench } from '../../composables/workbench'
import { api } from '../../lib/api'
import type { SyncLibraryResult, SyncScope } from '../../lib/types'

const app = useWorkbench()
const activeBook = computed(() => app.books.active || '')
const scope = ref<SyncScope>(activeBook.value && app.view !== 'home' ? 'book' : 'all')
const loading = ref(false)
const error = ref('')
const preview = ref<SyncLibraryResult | null>(null)
const synced = ref<SyncLibraryResult | null>(null)

const changeCount = computed(() => (preview.value ? preview.value.written + preview.value.pruned : 0))
const canRun = computed(
  () => !loading.value && !app.syncBusy && !!preview.value && changeCount.value > 0 && !synced.value,
)

async function checkDiff(nextScope?: SyncScope) {
  if (nextScope) scope.value = nextScope
  if (scope.value === 'book' && !activeBook.value) scope.value = 'all'
  loading.value = true
  error.value = ''
  synced.value = null
  try {
    preview.value = await api.syncLibrary({
      book: scope.value === 'book' ? activeBook.value : undefined,
      scope: scope.value,
      dry_run: true,
      prune: true,
    })
  } catch (e) {
    preview.value = null
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

async function runSync() {
  if (!canRun.value) return
  app.syncBusy = true
  error.value = ''
  try {
    const res = await api.syncLibrary({
      book: scope.value === 'book' ? activeBook.value : undefined,
      scope: scope.value,
      dry_run: false,
      prune: true,
    })
    synced.value = res
    preview.value = res
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    app.syncBusy = false
  }
}

function close() {
  if (app.syncBusy) return
  app.syncOpen = false
}

onMounted(() => {
  void checkDiff()
})
</script>

<template>
  <div id="syncLibraryModal" role="dialog" aria-label="增量同步到 OneDrive 教辅库" @click.self="close">
    <div class="modal sync-modal">
      <div class="modal-bar">
        <strong>增量同步到 OneDrive 教辅库</strong>
        <div class="sync-scope-tabs">
          <button
            id="syncScopeBook"
            type="button"
            :disabled="!activeBook || loading || app.syncBusy"
            :class="{ active: scope === 'book' }"
            @click="checkDiff('book')"
          >
            仅当前书
          </button>
          <button
            id="syncScopeAll"
            type="button"
            :disabled="loading || app.syncBusy"
            :class="{ active: scope === 'all' }"
            @click="checkDiff('all')"
          >
            全部活跃书目
          </button>
        </div>
        <button id="syncRefreshBtn" type="button" :disabled="loading || app.syncBusy" @click="checkDiff()">
          重新检测
        </button>
        <button id="closeSyncModal" type="button" :disabled="app.syncBusy" @click="close">关闭 Esc</button>
      </div>

      <div class="sync-meta">
        <div>
          范围：<strong>{{ scope === 'book' ? activeBook : '全部活跃书目' }}</strong>
        </div>
        <div v-if="preview?.output_dir" class="sync-path" :title="preview.output_dir">
          目标目录：{{ preview.output_dir }}
        </div>
      </div>

      <div v-if="loading" class="sync-state">正在比对与 OneDrive 上一版的差异…</div>
      <div v-else-if="error" class="sync-error" role="alert">{{ error }}</div>

      <template v-else-if="preview">
        <div v-if="synced" class="sync-done-banner" role="status">
          ✅ 增量同步完成：写入 <strong>{{ synced.written }}</strong> 个、跳过
          <strong>{{ synced.skipped }}</strong> 个、清理 <strong>{{ synced.pruned }}</strong> 个
          <span v-if="synced.index_stats?.fast_updated != null">（检索索引快速刷新）</span>
          <span v-else-if="!synced.unchanged">（检索索引已更新）</span>
          · 耗时 {{ (synced.elapsed_ms / 1000).toFixed(2) }}s
        </div>

        <div class="sync-summary">
          <span class="sync-stat" :class="{ highlight: preview.written > 0 }">
            {{ synced ? '本次写入' : '待写入' }} <b>{{ preview.written }}</b>
          </span>
          <span class="sync-stat"> 未变化跳过 <b>{{ preview.skipped }}</b> </span>
          <span class="sync-stat" :class="{ warn: preview.pruned > 0 }">
            {{ synced ? '已清理旧文件' : '待清理旧文件' }} <b>{{ preview.pruned }}</b>
          </span>
          <span class="sync-stat"> 涉及书目 <b>{{ preview.changed_books.length }}</b> 本 </span>
        </div>

        <div v-if="preview.errors.length" class="sync-error" role="alert">
          <div v-for="err in preview.errors" :key="err.book_key">{{ err.book_key }}：{{ err.error }}</div>
        </div>

        <div v-if="preview.written === 0 && preview.pruned === 0" class="sync-empty">
          ✅ OneDrive 教辅库中的对应 PDF 已是最新（{{ preview.skipped }} 个文件无变化），无需重新生成。
        </div>

        <div v-else class="sync-list">
          <div v-for="item in preview.written_items" :key="'w:' + item.rel_path" class="sync-item">
            <span class="sync-tag" :class="item.action === 'added' ? 'is-add' : 'is-update'">
              {{ item.action === 'added' ? '新增' : '更新' }}
            </span>
            <span class="sync-item-path" :title="item.rel_path">{{ item.rel_path }}</span>
          </div>
          <div v-for="item in preview.pruned_items" :key="'p:' + item.rel_path" class="sync-item">
            <span class="sync-tag is-prune">清理</span>
            <span class="sync-item-path" :title="item.rel_path">{{ item.rel_path }}</span>
          </div>
        </div>
      </template>

      <div class="sync-footer">
        <span class="sync-hint">仅重新生成存在差异的章节 PDF，保留未修改文件与手写批注（.xopp）。</span>
        <button id="confirmSyncBtn" type="button" class="sync-primary" :disabled="!canRun" @click="runSync">
          {{
            app.syncBusy
              ? '正在生成并写回 OneDrive…'
              : synced
                ? '已同步最新'
                : changeCount > 0
                  ? `确认增量同步（${preview?.written ?? 0} 写回${preview?.pruned ? ` / ${preview.pruned} 清理` : ''}）`
                  : '无需同步'
          }}
        </button>
      </div>
    </div>
  </div>
</template>
