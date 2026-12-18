"""Independent split points; the bookmark TOC is never written by this module."""

import json
import os
from pathlib import Path
import tempfile
import threading

from . import paths, toc

# 同进程的审核写入与虚拟块读取共用，避免读到一半新一半旧的多文件状态。
DATA_LOCK = threading.RLock()


def recompute_splits(items: list[dict], base_level: int, *,
                     skip_same_page_parent: bool = True) -> list[dict]:
    normalized = []
    for e in items:
        row = dict(level=e["level"], orig_level=e.get("orig_level", e["level"]),
                   title=e["title"], page=e["page"], override=e.get("override"))
        orig_page = e.get("orig_page")
        if orig_page is not None and orig_page != e["page"]:
            row["orig_page"] = orig_page
        normalized.append(row)
    next_candidate = None
    for item in reversed(normalized):
        override = item["override"]
        candidate = override if isinstance(override, bool) else item["level"] <= base_level
        item["split"] = candidate
        if (override is None and candidate and skip_same_page_parent
                and next_candidate is not None
                and next_candidate["page"] == item["page"]
                and next_candidate["level"] > item["level"]):
            item["split"] = False
        if candidate:
            next_candidate = item
    return normalized


def build_default_plan(toc_entries: list[dict], *, base_level: int = 3,
                       skip_same_page_parent: bool = True) -> dict:
    items = [dict(level=e["level"], orig_level=e["level"], title=e["title"],
                  page=e["page"], override=None) for e in toc_entries]
    return dict(version=1, base_level=base_level,
                items=recompute_splits(items, base_level,
                                       skip_same_page_parent=skip_same_page_parent))


def validate_plan(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("拆分规划须为对象")
    if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
        raise ValueError("不支持的拆分规划版本")
    base_level = data.get("base_level")
    if type(base_level) is not int or not 1 <= base_level <= 6:
        raise ValueError("base_level 须为 1 到 6 的整数")
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("items 须为非空列表")
    items, prev_page = [], None
    for i, item in enumerate(raw_items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 条须为对象")
        level = item.get("level")
        orig_level = item.get("orig_level", level)
        title, page = item.get("title"), item.get("page")
        orig_page = item.get("orig_page")
        split, override = item.get("split"), item.get("override")
        if any(type(v) is not int or not 1 <= v <= 6 for v in (level, orig_level)):
            raise ValueError(f"第 {i} 条层级须为 1 到 6 的整数")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"第 {i} 条标题须为非空字符串")
        if "|" in title or title.splitlines() != [title] or "\x00" in title:
            raise ValueError(f"第 {i} 条标题含边界文件不支持的分隔符或控制字符")
        if type(page) is not int or (prev_page is not None and page < prev_page):
            raise ValueError(f"第 {i} 条页码须为整数且不能递减")
        if orig_page is not None and type(orig_page) is not int:
            raise ValueError(f"第 {i} 条 orig_page 须为整数")
        if not isinstance(split, bool) or (override is not None and not isinstance(override, bool)):
            raise ValueError(f"第 {i} 条 split/override 类型非法")
        row = dict(level=level, orig_level=orig_level, title=title, page=page,
                   split=split, override=override)
        if orig_page is not None and orig_page != page:
            row["orig_page"] = orig_page
        items.append(row)
        prev_page = page
    if not any(item["split"] for item in items):
        raise ValueError("至少保留一条拆分条目")
    return dict(version=1, base_level=base_level, items=items)


def load_plan(book: str, *, default_level: int = 3,
              skip_same_page_parent: bool = True) -> tuple[dict, bool]:
    path = paths.split_plan_path(book)
    if path.exists():
        return validate_plan(json.loads(path.read_text(encoding="utf-8-sig"))), True
    entries = toc.load_file(paths.toc_parsed_path(book))
    return build_default_plan(entries, base_level=default_level,
                              skip_same_page_parent=skip_same_page_parent), False


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
            name = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def save_plan(book: str, data: dict) -> dict:
    with DATA_LOCK:
        return _save_plan(book, validate_plan(data))


def _save_plan(book: str, plan: dict) -> dict:
    path = paths.split_plan_path(book)
    previous = path.read_bytes() if path.exists() else None
    content = (json.dumps(plan, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    _atomic_write(path, content)
    try:
        if json.loads(path.read_text(encoding="utf-8-sig")) != plan:
            raise ValueError("拆分规划回读校验失败，修改已撤销")
    except Exception:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _atomic_write(path, previous)
        raise
    return plan


def reset_plan(book: str) -> None:
    with DATA_LOCK:
        paths.split_plan_path(book).unlink(missing_ok=True)


def effective_entries(book: str, *, level: int = 3,
                      skip_same_page_parent: bool = True) -> tuple[list[dict], bool]:
    if not paths.split_plan_path(book).exists():
        entries = toc.load_file(paths.toc_parsed_path(book))
        return [e for e in entries if e["level"] <= level], False
    plan, _ = load_plan(book, default_level=level,
                        skip_same_page_parent=skip_same_page_parent)
    items, entries = plan["items"], []
    for i, item in enumerate(items):
        if not item["split"]:
            continue
        preceding, following = [], []
        min_level = item["level"]
        j = i - 1
        while (j >= 0 and not items[j]["split"]
               and items[j]["page"] == item["page"]
               and items[j]["level"] < min_level):
            preceding.append(items[j]["title"])
            min_level = items[j]["level"]
            j -= 1
        preceding.reverse()
        j = i + 1
        while j < len(items) and not items[j]["split"] and items[j]["page"] == item["page"]:
            following.append(items[j]["title"])
            j += 1
        entries.append(dict(level=item["level"], title=item["title"], page=item["page"],
                            heading_title=preceding[0] if preceding else item["title"],
                            alias_titles=list(dict.fromkeys(preceding + following))))
    return entries, True
