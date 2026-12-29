# 书库 HTTP API

教学工作台（`math-teaching-hub`）使用 `http://127.0.0.1:8771`。在仓库根目录用 PowerShell 启动独立书库服务：

```powershell
$env:UV_CACHE_DIR = "$PWD/.uv-cache"
$env:UV_PROJECT_ENVIRONMENT = "$PWD/.venv-library"
uv run toc-library-serve --host 127.0.0.1 --port 8771
```

历史端口 `8766` 仍是独立 CLI 省略 `--port` 时的默认值，联动时请显式指定 `8771`。

可用 `uv run toc-catalog sync` 同步书目画像，用 `uv run toc-catalog show` 查看。审核台也提供 `/api/lib/*`，独立 CLI 拒绝占用审核台端口 `8765`。

## 请求约定

- GET 使用查询参数，POST 使用 `application/json` 对象（最多 512 KiB）。下表中 `?` 表示可选，`=值` 表示可选且列出默认值，两者都不是字段名的一部分。
- `book` 是相对书籍键，不接受绝对路径或 `..`。章节块编号如 `001`，预览、导出和 OneNote 也支持 `block_uid`。块内页码从 1 开始。
- 成功时返回 200 和 JSON，标注 PNG 或 PDF 的接口直接返回文件内容。参数错误返回 400，资源或接口不存在返回 404，错误信息见 `error`。
- 支持 OPTIONS 预检。允许无 Origin、HTTP 同源，以及 `http://localhost` 或 `http://127.0.0.1` 的 8790、8792、5173、5174、4173 端口。其他来源返回 403。

## 书目、规划与导出

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/health | 无。返回 `ok`、`book_count`、`binding_count`、`data_dir`、`onenote_available` |
| GET | /api/lib/books | 无。列出在用书籍及画像（含 `starred`、`parent_book_key`、`companion_kind`、`companion_label`、`companions`、`box_stats`） |
| GET | /api/lib/book | `book`，查看目录与虚拟块（含书架主从与星标字段） |
| GET | /api/lib/shelf-meta | 无。返回全部书目的星标、主从收纳关系与精修统计 |
| POST | /api/lib/shelf-meta | `book`、`starred?`、`parent_book_key?`（传 `null` 或 `""` 可解除默认收纳）、`companion_kind?`（`answer` / `practice` / `supplement`）、`companion_label?` |
| POST | /api/lib/catalog | `book`、`patch`，例如 `{"book":"书名","patch":{"difficulty":3}}`。此路径不支持 GET |
| GET | /api/lib/plan | `q`、`topic?`，按专题规划书架 |
| GET | /api/lib/toc-search | `q`、`book?`、`limit=120`（1–500）、`study?`（传 1 开启学习检索） |
| GET | /api/lib/block-page | `book`、`block`、`page=1`、`dpi=144`（36–220）、`original?`（传 1 跳过遮罩）。返回 PNG |
| POST | /api/lib/export-block | `book`、`block`，返回导出的 `pdf_path` 等信息 |
| POST | /api/lib/export-basket | `items`（1–50 个含 `book`、`block` 的对象）、`title?`，返回 `download_url` 等信息 |
| GET | /api/lib/basket-pdf | `file`，使用导出链接中的文件名下载 PDF |

书目包含 `has_source_pdf` 和 `binding_count`。可读取的书籍提供 `block_count` 和 `total_pages`，缺源等问题见 `unavailable_reason`。虚拟块由目录、拆分规划和边界文件计算，PDF 按需生成。

规划结果包含 `expanded_terms`、`detected_topics`、按教学阶段排序的 `books` 和 `unavailable_books`。每本书保留完整命中块列表。默认排除答案册，查询含“答案”时才纳入。`domain_terms` 用于专题过滤，`focus_terms` 用于具体知识点匹配与目录高亮。仅搜索专题名时回退到专题域词。

## OCR 与专家库

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/ocr-status | 无。查看 OCR 进度与运行状态 |
| GET | /api/lib/expert/blocks | `topic?`，同一列表以 `cards` 和 `blocks` 两个字段返回 |
| GET | /api/lib/expert/block | `book`、`block`，查看专家卡片、OCR 和题答信息 |
| GET | /api/lib/expert/units | `book`、`block`、`kind?`，列出题答单元 |
| GET | /api/lib/expert/search | `q?`、`topic?`，空查询返回空命中列表 |
| GET | /api/lib/unit-image | `unit`、`dpi=180`，返回题答单元 PNG |
| GET | /api/lib/chunk-image | `chunk`、`part?`（部分角色）、`dpi=180`，返回逻辑组块 PNG |

## 题答审核

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/qa-review/overview | 无。查看审核概况 |
| GET | /api/lib/qa-review/book | `book`、`status=all`、`block?`、`q?`、`limit=200`、`offset=0` |
| GET | /api/lib/qa-review/candidates | `unit`、`book?`、`block?`、`q?`、`limit=60` |
| POST | /api/lib/qa-review/save | `unit_id`、`status`（confirmed、rejected、manual、reset）、`note?`、`override_ans_unit_id?`（manual 时必填） |
| POST | /api/lib/qa-review/rematch | `book`，重新匹配全书 |
| POST | /api/lib/qa-unit/save-regions | `book`、`block`、`regions`、`unit_id?`、`unit_kind=question`（也可为 answer）、`label?` |
| POST | /api/lib/qa-unit/bind-answer | `q_unit_id`、`note?`。指定 `ans_unit_id`，或提供 `ans_book`、`ans_block` 和 `ans_regions` 框选答案 |

题答区域数组包含 1–24 个对象，每个对象含 `rel_page` 和 `bbox_norm`（归一化的左、上、右、下坐标）。

## 逻辑组块审校

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/chunks/overview | 无。查看组块概况 |
| GET | /api/lib/chunks/book | `book`、`type=all`、`status=all`、`block?`、`q?`、`limit=300`、`offset=0` |
| GET | /api/lib/chunks/overlay | `book`、`block`、`page`，查看块内指定页的覆盖区域 |
| GET | /api/lib/chunks/scene | `book`、`block`，加载章节画布数据 |
| GET | /api/lib/chunks/rule | `book`，读取分块规则 |
| POST | /api/lib/chunks/rule | `book`、`layout_mode?`、`rule_text?`、`intra_atom_split_re?`，保存规则 |
| POST | /api/lib/chunks/run | `book`、`block_id?`（指定单块）、`force=false`（全书任务） |
| GET | /api/lib/chunks/job | `book`，查询后台任务进度 |
| POST | /api/lib/chunks/create | `book`、`block`，提供 `atom_ids` 或 `manual_region`（含 `bbox_norm`、`rel_page=1`）。可选 `chunk_type=concept_explain`、`label?`、`title?` |
| POST | /api/lib/chunks/update | `chunk_id`、`review_status?`、`chunk_type?`、`label?`、`title?`、`review_note?` |
| POST | /api/lib/chunks/merge | `chunk_id`、`next_chunk_id` |
| POST | /api/lib/chunks/merge-many | `chunk_ids` |
| POST | /api/lib/chunks/split | `chunk_id`、`split_before_atom_id` |
| POST | /api/lib/chunks/append-atoms | `chunk_id`、`atom_ids` |
| POST | /api/lib/chunks/add-region | `chunk_id`、`rel_page`、`bbox_norm` |
| POST | /api/lib/chunks/update-region | `chunk_id`、`region_index`（从 0 开始）、`bbox_norm` |
| POST | /api/lib/chunks/delete-region | `chunk_id`、`region_index`（从 0 开始） |
| POST | /api/lib/chunks/delete | `chunk_id` |

## 学习收藏与反馈

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/anchor-page | `book`、`sha256`、`page`（原 PDF 页码，从 1 开始）、`box?`（归一化的 `x,y,w,h`）。返回 PNG |
| POST | /api/lib/build-clip | `item`，将收藏转换为带原书锚点的片段 |
| POST | /api/lib/study-ocr | `anchors`（1–40 个锚点）、`kind`（question 或 answer），读取已有 OCR 文本 |
| POST | /api/lib/study-clips | `items`，批量转换收藏并发送到教学工作台（8791） |
| POST | /api/lib/walkthrough | `point` 或非空 `note`，提交反馈并返回 `code` |
| GET | /api/lib/feedback-list | 无。读取反馈列表 |

收藏对象含 `id`、`title`、`note`、`kind`、`updated`（毫秒时间戳）、非空 `parts`，可附 `unitId`、`answers` 和 `answerUnitId`。每段提供 `block`（含 `book_key`、`block_uid`、`book_title`）、块内页码 `n`、印刷页码 `printed` 和可选的 `box` 对象（`x`、`y`、`w`、`h`）。

## OneNote 绑定

| 方法 | 路径 | 参数及用途 |
| --- | --- | --- |
| GET | /api/lib/bindings | 无。列出在用书籍的绑定 |
| POST | /api/lib/onenote/bind | `book`、`block`、`topic?`、`page?`，绑定并打开 |
| POST | /api/lib/onenote/open | `book`、`block`、`page?`，打开已有绑定 |
| POST | /api/lib/onenote/unbind | `book`、`block`，只删除账本记录 |

画像和绑定账本位于数据根的 `books-work`，块 PDF 缓存位于 `.block-cache`，OneNote 文件位于 `onenote-blocks`。再次绑定遇到已有的 `.one` 文件会直接打开。COM 桥接需要安装桌面 OneNote 的 Windows 环境。桥接不可用时返回 503，JSON 包含 `ok=false`、`error` 和 `pdf_path`。
