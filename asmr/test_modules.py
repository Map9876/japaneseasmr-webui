#!/usr/bin/env python3
"""
ASMR Toolkit - 测试脚本
逐一测试各模块功能。

运行: python test_modules.py
"""

import sys
import os

# 确保能导入同目录模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def test_rj_extractor():
    """测试 RJ 号提取模块。"""
    print("=" * 60)
    print("测试 1: RJ号提取 (rj_extractor)")
    print("=" * 60)

    from rj_extractor import extract_rj_numbers

    tests = [
        ("RJ01552180", ["RJ01552180"]),
        ("https://www.dlsite.com/maniax/work/=/product_id/RJ01552180.html", ["RJ01552180"]),
        ("https://asmr-300.com/work/RJ01552180?path=xxx", ["RJ01552180"]),
        ("RJ01552180RJ01552181RJ01552183", ["RJ01552180", "RJ01552181", "RJ01552183"]),
        ("mixed rj123456 RJ01020304", ["RJ123456", "RJ01020304"]),
        ("RJ01552180RJ01552180", ["RJ01552180"]),  # 去重
        ("no-rj-here", []),
    ]

    passed = 0
    for input_text, expected in tests:
        result = extract_rj_numbers(input_text)
        status = "PASS" if result == expected else "FAIL"
        if status == "PASS":
            passed += 1
        else:
            print(f"  [{status}] 输入: {input_text[:60]}")
            print(f"    期望: {expected}")
            print(f"    实际: {result}")
        print(f"  [{status}] {input_text[:50]:50s} -> {result}")

    print(f"\n结果: {passed}/{len(tests)} 通过\n")
    return passed == len(tests)


def test_dlsite():
    """测试 DLSite 元数据获取模块。"""
    print("=" * 60)
    print("测试 2: DLSite元数据获取 (dlsite)")
    print("=" * 60)

    from dlsite import fetch_metadata, format_metadata

    # 使用一个常见的RJ号测试
    test_rj = "RJ01552180"
    print(f"正在获取 {test_rj} 的元数据...")
    print("(如果网络不通会失败，属于正常情况)\n")

    try:
        meta = fetch_metadata(test_rj)
        if meta and meta.get("title"):
            print(format_metadata(meta))
            print("\n[PASS] DLSite获取成功\n")
            return True
        else:
            print("[FAIL] 未获取到数据\n")
            return False
    except Exception as e:
        print(f"[FAIL] 异常: {e}\n")
        return False


def test_duration_parser():
    """测试时长解析（不调用AI，仅测试解析逻辑）。"""
    print("=" * 60)
    print("测试 3: 时长解析 (duration_parser)")
    print("=" * 60)

    from duration_parser import _parse_duration_json, _normalize_duration, durations_to_seconds

    # 测试 JSON 解析
    json_tests = [
        ('["3:01", "6:09", "22:20"]', ["3:01", "6:09", "22:20"]),
        ('["01:05:30"]', ["01:05:30"]),
        ('[]', []),
        ('前导文字 ["3:01"] 后续文字', ["3:01"]),
    ]

    passed = 0
    for reply, expected in json_tests:
        result = _parse_duration_json(reply)
        status = "PASS" if result == expected else "FAIL"
        if status == "PASS":
            passed += 1
        print(f"  [{status}] {reply[:40]:40s} -> {result}")

    # 测试格式标准化
    norm_tests = [
        ("3分01秒", "3:01"),
        ("3:01", "3:01"),
        ("01:05:30", "01:05:30"),
        ("90秒", "1:30"),
    ]
    for input_s, expected in norm_tests:
        result = _normalize_duration(input_s)
        status = "PASS" if result == expected else "FAIL"
        if status == "PASS":
            passed += 1
        print(f"  [{status}] {input_s:15s} -> {result}")

    # 测试秒数转换
    sec_result = durations_to_seconds(["3:01", "6:09", "22:20"])
    expected_sec = [181, 369, 1340]
    status = "PASS" if sec_result == expected_sec else "FAIL"
    if status == "PASS":
        passed += 1
    print(f"  [{status}] 时长->秒数: {sec_result}")

    total = len(json_tests) + len(norm_tests) + 1
    print(f"\n结果: {passed}/{total} 通过\n")
    return passed == total


def test_audio_splitter():
    """测试音频分割模块（不实际切割文件，只测试辅助函数）。"""
    print("=" * 60)
    print("测试 4: 音频分割辅助 (audio_splitter)")
    print("=" * 60)

    from audio_splitter import print_split_plan, _durations_to_seconds

    # 测试秒数转换
    sec_tests = [
        (["3:01", "6:09", "22:20"], [181, 369, 1340]),
        (["01:05:30"], [3930]),
        ([], []),
    ]
    passed = 0
    for durations, expected in sec_tests:
        result = _durations_to_seconds(durations)
        status = "PASS" if result == expected else "FAIL"
        if status == "PASS":
            passed += 1
        print(f"  [{status}] {durations} -> {result}")

    # 测试分割计划打印
    print()
    print("  分割计划预览:")
    print("  " + "-" * 30)
    from io import StringIO
    old_stdout = sys.stdout
    sys.stdout = StringIO()
    print_split_plan(["3:01", "6:09", "22:20"])
    plan_output = sys.stdout.getvalue()
    sys.stdout = old_stdout
    for line in plan_output.strip().split("\n"):
        print(f"  {line}")

    if "3/3" in plan_output or "3 段" in plan_output or "第3段" in plan_output:
        passed += 1
        print("  [PASS] 分割计划正确")
    else:
        print("  [FAIL] 分割计划输出异常")

    print(f"\n结果: {passed}/{len(sec_tests) + 1} 通过\n")
    return passed == len(sec_tests) + 1


def main():
    print("\n" + "=" * 60)
    print("  ASMR Toolkit - 模块测试")
    print("=" * 60 + "\n")

    results = {
        "RJ号提取": test_rj_extractor(),
        "时长解析": test_duration_parser(),
        "音频分割": test_audio_splitter(),
        "DLSite": test_dlsite(),
    }

    print("=" * 60)
    print("  测试汇总")
    print("=" * 60)
    for name, ok in results.items():
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name}")

    total = len(results)
    passed = sum(1 for v in results.values() if v)
    print(f"\n  总计: {passed}/{total} 通过")


if __name__ == "__main__":
    main()
