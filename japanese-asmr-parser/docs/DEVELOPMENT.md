# japanese-asmr-parser 开发文档

> 本文档是完整的项目开发记录，包含从零安装、使用指南、技术架构、问题排查和未来规划。
> 旨在让新的 AI 对话可以无缝接续开发。

---

## 目录

1. [项目概览](#1-项目概览)
2. [从零安装流程](#2-从零安装流程)
3. [使用指南](#3-使用指南)
4. [项目架构](#4-项目架构)
5. [关键技术细节](#5-关键技术细节)
6. [问题排查](#6-问题排查)
7. [母项目集成](#7-母项目集成)
8. [未来规划](#8-未来规划)
9. [用户需求记录（一字不落）](#9-用户需求记录一字不落)

---

## 1. 项目概览

### 两个子项目的关系

```
/workspace/test/
├── japanese-asmr-parser/     # 子项目1：japaneseasmr.com 页面解析 + 音频下载
│   └── downloads/            # 下载的音频文件存放处
└── asmr/                     # 子项目2：DLSite 元数据获取 + AI 章节提取 + 音频分割
    └── pipeline.py           # 母项目入口，整合两个子项目
```

**japanese-asmr-parser** 负责：
- 解析 japaneseasmr.com 页面，提取 RJ 号、标题、音频 URL、封面图
- 绕过 Cloudflare JS Challenge（FlareSolverr）
- 提取页面内章节时间戳（`td.chapter_list.start_time` / `td.chapter_list.chapter_title`）
- 使用 N_m3u8DL-RE 高速下载 HLS 流（~5.6 MB/s）
- 按章节分割音频为 MP3

**asmr** 负责：
- 从 DLSite 获取作品元数据（标题、社团、声优、标签、简介）
- AI 提取简介中的章节时长（OpenRouter API）
- 正则提取作为降级方案
- ffmpeg 音频分割

**pipeline.py** 整合流程：下载音频 → DLSite 元数据 → AI 提取章节 → 分割

### 速度对比

| 方案 | 速度 | 300MB 预估时间 |
|------|------|---------------|
| **N_m3u8DL-RE** | **5.60 MB/s** | **~54s** |
| curl | 3.39 MB/s | ~88s |
| httpx 并行 (16线程) | 0.45 MB/s | ~11min |
| yt-dlp | 0.15 MB/s | ~33min |

---

## 2. 从零安装流程

### 2.1 系统依赖

```bash
# Ubuntu/Debian
sudo apt-get update
sudo apt-get install -y python3 python3-pip ffmpeg

# ffmpeg 用于音频分割和视频渲染
ffmpeg -version  # 验证安装
```

### 2.2 安装 uv（Python 包管理器，推荐）

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc  # 或 ~/.zshrc
uv --version
```

### 2.3 安装 japanese-asmr-parser

```bash
cd /workspace/test/japanese-asmr-parser

# 使用 uv 安装依赖（推荐）
uv pip install -e .

# 或使用 pip
pip install -e .

# 依赖列表：
# httpx, beautifulsoup4, click
```

如果项目没有 `setup.py` / `pyproject.toml` 的依赖声明，手动安装：

```bash
uv pip install httpx beautifulsoup4 click
```

### 2.4 安装 N_m3u8DL-RE（HLS 高速下载器）

**方式一：自动安装（推荐）**

首次下载 HLS 流时会自动检测并安装。也可以手动触发：

```bash
cd /workspace/test/japanese-asmr-parser
uv run python -m japanese_asmr setup
# 或强制更新
uv run python -m japanese_asmr setup --force
```

自动安装流程：
1. 检测当前平台（Linux/macOS/Windows + x64/arm64）
2. 从 GitHub API 获取最新 release
3. 下载对应平台的二进制包（~18MB）
4. 解压到项目 `bin/` 目录
5. 设置可执行权限

**方式二：手动安装**

```bash
# 从 https://github.com/nilaoda/N_m3u8DL-RE/releases 下载对应平台版本
mkdir -p /workspace/test/japanese-asmr-parser/bin
# 解压后将二进制放到 bin/ 目录
chmod +x bin/N_m3u8DL-RE
```

**⚠️ 重要：libicu 依赖问题**

N_m3u8DL-RE 是 .NET 应用，在某些 Linux 环境下会报 libicu 缺失错误。项目中已通过环境变量解决：

```python
env = {**os.environ, "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1"}
subprocess.run(cmd, env=env)
```

如果手动运行 N_m3u8DL-RE，需要设置：

```bash
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1
```

### 2.5 安装 FlareSolverr（Cloudflare 绕过）

japaneseasmr.com 使用 Cloudflare JS Challenge，直接请求会返回 403。FlareSolverr 是解决方案。

```bash
# 安装 Docker（如果未安装）
curl -fsSL https://get.docker.com | sh
sudo systemctl start docker

# 运行 FlareSolverr 容器
docker run -d \
  --name flaresolverr \
  -p 8191:8191 \
  -e LOG_LEVEL=info \
  --restart unless-stopped \
  ghcr.io/flaresolverr/flaresolverr:latest

# 验证运行
curl http://localhost:8191/health
# 应返回 {"status":"ok"}
```

**工作原理：**
1. `parser.py` 先尝试直接 httpx 请求
2. 如果返回 403/Cloudflare challenge，自动回退到 FlareSolverr
3. FlareSolverr 内部运行无头浏览器，等待 JS Challenge 完成
4. 返回完整的 HTML 内容

**尝试过但失败的方案：**
- curl_cffi — 无法绕过 Cloudflare JS Challenge
- cloudscraper — 无法绕过 Cloudflare JS Challenge
- 只有 FlareSolverr（真实浏览器渲染）可以成功

### 2.6 安装 asmr 子项目

```bash
cd /workspace/test/asmr
pip install -r requirements.txt
# 依赖：requests, lxml
```

---

## 3. 使用指南

### 3.1 japanese-asmr-parser CLI

```bash
cd /workspace/test/japanese-asmr-parser

# 查看页面信息（不下载）
uv run python -m japanese_asmr info https://japaneseasmr.com/145442/

# 提取 RJ 号
uv run python -m japanese_asmr rj https://japaneseasmr.com/145442/

# 下载音频（默认渲染视频）
uv run python -m japanese_asmr download https://japaneseasmr.com/145442/

# 仅下载音频（不渲染视频）
uv run python -m japanese_asmr download https://japaneseasmr.com/145442/ --no-video

# 下载 + 按章节分割一步到位
uv run python -m japanese_asmr download https://japaneseasmr.com/145442/ --split

# 指定输出目录
uv run python -m japanese_asmr download https://japaneseasmr.com/145442/ -o ./my_output

# 对已下载文件按章节分割
uv run python -m japanese_asmr split downloads/RJ01609913.m4a https://japaneseasmr.com/145442/

# 仅下载封面图
uv run python -m japanese_asmr download https://japaneseasmr.com/145442/ --image-only

# 手动安装/更新 N_m3u8DL-RE
uv run python -m japanese_asmr setup
uv run python -m japanese_asmr setup --force

# 启用调试日志
uv run python -m japanese_asmr -v info https://japaneseasmr.com/145442/
```

### 3.2 Python API

```python
from japanese_asmr.parser import parse_page, _time_to_seconds
from japanese_asmr.downloader import download_audio, download_audio_files, sanitize_filename

# 解析页面
page = parse_page("https://japaneseasmr.com/145442/")
print(page.title)        # 标题
print(page.rj_number)    # RJ 编号，如 "RJ01609913"
print(page.audio_urls)   # 音频链接列表（m3u8/mp3）
print(page.image_url)    # 封面图 URL
print(page.chapters)     # 章节列表 [Chapter(title, start_time, start_seconds)]

# 下载音频
download_audio(page.audio_urls[0], "output.m4a")

# 批量下载
download_audio_files(page.audio_urls, "./downloads", prefix=sanitize_filename(page.title))
```

### 3.3 FlareSolverr 直接调用

```python
import httpx
from bs4 import BeautifulSoup

r = httpx.post('http://localhost:8191/v1', json={
    'cmd': 'request.get',
    'url': 'https://japaneseasmr.com/145442/',
    'maxTimeout': 60000
}, timeout=120)

data = r.json()
html = data.get('solution', {}).get('response', '')
```

### 3.4 母项目 pipeline.py

```bash
cd /workspace/test/asmr

# 完整流程：下载 + DLSite元数据 + AI章节提取 + 分割
python pipeline.py https://japaneseasmr.com/145442/

# 指定 RJ 号
python pipeline.py RJ01609913

# 指定 AI API Key
python pipeline.py https://japaneseasmr.com/145442/ --api-key YOUR_KEY
```

### 3.5 下载文件命名规则

- HLS 流：`{标题}.0.m4a`、`{标题}.1.m4a`...
- 直接 mp3：`{标题}.0.mp3`
- 章节分割：`{章节标题}.mp3`，输出到 `{标题}/` 子文件夹
- RJ 号从页面标题或正文中自动提取

---

## 4. 项目架构

### 4.1 japanese-asmr-parser 目录结构

```
japanese-asmr-parser/
├── bin/
│   └── N_m3u8DL-RE          # 自动下载的 HLS 高速下载器
├── docs/
│   └── DEV_LOG.md            # 开发日志（前期）
├── downloads/                # 默认下载目录
├── src/japanese_asmr/
│   ├── __init__.py
│   ├── parser.py             # 页面解析（httpx + BeautifulSoup4）
│   ├── downloader.py         # 下载器（N_m3u8DL-RE 优先，Python 回退）
│   ├── bootstrap.py          # 跨平台自动安装 N_m3u8DL-RE
│   ├── cli.py                # Click CLI（info/rj/download/split/setup）
│   └── exceptions.py         # 自定义异常
├── pyproject.toml
└── readme.md
```

### 4.2 asmr 目录结构

```
asmr/
├── __init__.py
├── main.py                   # ASMR Toolkit 主流程入口
├── dlsite.py                 # DLSite 元数据抓取（HTML + JSON API）
├── duration_parser.py        # AI 章节提取 & 翻译模块
├── audio_splitter.py         # MP3/M4A 分割模块
├── rj_extractor.py           # RJ 号提取器
├── pipeline.py               # 母项目入口（整合两个子项目）
├── requirements.txt
├── test_flow.py              # 测试流程
├── test_modules.py           # 模块测试
├── AsmrUtils/                # 参考项目
└── kikoeru-express/          # 参考项目
```

### 4.3 核心数据结构

```python
# parser.py
@dataclass
class Chapter:
    title: str           # 章节标题
    start_time: str      # 起始时间 "00:13:29"
    start_seconds: float # 起始秒数 809.0

@dataclass
class AsmrPage:
    url: str
    title: str
    rj_number: Optional[str]
    audio_urls: list[str]
    image_url: Optional[str]
    description: str = ""
    chapters: list[Chapter] = field(default_factory=list)
```

### 4.4 页面解析策略

**音频提取（仅主播放器，过滤广告）：**

1. `.cleanPlayer source` — 主视频播放器的 source 标签（HLS m3u8 或直接媒体）
2. `.audio_main source` — 音频播放器的 source 标签
3. `.cleanPlayer audio[src], .cleanPlayer video[src]` — 直接 src 属性
4. 正则扫描原始 HTML 中的 m3u8/mp3/m4a URL（降级方案）
5. `<a>` 链接到音频文件（最终降级）

**过滤规则：**
- 跳过 `blob:` URL（JS 播放器生成的临时 URL）
- 不提取广告容器（`.video-thumb-wrapper`、`.exo-native-widget-item`、`.abVRI0ae`、`.exo_wrapper`）

**章节提取：**

从 `td.chapter_list.start_time` / `td.chapter_list.chapter_title` 表格结构提取：
```python
for td_time in soup.select("td.chapter_list.start_time"):
    time_text = td_time.get_text(strip=True)
    row = td_time.parent
    title_td = row.select_one("td.chapter_list.chapter_title")
    ch_title = title_td.get_text(strip=True)
```

**封面图提取策略（优先级从高到低）：**

1. `img.fotorama__img` 画廊（倒数第二张通常是主封面）
2. `img.lazy` 懒加载图片（过滤 logo/avatar）
3. `meta[property="og:image"]` meta 标签

### 4.5 下载决策树

```
download_audio(url, dest)
  │
  ├── url 以 .m3u8 结尾？─── 否 ──→ download_file() [httpx 流式, ~3 MB/s]
  │
  └── 是 ──→ download_hls()
              │
              ├── 找到 N_m3u8DL-RE？─── 是 ──→ _download_hls_nm3u8dl() [~5.6 MB/s]
              │                                ├── bin/ 目录
              │                                ├── 系统 PATH
              │                                └── 自动下载安装
              │
              └── 未找到 ──→ _download_hls_python() [~0.45 MB/s]
                              ├── 16线程 httpx 并行分段
                              └── ffmpeg concat 合并
```

---

## 5. 关键技术细节

### 5.1 Cloudflare 绕过

**问题**：japaneseasmr.com 使用 Cloudflare JS Challenge，直接 HTTP 请求返回 403。

**解决方案**：FlareSolverr（Docker 容器，运行无头浏览器）

```python
# parser.py 中的实现
def _fetch_via_flaresolverr(url: str, timeout: float = 60.0) -> str:
    r = httpx.post("http://localhost:8191/v1", json={
        "cmd": "request.get",
        "url": url,
        "maxTimeout": int(timeout * 1000),
    }, timeout=timeout + 30)
    data = r.json()
    if data.get("status") == "ok":
        return data["solution"]["response"]
    return ""
```

**降级策略**：先尝试直接请求，失败后回退到 FlareSolverr。

### 5.2 N_m3u8DL-RE 自动安装

**问题**：首次下载时 N_m3u8DL-RE 不存在，为什么？

**原因**：项目采用"懒加载"策略——N_m3u8DL-RE 不随 pip 包安装，而是在首次需要时自动从 GitHub 下载。这样做是因为：
1. N_m3u8DL-RE 是平台相关的二进制文件（Linux/macOS/Windows × x64/arm64）
2. 18MB 的体积不适合打包进 Python 包
3. 用户可能已经有系统安装的版本

**安装流程**（`bootstrap.py`）：
1. `get_nm3u8dl_path()` 检查 `bin/N_m3u8DL-RE` 是否存在
2. `shutil.which("N_m3u8DL-RE")` 检查系统 PATH
3. 如果都没有，调用 `ensure_nm3u8dl()` 从 GitHub 下载
4. 下载后设置可执行权限

### 5.3 DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1

**问题**：N_m3u8DL-RE 是 .NET 应用，在缺少 libicu 的 Linux 环境下报错。

**解决**：在 subprocess 中设置环境变量：

```python
env = {**os.environ, "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1"}
subprocess.run(cmd, env=env)
```

这会让 .NET 使用内置的全球化数据而非系统 libicu，牺牲部分 locale 功能但保证运行。

### 5.4 音频分割（按章节）

**japanese-asmr-parser 内置方案**（从页面提取章节）：

```python
# cli.py 中的 split_by_chapters()
# 使用 ffmpeg 切割，输出为 MP3（VBR ~190kbps）
cmd = [
    "ffmpeg", "-y",
    "-i", input_file,
    "-ss", str(start),
    "-t", str(duration),
    "-acodec", "libmp3lame", "-q:a", "2",
    "-avoid_negative_ts", "make_zero",
    filepath,
]
```

**asmr 项目方案**（从 DLSite 简介提取章节）：

```python
# audio_splitter.py 中的 split_mp3()
# 使用 ffmpeg -acodec copy（无重编码，更快）
cmd = [
    "ffmpeg", "-y",
    "-i", input_file,
    "-ss", str(start),
    "-t", str(duration),
    "-acodec", "copy",
    "-avoid_negative_ts", "make_zero",
    output_file,
]
```

### 5.5 DLSite 代理

dlsite.py 使用代理前缀来访问 DLSite：

```python
DLSITE_PROXY_PREFIX = "https://dlsite-china.map987.dpdns.org/"
```

如果 DLSite 无法直连，会自动拼接代理前缀。

---

## 6. 问题排查

### 6.1 Cloudflare 403 错误

```
httpx.HTTPStatusError: 403 Forbidden
```

**解决**：确保 FlareSolverr 正在运行：

```bash
docker ps | grep flaresolverr
# 如果没运行：
docker start flaresolverr
# 或重新创建：
docker run -d --name flaresolverr -p 8191:8191 --restart unless-stopped ghcr.io/flaresolverr/flaresolverr:latest
```

### 6.2 N_m3u8DL-RE 找不到 / libicu 错误

```
Fatal error. System.TypeInitializationException: The type initializer for 'System.Globalization.CultureInfo' threw an exception.
```

**解决**：设置环境变量 `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1`。项目中已内置此设置。

### 6.3 ffmpeg 未安装

```
FileNotFoundError: ffmpeg not found
```

**解决**：

```bash
sudo apt-get install -y ffmpeg
```

### 6.4 下载到广告音频

**原因**：页面 HTML 中包含广告容器的 `<source>` 标签。

**解决**：项目已改为仅从 `.cleanPlayer` 和 `.audio_main` 提取音频，过滤 `blob:` URL。

### 6.5 DLSite 无法访问

**解决**：配置代理前缀（`dlsite.py` 中的 `DLSITE_PROXY_PREFIX`），或使用 VPN。

---

## 7. 母项目集成

### 7.1 pipeline.py 工作流程

```python
# pipeline.py 完整流程
def main():
    # Step 1: 从 japaneseasmr.com 下载音频
    downloaded, rj, page = download_audio(url, audio_dir)

    # Step 2: 从 DLSite 获取元数据
    meta = fetch_metadata(rj)

    # Step 3: AI 提取章节时长
    chapters_data = extract_chapters(description, api_key=api_key, model=model)

    # Step 4: 按章节分割音频
    split_mp3(audio_file, durations, output_dir)
```

### 7.2 两种章节来源

| 来源 | 实现位置 | 数据格式 | 可靠性 |
|------|---------|---------|--------|
| japaneseasmr.com 页面 | `parser.py` 的 `Chapter` | `start_time` + `title` | 高（页面内置） |
| DLSite 简介 + AI | `duration_parser.py` | `duration` + `title` | 中（依赖 AI 解析） |

japanese-asmr-parser 的 `--split` 使用页面内置章节；pipeline.py 使用 DLSite + AI 提取。

---

## 8. Web 智能分割界面（已实现）

### 8.1 概述

Web 界面位于 `/workspace/test/japanese-asmr-parser/web/`，基于 Flask 构建。

**启动方式**：

```bash
cd /workspace/test/japanese-asmr-parser/web
source .venv/bin/activate
python app.py
# 打开 http://localhost:5000
```

**功能**：

1. **自动扫描**：扫描 `downloads/` 下的音频文件，显示 RJ 号、标题、大小、状态
2. **三种提取模式**：
   - **正则提取**：粘贴 Track 列表，正则匹配 `Track00_标题 (02:51)` 格式
   - **AI 提取**：粘贴 DLSite 作品简介，AI 自动提取章节 + 翻译（需 API Key）
   - **手动输入**：每行一个时长，如 `3:01` 或 `3:01 标题`
3. **分割**：提取后一键分割，自动命名输出文件
4. **去重保护**：已分割的文件不再显示处理按钮，需先删除旧输出才可重新处理
5. **元数据保存**：分割时自动生成 `.meta.json`

### 8.2 项目结构

```
web/
├── app.py              # Flask 后端
├── .venv/              # Python 虚拟环境
├── requirements.txt    # Web 依赖 (flask)
└── templates/
    └── index.html      # 单页前端（暗色主题）
```

### 8.3 API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/files` | 扫描并列出所有音频文件 |
| POST | `/api/extract` | 从文本提取章节（method: regex/ai/manual） |
| POST | `/api/split` | 启动后台分割任务 |
| GET | `/api/task/<id>` | 查询任务进度 |
| POST | `/api/delete-split` | 删除分割输出 + meta.json |
| POST | `/api/audio-info` | 获取音频时长（ffprobe） |

### 8.4 元数据存储规范

分割时自动保存 `.meta.json` 到音频文件旁：

```json
{
  "rj_number": "RJ01609913",
  "title": "已隐藏",
  "split_time": "2026-05-13T08:00:00",
  "durations": ["02:51", "23:09", "21:45"],
  "chapters": ["标题朗读", "已隐藏", "已隐藏"],
  "output_dir": "/path/to/RJ01609913_标题/",
  "output_files": ["001_Track00_标题朗读.m4a", "002_Track01_已隐藏.m4a"]
}
```

### 8.5 文件命名

- 下载的大文件：`RJ01609913_标题.m4a`
- 元数据：`RJ01609913_标题.meta.json`
- 分割输出文件夹：`RJ01609913_标题/`
  - `001_Track00_标题朗读.m4a`
  - `002_Track01_标题2.m4a`

### 8.6 多模块输入输出路径规范

```
/workspace/test/japanese-asmr-parser/downloads/
├── RJ01609913_标题.m4a              # 大音频文件（下载产物）
├── RJ01609913_标题.meta.json        # 元数据（标题+章节时长）
└── RJ01609913_标题/                 # 分割后的子音频（如有则已处理过）
    ├── 001_Track00_标题朗读.m4a
    ├── 001_Track01_已隐藏.m4a
    └── ...
```

**规则**：
- 存在 `RJ号_标题/` 文件夹且非空 = 已处理，Web 界面不再显示处理按钮
- `.meta.json` 存储元数据，供 Web 界面读取
- Web 界面显示 RJ 号 + 标题，更加可视化

### 8.7 DLSite 网络问题的替代方案

当前 `pipeline.py` 依赖 DLSite 获取元数据，但 DLSite 有网络问题不够灵活。

**Web 界面替代方案**（已实现）：
- 正则提取：粘贴 Track 列表直接匹配
- AI 提取：粘贴任意文本，AI 自动提取章节和翻译
- 手动输入：直接输入时长列表
- 不依赖 DLSite，更加灵活

---

## 9. 用户需求记录（一字不落）

以下是从项目开始至今所有用户消息的完整记录。

### 阶段一：japanese-asmr-parser 重构

> 模型修改为 xiaomi/mimo-v2-omni，然后就是git clone https://github.com/Map9876/japanese-asmr-parser 这个是网页解析到rj号然后下载mp3的项目，优化重构它

> 继续

> 下载这个 https://japaneseasmr.com/142155/的mp3音频观察下载速度

> 很好很好非常好问题是我需要下载

> 很好问题是我需要下载的是我给出的那个大的m3u8

> 直接使用开源项目yt-dlp m3u8dl-re等等进行啊问题是这些能有之前测试的httpx以及curl实现的3mb速度吗，开源项目能融合已有方法吗，当然如果直接就有相同速度那么直接使用即可

> 测试m3u8dl-re下载这m3u8的速度还是最好我需要3mb速度，要不然改语言

> 很好非常好，把我所有的从始至终说的话以及需求，一字不落写入文档，还有下载对比表格写入新文档，比如速度httpx，curl使用的模拟代码片段包含referer的等等。还有就是集成项目代码内需要会自动安装m3u8dl，根据系统平台也能相对应

### 阶段二：百度下载脚本

> 不要硬编码 bduss

> 我说过的所有话一字不落从始至终写入文档

> 敏感bttoken删除了吗

### 阶段三：工作空间清理

> /workspace/test删除这个的master分支

> 删除.git文件夹

> 查看该 /workspace/test文件夹MB大学

> 删除 /workspace/test文件夹内除了 /workspace/test/japanese-asmr-parser 和 /workspace/test/asmr外的所有文件和文件夹，不包括.开头文件和文件夹

> 重新查看大小

> 需要（确认调查隐藏文件夹大小）

> 需要（确认删除 .edgeone 28GB缓存）

### 阶段四：japaneseasmr.com 下载 + Cloudflare 绕过

> /workspace/test/japanese-asmr-parser下载 https://japaneseasmr.com/145442/

> 只需要下载 m3u8那个域名即可啊，不需要全部都下载下载，为啥会都下载，是html解析定位不精确吗

> https://cnb.cool/kfc60/test/-/git/raw/main/pipeline.py curl下载这个文件作为管线入口文件，先不用改代码，你了解就可以

### 阶段五：文档更新 + 未来规划

> 好的更新该项目文档 包括完整安装使用从零流程，包括你执行的python安装还有flare安装等等，后续咋安装，还有使用与更新技术报告，cd /workspace/test/japanese-asmr-parser && uv run python3 -c "..." 比如 # 下载 + 分割一步到位 japanese-asmr download https://japaneseasmr.com/145442/ --split # 对已下载文件分割 japanese-asmr split downloads/RJ01609913.m4a https://japaneseasmr.com/145442/ # 查看章节信息 japanese-asmr info https://japaneseasmr.com/145442/ 这种等等。还有就是m3u8dl会自己下载吗，为什么刚才一开始下载时候没有m3u8dl。需要包含完整思考上下文，因为当前ai对话快关闭了，我需要下一个ai可以做到等同于当前继续开发的效果。不写在 readme，写在dev文档，你可以看到 https://cnb.cool/kfc60/test/-/git/raw/main/pipeline.py其实是从dlsite网页html获取元数据包括时长，标题这俩文本，问题是该dlsite目前有网络问题所以不够灵活，我想的是我搭建一个web，复制其时间，或者时间＋标题，然后经由ai去提取后再调用分段代码，如果是这样的话那就需要一个多模块的输入输出文件路径规范，比如首先japaneseasmr下载的文件 ，比如 /workspace/test/japanese-asmr-parser/downloads/RJ01609913.m4a，那么asmr项目里的web智能扫描仪就会扫描这个路径下的音频文件，用户填写时长文本后再ai提取时长调用分割到对应rj号文件夹路径下，当然如果其大音频已经有子音频文件夹了，就可能是之前处理过或者经由japaneseasmr的时长数据切割过了，此时网页上就不能再处理了 ，japaneseasmr下载的文件也可以顺带一个元数据储存好，比如标题＋分段时长none 或者具体时长以及标题，比如储存在音频储存文件夹内，这样网页上音频既显示 rj号也显示标题更加可视化，或者下载的大文件音频直接就是rj号＋标题.m4a这样更加简单粗暴。这是后续想要实现的目标，还有就是你把之前我多次说过的关于这个总的项目的多次话一字不落也写入文档里包括这次

### 阶段六：Web UI 完善 + Bug 修复

> 问题是下载的在 /workspace/test/downloads文件夹啊之前的是在 /workspace/test/japanese-asmr-parser/downloads 按理说/workspace/test/main.py只是入口啊为啥路径会改变，问题是这样那原来的web扫描系统还能扫描得到吗

> 下载这个 https://japaneseasmr.com/145442/ 的元数据，只需要元数据即可，因为他就是牛体验音频的链接只不过之前没有meta功能所以没有保存。然后下载完了之后，更新完整目前进度为文档报告，包括我的多个原话一字不落，然后push

> 不对我本来就是想push后把它当做储存库的

> RJ01609913这个下载压缩包是空的，另外一个倒是正常怎么回事

> 所以现在是两种方法都可以使用吗更加强壮，还有就是代码注释不用英文

> 网页 🔗📤长按应该有文字注释，就像ant design那一般，当然网页风格不变

> 批量下载这些解释栏跑到网页最上面还上面了被遮住了，注意电脑手机版都是

---

## 9. Web UI Bug 修复与技术说明

### 9.1 下载路径不一致问题

**现象**：`main.py` 作为 CLI 入口时，`DOWNLOADS_DIR` 被设为 `test/downloads/`，但 Web 扫描器在 `japanese-asmr-parser/downloads/` 查找，导致 Web 页面看不到已下载的文件。

**根因**：`main.py` 中的路径硬编码与 `web/app.py` 不一致。

**修复**：统一 `main.py` 和 `web/app.py` 的 `DOWNLOADS_DIR` 和 `SUBTITLES_DIR`，都指向 `japanese-asmr-parser/downloads/` 和 `japanese-asmr-parser/subtitles/`。

### 9.2 RJ01609913 压缩包下载为空

**现象**：RJ01609913（已隐藏）的 zip 下载是空包，而 RJ01594288 正常。

**根因分析**：
- RJ01609913 的分割目录名是 `已隐藏`（日文标题），不包含 `RJ01609913` 字符串
- zip 下载逻辑在 `app.py` 三处（`_create_download_zip`、`_stream_download_zip`、`download_zip` 路由）使用 `rj in d.name` 按目录名匹配 RJ 号
- 匹配失败 → 找不到分割目录 → 空包

**修复方案**：新增 `_find_split_dir_by_rj()` 辅助函数，双重匹配：

```python
def _find_split_dir_by_rj(rj: str, parent: Path) -> str | None:
    """通过 RJ 号查找分割目录，支持两种方式：
    1) 目录名包含 RJ 号
    2) 通过 .meta.json 反查 RJ 号（文件名不含 RJ 号的情况）
    """
    # 方式1: 目录名包含 RJ 号
    for d in parent.iterdir():
        if d.is_dir() and rj in d.name and any(d.iterdir()):
            return str(d)
    # 方式2: 通过 meta.json 反查
    for f in parent.iterdir():
        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
            meta = _read_meta(f.stem, parent)
            if meta and meta.get("rj_number") == rj:
                split_dir = _find_split_dir(f.stem, rj, parent)
                if split_dir:
                    return split_dir
    return None
```

替换三处 `rj in d.name` 搜索逻辑为 `_find_split_dir_by_rj()` 调用。

**验证**：修复后 RJ01609913 的 zip 包含 **38 个文件**（14 mp3 + 24 字幕），324MB。

### 9.3 Meta.json 文件名不匹配

**现象**：Web 扫描器找不到 RJ01609913 的 meta 信息。

**根因**：meta 文件名为 `RJ01609913.0.meta.json`（编号格式），但对应 m4a 的 stem 是日文标题，两者不匹配。

**修复**：复制 meta 文件并重命名为与 m4a 文件 stem 一致的文件名，如 `已隐藏`。

### 9.4 Tooltip 被遮挡问题

**现象**：批量下载等按钮的 tooltip 弹出后跑到页面最上面被遮住，电脑和手机版都有。

**根因**：
1. Header 按钮在页面最顶部，tooltip 默认向上弹出，被浏览器视口边界裁剪
2. 文件列表按钮在 `.file-list`（`overflow-y: auto`）内，纯 CSS `::before`/`::after` 伪元素 tooltip 被 `overflow: hidden` 裁剪

**修复**：将纯 CSS tooltip 改为 JS 定位方案：
- 创建 `.tooltip-popup` 实体元素，`position: fixed`，`z-index: 9999`，挂载到 `<body>`
- 通过事件委托（`mouseenter`/`mouseleave`/`focus`/`blur`）动态定位
- 自动检测上下空间：默认向上弹出，上方不足时自动向下；`data-tooltip-below` 属性优先向下
- 300ms 延迟显示避免快速划过闪烁
- 左右溢出自动修正，上下边界兜底

### 9.5 代码注释中文化

**修复**：将 `web/app.py` 中所有英文注释和 docstring 转为中文。

---

## 10. 已修复 Bug 汇总（完整版）

| # | Bug | 根因 | 修复 | 影响版本 |
|---|-----|------|------|---------|
| 1 | 图片返回 `data:` 占位符 URL | `img.lazy` src 默认为 data URI | 过滤 `data:` 开头的 src | 早期 |
| 2 | 图片返回网站 logo | 未排除 logo/avatar 元素 | 添加 `skip_classes` 集合 + "logo" 关键字 | 早期 |
| 3 | 142155 页面找不到音频 | 页面使用 HLS (.m3u8) 非直接 mp3 | 添加选择器 + regex fallback | 早期 |
| 4 | ffmpeg 下载 HLS 403 | 未携带 Referer | 添加 `-headers "Referer: ..."` | 早期 |
| 5 | httpx SSL 错误 | 服务器证书问题 | `verify=False` | 早期 |
| 6 | 临时文件提前删除 | `tempfile.TemporaryDirectory` 在 merge 前清理 | 持久 temp dir + `finally` 清理 | 早期 |
| 7 | Python HLS 下载慢 | 每分段创建新 httpx.Client | 每线程一个持久连接 `_worker_batch()` | 早期 |
| 8 | 下载路径不一致 | `main.py` 和 `web/app.py` 的 DOWNLOADS_DIR 不同 | 统一指向 `japanese-asmr-parser/downloads/` | v1.0 |
| 9 | RJ01609913 zip 为空 | `rj in d.name` 匹配不到日文目录名 | 新增 `_find_split_dir_by_rj()` 双重匹配 | v1.0 |
| 10 | Meta.json 文件名不匹配 | meta 文件名与 m4a stem 不一致 | 复制 meta 文件匹配 m4a stem | v1.0 |
| 11 | Tooltip 被遮挡 | 纯 CSS tooltip 被 overflow/视口裁剪 | JS 定位 + fixed + 空间检测 | v1.0 |
| 12 | 代码注释英文 | 用户要求中文注释 | 全部转中文 | v1.0 |
