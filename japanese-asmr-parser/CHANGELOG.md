# Japanese ASMR Parser - 更新日志

## 2026-05-13 字幕系统 + AI提取调试 + SSE修复

### 新增功能：字幕/歌词系统

**后端 (`app.py`)**

| 路由 | 方法 | 说明 |
|------|------|------|
| `/api/upload-subtitles` | POST | 上传字幕zip，智能提取并按RJ号保存 |
| `/api/subtitles/<rj_number>` | GET | 获取指定RJ号的字幕列表及匹配状态 |
| `/api/translate-subtitles` | POST | AI翻译字幕文件名（日文→中文）并自动重命名 |
| `/api/rename-subtitles` | POST | 手动重命名字幕文件 |
| `/api/download-zip` | GET | 流式下载RJ音频+字幕zip包（支持Content-Length进度） |
| `/api/download-zip-info` | GET | 获取下载zip的大小/文件信息（不实际下载） |
| `/api/delete-subtitles` | POST | 删除指定RJ号的字幕 |
| `/subtitles/<path:filename>` | GET | 静态提供字幕文件（供播放器加载） |
| `/mitm.html` | GET | StreamSaver.js MITM页 |

新增辅助函数：
- `_extract_rj_from_path()` — 从路径提取RJ号
- `_smart_extract_subtitles_from_zip()` — 智能解析zip，支持嵌套目录/Shift-JIS编码
- `_save_subtitles()` — 保存到 `subtitles/RJ号/` 目录
- `_get_subtitles_for_rj()` — 获取RJ字幕列表
- `_match_subtitles_to_audio()` — 精确/模糊匹配字幕到音频文件
- `_translate_subtitle_titles()` — AI翻译字幕文件名并重命名

`scan_downloads()` 新增字段：`has_subtitles`, `subtitle_count`

**前端 (`index.html`)**

- StreamSaver.js 集成（CDN `streamsaver@2.0.6`），支持大文件流式下载+进度条
- 字幕上传弹窗（拖拽/点击选择zip）
- 文件列表显示字幕徽章：`字幕(N)` 蓝色标签
- 详情面板字幕区：匹配表、翻译、删除
- 批量下载按钮：按RJ顺序下载音频+字幕zip
- AI翻译字幕文件名：支持 CNB/OpenRouter API切换

### 修复：SSE流式响应UTF-8编码问题

**问题**：`_call_ai_stream()` 使用 `resp.iter_lines(decode_unicode=True)` 时，UTF-8多字节字符被拆分到不同chunk，导致：
- 中文/日文乱码
- JSON解析失败（`Unterminated string`）
- AI返回空结果（实际有内容但被截断）

**修复**：改用 `resp.iter_content(chunk_size=4096)` + 手动按 `\n\n` 分割SSE事件，字节级别拼接避免字符截断。

### 修复：AI content_filter 错误处理

**问题**：CNB AI (glm-5.1) 对ASMR简介文本触发 `content_filter`，但之前：
- SSE乱码导致无法读取AI返回的拒绝消息
- `extract_chapters()` 静默返回空结果，前端无提示

**修复**：
- `_call_ai_stream()` 正确解析 `finish_reason=content_filter`，抛出 `ValueError`
- `extract_chapters()` 中 `ValueError` 向上抛出给前端
- 前端错误提示从 `alert()` 改为内联红色卡片，content_filter时显示降级建议（正则提取/换模型/精简文本）
- AI配置区添加过滤警告提示

### 日志改进

**`app.py`**：
- `/api/extract` 路由添加请求参数日志（method/api_type/model/text长度）
- 响应日志（language/chapters数/note）

**`duration_parser.py`**：
- `_call_ai_stream()` 添加详细日志：URL、模型、HTTP状态、SSE事件数、finish_reason、内容长度
- 解析异常行打印
- `content_filter` 时明确提示

---

## 2026-05-13 之前（初始版本）

### 核心功能

- 文件列表扫描（`/api/files`）
- 音频分割（正则/AI/手动三种提取方式）
- 后台分割任务+轮询进度
- 音频信息获取（时长等）
- 分割结果删除

### AI集成

- `duration_parser.py`：`extract_chapters()` 调用AI提取章节+翻译
- `extract_chapters_dry()`：纯正则提取（无需AI）
- CNB AI IDE API 支持（流式SSE）
- OpenRouter API 支持
- `_resolve_api_config()`：根据api_type自动解析配置

### 文件结构

```
test/japanese-asmr-parser/
├── web/
│   ├── app.py                    # Flask后端主程序
│   ├── templates/
│   │   └── index.html            # 前端单页应用
│   └── .venv/                    # Python虚拟环境
├── downloads/                    # 音频文件目录
├── subtitles/                    # 字幕文件目录（新增）
│   └── RJ号/
│       └── *.lrc / *.vtt / *.srt / *.ass
└── CHANGELOG.md

test/asmr/
├── duration_parser.py            # AI提取+翻译核心模块
├── rj_extractor.py               # RJ号提取
└── AsmrUtils/
    ├── deal_long_lrc.py           # LRC处理
    ├── before_trans.py            # 翻译前处理
    └── after_trans.py             # 翻译后处理
```
