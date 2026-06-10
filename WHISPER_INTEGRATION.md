# Faster-Whisper + japanese-asmr 集成文档

## 概述

将 Faster-Whisper (ChickenRice 日转中模型) 集成到 japanese-asmr Web UI 中，实现：
- 下载 ASMR 音频后**自动触发** Whisper 翻译生成中文 VTT 字幕
- Web UI 上**手动触发** Whisper 翻译任意音频
- Web UI 上**显示中文歌词**（带时间戳）

## 架构

```
用户在 Web UI 输入 URL → 点击 "一键下载+分割"
    |
    v
_do_full_download() 后台线程
    |
    +-- Step 1: 解析页面 (parser.parse_page)
    +-- Step 2: 下载音频 (downloader.download_audio_files)
    +-- Step 3: 按章节分割 (cli.split_by_chapters)
    +-- Step 4: 保存元数据 (cli._save_meta)
    +-- Step 5: [NEW] 自动触发 Whisper 翻译
            |
            v
        _do_whisper_translate() 后台线程
            |
            +-- subprocess: python infer.py
            |     --model_name_or_path models/whisper-large-v2-translate-zh-v0.2-st-ct2
            |     --device cuda --sub_formats vtt --output_dir subtitles/{RJ}/
            |     {audio_file}
            |
            v
        生成 subtitles/{RJ}/{audio_name}.vtt
            |
            v
        Web UI 轮询 /api/task/{id} → 显示翻译进度
        Web UI 加载 /api/subtitles/{RJ} → 显示字幕列表
        Web UI 解析 VTT → 显示中文歌词面板
```

## 修改的文件

### 1. `japanese-asmr-parser/web/app.py`

#### 新增常量

```python
CHICKENRICE_DIR = "/workspace/Faster-Whisper-TransWithAI-ChickenRice"
CHICKENRICE_MODEL = os.path.join(CHICKENRICE_DIR, "models/whisper-large-v2-translate-zh-v0.2-st-ct2")
```

#### 新增函数: `_do_whisper_translate()`

后台线程函数，调用 Faster-Whisper 生成中文 VTT 字幕。

```python
def _do_whisper_translate(task_id: str, audio_path: str, rj_number: str):
    """后台线程: 用 Faster-Whisper (ChickenRice) 生成中文 VTT 字幕。"""
    # 1. 创建输出目录: subtitles/{RJ}/
    # 2. 构建命令: python infer.py --model ... --device cuda --sub_formats vtt --output_dir ... <audio>
    # 3. 设置 LD_LIBRARY_PATH=/opt/conda311/lib (ctranslate2 CUDA 兼容)
    # 4. subprocess.run() 执行，超时 3600 秒
    # 5. 检查输出目录中的 .vtt 文件
    # 6. 更新 task 状态
```

#### 新增 API: `POST /api/translate-whisper`

手动触发 Whisper 翻译的 HTTP 端点。

```python
@app.route("/api/translate-whisper", methods=["POST"])
def api_translate_whisper():
    """手动触发 Whisper 翻译。"""
    # 请求体: {"file_path": "/path/to/audio.m4a", "rj_number": "RJ01474348"}
    # 返回: {"task_id": "whisper-xxxxxxxx", "status": "started"}
```

#### 修改函数: `_do_full_download()`

在步骤4（保存元数据）之后新增步骤5：自动触发 Whisper 翻译。

```python
# --- 步骤5: 自动触发 Whisper 翻译 ---
if page.rj_number:
    whisper_task_id = f"whisper-{uuid.uuid4().hex[:8]}"
    tasks[whisper_task_id] = {
        "id": whisper_task_id, "type": "whisper-translate",
        "status": "pending", "progress": "排队中...",
        "rj_number": page.rj_number, "created": datetime.now().isoformat(),
    }
    tasks[task_id]["whisper_task_id"] = whisper_task_id
    wthread = threading.Thread(
        target=_do_whisper_translate,
        args=(whisper_task_id, str(paths[0]), page.rj_number),
        daemon=True,
    )
    wthread.start()
```

### 2. `japanese-asmr-parser/web/templates/index.html`

#### 新增 API 调用

```javascript
async translateWhisper(data) {
    const r = await fetch('/api/translate-whisper', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(data)
    });
    return r.json();
},
```

#### 新增字幕区 Whisper 翻译按钮

在字幕文件区域顶部添加：

```html
<button class="btn btn-sm btn-primary" onclick="whisperTranslate('...','...')"
    data-tooltip="使用 Faster-Whisper 将日语音频翻译为中文字幕">
    🎙 Whisper翻译
</button>
```

#### 新增中文歌词面板

```javascript
async function loadLyrics(rjNumber) {
    // 1. 调用 /api/subtitles/{RJ} 获取字幕列表
    // 2. 找到 .vtt 文件
    // 3. fetch VTT 内容
    // 4. parseVTT() 解析时间戳和文本
    // 5. 渲染歌词面板（带时间戳，最大高度400px可滚动）
}

function parseVTT(text) {
    // 解析 VTT 格式，提取 {start: "HH:MM:SS", text: "中文歌词"} 数组
}
```

#### 新增翻译进度轮询

```javascript
async function whisperTranslate(filePath, rjNumber) {
    // 1. 调用 POST /api/translate-whisper
    // 2. pollWhisperTask() 每3秒轮询 /api/task/{id}
    // 3. 完成后自动刷新字幕列表和歌词面板
}
```

## 环境依赖

| 依赖 | 版本 | 说明 |
|------|------|------|
| Faster-Whisper | 1.2.1 | Whisper 推理引擎 |
| ctranslate2 | 4.8.0 | C++ 推理后端 |
| pyjson5 | 2.0.1 | JSON5 解析 |
| ffmpeg | 7.1.4 | 音频处理 |
| CUDA | 13.0 | GPU 驱动 |

### CUDA 兼容性修复

ctranslate2 需要 `libcublas.so.12`，但 Conda CUDA 13 只提供 `.so.13`：

```bash
ln -sf /opt/conda311/lib/libcublas.so.13 /opt/conda311/lib/libcublas.so.12
ln -sf /opt/conda311/lib/libcublasLt.so.13 /opt/conda311/lib/libcublasLt.so.12
ln -sf /opt/conda311/lib/libcudart.so.13 /opt/conda311/lib/libcudart.so.12
```

运行时需要设置 `LD_LIBRARY_PATH=/opt/conda311/lib`。

### 模型文件

```
/workspace/Faster-Whisper-TransWithAI-ChickenRice/models/
├── whisper-large-v2-translate-zh-v0.2-st-ct2/  # 海南鸡日转中模型 (~3GB)
│   ├── model.bin
│   ├── config.json
│   ├── tokenizer.json
│   ├── vocabulary.json
│   └── preprocessor_config.json
├── whisper-base/                                # 特征提取器配置
│   ├── config.json
│   ├── preprocessor_config.json
│   ├── tokenizer.json
│   └── vocab.json
├── whisper_vad.onnx                             # VAD 模型 (~114MB)
└── whisper_vad_metadata.json
```

## 文件输出

### 下载目录

```
japanese-asmr-parser/downloads/
├── RJ01474348.0.m4a                # 下载的完整音频
├── RJ01474348.0.meta.json          # 元数据
└── RJ01474348_作品标题/             # 分割后的 MP3
    ├── 001_Track00_プロローグ.mp3
    └── 002_Track01_本編.mp3
```

### 字幕目录

```
japanese-asmr-parser/subtitles/
└── RJ01474348/
    └── RJ01474348.0.vtt            # Whisper 生成的中文字幕
```

### VTT 字幕格式

```vtt
WEBVTT

00:00:02.020 --> 00:00:08.740
小朋友 谢谢你再次光临活动室

00:00:10.400 --> 00:00:13.360
抱紧

00:00:13.760 --> 00:00:27.920
啊 已经在让小茜陪在身边了
```

## API 端点汇总

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/download-full` | POST | 一键下载+分割+自动翻译 |
| `/api/translate-whisper` | POST | 手动触发 Whisper 翻译 |
| `/api/task/<task_id>` | GET | 查询任务状态（含翻译进度） |
| `/api/subtitles/<rj>` | GET | 获取字幕文件列表 |
| `/api/upload-subtitles` | POST | 上传字幕压缩包 |
| `/api/translate-subtitles` | POST | AI 翻译字幕文件名 |
| `/subtitles/<rj>/<file>` | GET | 下载字幕文件 |

## 性能参考

| 音频时长 | 翻译耗时 | 模型加载 | 显存占用 |
|----------|----------|----------|----------|
| 33 分钟 | ~14 分钟 | ~2 分钟（首次） | ~6 GB |
| 10 分钟 | ~5 分钟 | 已加载时秒级 | ~6 GB |

- 模型首次加载约2分钟，之后复用
- 使用 `bfloat16` 精度，GPU 推理
- VAD 检测到 72% 语音内容，跳过静音部分
