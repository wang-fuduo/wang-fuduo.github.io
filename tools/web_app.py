#!/usr/bin/env python3
"""
本地博客自动化 Web 控制台后端。
提供已有文章与分类查询、生活型文章初始化/草稿导入、以及基于本地工程或 GitHub 仓库的技术报告自动生成。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from post_manager import (
    IMAGE_EXTS,
    REPO_ROOT,
    import_draft,
    init_post,
    list_drafts,
    list_posts,
    publish_generated,
)

WEB_DIR = Path(__file__).resolve().parent / "web"
TMP_REPO_DIR = REPO_ROOT / ".tmp_repo"


def _load_env_file() -> None:
    """从仓库根目录 .env 加载环境变量（不覆盖已有环境变量）。"""
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def _collect_project_context(project_dir: Path) -> dict[str, Any]:
    """扫描工程目录，提取 README、目录结构与图片素材。"""
    readme_text = ""
    for name in ("README.md", "readme.md", "README.zh-CN.md", "README.txt"):
        candidate = project_dir / name
        if candidate.exists():
            readme_text = candidate.read_text(encoding="utf-8", errors="replace")[:8000]
            break

    ignored_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".idea", ".vscode"}
    tree_lines: list[str] = []
    images: list[Path] = []

    for root, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d not in ignored_dirs]
        rel_root = Path(root).relative_to(project_dir)
        depth = len(rel_root.parts)
        if depth > 3:
            continue
        for f in sorted(files):
            rel_file = (rel_root / f) if str(rel_root) != "." else Path(f)
            if len(tree_lines) < 80:
                tree_lines.append(str(rel_file).replace("\\", "/"))
            if Path(f).suffix.lower() in IMAGE_EXTS and len(images) < 12:
                images.append(Path(root) / f)

    return {
        "name": project_dir.name,
        "readme": readme_text,
        "tree": "\n".join(tree_lines),
        "images": images,
    }


def _call_llm_for_report(context: dict[str, Any], custom_title: str | None = None) -> str:
    """调用兼容 OpenAI 格式的 LLM 接口生成轻量 Release Note 风格技术报告。"""
    api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "未检测到 OPENAI_API_KEY（或 GEMINI_API_KEY）环境变量，请在仓库根目录 .env 中配置后重试。"
        )

    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    image_names = [img.name for img in context["images"]]
    prompt = f"""你是一位技术博客作者，请根据以下工程信息，撰写一篇**轻量项目介绍 / Release Note 风格**的中文技术报告（Markdown 格式，不要包含 YAML Front Matter）。

要求：
1. 结构清晰，包含：**项目简介**、**亮点特性**、**快速上手**、**效果展示**（如有图片，请使用 `![描述](图片文件名)` 引用）。
2. 语言简洁干练，适合个人博客阅读。
3. 可用的本地图片文件名列表：{image_names if image_names else "无"}

项目名称：{custom_title or context["name"]}

目录结构：
```
{context["tree"]}
```

README 内容：
{context["readme"] or "（无 README）"}
"""

    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"LLM 接口调用失败 ({exc.code}): {detail}") from exc


def _resolve_source_dir(source_type: str, source_value: str) -> tuple[Path, bool]:
    """解析本地目录或 GitHub 仓库，返回 (目录路径, 是否需要清理)。"""
    if source_type == "local":
        p = Path(source_value).expanduser().resolve()
        if not p.exists() or not p.is_dir():
            raise FileNotFoundError(f"本地目录不存在: {source_value}")
        return p, False

    if source_type == "github":
        repo_url = source_value.strip()
        if not repo_url.startswith(("http://", "https://", "git@")):
            repo_url = f"https://github.com/{repo_url}.git"
        if TMP_REPO_DIR.exists():
            shutil.rmtree(TMP_REPO_DIR, ignore_errors=True)
        TMP_REPO_DIR.mkdir(parents=True, exist_ok=True)
        repo_name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
        target_dir = TMP_REPO_DIR / repo_name
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", repo_url, str(target_dir)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"GitHub 仓库克隆失败: {proc.stderr.strip()}")
        return target_dir, True

    raise ValueError(f"不支持的输入源类型: {source_type}")


class BlogConsoleHandler(SimpleHTTPRequestHandler):
    """处理静态页面与博客自动化 REST API。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/api/posts":
            self._send_json(list_posts())
            return
        if self.path == "/api/drafts":
            self._send_json({"drafts": list_drafts()})
            return
        super().do_GET()

    def do_POST(self) -> None:
        try:
            payload = self._read_json_body()
            if self.path == "/api/posts/init":
                res = init_post(
                    title=payload["title"],
                    categories=payload.get("categories") or ["日常"],
                    tags=payload.get("tags") or ["生活"],
                    date_str=payload.get("date") or None,
                    slug=payload.get("slug") or None,
                )
                self._send_json(res)
                return

            if self.path == "/api/posts/import":
                draft_rel = payload["draft_path"]
                res = import_draft(
                    draft_path=(REPO_ROOT / draft_rel).resolve(),
                    title=payload.get("title") or None,
                    categories=payload.get("categories") or None,
                    tags=payload.get("tags") or None,
                )
                self._send_json(res)
                return

            if self.path == "/api/generate":
                source_type = payload["source_type"]
                source_value = payload["source_value"]
                custom_title = payload.get("title") or None
                categories = payload.get("categories") or ["技术"]
                tags = payload.get("tags") or ["项目报告"]

                source_dir, should_cleanup = _resolve_source_dir(source_type, source_value)
                try:
                    ctx = _collect_project_context(source_dir)
                    report_body = _call_llm_for_report(ctx, custom_title=custom_title)
                    res = publish_generated(
                        title=custom_title or ctx["name"],
                        body_content=report_body,
                        source_dir=source_dir,
                        categories=categories,
                        tags=tags,
                        extra_images=ctx["images"],
                    )
                    res["preview"] = report_body[:1500]
                    self._send_json(res)
                finally:
                    if should_cleanup and TMP_REPO_DIR.exists():
                        shutil.rmtree(TMP_REPO_DIR, ignore_errors=True)
                return

            self._send_json({"error": "未知接口"}, status=HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)


def main() -> None:
    _load_env_file()
    host = os.environ.get("BLOG_CONSOLE_HOST", "127.0.0.1")
    port = int(os.environ.get("BLOG_CONSOLE_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), BlogConsoleHandler)
    print(f"博客自动化控制台已启动: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭控制台...")
        server.server_close()


if __name__ == "__main__":
    main()
