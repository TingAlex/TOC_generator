# Agent 开发约定（TOC_generator）

## 1. 仓库定位
- 本仓是 `math-teaching-hub` 的底层 **PDF 目录/书签/拆分/遮罩、OCR 检索与 `8771` 教辅阅读/专家库引擎**（独立 Git 仓库，不物理合并）。
- 架构细节按需局部读取 [ARCHITECTURE.md](ARCHITECTURE.md)；`LIBRARY_API.md` 中旧端口 `8766` 为历史记录，**实际联动端口统一为 `8771`**。

## 2. 运行环境与测试命令
- 使用独立 `uv` 环境 `.venv-library`（避免与原 `.venv` 权限冲突）：
  ```powershell
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  $OutputEncoding = [System.Text.Encoding]::UTF8
  $env:PYTHONIOENCODING = "utf-8"
  $env:UV_CACHE_DIR = "$PWD/.uv-cache"
  $env:UV_PROJECT_ENVIRONMENT = "$PWD/.venv-library"
  ```
- 测试套件基于 `unittest`（非 pytest）：
  ```powershell
  .\.venv-library\Scripts\python.exe -m unittest discover -s tests -q
  ```
- 前端审校 UI 在 `frontend/`，改完需执行对应构建验证。

## 3. 兼容性与版本联动红线
1. **保护 `8771` 跨仓契约**：`/api/lib/*` 由 `math-teaching-hub/prototype/src/api/tocgen.ts` 消费。修改接口路径或返回字段时，必须保持向后兼容，并同步更新 `C:\Users\tinga\Documents\GitHub\math-teaching-hub\docs\BASELINE.md`。
2. **保护离线流水线**：不要改动 Pipeline 1–5（书签、拆分、遮盖、OneNote 本地打印/整理/线性复制）的既有语义，除非任务明确要求。
3. **不提交本机数据与日志**：`books-todo/`、`books-work/`、`books-done/`、`.tocgen.toml`、OCR 复核资料与阅读日志均不入库。
4. **同名基线 Tag 联动**：发布稳定版时，与 `math-teaching-hub` 同步合入 `main` 并打同名标签（当前 `v2026.12.24-baseline`）。
