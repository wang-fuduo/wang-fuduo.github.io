#!/usr/bin/env python3
"""
Jekyll (Chirpy 主题) 文章与图片资源自动化管理引擎。
提供文章列表解析、模板初始化、草稿导入与图片路径重写、AI 生成内容归档等功能。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

# 仓库根目录默认为 tools/ 的上一级
REPO_ROOT = Path(__file__).resolve().parent.parent
POSTS_DIR = REPO_ROOT / "_posts"
ASSETS_DIR = REPO_ROOT / "assets"
DRAFTS_DIR = REPO_ROOT / "_drafts"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


def sanitize_slug(text: str) -> str:
    """清理标题或 slug 中的非法文件名字符。"""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "-", text.strip())
    cleaned = re.sub(r"\s+", "-", cleaned)
    return cleaned.strip("-") or "untitled"


def parse_front_matter(content: str) -> tuple[dict[str, Any], str]:
    """
    轻量解析 YAML Front Matter，不依赖 PyYAML。
    返回 (metadata_dict, body_text)。
    """
    match = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", content, re.DOTALL)
    if not match:
        return {}, content

    raw_yaml, body = match.group(1), match.group(2)
    meta: dict[str, Any] = {}
    current_parent: str | None = None

    for line in raw_yaml.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue

        # 处理缩进子键（如 image:\n  path: ...）
        if line.startswith((" ", "\t")) and current_parent:
            sub_match = re.match(r"^\s+([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
            if sub_match:
                sub_key, sub_val = sub_match.group(1), sub_match.group(2).strip()
                if not isinstance(meta.get(current_parent), dict):
                    meta[current_parent] = {}
                meta[current_parent][sub_key] = _parse_scalar(sub_val)
            continue

        top_match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if top_match:
            key, val = top_match.group(1), top_match.group(2).strip()
            if val == "":
                meta[key] = {}
                current_parent = key
            else:
                meta[key] = _parse_scalar(val)
                current_parent = None

    return meta, body


def _parse_scalar(val: str) -> Any:
    """解析简单的 YAML 标量或行内数组。"""
    val = val.strip()
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    return val


def build_front_matter(
    title: str,
    date_str: str,
    categories: list[str],
    tags: list[str],
    image_path: str | None = None,
    image_alt: str = "封面图",
    math: bool = True,
) -> str:
    """生成符合 Chirpy 主题规范的 YAML Front Matter。"""
    cats_str = ", ".join(categories) if categories else "未分类"
    tags_str = ", ".join(tags) if tags else ""
    lines = [
        "---",
        f"title: {title}",
        f"date: {date_str} 00:00:00 +0800",
        f"categories: [{cats_str}]",
        f"tags: [{tags_str}]",
        f"math: {'true' if math else 'false'}",
    ]
    if image_path:
        lines.extend([
            "image:",
            f"   path: {image_path}",
            f"   alt: {image_alt}",
        ])
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def list_posts(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """扫描 _posts/ 目录，返回文章列表与分类统计。"""
    posts_dir = repo_root / "_posts"
    if not posts_dir.exists():
        return {"posts": [], "categories": {}}

    posts = []
    cat_counter: Counter[str] = Counter()

    for md_file in sorted(posts_dir.glob("*.md"), reverse=True):
        if md_file.name.startswith("."):
            continue
        content = md_file.read_text(encoding="utf-8", errors="replace")
        meta, _ = parse_front_matter(content)

        categories = meta.get("categories", [])
        if isinstance(categories, str):
            categories = [categories]
        for cat in categories:
            cat_counter[cat] += 1

        tags = meta.get("tags", [])
        if isinstance(tags, str):
            tags = [tags]

        image_info = meta.get("image", {})
        cover_path = image_info.get("path") if isinstance(image_info, dict) else None

        posts.append({
            "filename": md_file.name,
            "title": meta.get("title") or md_file.stem,
            "date": str(meta.get("date", "")),
            "categories": categories,
            "tags": tags,
            "cover": cover_path,
            "path": str(md_file.relative_to(repo_root)).replace("\\", "/"),
        })

    return {
        "posts": posts,
        "categories": dict(cat_counter.most_common()),
        "total": len(posts),
    }


def list_drafts(repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    """扫描 _drafts/ 目录下的待导入草稿。"""
    drafts_dir = repo_root / "_drafts"
    if not drafts_dir.exists():
        return []

    drafts = []
    for md_file in sorted(drafts_dir.rglob("*.md")):
        drafts.append({
            "name": md_file.stem,
            "path": str(md_file.relative_to(repo_root)).replace("\\", "/"),
        })
    return drafts


def init_post(
    title: str,
    categories: list[str] | None = None,
    tags: list[str] | None = None,
    date_str: str | None = None,
    slug: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, str]:
    """原地初始化一篇生活型文章模板及对应的 assets 图片目录。"""
    date_val = date_str or datetime.now().strftime("%Y-%m-%d")
    folder_slug = f"{date_val}-{sanitize_slug(slug or title)}"

    posts_dir = repo_root / "_posts"
    assets_dir = repo_root / "assets" / folder_slug
    posts_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    post_path = posts_dir / f"{folder_slug}.md"
    if post_path.exists():
        raise FileExistsError(f"文章已存在: {post_path}")

    fm = build_front_matter(
        title=title,
        date_str=date_val,
        categories=categories or ["日常"],
        tags=tags or ["生活"],
    )
    body = f"## 前言\n\n在这里开始撰写《{title}》的正文内容。\n\n<!-- 将图片放入 assets/{folder_slug}/ 后，使用 ![ ](assets/{folder_slug}/图片名.png) 引用 -->\n"
    post_path.write_text(fm + body, encoding="utf-8")

    return {
        "post_path": str(post_path.relative_to(repo_root)).replace("\\", "/"),
        "assets_dir": str(assets_dir.relative_to(repo_root)).replace("\\", "/"),
        "folder_slug": folder_slug,
    }


def _rewrite_and_copy_images(
    body: str,
    source_base_dir: Path,
    target_assets_dir: Path,
    target_rel_prefix: str,
    extra_images: list[Path] | None = None,
) -> tuple[str, list[str]]:
    """
    扫描 Markdown 中的本地图片引用，复制到目标 assets 目录并重写路径。
    返回 (重写后的正文, 已归档的相对路径列表)。
    """
    target_assets_dir.mkdir(parents=True, exist_ok=True)
    copied_rel_paths: list[str] = []

    def _copy_single(raw_src: str) -> str | None:
        raw_src_clean = raw_src.strip().strip("<>")
        if raw_src_clean.startswith(("http://", "https://", "data:", "//")):
            return None

        candidate = Path(raw_src_clean)
        if not candidate.is_absolute():
            candidate = (source_base_dir / raw_src_clean).resolve()

        if not candidate.exists() or not candidate.is_file():
            # 尝试在 source_base_dir 下按文件名兜底查找
            fallback = list(source_base_dir.rglob(Path(raw_src_clean).name))
            if fallback:
                candidate = fallback[0]
            else:
                return None

        dest = target_assets_dir / candidate.name
        if candidate.resolve() != dest.resolve():
            shutil.copy2(candidate, dest)
        rel_path = f"{target_rel_prefix}/{candidate.name}"
        if rel_path not in copied_rel_paths:
            copied_rel_paths.append(rel_path)
        return rel_path

    # 1. 重写 Markdown 图片语法 ![alt](path)
    def _md_repl(match: re.Match[str]) -> str:
        alt_text, raw_path = match.group(1), match.group(2)
        new_path = _copy_single(raw_path)
        if new_path:
            return f"![{alt_text}]({new_path})"
        return match.group(0)

    updated_body = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", _md_repl, body)

    # 2. 重写 HTML <img src="...">
    def _html_repl(match: re.Match[str]) -> str:
        prefix, raw_path, suffix = match.group(1), match.group(2), match.group(3)
        new_path = _copy_single(raw_path)
        if new_path:
            return f"{prefix}{new_path}{suffix}"
        return match.group(0)

    updated_body = re.sub(r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'][^>]*>)', _html_repl, updated_body, flags=re.IGNORECASE)

    # 3. 复制额外指定的图片（如技术报告中的工程截图）
    if extra_images:
        for img in extra_images:
            if img.exists() and img.is_file():
                dest = target_assets_dir / img.name
                if img.resolve() != dest.resolve():
                    shutil.copy2(img, dest)
                rel_path = f"{target_rel_prefix}/{img.name}"
                if rel_path not in copied_rel_paths:
                    copied_rel_paths.append(rel_path)

    return updated_body, copied_rel_paths


def import_draft(
    draft_path: Path,
    title: str | None = None,
    categories: list[str] | None = None,
    tags: list[str] | None = None,
    date_str: str | None = None,
    slug: str | None = None,
    cover: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """从草稿文件导入文章，自动归档图片并重写路径。"""
    if not draft_path.exists():
        raise FileNotFoundError(f"草稿文件不存在: {draft_path}")

    raw_content = draft_path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_front_matter(raw_content)

    final_title = title or meta.get("title") or draft_path.stem
    date_val = date_str or datetime.now().strftime("%Y-%m-%d")
    folder_slug = f"{date_val}-{sanitize_slug(slug or final_title)}"

    final_cats = categories or meta.get("categories") or ["日常"]
    if isinstance(final_cats, str):
        final_cats = [final_cats]
    final_tags = tags or meta.get("tags") or ["生活"]
    if isinstance(final_tags, str):
        final_tags = [final_tags]

    target_assets_dir = repo_root / "assets" / folder_slug
    target_rel_prefix = f"assets/{folder_slug}"

    updated_body, copied_images = _rewrite_and_copy_images(
        body=body,
        source_base_dir=draft_path.parent,
        target_assets_dir=target_assets_dir,
        target_rel_prefix=target_rel_prefix,
    )

    cover_path = None
    if cover:
        cover_path = f"{target_rel_prefix}/{Path(cover).name}"
    elif copied_images:
        cover_path = copied_images[0]

    fm = build_front_matter(
        title=final_title,
        date_str=date_val,
        categories=final_cats,
        tags=final_tags,
        image_path=cover_path,
    )

    post_path = repo_root / "_posts" / f"{folder_slug}.md"
    post_path.parent.mkdir(parents=True, exist_ok=True)
    post_path.write_text(fm + updated_body.lstrip(), encoding="utf-8")

    return {
        "post_path": str(post_path.relative_to(repo_root)).replace("\\", "/"),
        "assets_dir": target_rel_prefix,
        "copied_images": copied_images,
        "cover": cover_path,
    }


def publish_generated(
    title: str,
    body_content: str,
    source_dir: Path,
    categories: list[str] | None = None,
    tags: list[str] | None = None,
    date_str: str | None = None,
    slug: str | None = None,
    extra_images: list[Path] | None = None,
    cover: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """将 AI 生成的技术报告正文与工程图片归档写入 _posts/ 与 assets/。"""
    date_val = date_str or datetime.now().strftime("%Y-%m-%d")
    folder_slug = f"{date_val}-{sanitize_slug(slug or title)}"
    target_assets_dir = repo_root / "assets" / folder_slug
    target_rel_prefix = f"assets/{folder_slug}"

    updated_body, copied_images = _rewrite_and_copy_images(
        body=body_content,
        source_base_dir=source_dir,
        target_assets_dir=target_assets_dir,
        target_rel_prefix=target_rel_prefix,
        extra_images=extra_images,
    )

    cover_path = None
    if cover:
        cover_path = f"{target_rel_prefix}/{Path(cover).name}"
    elif copied_images:
        cover_path = copied_images[0]

    fm = build_front_matter(
        title=title,
        date_str=date_val,
        categories=categories or ["技术"],
        tags=tags or ["项目报告"],
        image_path=cover_path,
    )

    post_path = repo_root / "_posts" / f"{folder_slug}.md"
    post_path.parent.mkdir(parents=True, exist_ok=True)
    post_path.write_text(fm + updated_body.lstrip(), encoding="utf-8")

    return {
        "post_path": str(post_path.relative_to(repo_root)).replace("\\", "/"),
        "assets_dir": target_rel_prefix,
        "copied_images": copied_images,
        "cover": cover_path,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Jekyll Chirpy 文章与图片自动化管理工具")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # list 子命令
    subparsers.add_parser("list", help="列出已有文章与分类统计")

    # init 子命令
    p_init = subparsers.add_parser("init", help="初始化生活型文章模板")
    p_init.add_argument("--title", required=True, help="文章标题")
    p_init.add_argument("--categories", nargs="*", default=["日常"], help="分类列表")
    p_init.add_argument("--tags", nargs="*", default=["生活"], help="标签列表")
    p_init.add_argument("--date", help="日期 YYYY-MM-DD")
    p_init.add_argument("--slug", help="自定义文件名后缀")

    # import 子命令
    p_imp = subparsers.add_parser("import", help="从草稿导入文章并重写图片路径")
    p_imp.add_argument("--draft", required=True, help="草稿 Markdown 文件路径")
    p_imp.add_argument("--title", help="覆盖标题")
    p_imp.add_argument("--categories", nargs="*", help="分类列表")
    p_imp.add_argument("--tags", nargs="*", help="标签列表")
    p_imp.add_argument("--date", help="日期 YYYY-MM-DD")
    p_imp.add_argument("--slug", help="自定义文件名后缀")
    p_imp.add_argument("--cover", help="指定封面图文件名")

    # publish 子命令
    p_pub = subparsers.add_parser("publish", help="归档 AI 生成的技术报告")
    p_pub.add_argument("--title", required=True, help="文章标题")
    p_pub.add_argument("--content-file", required=True, help="正文 Markdown 文件路径")
    p_pub.add_argument("--source-dir", default=".", help="图片查找基准目录")
    p_pub.add_argument("--images", nargs="*", default=[], help="额外需要归档的图片路径")
    p_pub.add_argument("--categories", nargs="*", default=["技术"], help="分类列表")
    p_pub.add_argument("--tags", nargs="*", default=["项目报告"], help="标签列表")
    p_pub.add_argument("--date", help="日期 YYYY-MM-DD")
    p_pub.add_argument("--slug", help="自定义文件名后缀")
    p_pub.add_argument("--cover", help="指定封面图文件名")

    args = parser.parse_args()

    try:
        if args.command == "list":
            result = list_posts()
        elif args.command == "init":
            result = init_post(
                title=args.title,
                categories=args.categories,
                tags=args.tags,
                date_str=args.date,
                slug=args.slug,
            )
        elif args.command == "import":
            result = import_draft(
                draft_path=Path(args.draft).resolve(),
                title=args.title,
                categories=args.categories,
                tags=args.tags,
                date_str=args.date,
                slug=args.slug,
                cover=args.cover,
            )
        elif args.command == "publish":
            body = Path(args.content_file).read_text(encoding="utf-8")
            result = publish_generated(
                title=args.title,
                body_content=body,
                source_dir=Path(args.source_dir).resolve(),
                categories=args.categories,
                tags=args.tags,
                date_str=args.date,
                slug=args.slug,
                extra_images=[Path(p).resolve() for p in args.images],
                cover=args.cover,
            )
        else:
            parser.print_help()
            sys.exit(1)

        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
