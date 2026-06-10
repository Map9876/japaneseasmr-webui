# ASMR Toolkit

这样挺好的，因为我本来就想这样集成项目，发布环境下，我需要用户一键命令即可使用安装，我想实现的就是openlist那种或者说autobangumi那种开源项目一样，既大型又复杂，多文件夹但是又富有条理，容易热插拔，比如openlist更新一个来源作为储存服务器，应该只需要在对应文件夹添加代码即可，或者说大型项目都是这样的。如果以 /workspace/test作为母文件夹发布到发布环境，用户怎么一键安装环境以及启动，大概是只启动main.py即可在网页或者 curl api https://japaneseasmr.com/145414/ 这样方便即可实现下载切割功能吧，当然后续进一步开发，main.py也可以作为分离前后端 ，ts文件等等，毕竟大型项目的入口文件一般不会是一个包含html和api的flask代码吧，当然可以暂时先这样。我需要所需运行的命令，包含基础安装python或者pip然等等的一键命令，可以多行在一个代码片段中也可以直接 &&链接

---

## 一键安装 + 启动

**Debian/Ubuntu 环境（全新机器）：**

```bash
# 1. 安装系统依赖 (Python3 + ffmpeg)
apt-get update && apt-get install -y python3 python3-pip ffmpeg

# 2. 安装 Python 依赖
cd /workspace/test
pip3 install --break-system-packages -r requirements.txt

# 3. 启动
python3 main.py
```

**已有 Python3 的环境（更简洁）：**

```bash
cd /workspace/test && pip3 install -r requirements.txt && python3 main.py
```

**三行合一：**

```bash
apt-get update && apt-get install -y python3 python3-pip ffmpeg && cd /workspace/test && pip3 install --break-system-packages -r requirements.txt && python3 main.py
```

---

## 使用方式

| 方式 | 命令 |
|------|------|
| **Web UI** | `python3 main.py` → 浏览器打开 `http://localhost:5000` |
| **API 下载** | `curl -X POST http://localhost:5000/api/download-full -H "Content-Type: application/json" -d '{"url":"https://japaneseasmr.com/145414","split":true}'` |
| **CLI 下载** | `python3 main.py download https://japaneseasmr.com/145414` |
| **CLI 信息** | `python3 main.py info https://japaneseasmr.com/145414` |
| **指定端口** | `python3 main.py --port 8080` |

---

## 项目架构

```
test/
├── main.py                  ← 唯一入口（Web + CLI + API）
├── requirements.txt         ← 统一依赖
├── readme.md                ← 本文件
├── asmr/                    ← 热插拔：元数据+AI+分割模块
│   ├── dlsite.py
│   ├── duration_parser.py
│   ├── audio_splitter.py
│   └── rj_extractor.py
├── japanese-asmr-parser/    ← 热插拔：下载器模块
│   ├── src/japanese_asmr/   ← Python 包
│   │   ├── parser.py        ← 页面解析（标题/RJ号/m3u8/章节）
│   │   ├── downloader.py    ← HLS下载（N_m3u8DL-RE + Python fallback）
│   │   └── cli.py           ← CLI 分割+元数据保存
│   ├── web/                 ← Web UI（Flask 模板+静态资源）
│   │   ├── app.py           ← Flask 主程序
│   │   └── templates/       ← HTML 模板
│   └── downloads/           ← 下载输出目录（Web 扫描路径）
└── asmr-toolkit → asmr/     ← 符号链接（兼容旧模块引用）
```

后续扩展存储源，只需在对应目录添加模块代码，`main.py` 中注册新路由即可——无需改动现有结构。

---

## 当前进度报告

### 已完成功能

1. **统一入口 `main.py`**
   - Web 模式（默认）：启动 Flask 服务，提供 Web UI + REST API
   - CLI 模式：`download`（下载+分割）、`info`（查看信息）
   - 支持指定端口 `--port`、监听地址 `--host`

2. **下载功能**
   - 解析 japaneseasmr.com 页面，提取 m3u8 链接、章节信息
   - HLS 下载：优先使用 N_m3u8DL-RE（16线程），回退到 Python httpx
   - 自动转码 m4a（ffmpeg）

3. **分割功能**
   - 按章节时间戳自动分割音频
   - 保存 .meta.json 元数据（RJ号、标题、CV、章节列表、描述等）
   - 分割后自动生成 zip 打包下载

4. **Web UI**
   - 文件列表：显示已下载音频、元数据、分割状态
   - 详情面板：封面图、章节列表、字幕、下载按钮
   - API 下载：`/api/download-full` 一键下载+分割
   - 移动端响应式适配

5. **热插拔架构**
   - `asmr/` 模块：元数据解析、AI 功能、音频分割
   - `japanese-asmr-parser/` 模块：页面解析、HLS 下载、CLI 分割
   - 新增存储源只需添加目录+注册路由

6. **零环境一键部署验证**
   - 从纯净 Debian 环境测试通过
   - 三行命令完成全部安装+启动

7. **元数据补全**
   - 为已有下载补全 .meta.json（如 已隐藏 RJ01609913）
   - Web 扫描自动关联元数据

### 已下载作品

| RJ号 | 标题 | 状态 |
|------|------|------|
| RJ01594288 | 已隐藏 | ✅ 已下载+分割+元数据 |
| RJ01609913 | 已隐藏 | ✅ 已下载+分割+元数据（补全） |

### 已知问题 & 待改进

- 下载路径统一为 `japanese-asmr-parser/downloads/`（与 Web 扫描路径一致）
- N_m3u8DL-RE 偶尔卡死，需 Python fallback 兜底
- 大型项目后续可拆分前后端（FastAPI/TS）
- 元数据文件名需匹配 m4a 文件 stem（如文件名不含 RJ 号，需复制 meta 文件）
