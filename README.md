# PDF 自动识别目录 · 添加书签 · 按章节拆分 · OneNote 整理与线性同步

将 PDF 中的目录页交给 **Claude 自身的多模态能力**看图识别，自动生成 PDF 书签（大纲），再按目录层级把整本 PDF 拆分成独立章节文件，并提供把成果导入 OneNote 的本地整理工具。适用于扫描版教材、无书签的电子书等场景。**目录识别全程不调用任何外部 AI / OCR API。**

> 代码组织为一个可安装的包 `src/tocgen/`，对外暴露一组 `toc-*` 命令（console_scripts）。
> 默认从当前目录读取数据；可用项目根的 `.tocgen.toml`、环境变量或 `--data-dir` 指定独立数据根。

数据根包含 `books-todo/`、`books-done/`、`books-work/`，优先级为
`--data-dir` > `TOCGEN_DATA_DIR` > `.tocgen.toml` 的 `data_dir` > 当前目录。
复制 `.tocgen.toml.example` 为 `.tocgen.toml`（本机配置不入库）：

```toml
data_dir = "D:/tocgen-data"
paddle_python = "C:/path/to/paddle-env/Scripts/python.exe"
ocr_root = "D:/scanbook-data"
```

`TOCGEN_PADDLE_PYTHON` / `TOCGEN_OCR_ROOT` 可覆盖对应配置；均无内置默认值。
例如 `uv run toc-boundaries auto-mask "书名" --data-dir D:/tocgen-data`。

---

## 整体流程

```
books-todo/*.pdf
      │
      ▼  /toc-by-claude（skill）+ uv run toc-claude   【Pipeline 1：书签（Claude 看图，零 API）】
      │
      ├─[1] toc-claude render：渲染目录页为图片 (300 DPI)
      ├─[2] Claude 看图识别目录结构 → books-work/{书}/toc_parsed.txt
      └─[3] toc-claude bookmarks：写入 PDF 书签 → books-done/{书}.pdf
      │
      ▼  uv run toc-init                 【初始化配置 Excel】
      │
      books-work/books_config.xlsx   ← 进度监控 + 每本书配置
      books-work/split_config.xlsx   ← 全局拆分格式
      │
      ▼  uv run toc-split-all           【Pipeline 2：拆分】
      │
      books-done/{书}_拆分/
          01/  001-第一章.pdf  002-第一节.pdf  ...
          02/  ...
      │
      ▼  uv run toc-onenote-sections    【Pipeline 2.5：导入前准备】
         按 0N 文件夹数，在指定笔记本建「书名分区组」+ 空分区 01…0N
      │
      ▼  uv run toc-onenote-import      【Pipeline 3：打印导入（需 SumatraPDF）】
         SetFilingLocation 定向分区 → SumatraPDF 静默打印 → 轮询落地
      │
      ▼  uv run toc-onenote-titles      【Pipeline 4：OneNote 本地整理】
         核对/改标题 · 删占位页 · 去重（toc-onenote-strip：删误插入附件）
      │
      ▼  uv run toc-onenote-copy-online 【Pipeline 5：OneNote 原生整页复制到 OneDrive】
         原生“移动或复制页”保留 XPS · 同步/复读完成后才处理下一页 · 支持安全续跑
```

所有进度和配置统一由 `books-work/books_config.xlsx` 管理，可直接用 Excel 查看和修改。

### 目录结构：一套系列 / 一份教辅多本小册子

一份教辅常含多本小册子（主书 + 答案册），一套系列又含多份教辅。**书的名字就是它相对
`books-todo/` 的路径**，三棵树按同一路径镜像；层级按需建，单本书仍直接躺在根上：

```
books-todo/
├── 名师大招册.pdf                      单本，不建文件夹
├── 薛金星教材全解-人教B/                 一套系列
│   ├── 必修第一册.pdf … 必修第四册.pdf
│   └── 选择性必修第一册.pdf … 选择性必修第三册.pdf
├── Taxi/1/                            一份教辅两本小册子
│   ├── 教师用书.pdf
│   └── 练习册.pdf
└── 高中必刷题-人教B/必修4/               系列 + 教辅 + 小册，三层
    ├── 主书.pdf
    └── 答案解析.pdf
```

对应地 `books-work/薛金星教材全解-人教B/必修第一册/`（中间产物）、
`books-done/薛金星教材全解-人教B/必修第一册_拆分/`（拆分输出），Excel 的「书名」列填这条路径。

命令行**不必打全路径**，唯一命中即可：`toc-split "必修第四册"`、`toc-split "主书"`；
撞名时（人教A 和人教B 都有「必修第一册」）会列出候选，写 `"人教B/必修第一册"` 即可区分。

> 主书与答案册是**两本独立的书**，各有自己的 offset、目录识别、书签和拆分输出——
> 文件夹只是组织层，不改变流水线的处理单位。

> **默认处理范围**：「把新书按流程处理一遍」默认只跑到 **Pipeline 2（拆分）** 为止。
> OneNote 步骤（Pipeline 2.5 / 3 / 4 / 5）会改动 OneNote、且依赖桌面版及同步状态，
> 需逐本单独确认后再跑，不随「按流程处理」自动执行。

---

## 环境要求

- **Python 3.14+**（建议通过 `uv` 自动管理）
- **uv**（Python 包管理器）
- **Claude Code**（Pipeline 1 的目录识别由 Claude 看图完成，通过 `/toc-by-claude` skill 驱动；**无需任何 AI / OCR API Key**）
- **（仅 Pipeline 2.5 / 3 / 4 / 5 需要）** Windows + OneNote 桌面版（Office16，非 UWP 版）
- **（仅 Pipeline 3 需要）** [SumatraPDF](https://www.sumatrapdfreader.org/download-free-pdf-viewer)（静默打印 PDF 到 OneNote 打印机）

---

## 安装

```powershell
# 1. 安装 uv（如未安装）
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# 2. 克隆并同步（uv 自动建虚拟环境、装依赖，并把本项目作为包安装，注册 toc-* 命令）
git clone https://github.com/TingAlex/TOC_generator.git
cd TOC_generator
uv sync
```

> 无需配置任何 API Key——目录识别由 Claude 看图完成。

> 改动 `src/tocgen/` 后通常无需重装（editable 安装）；改了 `pyproject.toml`（如新增命令）后重跑 `uv sync`。

---

## 命令速查

| 命令 | 作用 |
|------|------|
| `toc-claude` | Pipeline 1 辅助：`render`（渲染目录页）/ `bookmarks`（写书签），不调用 API；配合 `/toc-by-claude` skill |
| `toc-init` | 扫描书目，生成/更新 Excel 配置 |
| `toc-split` | Pipeline 2 单本拆分 |
| `toc-split-all` | Pipeline 2 批量拆分（读 Excel） |
| `toc-export-library` | 按最新虚拟块与互补遮罩增量导出独立章节 PDF（含内嵌子标题书签）并构建 DOpus 本地 SQLite 检索索引 |
| `toc-boundaries` | `render` 判读 fresh/shared；`grid` 人工定切线；`auto-mask` 自动生成保留页眉页脚的选择性遮罩与预览 |
| `toc-onenote-sections` | Pipeline 2.5 预建分区组 + 空分区（支持 `--local-path` 本地笔记本） |
| `toc-onenote-clear` | 重打印前清空分区组内所有页（进回收站可恢复） |
| `toc-onenote-import` | Pipeline 3 打印 PDF 进分区（需 SumatraPDF） |
| `toc-onenote-fix` | 修复 OneNote「正在清理…」卡死（杀进程+重启，不删数据） |
| `toc-onenote-titles` | Pipeline 4 核对标题 + 删占位页 + 去重 |
| `toc-onenote-strip` | 遗留工具：删除误插入的 PDF 附件（当前打印流程不产生此问题） |
| `toc-onenote-copy-online` | Pipeline 5 调用 OneNote 原生“移动或复制页”，把本地打印页完整复制到 OneDrive，保留 XPS 缩放重绘能力 |
| `toc-onenote-batch` | Pipeline 5 无人值守执行器：多本串行、断点续跑、有限重试、状态与日志落盘 |

每个命令都支持 `--help`。

---

## 使用方法

### Pipeline 1：用 Claude 看图识别目录 + 添加书签

目录识别由 **Claude 自身的多模态能力**完成，**不调用任何外部 AI / OCR API**。
在 Claude Code 对话里输入 **`/toc-by-claude`** 触发该 skill，它固定走：

1. `uv run toc-claude render "书名" --pages 2-4` 渲染目录页为 PNG（**不调用任何 API**）；
2. 派发一个**子任务**让 Claude 直接看这些 PNG，写出 `books-work/{书名}/toc_parsed.txt`；
3. `uv run toc-claude bookmarks "书名" --offset 18` 写入书签 → `books-done/{书名}.pdf`。

目录页范围（如 `7`、`7-9`）和偏移量（PDF 实际页码 vs 印刷页码）在 skill 流程中确定；
若已在 `books_config.xlsx` 的 `toc_pages` / `offset` 列预填，则可直接复用。
进度照常记入 `books_config.xlsx`。skill 定义见 `.claude/skills/toc-by-claude/SKILL.md`。

识别完成后，`books-work/{书名}/toc_parsed.txt` 可手工编辑修正，格式为 `层级|标题|印刷页码`：

```
1|第一章 标题|12
2|第一节 小节|12
3|1.1.1 细目|15
```

> **清单 / 知识手册类书**（如《高中知识清单》）原始目录常有 4 级（册→章→节→知识/考点/专题）。
> 约定映射为 **册=L1、章=L2、节(x.x)=L3**，**丢弃**最细的「知识N/考点N/专题N」**以及 x.x.x 小节**
> （x.x.x 常与父 x.x 同页，按 L3 拆会切出空段）。即这类书最多取到 `x.x` 一级。详见 ARCHITECTURE.md。

> 也可不用 skill 而手动驱动：先 `uv run toc-claude render "书名" --pages 2-4`，再自行让 Claude
> 看 `books-work/{书名}/pages/*.png` 写出 `toc_parsed.txt`，最后 `uv run toc-claude bookmarks "书名" --offset 18`。

### 初始化配置 Excel

```powershell
uv run toc-init   # 扫描所有书，生成/更新 Excel 配置（新书入库时重跑）
```

| 文件 | 内容 |
|------|------|
| `books-work/books_config.xlsx` | 每本书一行：进度 flag、offset、拆分层级、是否完成 |
| `books-work/split_config.xlsx` | 全局格式：文件夹大小上限、单文件页数上限、前缀位数等 |

> Excel 不存在时（如新机器克隆后），`toc-claude` 首次写状态会**自动建表**，无需先跑 `toc-init`；`toc-init` 仍用于批量登记书目和生成 `split_config.xlsx`。

### Pipeline 2：按章节拆分 PDF

```powershell
uv run toc-split-all --dry-run        # 预览待处理书目
uv run toc-split-all                  # 批量拆分所有未完成的书
uv run toc-split-all --book "必修第四册"   # 只拆某一本（部分匹配）

# 单本调试（书名可只写片段，唯一命中即可；撞名时会列出候选）：
uv run toc-split "必修第四册" --level 3 --max-pages 100
uv run toc-split "人教B/必修第一册" --level 3        # 人教A/人教B 同名册用路径区分
```

| 参数（`toc-split`） | 默认 | 说明 |
|------|------|------|
| `--level` | 3 | 拆分最大层级（1=章, 2=节, 3=小节） |
| `--max-pages` | 100 | 每个文件夹（= OneNote 分区）总页数**硬上限** |
| `--max-pages-per-file` | 不限 | 单文件最大页数，超出则切为 `_1/_2/…` 多份 |
| `--prefix-digits` | 3 | 前缀位数（3 → `001-`） |
| `--prefix-sep` | `-` | 前缀分隔符 |
| `--folder-digits` | 2 | 文件夹编号位数（2 → `01`） |
| `--offset` | 自动 | 手动覆盖页码偏移量 |

在 `split_config.xlsx` 的 `max_pages_per_file` 列填入目标值（如 `20`）控制单 PDF 页数。
`skip_same_page_parent=True`（默认）跳过与首个子条目同页的父标题壳，完整 TOC 和书签层级仍保留。
单本命令可用 `--keep-same-page-parent` 保留这些一页父标题文件；批量拆分读取 Excel 的同名配置。
文件夹按 `max_pages` **硬上限**以「文件」为单位贪心装满（只要 `max_pages_per_file ≤ max_pages` 就绝不超限），
一章若被切成多份可能落到不同文件夹——优先保证分区大小，也使每个分区打印后的 `.one` 文件尽量小（避免同步超限）。

> **拆分边界出错排查**：若相邻两个输出文件错位（前一个被截断、后一个头部混入上一节），**先别动 offset**——
> offset 是全书一个的全局常量，只有两文件错位通常是 `toc_parsed.txt` 里**某节印刷页码识别错**。
> 渲染源 PDF 边界附近页核对真实起始页，改对应行页码即可，并可只重切受影响的两个文件而不全量重跑。
> 完整诊断与「只重切」做法见 ARCHITECTURE.md「拆分边界排查与只重切受影响文件」。

#### 边界重叠：保证 PDF1 完整（toc-boundaries）

拆分时第 N 节取 `[起页, 下一节起页-1]`，下一节起页那一**整页**归 PDF2。若下一节在该页**中间**才开始
（如上一节课后训练做到一半，或下一节是「（略）」省略节、标题只在页底一行），则该页顶部是第 N 节的结尾，
没进 PDF1 → **PDF1 不完整**。`toc-boundaries` 渲染每个边界页顶部供判读，对确实「上一节残留」的边界，
把**前一节末尾 +1 页**（整页并入，与下一节首页重叠一页），保证 PDF1 完整。

```powershell
# 1) 渲染各边界页顶部 → montage（先确保 toc_parsed.txt 页码已校正）
$env:PYTHONUTF8=1
uv run toc-boundaries render "书名"
# 2) 看图判读每个边界：顶部是「新节标题横幅」=fresh（跳过）；「上一节正文/习题残留」=shared
# 3) 把 shared 边界写入 books-work/{书}/boundary_overlap.txt（每行 `印刷页|标题`，照抄 toc_parsed.txt 标题）
# 4) 重切：toc-split / toc-split-all 会自动读 sidecar，把对应前一节 +1 页
```

| 参数（`toc-boundaries render`） | 默认 | 说明 |
|------|------|------|
| `--level` | 3 | 拆分最大层级（须与拆分时一致） |
| `--offset` | 自动 | 页码偏移量（不填从 Excel 读） |
| `--top-frac` | 0.45 | 渲染每个边界页顶部的比例 |
| `--cols` / `--per-montage` | 2 / 6 | montage 列数 / 每张格子数 |

> **判读偏安全**：把 shared 误判成 fresh 会让 PDF1 残缺，故**存疑就标 shared**（宁可多一页也不残缺）。
> `boundary_overlap.txt` 不存在 = 全部 fresh（向后兼容）。overlap 多半只给个别节 +1 页；若没把后续文件挤过
> `max_pages` 文件夹边界，则**只有那一个 PDF1 文件变**，就地重切它即可（无需全量重切/重同步）。

#### 边界白色遮盖：每段内容只出现一份（v1.5）

`boundary_overlap.txt` 解决了「PDF1 不残缺」，但代价是那张边界页**整页出现在两份文件里**：
PDF1 末页上半是上一节残留、下半已是新章节；PDF2 首页正是同一页。于是新章节开头和上一节结尾
各被看了两遍。v1.5 用**两侧互补盖白**消除重复：

```
                    边界页（同一页，两份副本）
        ┌───────────────────────────┐
   0%   │  上一节残留（旧内容）        │  → PDF2 首页：盖白这一半
        ├─────────── 起始线 y ───────┤
        │  新章节内容                │  → PDF1 末页：盖白这一半
 100%   └───────────────────────────┘
```

合起来正好覆盖整页一次：旧内容只在 PDF1 可见，新内容只在 PDF2 可见。画线用 PyMuPDF 的
`page.derotation_matrix` 换算到未旋转坐标系，旋转过的扫描页同样正确。

```powershell
$env:PYTHONUTF8=1
# 0) 前置：必须先跑过 render 并写好 boundary_overlap.txt（只遮盖 shared 边界）
# 1) 渲染 shared 边界整页 + 10% 红色参考线 → boundaries/mask_grid_NN.png
uv run toc-boundaries grid "书名"
# 2) 看图定出「新章节从几条红线处开始」，写 books-work/{书}/boundary_mask.txt
#    每行 `印刷页|标题|0.62`；前两列照抄 grid 打印的清单，第三列是 y 比例（0<y<1）
#    例：19|第二章 分离参数量|0.55
# 3) 重切：toc-split / toc-split-all 自动读 sidecar，两侧互补盖白
```

| 参数（`toc-boundaries grid`） | 默认 | 说明 |
|------|------|------|
| `--level` / `--offset` | 3 / 自动 | 须与拆分时一致 |
| `--dpi` | 72 | 整页渲染 DPI；看不清标题可调到 110~150 |
| `--cols` / `--per-montage` | 2 / 4 | montage 列数 / 每张格子数 |
| `--all-boundaries` | 关 | 渲染全部边界；缺省只渲染 `boundary_overlap.txt` 里的 shared |

> **两个 sidecar 的关系**：`boundary_overlap.txt`（每行 `印刷页|标题`）决定「谁多一页」，
> `boundary_mask.txt`（每行 `印刷页|标题|y比例`）决定「这一页怎么盖白」。遮盖条目必须首先是个 shared
> 边界，否则拆分时会打印警告并忽略；`boundary_mask.txt` 不存在则完全不遮盖（**向后兼容**，
> 已拆完的书不会因升级而改变）。两张 sidecar 都存在时，只重切受影响文件即可。
>
> 回归测试：`uv run python -m unittest discover -s tests -p "test_boundary_mask.py" -v`。

#### 自动选择性遮罩（PP-DocLayout_plus-L）

先写好 `boundary_overlap.txt`，再运行：

```powershell
uv run toc-boundaries auto-mask "书名" --level 3
uv run toc-boundaries auto-mask --all --no-preview --data-dir D:/tocgen-data
```

版面来源依次为本书 `boundaries/layout/pNNNN.json` 缓存、`ocr_root` 下预计算的
`layout-plus-batch-20261027/validation.json`（同时复用 PP-StructureV3 标题文字）、独立 Paddle GPU Python。
`--all` 将所有缺失页合并到一个 worker 批次，只加载一次模型；主 Python 无需安装 Paddle。
`--force` 刷新版面缓存，仍优先复用预计算结果；`--offset N` 覆盖 Excel 页码偏移。
空 shared 清单不生成遮罩。

`boundary_mask.txt` 兼容三种格式（坐标均相对旋转后的可视页面，范围 `[0,1]`）：

```text
# 旧格式：整片盖白，0 < cut < 1
19|第二节|0.5500
# 竖版：只遮正文带，0 <= body_top < cut < body_bottom <= 1
19|第二节|0.5500|0.1000|0.9100
# 横版双页/多栏：rects|PDF1末页矩形|PDF2首页矩形；分号分隔多个矩形，- 表示不遮罩
19|第二节|rects|0.5040,0.1000,0.9950,0.9100|0.0050,0.1000,0.4960,0.9100
```

5 列格式让 PDF1 盖 `[cut, body_bottom]`、PDF2 盖 `[body_top, cut]`，两份都保留页眉页脚页码。
自动算法以标题框/嵌入文字定位章节，以像素空白带定线；横版支持右半页、左半页中间、右半页中间开节。
结果写入 `boundaries/mask_report.json`，缺少家具框或使用像素兜底会列出 `low_confidence` 与原因；
预览为 `boundaries/mask_preview/cmp_NNNN.png`，含四宫格原图/遮罩图及正文、切线、书脊虚线。
复核后运行 `toc-split` / `toc-split-all` 消费 sidecar；生成遮罩本身不重切 PDF。

#### 边界遮罩工作台与 OneDrive 增量写回（`toc-boundaries review` / `toc-export-library`）

```powershell
# 启动离线边界遮罩与目录规划工作台（默认 8765，与主工作台联动时使用 8771）
uv run toc-boundaries review --no-open --host 127.0.0.1 --port 8771

# 命令行增量导出有变更的章节 PDF 到 OneDrive 教辅库并刷新 DOpus 检索索引
uv run toc-export-library --dry-run
uv run toc-export-library --book "书名"
```

工作台 `② 边界遮罩` 支持完整闭环，无需手动再跑命令行全量重拆：

- **漏拆快扫与未拆起点补录**：页码条新增 `未拆起点 (N)` 虚线筛选胶囊与 **「🔍 漏拆快扫」** 弹窗，默认以整页缩略图网格（支持 `3/4/5 列` 及 `整页 / 顶部 50%` 切换）完整展示所有未标 `shared` 的章节起始页。勾选漏判页一键「加入遮罩待审队列」后自动切到「未确认」筛选；也可直接点「去切分 →」或在「未拆起点」中点画布拉出第一条切线，自动转为共享拆分并写入 `boundary_overlap.txt` / `boundary_mask.txt`。
- **筛选视图内顺序切换**：在「未确认」「有备注」「新增」等筛选下，按 `Enter` / `Space` / `←` / `→` 严格在当前筛选的页码胶囊之间顺切，不跳入已隐藏的已确认页；切回「全部」时所有补录页按原书物理页码有序排列。
- **一键增量同步 OneDrive（顶部栏「⬆ 同步 OneDrive」）**：自动先保存未落盘编辑，打开差异预览弹窗并调用 `POST /api/sync-library`（支持「仅当前书 / 全部活跃书目」）。确认写回后仅重新生成存在差异的章节 PDF（保留未改文件与 `.xopp` 手写批注）、清理当前书的过期旧 PDF；若仅调整了遮罩像素且目录结构未变，本地检索库 `math_search.db` 自动走 SQLite 指纹快速刷新（约 1 秒完成）。

### Pipeline 2.5：OneNote 预建分区组 + 空分区（导入前准备）

按 `books-done/{书名}_拆分/` 下的 `0N` 文件夹数量，在指定笔记本建一个**以书名命名的分区组**，
并在组内建好同名空分区 `01…0N`。**纯本地离线**（OneNote 桌面 COM），把分区放进书名分区组里使
`01…0N` 名天然隔离，不会和其它书的同名分区冲突；唯一查重的是分区组名（书名）本身。

```powershell
$env:PYTHONUTF8=1
uv run toc-onenote-sections --book "书名"            # dry-run 预览
uv run toc-onenote-sections --book "书名" --write     # 在已有笔记本里正式创建
# 推荐：新建本地笔记本（不同步，无 SharePoint 100MB 限制）
uv run toc-onenote-sections --book "书名" --local-path "C:\Users\用户\Documents\书名_本地" --write
# 新建在线笔记本（同级于现有在线笔记本）
uv run toc-onenote-sections --book "书名" --notebook "新本子" --new-notebook --write
```

| 参数 | 说明 |
|------|------|
| `--book` | 书名，定位 `books-done/{书名}_拆分/`（部分匹配） |
| `--notebook` | 目标笔记本名（默认 `高中数学教辅`） |
| `--local-path` | **新建本地笔记本**的磁盘绝对路径（文件夹名即笔记本名）；不同步，无 SharePoint 限制；**推荐** |
| `--new-notebook` | 笔记本不存在时**新建在线笔记本**（做成现有在线笔记本的同级；否则中止报警） |
| `--ref-notebook` | 新建时作「同级参考」的现有在线笔记本名（缺省取第一个在线笔记本） |
| `--write` | 真正创建（默认 dry-run） |

> **安全**：默认 dry-run；创建为纯增量（只新增空分区组/空分区）；同名分区组**中止并报警**。
>
> **SharePoint 100MB 限制**：在线（OneDrive/SharePoint）笔记本的 `.one` 分区文件有 100MB 同步上限，打印大量 PDF 后极易超限报错。推荐先用 `--local-path` 建本地笔记本接收打印，并让 Pipeline 2 的 `max_pages` 把每个分区控制在容量上限内；打印和整理完成后，用 Pipeline 5 逐页复制、逐页同步到独立在线笔记本。

### Pipeline 3：打印 PDF 进分区（toc-onenote-import）

把每个 `0N` 文件夹的 PDF 打进 Pipeline 2.5 建好的对应分区：COM `SetFilingLocation` 把打印输出
**定向到目标分区**，再用 **SumatraPDF** 把 PDF 静默打到 `OneNote (Desktop)` 打印机；**串行**打印——
打一份、轮询分区页数 +1 确认落地、再打下一份，保证「打印顺序 = 页显示顺序」。

```powershell
$env:PYTHONUTF8=1
# 先装 SumatraPDF（https://www.sumatrapdfreader.org/download-free-pdf-viewer）

# 重打印前先清空旧页（首次可跳过）
uv run toc-onenote-clear --notebook "书名_本地" --section-group "书名" --write

uv run toc-onenote-import --notebook "书名_本地" --section-group "书名" --section-prefix= --root books-done/书名_拆分            # dry-run 看映射
uv run toc-onenote-import --notebook "书名_本地" --section-group "书名" --section-prefix= --root books-done/书名_拆分 --write     # 正式打印
uv run toc-onenote-import --list --notebook "书名_本地" --section-group "书名"                                                   # 只读看分区/页
```

| 参数 | 说明 |
|------|------|
| `--notebook` | 目标笔记本名（默认 `高中数学教辅`） |
| `--root` | 拆分文件夹根目录（如 `books-done/书名_拆分`） |
| `--section-prefix` | 分区名前缀（默认 `新分区`；配合 Pipeline 2.5 的 `01…0N` 用 `--section-prefix=`） |
| `--section-group` | 只处理该分区组内的分区（避免多本书同名 0N 混淆） |
| `--printer` | OneNote 桌面版打印机名（默认 `OneNote (Desktop)`；**勿用** UWP 版 `Send to Microsoft OneNote`） |
| `--sumatra` | SumatraPDF.exe 路径（缺省自动查 PATH 与常见安装位置） |
| `--settle` | 每份落地后停顿秒数（默认 0.5） |
| `--timeout` | 单文件等待落地超时秒数（默认 90，超时则中止本分区防错位） |
| `--fix` | 打印前先修复 OneNote「正在清理…」卡死（= 跑 `toc-onenote-fix`，见下） |
| `--write` | 真正打印（默认 dry-run） |

> **前提**：先用 `toc-onenote-sections` 建好 `01…0N` 空分区，且目标笔记本已在 OneNote 桌面版里打开。
> 打印路径**不嵌源文件附件**（无需 `toc-onenote-strip`）。打印后用 `toc-onenote-titles --delete-placeholders --write` 改标题、删占位页。
> 首跑若 OneNote 仍弹「选择打印输出位置」框，去 OneNote 选项关掉「总是询问打印输出的发送位置」。
> 打印完成并整理好标题后，用 `toc-onenote-copy-online` 逐页复制到在线笔记本；不要同时手工拖动同一批页面。

#### 修复 OneNote「正在清理上次打开之后的内容」卡死（toc-onenote-fix）

打印副本没处理完时，OneNote 下次启动会卡在「很抱歉，OneNote 正在清理上次打开之后的内容」。
本工具复刻 OneFix 的「Fix Relaunch」：**强杀 `ONENOTE.EXE`/`ONENOTEM.EXE` → 重启 → 等 COM 恢复响应**，
免重启电脑。**绝不删除任何缓存/数据**——本项目用户全是在线笔记本 + 关同步 + 离线编辑，未同步改动
只在本地缓存里，网上「删 `16.0` 缓存」的通用解法会丢笔记，故本工具不碰文件。

```powershell
$env:PYTHONUTF8=1
uv run toc-onenote-fix                       # 卡住时手动救
uv run toc-onenote-import ... --fix --write   # 打印前自动先修一遍
```

> 重启后旧的 COM 连接失效，本工具内部会自动等到**新实例**就绪；脚本里如需复用，请在 fix 之后重新建 `OneNoteClient`。

### Pipeline 4：OneNote 本地整理（核对标题 + 删占位页 + 去重）

Pipeline 3 打印完成后，调用 **OneNote 桌面版本地 COM 接口**核对修正，**全程本地离线**（可在关闭同步状态下安全操作）。

```powershell
$env:PYTHONUTF8=1
uv run toc-onenote-titles --list                                  # 只读探查
uv run toc-onenote-titles --root books-done/书名_拆分              # dry-run 预览
uv run toc-onenote-titles --root books-done/书名_拆分 --delete-placeholders --dedupe --write

# 配合 Pipeline 2.5 的「书名分区组」+ 01…0N 分区（分区组感知，避免多本书同名 0N 混淆）：
uv run toc-onenote-titles --section-group "书名" --section-prefix= --root books-done/书名_拆分 --delete-placeholders --dedupe --write
```

| 参数 | 说明 |
|------|------|
| `--notebook` | 目标笔记本名（默认 `高中数学教辅`） |
| `--root` | 拆分文件夹根目录（如 `books-done/书名_拆分`） |
| `--section-prefix` | 分区名前缀（默认 `新分区`；配合 Pipeline 2.5 的 `01…0N` 用 `--section-prefix=`） |
| `--section-group` | 只处理该分区组内的分区（避免多本书同名 0N 混淆） |
| `--delete-placeholders` | 删除每个分区开头的空白占位页 |
| `--dedupe` | 当分区页数正好是文件数 2 倍（误打印两遍）时，删除后一份重复块 |
| `--write` | 真正写入（默认 dry-run） |

> **安全**：所有删除进 OneNote **回收站**（可恢复）；标题改动可手动撤销。务必先看 dry-run。

### Pipeline 5：OneNote 原生整页线性复制到 OneDrive

适用于“先把 PDF 打进本地笔记本，确认完整后再归档到云端”的流程。源、目标允许使用同一个
显示名称：命令通过层级 `path` 自动区分本地笔记本与 `https://…` 在线笔记本。源分区组中的
`01…0N` 会映射为目标在线笔记本根下的同名直属分区。

```powershell
$env:PYTHONUTF8=1

# 1. 完整只读预检：检查全部源页、在线结构与可续跑前缀，不作改动
uv run toc-onenote-copy-online `
  --source-notebook "书名" `
  --source-section-group "书名"
# 如果在线目标尚不存在，dry-run 时也加 --create-target（仍然不会创建）

# 2. 创建同名在线笔记本/缺失分区，并严格逐页复制
uv run toc-onenote-copy-online `
  --source-notebook "书名" `
  --source-section-group "书名" `
  --create-target --write

# 目标要用另一个名字时
uv run toc-onenote-copy-online `
  --source-notebook "书名_本地" `
  --source-section-group "书名" `
  --target-notebook "书名" `
  --create-target --write
```

| 参数 | 说明 |
|------|------|
| `--source-notebook` | 源**本地**笔记本名（必填） |
| `--source-section-group` | 源分区组；省略时只取源笔记本根下的直属分区 |
| `--target-notebook` | 目标**在线**笔记本名；默认与源同名 |
| `--create-target` | 目标在线本不存在时创建，并补齐缺失的直属同名分区 |
| `--ref-notebook` | 创建在线本时用于确定 OneDrive 同级父目录的现有在线本；缺省取第一个 |
| `--sync-settle` | 每页首次同步后的稳定等待秒数（默认 `8`） |
| `--ready-timeout` | 原生复制、新页落地及复读校验超时（默认 `90` 秒） |
| `--write` | 真正创建/复制；缺省为完整只读 dry-run |

每页是一个不可交错的原生复制步骤：

1. COM `NavigateTo` 精确打开源页。
2. 触发 OneNote 自身的 `Ctrl+Alt+M`“移动或复制页”对话框，按“在线笔记本名 + 直属分区名”精确选择目标并点击**复制**。
3. 等 OneNote 自己生成目标页；代码绝不调用 `UpdatePageContent` 重建正文。
4. 只读复查目标页必须同时保留 `XPSFile + CallbackID`，并逐张比对预览图片 SHA-256、格式、位置/尺寸及标题。
5. 同步目标页和目标笔记本，等待 `--sync-settle`，再次同步/复读；全部通过才进入下一页。

安全与续跑约束：

- dry-run 会扫描**所有源页**。正式写入改为按分区流式校验：新在线本和分区先创建，随后每次只读取当前
  源页/目标页的大型 `PI_ALL` XML，验证后立即释放，避免整本双扫让 OneNote 长时间卡顿。
- 每个新页仍必须有 XPS 打印源；批注、手写和其它页面对象由 OneNote 原生复制一并处理。
- 已有目标页必须逐页与源页构成“标题 + XPS + 图片内容 + 版面”完全一致的前缀；否则中止，不猜测、不覆盖。
- 中断后原命令重跑即可从已核验前缀的下一页继续。目标分区开头若只有安全判定出的空白占位页，会先移入回收站。
- 单页写入或校验失败时，只把**本次新建页**移入 OneNote 回收站并立即停止；不会删除既有已同步页。
- `SyncHierarchy` 返回和二次复读是桌面 COM 可获得的确认边界；执行期间不要在另一台设备或 OneNote UI 同时编辑/拖动目标页。
- 原生复制需要前台驱动 OneNote 对话框；运行期间保持 OneNote 解锁且无其它弹窗，不要同时使用键盘鼠标操作 OneNote。
- 源、目标同名时，会用“目标直属分区名”区分在线本与本地分区组；若仍有多个同名候选则中止，不盲选。

> **旧版栅格页保护**：v1.2 曾通过 XML 重建页面，目标只保留约 144 DPI 的 PNG 预览，丢失 XPS，
> 放大后会出现锯齿。v1.3 起完全禁用该写入路径；dry-run 若发现这类页会明确报错，绝不会把它当作
> 可续跑前缀。工具不会自动删除旧页；需要重做时先确认目标，再将旧页移入回收站后运行原生复制。

#### 无人值守批处理（推荐）

多本书不需要 AI 逐页盯守。把任务写入 `version=1` 的 JSON 清单，执行器会逐本调用上面的原生复制命令；
每本内部仍然严格逐页同步和复读，失败后从目标中已验证的原生副本前缀继续，而不是重复复制。

```json
{
  "version": 1,
  "jobs": [
    {
      "source_notebook": "2027数学真题分类全刷2000",
      "target_notebook": "2027数学真题分类全刷2000",
      "create_target": true,
      "sync_settle": 8,
      "ready_timeout": 120
    },
    {
      "source_notebook": "名师大招册",
      "target_notebook": "名师大招册",
      "create_target": true,
      "sync_settle": 8,
      "ready_timeout": 120
    }
  ]
}
```

```powershell
# 隐藏后台运行；命令立即返回，复制无需保持 AI 会话
uv run toc-onenote-batch --plan .runtime\math-onenote.json --write --detach

# 随时只读查看机器状态，不接管复制过程
uv run toc-onenote-batch --plan .runtime\math-onenote.json --status
Get-Content -Encoding UTF8 .runtime\math-onenote.log -Tail 30

# 长任务推荐交给 Windows 任务计划程序；异常退出由系统重启，不依赖终端或 AI 会话
.\scripts\start_onenote_batch_task.ps1 -Plan .runtime\math-onenote.json
```

默认每本最多尝试 3 次、失败后等 30 秒；可用 `--max-attempts` 和 `--retry-delay` 调整。状态 JSON 每收到
一行进度就原子替换，日志只追加，锁文件阻止同一批任务被重复启动。任务中途退出后，原命令再次运行即可；
完成的书会跳过，未完成的书由底层页前缀校验决定续跑位置。清单内容改变时必须使用新的状态文件，避免把
旧进度误套到新任务。运行期间仍需保持 Windows 会话解锁、OneNote 无弹窗，并且不要手工操作 OneNote。
`--status` 会同时探测单实例锁：若 JSON 仍写着 `running` 但进程锁已经释放，会显示
`effective_status: interrupted`，明确提示可安全重启，不再把陈旧状态伪装成正在运行。
任务计划程序入口使用当前登录用户的交互会话（OneNote 原生对话框必须在该会话里运行），设置 3 次一分钟
间隔的进程级重启和 12 小时执行上限；同名任务再次启动会更新定义但不会并行执行。

源本和在线本同名且都使用直属同名分区时，请先让源本的 OneNote **显示昵称**与在线本不同（例如追加
`_本地`；磁盘目录及层级 `name` 不必改变）。这是原生“移动或复制页”对话框消除同名歧义所必需；若
仍出现多个候选，代码会停止，不会猜选。

### 重打印前清空分区（toc-onenote-clear）

重新打印前需先清空目标分区的旧页，防止新旧内容叠加。**删除进回收站，可恢复。**

```powershell
$env:PYTHONUTF8=1
uv run toc-onenote-clear --notebook "书名_本地" --section-group "书名"          # dry-run 预览
uv run toc-onenote-clear --notebook "书名_本地" --section-group "书名" --write   # 真正删除
```

| 参数 | 说明 |
|------|------|
| `--notebook` | 目标笔记本名（默认 `高中数学教辅`） |
| `--section-group` | 只清空该分区组内的分区（**强烈建议填写**，避免误删其他书） |
| `--write` | 真正删除（默认 dry-run） |

### Pipeline 4 子工具：删除误插入的 PDF 源文件附件（toc-onenote-strip，遗留工具）

> **当前打印流程（toc-onenote-import）不会产生此问题**，无需使用。此工具保留供历史数据清理。

如果笔记本里存在嵌入的 PDF 附件导致体积暴涨，可用本工具逐页删除，**只删附件、保留打印页图片**。

```powershell
$env:PYTHONUTF8=1
uv run toc-onenote-strip --sections "新分区 1" --list
uv run toc-onenote-strip --sections "新分区 1,新分区 2" --write
uv run toc-onenote-strip --section-group "书名" --sections "01,02" --write
```

| 参数 | 说明 |
|------|------|
| `--notebook` | 目标笔记本名（默认 `高中数学教辅`） |
| `--sections` | 目标**分区名**，逗号分隔（精确匹配，注意 Batch 生成的分区名是 `新分区 N`，**带空格**） |
| `--section-group` | 只在该分区组内按名匹配分区（缺省全部分区） |
| `--ext` | 要删除的附件扩展名，逗号分隔（默认 `pdf`） |
| `--list` | 只读：列出每页识别出的附件后退出 |
| `--write` | 真正删除（默认 dry-run） |

---

## 进度管理（Excel）

`books-work/books_config.xlsx` 是项目的统一监控面板（列：`书名` `offset` `toc_pages` `split_level`
`rendered` `toc_parsed` `bookmarks_added` `bookmark_count` `拆分完成` `边界已判读` `边界shared数`）。

**重做某步**：在 Excel 中把对应列改为 `False`，下次运行自动从该步重做。例如：
- 改 `toc_parsed.txt` 后重写书签 → `bookmarks_added` 改 False
- 重新拆分 → `拆分完成` 改 False

**跨电脑不重复劳动**：`books-work/` 不入 git，但和书本数据一起放在同步盘（本机在 OneDrive），
所以 `books_config.xlsx` 与各书的 `boundary_overlap.txt` / `boundary_mask.txt` 会跟着同步到别的机器。判断某书**边界是否已判读**
看 `边界已判读` 列（`边界shared数=0` 也算已判读，代表判过且无需重叠）——不要只看 sidecar 有没有内容，
shared=0 的书 sidecar 只有注释行，容易误判为没做过。

---

## 项目结构

```
.
├── pyproject.toml           # 依赖 + console_scripts（toc-* 命令）
├── .claude/skills/toc-by-claude/SKILL.md   # /toc-by-claude（Pipeline 1：Claude 看图识别目录）
│
├── src/tocgen/              # 可安装包：库代码
│   ├── paths.py             # 路径与书名约定（单一事实来源）
│   ├── toc.py               # 目录模型：读取/序列化/校验
│   ├── pdf.py               # 渲染页面 / 写书签 / 文件名净化
│   ├── registry.py          # 每书状态读写（Excel）
│   ├── bookconfig.py        # Excel 模板/创建/读取（books_config + split_config）
│   ├── split.py             # 按目录拆分编排（run_split，含边界重叠 overlap + 互补盖白 mask）
│   ├── boundary.py          # 拆分边界分析：顶部 montage 判 fresh/shared；整页网格判新章节起始线
│   ├── onenote/
│   │   ├── client.py        # OneNote 桌面 COM 薄封装（打印定向/页 XML/显式同步）
│   │   ├── common.py        # OneNote CLI 共享：默认笔记本/编号解析/排序/范围限定
│   │   ├── copy.py          # 原生整页副本的 XPS/图片只读校验与续跑
│   │   ├── native_copy.py   # 驱动 OneNote 自身“移动或复制页”，逐页同步并验证
│   │   ├── printer.py       # 打印后端：SumatraPDF 静默打印到 OneNote 打印机
│   │   └── fix.py           # 修复「正在清理…」卡死：杀进程+重启+等就绪（不删数据）
│   └── cli/                 # 薄入口（argparse + 打印），对应各 toc-* 命令
│       ├── claude_toc.py  init.py
│       ├── split.py  split_all.py  boundaries.py
│       └── onenote_sections.py  onenote_clear.py  onenote_import.py  onenote_fix.py
│           onenote_titles.py  onenote_strip.py  onenote_copy_online.py
│
├── books-todo/   # 放入待处理 PDF（不入库）
├── books-done/   # 成品 PDF + {书名}_拆分/ 拆分输出（不入库）
└── books-work/   # 中间产物与 Excel 配置（不入库）
```

---

## 目录识别说明

Pipeline 1 的目录识别**完全依赖 Claude 自身的多模态能力**：`toc-claude render` 把目录页渲染为
PNG，Claude（经 `/toc-by-claude` skill 派发的子任务）直接看图、转写并结构化为
`toc_parsed.txt`，再由 `toc-claude bookmarks` 写入书签。**不调用任何外部 AI / OCR API，
也无需任何 API Key。**
