# japanese-asmr-parser 开发记录

## 用户需求记录（一字不落）

### 需求 1
> 模型修改为 xiaomi/mimo-v2-omni，然后就是git clone https://github.com/Map9876/japanese-asmr-parser 这个是网页解析到rj号然后下载mp3的项目，优化重构它

### 需求 2
> 继续

### 需求 3
> 下载这个 https://japaneseasmr.com/142155/的mp3音频观察下载速度

### 需求 4
> 很好很好非常好问题是我需要下载

### 需求 5
> 很好问题是我需要下载的是我给出的那个大的m3u8

### 需求 6
> 直接使用开源项目yt-dlp m3u8dl-re等等进行啊问题是这些能有之前测试的httpx以及curl实现的3mb速度吗，开源项目能融合已有方法吗，当然如果直接就有相同速度那么直接使用即可

### 需求 7
> 测试m3u8dl-re下载这m3u8的速度还是最好我需要3mb速度，要不然改语言

### 需求 8
> 很好非常好，把我所有的从始至终说的话以及需求，一字不落写入文档，还有下载对比表格写入新文档，比如速度httpx，curl使用的模拟代码片段包含referer的等等。还有就是集成项目代码内需要会自动安装m3u8dl，根据系统平台也能相对应

---

## 需求解析与实现路径

| 需求 | 核心目标 | 实现方案 |
|------|---------|---------|
| 1 | 模型切换 + 项目重构 | 修改 test_flow.py；完全重写 japanese-asmr-parser 四个核心模块 |
| 2 | 继续重构 | 完善 image 提取、HLS 支持 |
| 3 | 测试下载速度 | httpx 流式下载 + 实时 MB/s 显示 |
| 4-5 | 下载大 m3u8 文件 | 实现并行 HLS 下载器（16线程 + ffmpeg 合并）|
| 6 | 评估开源工具速度 | 测试 yt-dlp、ffmpeg；发现均慢于预期 |
| 7 | 测试 N_m3u8DL-RE 速度 | 安装并测试，达到 **5.60 MB/s** |
| 8 | 文档 + 自动安装 + 跨平台 | 本文档 + bootstrap.py 自动下载二进制 |

---

## 项目重构详情

### 原始项目问题（https://github.com/Map9876/japanese-asmr-parser）

- **依赖过时**: 使用已废弃的 `requests-html`（基于 pyppeteer/chromium）
- **安全漏洞**: 使用 `shell=True` 执行子进程，存在命令注入风险
- **无错误处理**: 任意异常直接崩溃
- **功能缺失**: 无法提取 RJ 号、无法提取封面图
- **HLS 不支持**: 仅能下载直接 mp3 链接

### 重构后架构

```
japanese-asmr-parser/
├── bin/
│   └── N_m3u8DL-RE          # 自动下载的 HLS 高速下载器
├── src/japanese_asmr/
│   ├── __init__.py           # 版本号 v1.0.0
│   ├── parser.py             # 页面解析（httpx + BeautifulSoup4）
│   ├── downloader.py         # 下载器（N_m3u8DL-RE 优先，Python 回退）
│   ├── bootstrap.py          # 跨平台自动安装 N_m3u8DL-RE
│   ├── cli.py                # Click CLI（info/rj/download/setup）
│   └── exceptions.py         # 自定义异常
├── setup.cfg
└── requirements.txt
```

### 依赖变更

```
# 旧依赖
requests, requests-html, pyppeteer, beautifulsoup4

# 新依赖
httpx, beautifulsoup4, click
# N_m3u8DL-RE 二进制由 bootstrap.py 自动管理
```

---

## 下载速度对比测试

### 测试环境

- **目标**: `https://japaneseasmr.com/142155/`
- **m3u8 URL**: `https://v.weeab0o.xyz/RJ01525051.m3u8`
- **内容**: 1895 个 .ts 分段，每段 ~128KB，总时长 ~5h15m，总大小 ~300MB
- **服务器**: 需要 Referer: `https://japaneseasmr.com/`，否则 403

### 速度对比总表

| 下载方案 | 语言/工具 | 模式 | 速度 | 相对倍率 | 300MB 预估时间 |
|---------|----------|------|------|---------|-------------|
| **N_m3u8DL-RE** | **C#/.NET** | 16线程并行分段 | **5.60 MB/s** | **1.0x (基准)** | **~54s** |
| curl | C | 直接 mp3 流式 | 3.39 MB/s | 0.61x | ~88s |
| httpx (优化后) | Python | 直接 mp3 流式 | 2.76 MB/s | 0.49x | ~109s |
| httpx 并行 | Python | 16线程分段下载 | 0.45 MB/s | 0.08x | ~11min |
| yt-dlp | Python | 分段下载 | 0.15 MB/s | 0.03x | ~33min |
| ffmpeg | C | 单线程分段下载 | 0.08 MB/s | 0.01x | ~62min |

### 结论

- **HLS 直接文件下载**（curl/httpx 对 mp3）：可达 2.76-3.39 MB/s，受 TCP 窗口加速
- **HLS 分段下载**（小文件并行）：Python 受限于每请求 TLS 握手开销，速度骤降至 0.45 MB/s
- **N_m3u8DL-RE**：C# HttpClient 并发效率极高，16线程达 **5.60 MB/s**，为最佳方案

---

## 各方案代码片段与用法

### 1. httpx 直接下载 mp3（含 Referer）

```python
import httpx

headers = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/110.0",
    "Accept": "audio/webm,audio/ogg,audio/wav,audio/*;q=0.9,application/ogg;q=0.7,video/*;q=0.6,*/*;q=0.5",
    "Accept-Encoding": "identity",
    "Range": "bytes=0-",
    "Connection": "keep-alive",
    "Referer": "https://japaneseasmr.com/",
}

with httpx.Client(headers=headers, follow_redirects=True, verify=False) as client:
    with client.stream("GET", url) as resp:
        with open("output.mp3", "wb") as f:
            for chunk in resp.iter_bytes(chunk_size=131072):  # 128KB chunks
                f.write(chunk)
```

**关键优化点**: `Accept-Encoding: identity`（禁用压缩）、`verify=False`（跳过SSL验证）、128KB chunk。

### 2. curl 下载（含 Referer）

```bash
curl -H "Referer: https://japaneseasmr.com/" \
     -H "User-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/110.0" \
     -H "Accept-Encoding: identity" \
     -o output.mp3 \
     "https://example.com/audio.mp3"
```

### 3. N_m3u8DL-RE 下载 HLS（含 Referer）

```bash
N_m3u8DL-RE "https://v.weeab0o.xyz/RJ01525051.m3u8" \
    --save-dir ./downloads \
    --save-name RJ01525051 \
    --thread-count 16 \
    -H "Referer: https://japaneseasmr.com/" \
    -H "User-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/110.0"
```

### 4. ffmpeg 下载 HLS（慢，不推荐）

```bash
ffmpeg -headers "Referer: https://japaneseasmr.com/" \
       -i "https://v.weeab0o.xyz/RJ01525051.m3u8" \
       -c copy output.m4a
```

### 5. yt-dlp 下载 HLS（慢，不推荐）

```bash
yt-dlp --referer "https://japaneseasmr.com/" \
       -o "output.m4a" \
       "https://v.weeab0o.xyz/RJ01525051.m3u8"
```

### 6. Python 集成调用（项目内实际使用）

```python
from japanese_asmr.parser import parse_page
from japanese_asmr.downloader import download_audio, download_audio_files

# 解析页面，自动提取 m3u8/mp3 URL
page = parse_page("https://japaneseasmr.com/142155/")
# page.audio_urls = ["https://v.weeab0o.xyz/RJ01525051.m3u8"]

# 下载单个音频（自动检测 HLS 并使用 N_m3u8DL-RE）
download_audio(page.audio_urls[0], "output.m4a", desc="ASMR音频")

# 批量下载
download_audio_files(page.audio_urls, "./downloads", prefix=page.title)
```

### 7. CLI 用法

```bash
# 查看页面信息（不下载）
japanese-asmr info https://japaneseasmr.com/142155/

# 提取 RJ 号
japanese-asmr rj https://japaneseasmr.com/142155/

# 下载音频
japanese-asmr download https://japaneseasmr.com/142155/ -o ./downloads

# 仅下载音频（不渲染视频）
japanese-asmr download https://japaneseasmr.com/142155/ -o ./downloads --no-video

# 手动安装/更新 N_m3u8DL-RE
japanese-asmr setup
japanese-asmr setup --force
```

---

## 跨平台自动安装 (bootstrap.py)

### 支持平台

| 操作系统 | 架构 | Asset 匹配 |
|---------|------|-----------|
| Linux | x86_64/amd64 | `linux-x64` |
| Linux | aarch64/arm64 | `linux-arm64` |
| macOS | x86_64 | `osx-x64` |
| macOS | arm64 (Apple Silicon) | `osx-arm64` |
| Windows | AMD64/x64 | `win-x64` |
| Windows | ARM64 | `win-arm64` |

### 安装策略

1. 首次下载 HLS 时自动检测并下载 N_m3u8DL-RE
2. 二进制存放在项目 `bin/` 目录
3. 已安装则跳过（检查文件是否存在）
4. 不支持的平台自动回退到 Python 并行下载
5. 可通过 `japanese-asmr setup --force` 强制更新

### 下载来源

```
https://api.github.com/repos/nilaoda/N_m3u8DL-RE/releases/latest
```

---

## HLS 下载决策树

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

## 已修复的 Bug

| Bug | 原因 | 修复 |
|-----|------|------|
| 图片返回 `data:` 占位符 URL | `img.lazy` 的 src 默认为 data URI | 过滤 `data:` 开头的 src |
| 图片返回网站 logo | 未排除 logo/avatar 元素 | 添加 `skip_classes` 集合 + "logo" 关键字检查 |
| 142155 页面找不到音频 | 页面使用 HLS (.m3u8) 非直接 mp3 | 添加 `.cleanPlayer source` 选择器 + regex fallback |
| ffmpeg 下载 HLS 403 | 未携带 Referer | 添加 `-headers "Referer: ..."` |
| httpx SSL 错误 | 服务器证书问题 | 添加 `verify=False` |
| 临时文件提前删除 | `tempfile.TemporaryDirectory` 在 merge 前清理 | 改为持久 temp dir + `finally` 清理 |
| Python HLS 下载慢 | 每分段创建新 httpx.Client | 每线程一个持久连接 `_worker_batch()` |
