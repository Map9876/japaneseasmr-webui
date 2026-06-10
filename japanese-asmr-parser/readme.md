# japanese-asmr-parser

japaneseasmr.com 音频下载器。解析页面，提取 RJ 编号、CV、章节，高速下载 mp3/m3u8 音频并按章节分割。

## 下载速度

使用 [nilaoda/N_m3u8DL-RE](https://github.com/nilaoda/N_m3u8DL-RE) 作为 HLS 下载引擎，实测速度对比：

| 方案 | 速度 | 300MB 预估时间 |
|------|------|---------------|
| **N_m3u8DL-RE** | **5.60 MB/s** | **~54s** |
| curl | 3.39 MB/s | ~88s |
| httpx 并行 (16线程) | 0.45 MB/s | ~11min |
| yt-dlp | 0.15 MB/s | ~33min |

比 yt-dlp 快 **37 倍**，比 Python 多线程快 **12 倍**。

## 快速开始

```bash
cd japanese-asmr-parser
pip install -r requirements.txt
pip install -e .
```

首次使用会自动下载 N_m3u8DL-RE 二进制文件（18MB），支持 Linux / macOS / Windows。

## CLI 使用

### 下载音频 + 按章节分割（推荐）

```bash
python -m japanese_asmr download https://japaneseasmr.com/144236/ --no-video --split
```

### 仅下载音频（不分割）

```bash
python -m japanese_asmr download https://japaneseasmr.com/144236/ --no-video
```

### 指定输出目录

```bash
python -m japanese_asmr download https://japaneseasmr.com/144236/ -o ./my_downloads
```

### 仅查看页面信息（不下载）

```bash
python -m japanese_asmr info https://japaneseasmr.com/144236/
```

输出示例：
```
已隐藏
URL:        https://japaneseasmr.com/145414/
RJ Number:  RJ01594288
Audio URLs: 1
  [1] https://v.weeab0o.xyz/RJ01594288.m3u8
Cover:      https://...
Chapters:   15
  00:00:00  01.誓約の儀式... (10:29)
  00:10:29  02.××... (13:44)
  ...
```

### 提取 RJ 编号

```bash
python -m japanese_asmr rj https://japaneseasmr.com/144236/
# 输出: RJ01594288
```

### 对已下载文件按章节分割

```bash
python -m japanese_asmr split ./downloads/RJ01594288.0.m4a https://japaneseasmr.com/145414/
```

### 安装/更新 N_m3u8DL-RE

```bash
python -m japanese_asmr setup
python -m japanese_asmr setup --force  # 强制重新下载
```

## CLI 命令一览

| 命令 | 说明 |
|------|------|
| `download URL` | 下载音频，可选 `--no-video` `--split` `--image-only` `-o DIR` |
| `info URL` | 仅解析页面，显示元数据（不下载） |
| `rj URL` | 仅提取并输出 RJ 编号 |
| `split FILE URL` | 对已下载文件按章节分割 |
| `setup` | 安装/更新 N_m3u8DL-RE 二进制 |

## Web 界面

```bash
cd web
pip install -r requirements.txt
python app.py
# 打开 http://localhost:5000
```

Web 界面提供：
- 从 URL 获取页面信息（通过 CF Workers 代理绕过 Cloudflare 保护）
- 一键下载+分割（解析→下载→分割→保存元数据）
- HLS 音频下载（后台任务，调用 CLI 模块的 N_m3u8DL-RE 引擎）
- 音频文件管理、按章节分割、元数据显示
- 字幕上传/翻译/匹配
- 打包下载（音频 + 字幕 zip）

### Web UI 操作说明

- **左侧文件列表**：点击文件展开详情，再点同一文件收起
- **URL 下载**：点击顶部「🔗 URL下载」→ 输入页面链接 → 「🔍 获取」→ 选择「一键下载+分割」或「仅下载音频」
- **详情面板**：显示文件信息、作品信息（CV/原链接）、章节列表、分割文件、字幕

---

## Web API 文档

所有 API 基础地址：`http://localhost:5000`

### 1. 解析页面信息

**`POST /api/fetch-page`**

调用 CLI 模块的 `parse_page()`，自动通过 CF Workers 代理解析页面。

| 文件位置 | `web/app.py` 第 1215 行 |
|----------|-------------------------|
| 调用模块 | `japanese_asmr.parser.parse_page()` |

请求：
```bash
curl -s -X POST http://localhost:5000/api/fetch-page \
  -H "Content-Type: application/json" \
  -d '{"url":"https://japaneseasmr.com/145414/"}'
```

响应：
```json
{
  "source_url": "https://japaneseasmr.com/145414/",
  "title": "已隐藏",
  "rj_number": "RJ01594288",
  "cv": "Tsubame Yuzuki",
  "m3u8_url": "https://v.weeab0o.xyz/RJ01594288.m3u8",
  "audio_urls": ["https://v.weeab0o.xyz/RJ01594288.m3u8"],
  "image_url": "https://...",
  "total_chapters": 15,
  "chapters": [
    {"original_id": "1", "title": "01.誓約の儀式...", "start_time": "00:00:00", "duration": "", "start_seconds": 0.0},
    ...
  ],
  "description": "..."
}
```

### 2. 完整下载（解析→下载→分割→元数据）

**`POST /api/download-full`**

一键完成：解析页面 → 下载音频 → 按章节分割 → 保存 `.meta.json`。

| 文件位置 | `web/app.py` 第 1350 行（路由）、第 1383 行（`_do_full_download`） |
|----------|-------------------------------------------------------------------|
| 调用模块 | `japanese_asmr.parser.parse_page()` + `japanese_asmr.downloader.download_audio_files()` + `japanese_asmr.cli.split_by_chapters()` + `japanese_asmr.cli._save_meta()` |

请求：
```bash
curl -s -X POST http://localhost:5000/api/download-full \
  -H "Content-Type: application/json" \
  -d '{"url":"https://japaneseasmr.com/145414/","split":true}'
```

响应：
```json
{"task_id": "8d54c009", "status": "started"}
```

查询任务状态：
```bash
curl -s http://localhost:5000/api/task/8d54c009
```

响应（进行中）：
```json
{
  "id": "8d54c009",
  "status": "running",
  "progress": "解析完成: 已隐藏 | RJ:RJ01594288 | 下载中...",
  "rj_number": "RJ01594288",
  "title": "已隐藏"
}
```

响应（完成）：
```json
{
  "id": "8d54c009",
  "status": "completed",
  "progress": "完成! RJ:RJ01594288 | 1 音频 | 254.48 MB | 已分割 15 chapters",
  "output_path": "/path/to/downloads/RJ01594288.0.m4a",
  "rj_number": "RJ01594288",
  "title": "已隐藏"
}
```

**任务轮询说明**：前端使用 `setInterval` 每 3 秒轮询 `/api/task/{id}`，直到 `status` 为 `completed` 或 `failed`。用户无需手动 sleep + curl。

### 3. 仅下载 HLS 音频

**`POST /api/download-hls`**

仅下载 m3u8 音频流为 m4a，不分割。调用 CLI 模块的 `download_hls()`。

| 文件位置 | `web/app.py` 第 1293 行（路由）、第 1307 行（`_do_hls_download`） |
|----------|-------------------------------------------------------------------|
| 调用模块 | `japanese_asmr.downloader.download_hls()`（使用 N_m3u8DL-RE + Referer/User-Agent headers） |

请求：
```bash
curl -s -X POST http://localhost:5000/api/download-hls \
  -H "Content-Type: application/json" \
  -d '{"m3u8_url":"https://v.weeab0o.xyz/RJ01594288.m3u8","rj_number":"RJ01594288","title":"测试"}'
```

响应：
```json
{"task_id": "86e6a191", "status": "started", "output_path": "/path/to/RJ01594288.m4a"}
```

> **注意**：此端点之前直接调用 `ffmpeg -i m3u8_url`（不带 headers，导致 403）。现已改为调用 CLI 模块的 `download_hls()` 函数，使用 N_m3u8DL-RE + 正确的 Referer/User-Agent headers。

### 4. 查询任务状态

**`GET /api/task/<task_id>`**

| 文件位置 | `web/app.py` 第 793 行 |

```bash
curl -s http://localhost:5000/api/task/8d54c009
```

响应字段：
- `status`: `pending` / `running` / `completed` / `failed`
- `progress`: 人类可读的进度文本
- `output_path`: 下载文件路径（完成后）
- `rj_number` / `title`: 作品信息

### 5. 列出已下载文件

**`GET /api/files`**

| 文件位置 | `web/app.py` 第 678 行（路由），`scan_downloads()` 函数 |

```bash
curl -s http://localhost:5000/api/files | python3 -m json.tool
```

响应中每个文件包含：
- `filename`, `path`, `rj_number`, `title`, `size_mb`
- `has_meta`: 是否有 `.meta.json`
- `meta`: 完整元数据（含 `cv`, `url`, `chapters` 等）
- `is_split`, `split_count`, `split_files`
- `has_subtitles`, `subtitle_count`

### 6. 按章节分割

**`POST /api/split`**

| 文件位置 | `web/app.py` 第 741 行 |

```bash
curl -s -X POST http://localhost:5000/api/split \
  -H "Content-Type: application/json" \
  -d '{"audio_path":"/path/to/audio.m4a","durations":["10:29","13:44"],"chapter_titles":["Track01","Track02"],"rj_number":"RJ01594288"}'
```

### 7. 获取音频时长

**`POST /api/audio-info`**

| 文件位置 | `web/app.py` 第 824 行 |

```bash
curl -s -X POST http://localhost:5000/api/audio-info \
  -H "Content-Type: application/json" \
  -d '{"path":"/path/to/audio.m4a"}'
```

### 8. 从文本提取章节

**`POST /api/extract`**

| 文件位置 | `web/app.py` 第 683 行 |

```bash
curl -s -X POST http://localhost:5000/api/extract \
  -H "Content-Type: application/json" \
  -d '{"text":"Track00_标题 (02:51)\nTrack01_标题2 (23:09)","method":"regex"}'
```

`method` 可选：`regex`（正则提取）、`ai`（AI 提取）、`manual`（手动输入）

### 9. 字幕相关 API

| 路由 | 方法 | 文件位置 | 说明 |
|------|------|----------|------|
| `/api/upload-subtitles` | POST | 第 836 行 | 上传字幕 zip |
| `/api/subtitles/<rj>` | GET | 第 905 行 | 获取 RJ 对应字幕 |
| `/api/translate-subtitles` | POST | 第 933 行 | AI 翻译字幕文件名 |
| `/api/rename-subtitles` | POST | 第 988 行 | 重命名字幕文件 |
| `/api/delete-subtitles` | POST | 第 1093 行 | 删除字幕文件 |

### 10. 其他 API

| 路由 | 方法 | 文件位置 | 说明 |
|------|------|----------|------|
| `/api/download-zip` | GET | 第 1013 行 | 打包下载音频+字幕 |
| `/api/download-zip-info` | GET | 第 1113 行 | 获取 zip 大小信息 |
| `/api/delete-split` | POST | 第 800 行 | 删除分割输出 |
| `/mitm.html` | GET | 第 1164 行 | StreamSaver MITM 页面 |
| `/downloads/<path>` | GET | 第 1203 行 | 提供下载文件访问 |
| `/subtitles/<path>` | GET | 第 1158 行 | 提供字幕文件访问 |

---

## 项目结构

```
japanese-asmr-parser/
├── src/japanese_asmr/          # CLI 核心（Python 包）
│   ├── __init__.py
│   ├── __main__.py             # 入口: python -m japanese_asmr
│   ├── cli.py                  # Click CLI 命令定义 + _save_meta + split_by_chapters
│   ├── parser.py               # 页面解析器（AsmrPage 数据模型 + CF Workers 代理）
│   ├── downloader.py           # 下载引擎（N_m3u8DL-RE / Python / ffmpeg）
│   ├── bootstrap.py            # N_m3u8DL-RE 自动安装
│   └── exceptions.py           # 自定义异常
├── web/                        # Web 界面（Flask）
│   ├── app.py                  # Flask 服务（API + 前端）
│   ├── requirements.txt
│   └── templates/index.html
├── downloads/                  # 下载输出目录
├── subtitles/                  # 字幕文件目录
└── readme.md
```

## 核心模块详解

### `parser.py` — 页面解析器

**文件位置**：`src/japanese_asmr/parser.py`

**入口函数：**

```python
parse_page(url, *, timeout=30.0) -> AsmrPage   # 第 122 行
parse_html(html, url="") -> AsmrPage            # 第 159 行（解析已有 HTML）
```

**流程：**
1. 直接请求 URL（带浏览器 headers，第 139-143 行）
2. 若失败（CF 403 等），尝试 **CF Workers 代理**（第 147 行，`_fetch_via_cf_workers`）
3. 若 CF Workers 也失败，尝试 **FlareSolverr**（第 151 行，`_fetch_via_flaresolverr`）
4. 用 BeautifulSoup 解析 HTML，`_parse_soup()` 提取元数据（第 168 行）

**`AsmrPage` 数据模型**（第 50 行）：

| 字段 | 类型 | 说明 |
|------|------|------|
| `url` | `str` | 原始页面链接 |
| `title` | `str` | 作品标题 |
| `rj_number` | `str \| None` | RJ 编号（如 `RJ01594288`） |
| `audio_urls` | `list[str]` | 音频链接列表（m3u8 或 mp3） |
| `image_url` | `str \| None` | 封面图 URL |
| `cv` | `str` | CV 信息 |
| `description` | `str` | 作品描述 |
| `chapters` | `list[Chapter]` | 章节列表 |

**`Chapter` 数据模型**（第 43 行）：

| 字段 | 类型 | 说明 |
|------|------|------|
| `title` | `str` | 章节标题 |
| `start_time` | `str` | 起始时间（如 `"00:13:29"`） |
| `start_seconds` | `float` | 起始秒数（如 `809.0`） |

**RJ 号提取逻辑**（第 175-178 行）：
1. 先从 `<title>` 标签文本用正则 `RJ\d{6,10}` 提取
2. 若标题无 RJ，从整个页面文本提取
3. 正则：`RJ_PATTERN = re.compile(r"(RJ\d{6,10})", re.IGNORECASE)`（第 39 行）

**章节提取逻辑**（第 278-298 行）：
- 从 `td.chapter_list.start_time` + `td.chapter_list.chapter_title` 提取
- 跳过标题为 `トラックリスト` 的条目

**CF Workers 代理函数**（第 90 行）：
```python
_fetch_via_cf_workers(url, timeout=30.0) -> str
# proxy_url = "https://c.map987.dpdns.org/" + quote(url, safe="")
```

**FlareSolverr 回退函数**（第 105 行）：
```python
_fetch_via_flaresolverr(url, timeout=60.0) -> str
# POST http://localhost:8191/v1
```

### `downloader.py` — 下载引擎

**文件位置**：`src/japanese_asmr/downloader.py`

**主要函数：**

| 函数 | 行号 | 说明 |
|------|------|------|
| `download_audio(url, dest)` | 401 | 自动检测 HLS/direct 并下载 |
| `download_hls(m3u8_url, dest, workers=16)` | 218 | HLS 下载（优先 N_m3u8DL-RE） |
| `download_file(url, dest)` | 101 | 直接文件下载（httpx 流式） |
| `download_audio_files(urls, output_dir, prefix)` | 416 | 批量下载多个音频 |
| `download_image(url, dest)` | 452 | 封面图下载 |
| `render_videos(audio_urls, image_url, ...)` | 462 | 音频+封面合成视频 |
| `sanitize_filename(name)` | 60 | 清理文件名非法字符 |
| `_find_nm3u8dl(auto_install=True)` | 24 | 查找/安装 N_m3u8DL-RE |
| `_download_hls_nm3u8dl(...)` | 239 | N_m3u8DL-RE 子进程调用 |
| `_download_hls_python(...)` | 301 | Python 回退下载 |

**HLS 下载优先级：**
1. **N_m3u8DL-RE**（~5.6 MB/s）— 多线程下载 ts 分段并自动合并
2. **Python 回退**（~0.45 MB/s）— httpx 并行下载分段 + ffmpeg 合并

**N_m3u8DL-RE 调用参数**（第 251 行）：
- `--thread-count 16`：16 线程
- 自动传递 `Referer` 和 `User-Agent` headers
- 环境变量 `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` 避免 libicu 依赖

### `cli.py` — CLI 命令

**文件位置**：`src/japanese_asmr/cli.py`

**命令定义（Click）：**

| 命令 | 函数 | 行号 | 说明 |
|------|------|------|------|
| `download` | `download()` | 86 | 下载音频，可选 `--no-video`/`--split`/`--image-only` |
| `info` | `info()` | 147 | 显示页面信息 |
| `rj` | `rj()` | 180 | 仅输出 RJ 号 |
| `split` | `split()` | 266 | 对已下载文件按章节分割 |
| `setup` | `setup()` | 57 | 安装 N_m3u8DL-RE |

**`_save_meta(audio_path, page)` — 元数据保存**（第 19 行）：

下载/分割后自动保存 `.meta.json`，与音频文件同目录，文件名为 `{音频stem}.meta.json`。

内容：
```json
{
  "rj_number": "RJ01594288",
  "title": "作品标题",
  "cv": "CV名",
  "url": "https://japaneseasmr.com/145414/",
  "audio_urls": ["https://...m3u8"],
  "image_url": "https://...",
  "chapters": [{"title": "...", "start_time": "00:00:00", "start_seconds": 0.0}],
  "description": "..."
}
```

**`split_by_chapters(input_file, chapters, output_dir)`**（第 192 行）：
- 用 ffmpeg 按章节分割为 MP3（VBR ~190kbps）
- 输出文件名：`{章节标题}.mp3`

**文件命名规则：**
- 音频文件：`{RJ号}.{序号}.m4a`（如 `RJ01594288.0.m4a`），无 RJ 号时用标题
- 分割目录：`{RJ号}_{标题}/`（如 `RJ01594288_已隐藏`）
- 分割文件：`{章节标题}.mp3`

### `web/app.py` — Web 服务

**文件位置**：`web/app.py`

**关键函数：**

| 函数 | 行号 | 说明 |
|------|------|------|
| `fetch_page()` | 1215 | 调用 CLI 的 `parse_page()` 解析页面 |
| `download_hls()` | 1293 | 仅下载 HLS 音频（m3u8 → m4a） |
| `_do_hls_download()` | 1307 | 后台线程：调用 CLI 的 `download_hls()` + 保存 `.meta.json` |
| `download_full()` | 1350 | 完整流程入口 |
| `_do_full_download()` | 1383 | 后台线程：parse→download→split→meta |
| `scan_downloads()` | 543 | 扫描下载目录，返回文件列表 |
| `do_split()` | 741 | 按章节分割（保存 `.meta.json`） |
| `_rj_from_name()` | 58 | 从文件名提取 RJ 号 |
| `_read_meta()` | 64 | 读取 `.meta.json` |
| `_find_split_dir()` | 76 | 查找分割输出目录 |

**`app.py` 获取 RJ 号的逻辑（三级回退）**（第 559-569 行）：

1. **文件名** — `_rj_from_name(name)` 正则从文件名提取（如 `RJ01594288.0.m4a`）
2. **`.meta.json`** — `_read_meta()` 读取 JSON 中的 `rj_number` 字段
3. **分割目录名** — `_rj_from_name(Path(split_dir).name)` 从目录名提取

**`_do_hls_download` 使用的模块**：
- ✅ 调用 `from japanese_asmr.downloader import download_hls`（第 1309 行）
- 使用 N_m3u8DL-RE + 正确的 Referer/User-Agent headers
- 之前直接调 `ffmpeg -i m3u8_url`（不带 headers → 403），已修复

**`_do_full_download` 使用的模块**：
- `japanese_asmr.parser.parse_page()` — 解析页面
- `japanese_asmr.downloader.download_audio_files()` — 下载音频
- `japanese_asmr.cli.split_by_chapters()` — 按章节分割
- `japanese_asmr.cli._save_meta()` — 保存元数据

## Cloudflare 绕过策略

japaneseasmr.com 使用 Cloudflare 保护，直接请求可能返回 403。解析器按以下顺序尝试：

1. **直接请求** — 带完整浏览器 headers 直接访问（部分页面可行）
2. **CF Workers 代理** — 通过 `https://c.map987.dpdns.org/` 代理访问（推荐）
3. **FlareSolverr** — 通过本地 FlareSolverr 服务（需要额外部署）

CF Workers 代理 URL 格式：
```
https://c.map987.dpdns.org/https%3A%2F%2Fjapaneseasmr.com%2F145414%2F
```

## 支持格式

- **mp3** — 直接文件下载
- **m3u8 (HLS)** — 通过 N_m3u8DL-RE 多线程下载分段并自动合并，无 N_m3u8DL-RE 时回退到 Python 下载

## 依赖

- Python >= 3.9
- httpx, beautifulsoup4, click
- ffmpeg（分割和视频渲染时需要）
- N_m3u8DL-RE（自动安装，HLS 下载时需要）
- Flask（Web 界面时需要）
