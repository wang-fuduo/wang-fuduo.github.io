---
name: write-post
description: 自动化撰写与归档个人博客文章（支持生活型文章初始化/草稿导入，以及基于本地工程或 GitHub 仓库自动生成轻量 Release Note 风格技术报告）。
---

# 博客文章自动化写作技能

当用户希望新增博客文章、导入草稿或根据工程生成技术报告时，按以下流程执行：

## 1. 生活型文章（手动编写 + 脚手架）
- **原地初始化**：调用 `python tools/post_manager.py init --title "<标题>" --categories <分类> --tags <标签>`，生成 `_posts/YYYY-MM-DD-<标题>.md` 与 `assets/YYYY-MM-DD-<标题>/`。
- **草稿导入**：当用户已在 `_drafts/` 中写好草稿并随手放入图片时，调用 `python tools/post_manager.py import --draft "<草稿路径>"`，自动归档图片并重写路径。

## 2. 技术报告文章（AI 自动生成 + 图文归档）
1. **获取输入源**：
   - 若用户提供**本地工程文件夹**：直接读取该目录下的 `README.md`、目录结构、核心源码与截图/图表素材。
   - 若用户提供**GitHub 仓库链接或名称**（如 `owner/repo`）：使用 `git clone --depth 1` 克隆到 `.tmp_repo/`，读取完成后清理 `.tmp_repo/`。
2. **生成轻量 Release Note 风格报告**：
   - 结构包含：**项目简介**、**亮点特性**、**快速上手**、**效果展示**。
   - 不要手写 YAML Front Matter，图片直接使用文件名引用（如 `![效果截图](demo.png)`）。
3. **图文归档**：
   - 将生成的 Markdown 正文写入临时文件，调用 `python tools/post_manager.py publish --title "<标题>" --content-file "<临时正文>" --source-dir "<工程目录>" --images <图片列表> --categories 技术 --tags 项目报告` 完成归档。

## 3. 启动本地 Web 控制台
- 运行 `python tools/web_app.py` 即可在 `http://127.0.0.1:8765` 打开可视化控制台，查看已有文章列表与分类，并在网页上直接触发上述流程。
