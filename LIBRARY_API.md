书库引擎通过目录、拆分规划与边界 sidecar 计算虚拟块，只在请求预览、导出或绑定 OneNote 时处理该块的正文。核心模块不加载 OCR、GPU 或模型。

本机原 `.venv` 的已有 CLI 可执行文件存在写入权限限制，本次验证使用项目内独立环境。当前机器运行下面命令前先设置（仅影响当前 PowerShell 会话）：

```powershell
$env:UV_CACHE_DIR = "$PWD/.uv-cache"
$env:UV_PROJECT_ENVIRONMENT = "$PWD/.venv-library"
```

```powershell
uv run toc-catalog sync
uv run toc-catalog show
uv run toc-library-serve --host 127.0.0.1 --port 8766
```

审核台在重启并加载新代码后也可提供 `/api/lib/*`，原有审核接口保持原行为。独立 CLI 拒绝使用 8765。

| 方法 | 路径 | 参数 |
| --- | --- | --- |
| GET | /api/lib/health | 无 |
| GET | /api/lib/books | 无 |
| GET | /api/lib/book | book |
| GET | /api/lib/plan | q，topic（可选） |
| GET | /api/lib/block-page | book，block，page=1，dpi=144 |
| GET | /api/lib/bindings | 无 |
| POST | /api/lib/catalog | `{ "book": "书名", "patch": { "difficulty": 3 } }` |
| POST | /api/lib/export-block | `{ "book": "书名", "block": "001" }` |
| POST | /api/lib/onenote/bind | book，block，topic（可选） |
| POST | /api/lib/onenote/open | book，block |
| POST | /api/lib/onenote/unbind | book，block |

POST 使用 application/json。支持 OPTIONS，允许同源和 http://localhost、127.0.0.1 的 8790、5173、5174、4173 端口；其他来源返回 403。参数中的 book 是相对书 key，不接受绝对路径或 `..`。

规划结果含 `expanded_terms`、`detected_topics`、按教学阶段排序的 `books`，以及源文件缺失时的 `unavailable_books`。每本书保留完整命中块列表，前端可自行截取卡片预览。默认排除答案册；只有显式查询“答案”才纳入。

画像和绑定账本位于动态 books-work 根目录。PDF 按需缓存于数据根的 `.block-cache`，OneNote 文件位于 `onenote-blocks`。解绑只删账本记录；再次绑定遇到既有 .one 会直接打开。OneNote 失败返回 503，JSON 包含中文 error 与可用的 pdf_path。COM 桥接须在装有桌面 OneNote 的 Windows 上运行；自动测试使用 mock，不会创建真实笔记。

规划结果的 `domain_terms` 用于专题过滤，`focus_terms` 用于具体知识点匹配与目录高亮；仅搜索专题名时回退使用专题域词匹配。书目列表附带 `has_source_pdf`、`binding_count`，可用书籍还提供缓存的 `block_count` 与 `total_pages`；缺源书籍通过 `unavailable_reason` 说明原因。
