#!/usr/bin/env python3
"""
AI 章节提取 & 翻译模块
使用 AI（OpenRouter/OpenAI兼容API）从 ASMR 作品简介中提取各章节的时长和标题，
并判断语言，如果是日文则翻译为中文。

AI 调用方式与 /workspace/chat.py 一致。

用法:
  1. 先用 dlsite.py 获取作品简介
  2. 调用 extract_chapters(description) 获取章节列表
  3. 返回结构如: [{"index": 1, "title": "标题朗读", "duration": "02:51", "duration_sec": 171}, ...]
"""

import json
import os
import re
import requests

# --- API 配置 (与 chat.py 相同的调用方式) ---
DEFAULT_API_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_API_KEY = ""  # 请填入你的 API Key，或通过环境变量 OPENROUTER_API_KEY 设置
DEFAULT_MODEL = "xiaomi/mimo-v2-pro"
DEFAULT_EXTRA_HEADERS = '{"HTTP-Referer":"https://openclaw.ai","X-OpenRouter-Title":"ASMR-Toolkit"}'


def _resolve_api_config(api_type: str = "", api_url: str = "", api_key: str = "", model: str = "", extra_headers: str = "") -> tuple[str, str, str, str]:
    """根据 api_type 解析 API 配置，返回 (api_url, api_key, model, extra_headers)。

    支持的 api_type:
      - "cnb" / "cnb.cool": 使用 CNB AI IDE API
        endpoint: https://api.cnb.cool/{CNB_REPO_SLUG_LOWERCASE}/-/ai-ide/v2/chat/completions
        api_key:  从 CNB_TOKEN 环境变量获取
        model:    默认 glm-5.1
      - "" / "openrouter": 使用 OpenRouter API (默认)
    """
    api_type = (api_type or "").strip().lower()

    if api_type in ("cnb", "cnb.cool"):
        repo_slug = os.environ.get("CNB_REPO_SLUG_LOWERCASE", "")
        if not repo_slug:
            raise ValueError("api_type=cnb.cool 但未设置 CNB_REPO_SLUG_LOWERCASE 环境变量")
        url = f"https://api.cnb.cool/{repo_slug}/-/ai-ide/v2/chat/completions"
        key = api_key or os.environ.get("CNB_TOKEN", "")
        if not key:
            raise ValueError("api_type=cnb.cool 但未设置 CNB_TOKEN 环境变量")
        mdl = model or "glm-5.1"
        hdrs = extra_headers or "{}"
        return url, key, mdl, hdrs

    # 默认: openrouter
    url = api_url or DEFAULT_API_URL
    key = api_key or DEFAULT_API_KEY
    mdl = model or DEFAULT_MODEL
    hdrs = extra_headers or DEFAULT_EXTRA_HEADERS
    return url, key, mdl, hdrs

CHAPTER_PROMPT = """你是一个ASMR作品信息提取和翻译助手。请完成以下任务：

**任务1**：从作品简介中提取所有章节（Track）信息，包括每个章节的原始编号/序号、标题和时长。
**任务2**：判断简介整体语言。如果是日文，将每个章节标题翻译为中文。如果是中文，保留原标题即可。如果是混合语言，标题中的日文部分翻译为中文。

**提取规则**：
1. 章节编号保持原文格式，如 "Track00"、"Track01"、"Track11-2" 等
2. 标题提取原文中的章节标题
3. 时长提取括号中的时间，如 (02:51)、(23:09)、(12:51)
4. 只提取每节/每曲的时长，不要提取总时长（如"总收录时长"）
5. 按照简介中出现的顺序排列

**严格按以下JSON格式输出，不要输出任何其他内容**：

```json
{
  "language": "原文语言（ja/zh/其他）",
  "total_duration": "总时长描述（如有）",
  "translation_note": "翻译说明（如：标题中包含日文，已翻译为中文）",
  "chapters": [
    {
      "index": 1,
      "original_id": "Track00",
      "title": "标题朗读（中文翻译后）",
      "duration": "02:51",
      "duration_sec": 171
    },
    {
      "index": 2,
      "original_id": "Track01",
      "title": "已隐藏",
      "duration": "23:09",
      "duration_sec": 1389
    }
  ]
}
```

**作品简介**：
{description}

请只输出上面的JSON，不要输出任何其他文字："""


def _build_headers(api_key: str, extra_headers: str = DEFAULT_EXTRA_HEADERS) -> dict:
    """构建请求头，与 chat.py 逻辑一致。"""
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    try:
        headers.update(json.loads(extra_headers))
    except (json.JSONDecodeError, TypeError):
        pass
    return headers


def _call_ai(
    messages: list[dict],
    api_url: str = DEFAULT_API_URL,
    api_key: str = DEFAULT_API_KEY,
    model: str = DEFAULT_MODEL,
    extra_headers: str = DEFAULT_EXTRA_HEADERS,
    api_type: str = "",
    timeout: int = 180,
) -> str:
    """调用 AI API，返回完整回复文本。CNB API 使用流式请求。"""
    # 如果指定了 api_type，则由 _resolve_api_config 统一解析
    is_cnb = False
    if api_type:
        api_url, api_key, model, extra_headers = _resolve_api_config(
            api_type=api_type, api_url=api_url, api_key=api_key, model=model, extra_headers=extra_headers
        )
        is_cnb = api_type.strip().lower() in ("cnb", "cnb.cool")
    else:
        # 兼容旧行为：从环境变量 fallback
        if not api_key:
            api_key = os.environ.get("OPENROUTER_API_KEY", "")
        if not api_key:
            raise ValueError("未设置 API Key。请设置环境变量 OPENROUTER_API_KEY 或传入 api_key 参数。")

    headers = _build_headers(api_key, extra_headers)

    if is_cnb:
        # CNB AI IDE API requires streaming
        return _call_ai_stream(api_url, headers, model, messages, timeout)

    # 非流式请求 (OpenRouter 等)
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }

    resp = requests.post(api_url, headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


def _call_ai_stream(api_url: str, headers: dict, model: str, messages: list[dict], timeout: int = 180) -> str:
    """调用流式 AI API (SSE)，拼接完整回复文本。

    使用 iter_content(bytes) + 手动按 \\n\\n 分割SSE事件，
    避免 iter_lines 在 UTF-8 多字节字符跨 chunk 时截断乱码。
    """
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
    }

    print(f"[STREAM] URL={api_url}, model={model}, msgs={len(messages)}")

    resp = requests.post(api_url, headers=headers, json=payload, timeout=timeout, stream=True)
    print(f"[STREAM] HTTP {resp.status_code}")
    if resp.status_code != 200:
        print(f"[STREAM] 响应前500字: {resp.text[:500]}")
    resp.raise_for_status()

    # 用 bytes 级别拼接，避免 UTF-8 多字节字符被截断
    buffer = b""
    full_content = []
    event_count = 0
    finish_reason = None

    for chunk_bytes in resp.iter_content(chunk_size=4096):
        if not chunk_bytes:
            continue
        buffer += chunk_bytes

        # SSE 事件以 \n\n 分隔
        while b"\n\n" in buffer:
            event_raw, buffer = buffer.split(b"\n\n", 1)
            event_str = event_raw.decode("utf-8", errors="replace").strip()
            if not event_str:
                continue

            # 提取 data: 行
            data_lines = []
            for line in event_str.split("\n"):
                line = line.strip()
                if line.startswith("data:"):
                    data_lines.append(line[5:].strip())

            if not data_lines:
                continue

            data_str = data_lines[-1]  # 取最后一个 data 行
            if data_str == "[DONE]":
                break

            event_count += 1
            try:
                chunk = json.loads(data_str)
                choice = chunk.get("choices", [{}])[0]
                delta = choice.get("delta", {})
                content = delta.get("content", "")
                if content:
                    full_content.append(content)
                fr = choice.get("finish_reason")
                if fr:
                    finish_reason = fr
            except (json.JSONDecodeError, IndexError, KeyError) as e:
                print(f"[STREAM] 解析异常#{event_count}: {data_str[:150]}, err={e}")
                continue

    result_text = "".join(full_content).strip()
    print(f"[STREAM] {event_count}事件, finish={finish_reason}, 内容长度={len(result_text)}")
    if result_text:
        print(f"[STREAM] 前200字: {result_text[:200]}")
    else:
        print(f"[STREAM] ⚠️ AI返回空内容! finish_reason={finish_reason}")

    # 如果被内容过滤，抛出明确异常
    if finish_reason == "content_filter":
        raise ValueError(f"AI 内容安全过滤拒绝响应 (content_filter)。请尝试修改简介文本或换用其他模型。AI返回内容: {result_text[:200]}")

    return result_text


def _parse_chapters_json(text: str) -> dict:
    """从 AI 回复中解析出章节 JSON 对象。"""
    # 尝试提取 JSON 对象（花括号包围的内容）
    # 先尝试 ```json ... ``` 代码块
    m = re.search(r'```json\s*\n?(.*?)\n?\s*```', text, re.DOTALL)
    if m:
        json_str = m.group(1).strip()
    else:
        # 尝试直接提取花括号内容
        m = re.search(r'\{.*\}', text, re.DOTALL)
        if m:
            json_str = m.group()
        else:
            print(f"[AI] 未能从回复中找到JSON: {text[:200]}")
            return {"language": "", "chapters": []}

    try:
        result = json.loads(json_str)
    except json.JSONDecodeError as e:
        print(f"[AI] JSON解析失败: {e}")
        print(f"[AI] 原始内容: {json_str[:300]}")
        return {"language": "", "chapters": []}

    # 校验并规范化
    if not isinstance(result, dict):
        return {"language": "", "chapters": []}

    chapters = result.get("chapters", [])
    if not isinstance(chapters, list):
        chapters = []

    # 规范化每个章节
    normalized = []
    for i, ch in enumerate(chapters):
        if not isinstance(ch, dict):
            continue
        original_id = ch.get("original_id", "")
        title = ch.get("title", "").strip()
        duration = ch.get("duration", "").strip()
        duration_sec = ch.get("duration_sec", 0)

        # 如果 AI 没给 duration_sec，从 duration 计算
        if not duration_sec and duration:
            duration_sec = _duration_to_seconds(duration)

        if not duration:
            continue

        # 标准化时长格式
        duration = _normalize_duration(duration)

        normalized.append({
            "index": i + 1,
            "original_id": original_id,
            "title": title,
            "duration": duration,
            "duration_sec": duration_sec or _duration_to_seconds(duration),
        })

    return {
        "language": result.get("language", ""),
        "total_duration": result.get("total_duration", ""),
        "translation_note": result.get("translation_note", ""),
        "chapters": normalized,
    }


def extract_chapters(
    description: str,
    api_url: str = DEFAULT_API_URL,
    api_key: str = DEFAULT_API_KEY,
    model: str = DEFAULT_MODEL,
    extra_headers: str = DEFAULT_EXTRA_HEADERS,
    api_type: str = "",
) -> dict:
    """用 AI 从作品简介中提取章节信息和翻译。

    Args:
        description: 作品简介文本
        api_url: API端点URL
        api_key: API密钥
        model: 模型名
        extra_headers: 额外请求头JSON
        api_type: API类型，"cnb"/"cnb.cool" 使用 CNB AI IDE API，其他使用 OpenRouter

    Returns:
        包含章节信息的字典:
        {
            "language": "zh/ja",
            "total_duration": "约1小时27分钟",
            "translation_note": "...",
            "chapters": [
                {"index": 1, "original_id": "Track00", "title": "标题朗读", "duration": "02:51", "duration_sec": 171},
                ...
            ]
        }
    """
    if not description or not description.strip():
        return {"language": "", "total_duration": "", "translation_note": "", "chapters": []}

    prompt = CHAPTER_PROMPT.replace("{description}", description[:6000])
    messages = [{"role": "user", "content": prompt}]

    try:
        reply = _call_ai(messages, api_url, api_key, model, extra_headers, api_type=api_type)
    except ValueError as e:
        # content_filter 等明确错误，向上抛出
        raise
    except Exception as e:
        print(f"[AI] 调用失败: {e}")
        return {"language": "", "total_duration": "", "translation_note": "", "chapters": []}

    return _parse_chapters_json(reply)


def extract_chapters_dry(description: str) -> dict:
    """不调用 AI，仅用正则从简介中直接提取章节信息（用于快速预览/降级方案）。

    适用于简介中有明确 Track 行的情况，如:
      Track00_标题朗读\t\t(02:51)
      Track01_已隐藏\t(23:09)
      Track11-2已隐藏(12:51)

    Returns:
        同 extract_chapters 返回格式
    """
    if not description:
        return {"language": "", "total_duration": "", "translation_note": "", "chapters": []}

    # 匹配 Track 编号 + 标题 + 时长
    # 格式: Track00_xxx(02:51)  或  Track01_xxx (23:09)  或  Track11-2xxx(12:51)
    pattern = r'(Track\d+(?:-\d+)?)[_\s]*(.*?)[\s(]*\((\d{1,2}:\d{2}(?::\d{2})?)\)'
    matches = re.findall(pattern, description)

    chapters = []
    for i, (orig_id, title, duration) in enumerate(matches):
        title = title.strip().rstrip('_').strip()
        duration_sec = _duration_to_seconds(duration)
        duration = _normalize_duration(duration)
        chapters.append({
            "index": i + 1,
            "original_id": orig_id,
            "title": title,
            "duration": duration,
            "duration_sec": duration_sec,
        })

    return {
        "language": "",
        "total_duration": "",
        "translation_note": "(正则提取，未翻译)",
        "chapters": chapters,
    }


# --- 工具函数 ---

def _normalize_duration(s: str) -> str:
    """将各种时长格式统一为 M:SS 或 H:MM:SS。"""
    s = s.strip()

    # "3分01秒" / "3分1秒" 格式
    m = re.match(r'(\d+)\s*分\s*(\d+)\s*秒', s)
    if m:
        return f"{int(m.group(1))}:{int(m.group(2)):02d}"

    # "H:MM:SS" 格式
    m = re.match(r'(\d+):(\d{2}):(\d{2})$', s)
    if m:
        return s

    # "M:SS" 格式
    m = re.match(r'(\d+):(\d{2})$', s)
    if m:
        return s

    # 纯秒数
    m = re.match(r'^(\d+)秒?$', s)
    if m:
        total = int(m.group(1))
        return f"{total // 60}:{total % 60:02d}"

    return s


def _duration_to_seconds(d: str) -> int:
    """将时长字符串转为秒数。"""
    if not d:
        return 0
    parts = d.strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        elif len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        elif len(parts) == 1:
            return int(parts[0])
    except (ValueError, IndexError):
        pass
    return 0


def durations_to_seconds(durations: list[str]) -> list[int]:
    """将时长列表转换为秒数列表。"""
    return [_duration_to_seconds(d) for d in durations]


def chapters_to_duration_list(chapters_data: dict) -> list[str]:
    """从 extract_chapters 的返回值中提取纯时长列表，兼容 audio_splitter。"""
    return [ch["duration"] for ch in chapters_data.get("chapters", [])]


def format_chapters(chapters_data: dict) -> str:
    """将章节信息格式化为可读文本。"""
    lines = []
    meta = chapters_data.get("language", "")
    if meta:
        lines.append(f"检测语言: {meta}")
    total = chapters_data.get("total_duration", "")
    if total:
        lines.append(f"总时长: {total}")
    note = chapters_data.get("translation_note", "")
    if note:
        lines.append(f"翻译说明: {note}")
    lines.append(f"章节数: {len(chapters_data.get('chapters', []))}")
    lines.append("")

    for ch in chapters_data.get("chapters", []):
        lines.append(
            f"  {ch['index']:>3}. [{ch['original_id']}] {ch['title']}  ({ch['duration']})"
        )
    return "\n".join(lines)


def generate_filename(ch: dict) -> str:
    """根据章节信息生成文件名，用于 audio_splitter 命名。

    示例: "001_Track00_标题朗读.mp3"
           "011_Track11-2_已隐藏.mp3"
    """
    index = f"{ch['index']:03d}"
    orig_id = ch.get("original_id", "")
    title = ch.get("title", "").strip()
    # 清理文件名中的非法字符
    title = re.sub(r'[\\/:*?"<>|]', '_', title)
    return f"{index}_{orig_id}_{title}"


# --- 快速测试 ---
if __name__ == "__main__":
    test_desc = """
Track00_标题朗读\t\t(02:51)
Track01_已隐藏\t(23:09)→ 第1次已隐藏[16:39] 第2次[21:08]
Track02_已隐藏\t(21:45)→ 第1次已隐藏[05:18] 第2次[11:45] 第3次[20:18]
Track03_给你所有需要的勇气\t(20:08)→ 第1次已隐藏[07:07] 第2次[09:48] 第3次[19:03]
Track04_致最帅气最珍爱的你\t(04:23)
Track05_请给我喜欢上你的勇气\t(15:15)→ 第1次已隐藏[05:54] 第2次[13:38]

总收录时长 (约1小时27分钟)
    """

    print("=== 测试1: 正则提取（不调用AI）===")
    result = extract_chapters_dry(test_desc)
    print(format_chapters(result))
    print()

    print("=== 测试2: 文件名生成 ===")
    for ch in result["chapters"]:
        print(f"  {generate_filename(ch)}.mp3")

    print("\n=== 测试3: JSON解析 ===")
    test_reply = '''
```json
{
  "language": "zh",
  "total_duration": "约1小时27分钟",
  "translation_note": "标题已为中文，无需翻译",
  "chapters": [
    {"original_id": "Track00", "title": "标题朗读", "duration": "02:51", "duration_sec": 171},
    {"original_id": "Track01", "title": "已隐藏", "duration": "23:09", "duration_sec": 1389},
    {"original_id": "Track02", "title": "已隐藏", "duration": "21:45", "duration_sec": 1305},
    {"original_id": "Track03", "title": "给你所有需要的勇气", "duration": "20:08", "duration_sec": 1208},
    {"original_id": "Track04", "title": "致最帅气最珍爱的你", "duration": "04:23", "duration_sec": 263},
    {"original_id": "Track05", "title": "请给我喜欢上你的勇气", "duration": "15:15", "duration_sec": 915}
  ]
}
```
'''
    parsed = _parse_chapters_json(test_reply)
    print(format_chapters(parsed))
