#!/usr/bin/env python3
"""
DLSite 元数据获取模块
从 DLSite 页面抓取 ASMR 作品的完整元数据。
参考项目: kikoeru-express (scraper/dlsite.js) 和 AsmrUtils (asmr_db.py)

获取的元数据包括:
  - rj: RJ号
  - title: 标题
  - circle: 社团名
  - cover: 封面图URL
  - nsfw: 是否18禁
  - release: 发售日期 (YYYY-MM-DD)
  - tags: 标签列表
  - vas: 声优列表
  - description: 作品简介
  - age_category: 年龄分类 (1=全年龄, 2=R15, 3=R18)
  - dl_count: 售出数
  - rate_average: 平均评价
  - rate_count: 评价数量
  - price: 价格
"""

import re
import json
import requests
from lxml import etree


_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "Accept-Language": "ja,en;q=0.9,zh-CN;q=0.8,zh-TW;q=0.7",
    "Cookie": ("localesuggested=true; locale=zh-cn; uniqid=0.68km8tf14h; "
               "_inflow_params=%7B%22referrer_uri%22%3A%22%22%7D; "
               "_inflow_ad_params=%7B%22ad_name%22%3A%22referral%22%7D; "
               "__lt__cid=77e5edb6-3b3f-4680-9e92-9568260f984d; "
               "_gaid=2019146159.1700016022; _tt_enable_cookie=1; "
               "_ttp=9WUw92AYXZI40PWxZ4LrZ8t59np; "
               "adr_id=symBOqdnts9BSWaFoCGdMuK0DiKMlZ05IFaO2cqa8NLm6I7g; "
               "_yjsu_yjad=1700016023.5e4493ac-1a47-4c69-8050-3778fb8cd65d; "
               "adultchecked=1; dlloginjp=1; DL_STAR_ID=8; cptl1=1; "
               "OptanonAlertBoxClosed=2024-02-06T07:18:09.330Z; _ga_sid=1707996694; "
               "_inflow_dlsite_params=%7B%22dlsite_referrer_url%22%3A%22https%3A%2F%2Fwww.dlsite.com%2Fmaniax%2Fcircle%2Fprofile%2F%3D%2Fmaker_id%2FRG69847.html%22%7D; "
               "_ga=GA1.1.2019146159.1700016022; "
               "_ga_YG879NVEC7=GS1.1.1707997183.1.1.1707997193.0.0.0; "
               "_ga_8CE5GPSG57=GS1.1.1707997184.1.1.1707997193.0.0.0; "
               "_ga_7SZK58MGBY=GS1.1.1707997184.1.1.1707997193.0.0.0; "
               "_ga_ZW5GTXK6EV=GS1.1.1707996694.5.1.1707997835.0.0.0; "
               "cptl3=1; cptl2=1; utm_c=work_link; "
               "session_state=cf30a107dd9b2750c66bb6cf7c713595c9ec0b5012a99c27d5c030b75e32ac87.4tced31jpiiok884cgoskkc8c; "
               "vendor_design=normal; __DLsite_SID=3rv9k5m4thpvk5tfqhgadeqbqq; "
               "loginchecked=1; uhashjp=9b27e974abc1a4048636f9370ec786717ca5ceb6; "
               "iom_jp=SFT000005448281; uid_jp=SFT000005448281; "
               "OptanonConsent=isGpcEnabled=0&datestamp=Fri+Oct+04+2024+11%3A13%3A43+GMT%2B0800+(%E4%B8%AD%E5%9B%BD%E6%A0%87%E5%87%86%E6%97%B6%E9%97%B4)&version=6.23.0&isIABGlobal=false&hosts=&landingPath=NotLandingPage&AwaitingReconsent=false&groups=C0003%3A1%2CC0001%3A1%2CC0002%3A1%2CC0004%3A1%2CBG5%3A1&geolocation=US%3BCA"),
}

# 默认代理前缀，DLSite URL 会拼接在代理前缀后面
# 例如 "https://c.map987.dpdns.org/"  => 请求地址变为 https://c.map987.dpdns.org/https://www.dlsite.com/...
# 设为 None 表示直连
DLSITE_PROXY_PREFIX = "https://dlsite-china.map987.dpdns.org/"


def _build_url(original_url: str) -> str:
    """如果设置了代理前缀，将原始URL拼接在代理前缀后面。"""
    if DLSITE_PROXY_PREFIX:
        from urllib.parse import quote
        return f"{DLSITE_PROXY_PREFIX}{quote(original_url, safe='')}"
    return original_url


def set_proxy_prefix(prefix: str | None):
    """设置 DLSite 代理前缀。传 None 取消代理（直连）。"""
    global DLSITE_PROXY_PREFIX
    DLSITE_PROXY_PREFIX = prefix

# 表头标签名映射（按语言）
_LANG_MAP = {
    "zh-cn": {"age": "年龄指定", "genre": "分类", "va": "声优", "release": "发售日", "series": "系列名"},
    "zh-tw": {"age": "年齡指定", "genre": "分類", "va": "聲優", "release": "販賣日", "series": "系列名"},
    "ja-jp": {"age": "年齢指定", "genre": "ジャンル", "va": "声優", "release": "販売日", "series": "シリーズ名"},
}

# 多语言兼容：同时尝试这些关键词匹配
_RELEASE_LABELS = ["贩卖日", "发售日", "販売日"]
_AGE_LABELS = ["年龄指定", "年齡指定", "年齢指定"]
_GENRE_LABELS = ["分类", "分類", "ジャンル"]
_VA_LABELS = ["声优", "聲優"]


def _fetch_html(url: str, retries: int = 3, timeout: int = 15) -> etree._Element | None:
    """请求URL并返回lxml HTML树，支持重试。"""
    actual_url = _build_url(url)
    for attempt in range(retries):
        try:
            resp = requests.get(actual_url, headers=_DEFAULT_HEADERS, timeout=timeout, verify=False)
            resp.raise_for_status()
            return etree.HTML(resp.text)
        except Exception as e:
            if attempt == retries - 1:
                print(f"[DLSite] 请求失败 ({actual_url}): {e}")
                return None
            print(f"[DLSite] 重试中... ({attempt + 1}/{retries})")


def _fetch_json_api(rj: str, language: str = "zh-cn") -> dict | None:
    """通过 DLSite JSON API 获取元数据（备用方案）。"""
    url = f"https://www.dlsite.com/maniax/api/=/product.json?workno={rj}"
    headers = {**_DEFAULT_HEADERS, "Cookie": f"adultchecked=1; locale={language}"}
    actual_url = _build_url(url)
    try:
        resp = requests.get(actual_url, headers=headers, timeout=15, verify=False)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and len(data) > 0:
            return data[0]
    except Exception as e:
        print(f"[DLSite] JSON API 请求失败: {e}")
    return None


def _find_row(tree: etree._Element, header_table: dict, key: str) -> list[etree._Element]:
    """在 #work_outline 表格中查找指定表头对应的 td 内容元素。"""
    label = header_table.get(key, key)
    ths = tree.xpath("//div[@id='work_outline']//th")
    for th in ths:
        if th.text and label in th.text:
            return th.getparent().find("td")
    return []


def _get_cover_url(rj: str) -> str:
    """根据RJ号生成封面图URL（DLSite图片CDN规律）。"""
    num = int(rj[2:])
    id2 = (num // 1000) * 1000 + 1000
    return f"https://img.dlsite.jp/modpub/images2/work/doujin/RJ{id2:08d}/{rj}_img_main_360x360.jpg"


def fetch_metadata(rj: str, language: str = "zh-cn") -> dict:
    """从 DLSite 获取作品的完整元数据。

    优先使用 HTML 页面解析，失败时回退到 JSON API。

    Args:
        rj: RJ号，如 "RJ01552180"（不区分大小写）
        language: 标签语言，'zh-cn'/'zh-tw'/'ja-jp'

    Returns:
        包含所有元数据的字典，失败字段为空
    """
    rj = rj.upper().strip()
    if not re.match(r'^RJ\d{6,8}$', rj):
        print(f"[DLSite] 无效的RJ号: {rj}")
        return {}

    result = {
        "rj": rj,
        "title": "",
        "circle": "",
        "cover": _get_cover_url(rj),
        "nsfw": False,
        "release": "",
        "tags": [],
        "vas": [],
        "description": "",
        "age_category": 0,
        "dl_count": "",
        "rate_average": 0.0,
        "rate_count": 0,
        "price": 0,
    }

    header_table = _LANG_MAP.get(language, _LANG_MAP["zh-cn"])
    url = f"https://www.dlsite.com/maniax/work/=/product_id/{rj}.html"
    tree = _fetch_html(url)

    if tree is not None:
        # 标题 - 优先 og:title
        og_title = tree.xpath('//meta[@property="og:title"]/@content')
        if og_title:
            result["title"] = re.sub(r' \[.+\] \| DLsite$', '', og_title[0]).strip()
        else:
            work_name = tree.xpath('//*[@id="work_name"]//text()')
            if work_name:
                result["title"] = "".join(work_name).strip()

        # 社团
        circle = tree.xpath('//span[@class="maker_name"]/a/text()')
        if circle:
            result["circle"] = circle[0].strip()

        # 获取 work_outline 下的所有 th (work_outline 可能是 table 或 div)
        ths = tree.xpath("//*[@id='work_outline']//th")

        # NSFW
        for th in ths:
            if th.text and any(l in th.text for l in _AGE_LABELS):
                tr = th.getparent()
                td = tr.find("td") if tr is not None else None
                if td is not None:
                    span_text = td.findtext("span") or ""
                    a_text = td.xpath(".//a/text()")
                    age_text = span_text or (" ".join(a_text) if a_text else "")
                    result["nsfw"] = "18禁" in age_text
                    result["age_category"] = 3 if result["nsfw"] else (2 if "15" in age_text else 1)
                break

        # 发售日期
        for th in ths:
            if th.text and any(l in th.text for l in _RELEASE_LABELS):
                tr = th.getparent()
                td = tr.find("td") if tr is not None else None
                if td is not None:
                    a_text = td.xpath(".//a/text()")
                    if a_text:
                        raw = re.sub(r'[^0-9]', '', a_text[0])
                    else:
                        raw = re.sub(r'[^0-9]', '', td.text or "")
                    if len(raw) >= 8:
                        result["release"] = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
                break

        # 标签
        for th in ths:
            if th.text and any(l in th.text for l in _GENRE_LABELS):
                tr = th.getparent()
                td = tr.find("td") if tr is not None else None
                if td is not None:
                    tags = td.xpath(".//div/a/text()")
                    if not tags:
                        tags = td.xpath(".//a/text()")
                    result["tags"] = [t.strip() for t in tags if t.strip()]
                break

        # 声优
        for th in ths:
            if th.text and any(l in th.text for l in _VA_LABELS):
                tr = th.getparent()
                td = tr.find("td") if tr is not None else None
                if td is not None:
                    vas = td.xpath(".//a/text()")
                    result["vas"] = [v.strip() for v in vas if v.strip()]
                break

        # 简介 (作品介绍)
        desc_div = tree.xpath('//div[@itemprop="description"]//text()')
        if desc_div:
            raw = " ".join(t.strip() for t in desc_div if t.strip())
            raw = raw.replace("\xa0", " ")
            # 清理多余空白：连续空白压缩为单空格，但保留段落分隔
            raw = re.sub(r'[ \t]+', ' ', raw)
            raw = re.sub(r'\n{3,}', '\n\n', raw)
            result["description"] = raw.strip()

    else:
        # HTML 解析失败，回退到 JSON API
        print(f"[DLSite] HTML解析失败，尝试JSON API...")
        json_data = _fetch_json_api(rj, language)
        if json_data:
            result["title"] = re.sub(r' \[.+\] \| DLsite$', '', json_data.get("product_name", ""))
            maker = json_data.get("maker_name", "")
            result["circle"] = maker
            result["nsfw"] = json_data.get("age_category", 0) == 3
            result["age_category"] = json_data.get("age_category", 0)
            reg_date = json_data.get("regist_date", "")
            m = re.search(r'\d{4}-\d{2}-\d{2}', reg_date)
            if m:
                result["release"] = m.group()
            for g in json_data.get("genres", []):
                result["tags"].append(g.get("name", ""))
            for v in json_data.get("creaters", {}).get("voice_by", []):
                result["vas"].append(v.get("name", ""))

    # 获取动态元数据（售出数、评价等）
    try:
        dynamic_url = f"https://www.dlsite.com/maniax-touch/product/info/ajax?product_id={rj}"
        actual_url = _build_url(dynamic_url)
        resp = requests.get(actual_url, headers=_DEFAULT_HEADERS, timeout=10, verify=False)
        resp.raise_for_status()
        dynamic = resp.json()
        if rj in dynamic:
            d = dynamic[rj]
            result["dl_count"] = d.get("dl_count", "0")
            result["rate_average"] = d.get("rate_average_2dp", 0.0)
            result["rate_count"] = d.get("rate_count", 0)
            result["price"] = d.get("price", 0)
    except Exception:
        pass

    return result


def format_metadata(meta: dict) -> str:
    """将元数据格式化为可读文本。"""
    lines = [
        f"RJ号:     {meta.get('rj', '')}",
        f"标题:     {meta.get('title', '')}",
        f"社团:     {meta.get('circle', '')}",
        f"发售日:   {meta.get('release', '')}",
        f"年龄分级: {'R' if meta.get('nsfw') else '全年龄'}",
        f"标签:     {', '.join(meta.get('tags', []))}",
        f"声优:     {', '.join(meta.get('vas', []))}",
        f"售出数:   {meta.get('dl_count', '')}",
        f"平均评价: {meta.get('rate_average', 0)}",
        f"评价数:   {meta.get('rate_count', 0)}",
        f"价格:     {meta.get('price', 0)}",
        f"封面:     {meta.get('cover', '')}",
    ]
    if meta.get("description"):
        lines.append(f"简介:     {meta['description'][:200]}...")
    return "\n".join(lines)


# --- 快速测试 ---
if __name__ == "__main__":
    test_rjs = ["RJ01552180"]
    for rj in test_rjs:
        print(f"=== 正在获取 {rj} ===")
        meta = fetch_metadata(rj)
        print(format_metadata(meta))
        print()
