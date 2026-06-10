#!/usr/bin/env python3
"""
ASMR Toolkit - 统一入口
整合 Web UI + CLI + API，一键启动。

使用:
  # 启动 Web 服务 (默认 http://localhost:5000)
  python main.py

  # 指定端口
  python main.py --port 8080

  # CLI 下载 (不带 --serve)
  python main.py download https://japaneseasmr.com/145414 --split

  # CLI 查询信息
  python main.py info https://japaneseasmr.com/145414

架构:
  test/
  ├── main.py                  ← 本文件（统一入口）
  ├── requirements.txt         ← 统一依赖
  ├── asmr/                    ← asmr-toolkit 模块（元数据+AI+分割）
  │   ├── dlsite.py
  │   ├── duration_parser.py
  │   ├── audio_splitter.py
  │   └── rj_extractor.py
  ├── japanese-asmr-parser/    ← 下载器模块（解析+HLS下载+CLI分割）
  │   ├── src/japanese_asmr/
  │   │   ├── parser.py
  │   │   ├── downloader.py
  │   │   └── cli.py
  │   └── web/                 ← Web UI（Flask 模板+静态资源）
  │       ├── app.py
  │       └── templates/
  └── downloads/               ← 下载输出目录（japanese-asmr-parser/downloads/）
"""

import sys
import os
import argparse
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup — 让所有子模块可被 import
# ---------------------------------------------------------------------------
BASE = Path(__file__).resolve().parent

# asmr-toolkit 模块
sys.path.insert(0, str(BASE / "asmr"))

# japanese-asmr-parser 模块
sys.path.insert(0, str(BASE / "japanese-asmr-parser" / "src"))

# asmr-toolkit 也可能是 asmr/ 的别名（兼容 pipeline.py）
if not (BASE / "asmr-toolkit").exists():
    _toolkit_link = BASE / "asmr-toolkit"
    try:
        os.symlink(str(BASE / "asmr"), str(_toolkit_link), target_is_directory=True)
    except OSError:
        pass


def serve_web(port: int = 5000, host: str = "0.0.0.0"):
    """启动 Web 服务 (Flask)。"""
    # 延迟 import，避免 CLI 模式也加载 Flask
    from japanese_asmr.parser import parse_page as _  # 预检模块可用

    # 将 web 目录加入 sys.path 以便 import app
    web_dir = str(BASE / "japanese-asmr-parser" / "web")
    if web_dir not in sys.path:
        sys.path.insert(0, web_dir)
    os.chdir(web_dir)

    # 使用 japanese-asmr-parser/downloads 作为统一下载目录（与原 web 扫描路径一致）
    import app as web_app
    web_app.DOWNLOADS_DIR = str(BASE / "japanese-asmr-parser" / "downloads")
    web_app.SUBTITLES_DIR = str(BASE / "japanese-asmr-parser" / "subtitles")

    # 确保 downloads 和 subtitles 目录存在
    Path(web_app.DOWNLOADS_DIR).mkdir(parents=True, exist_ok=True)
    Path(web_app.SUBTITLES_DIR).mkdir(parents=True, exist_ok=True)

    print(f"""
╔══════════════════════════════════════════════════════╗
║  🎵 ASMR Toolkit                                     ║
║  Web UI:  http://{host}:{port}                        ║
║  API:     http://{host}:{port}/api/download-full      ║
║  Downloads: {web_app.DOWNLOADS_DIR:<38}║
╚══════════════════════════════════════════════════════╝
""")
    web_app.app.run(host=host, port=port, debug=False, use_reloader=False)


def cli_download(url: str, output: str = "", split: bool = True, api_key: str = "", model: str = "xiaomi/mimo-v2-pro"):
    """CLI 模式：下载 + 分割。"""
    from japanese_asmr.parser import parse_page
    from japanese_asmr.downloader import download_audio_files, sanitize_filename
    from japanese_asmr.cli import split_by_chapters, _save_meta

    if not output:
        output = str(BASE / "japanese-asmr-parser" / "downloads")

    # 解析 URL
    if url.upper().startswith("RJ"):
        url = f"https://japaneseasmr.com/{url[2:]}/"
    elif not url.startswith("http"):
        url = f"https://japaneseasmr.com/{url}/"

    print(f"[1/3] 解析页面: {url}")
    page = parse_page(url)
    print(f"  标题: {page.title}")
    print(f"  RJ号: {page.rj_number or 'N/A'}")
    print(f"  音频: {len(page.audio_urls)} 个")
    print(f"  章节: {len(page.chapters)} 个")

    # 下载
    prefix = page.rj_number or sanitize_filename(page.title)
    print(f"\n[2/3] 下载音频...")
    paths = download_audio_files(page.audio_urls, output, prefix=prefix)

    if not paths:
        print("下载失败!")
        return

    # 分割
    if split and page.chapters and paths:
        split_dir = os.path.join(output, f"{prefix}_{sanitize_filename(page.title)}") if page.rj_number else os.path.join(output, sanitize_filename(page.title))
        print(f"\n[3/3] 分割为 {len(page.chapters)} 章节...")
        output_files = split_by_chapters(paths[0], page.chapters, split_dir)
        print(f"完成! 分割为 {len(output_files)} 个文件")
    else:
        print(f"\n[3/3] 下载完成 (跳过分割)")

    _save_meta(paths[0], page)
    print(f"输出目录: {output}")


def cli_info(url: str):
    """CLI 模式：查看页面信息（不下载）。"""
    from japanese_asmr.parser import parse_page

    if url.upper().startswith("RJ"):
        url = f"https://japaneseasmr.com/{url[2:]}/"
    elif not url.startswith("http"):
        url = f"https://japaneseasmr.com/{url}/"

    page = parse_page(url)
    print(f"标题:   {page.title}")
    print(f"RJ号:   {page.rj_number or 'N/A'}")
    print(f"音频:   {len(page.audio_urls)} 个")
    for i, a in enumerate(page.audio_urls):
        print(f"  [{i+1}] {a}")
    if page.image_url:
        print(f"封面:   {page.image_url}")
    if page.chapters:
        print(f"章节:   {len(page.chapters)} 个")
        for i, ch in enumerate(page.chapters):
            dur = ""
            if i + 1 < len(page.chapters):
                dur_sec = page.chapters[i + 1].start_seconds - ch.start_seconds
                m, s = divmod(int(dur_sec), 60)
                dur = f" ({m}:{s:02d})"
            else:
                dur = " (until end)"
            print(f"  {ch.start_time}  {ch.title}{dur}")


def main():
    parser = argparse.ArgumentParser(
        description="🎵 ASMR Toolkit — 一键下载+分割 Japanese ASMR 音频",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py                                    # 启动 Web 服务
  python main.py --port 8080                        # 指定端口
  python main.py download https://japaneseasmr.com/145414 --split
  python main.py download RJ0145414
  python main.py info https://japaneseasmr.com/145414

API 使用 (Web 模式启动后):
  curl -X POST http://localhost:5000/api/download-full \
    -H "Content-Type: application/json" \
    -d '{"url":"https://japaneseasmr.com/145414","split":true}'
  curl http://localhost:5000/api/task/<task_id>
""",
    )

    sub = parser.add_subparsers(dest="command")

    # Web 服务（默认）
    sub.add_parser("serve", help="启动 Web 服务 (默认)")
    parser.add_argument("--port", type=int, default=5000, help="Web 服务端口 (默认 5000)")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址 (默认 0.0.0.0)")

    # CLI 下载
    dl = sub.add_parser("download", help="CLI 下载+分割")
    dl.add_argument("url", help="japaneseasmr.com 链接 或 RJ号")
    dl.add_argument("-o", "--output", default="", help="输出目录 (默认 ./downloads)")
    dl.add_argument("--no-split", action="store_true", help="不分割，仅下载完整音频")

    # CLI 信息
    inf = sub.add_parser("info", help="查看页面信息 (不下载)")
    inf.add_argument("url", help="japaneseasmr.com 链接 或 RJ号")

    args = parser.parse_args()

    if args.command == "download":
        cli_download(args.url, output=args.output, split=not args.no_split)
    elif args.command == "info":
        cli_info(args.url)
    else:
        # 默认启动 Web 服务
        serve_web(port=args.port, host=args.host)


if __name__ == "__main__":
    main()
