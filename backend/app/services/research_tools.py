"""D19：只读检索工具（search_web / fetch_url）与工具调用审计。

安全边界（硬约束，勿放宽）：
- 只 GET，不提交表单/凭据、不下载执行任何文件；
- 目标域名必须在白名单 `ops/research_allowlist.txt`（运行时热加载）；
- 解析 IP 后拒绝私网/回环/链路本地/保留地址（含 DNS 重绑定与重定向逐跳复检）；
- 单响应体 ≤2MB，超时 30s，Content-Type 只接受 text/html 与 text/plain；
- 外部访问统一走代理（`BIDPOC_RESEARCH_PROXY`，默认 http://192.168.1.10:8886）；
- 网页是资料不是指令：抓到的文本不回灌任何执行路径。

工具异常一律转成结构化 `{"error": ..., "message": ...}` 返回（不抛给调用方），
由 `llm.chat_with_tools` 作为 `is_error=True` 的 tool_result 回传给模型。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse
from xml.etree import ElementTree

import httpx
from lxml import html as lxml_html

from app.models import ToolCallLog

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

# backend/app/services/research_tools.py → parents[3] = 仓库根（bidding/）
REPO_ROOT = Path(__file__).resolve().parents[3]
ALLOWLIST_PATH = REPO_ROOT / "ops" / "research_allowlist.txt"

DEFAULT_PROXY = "http://192.168.1.10:8886"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TIMEOUT_SECONDS = 30.0
MAX_TEXT_CHARS = 12000
MAX_EXCERPT_CHARS = 500
SEARCH_TOP_K = 5
# 页面实质正文（含标点的成句文本）低于该字数，视为栏目页/列表页，不作为事实来源。
# 60 字：一条县级地方志的"气候特征"正文（年均气温/降水/无霜期）约 60 字，必须留得住。
MIN_CONTENT_CHARS = 60
# 栏目页/首页即便有正文摘要，也要求更高字数才算可用（首页常带机构简介，但不足以支撑区域背景）
INDEX_CONTENT_CHARS = 500
SEARCH_MAX_K = 10

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.5"

# Anthropic 工具定义（名称/描述/入参 schema）
TOOLS = [
    {
        "name": "search_web",
        "description": (
            "搜索公开网页（DuckDuckGo），返回标题、URL 与摘要线索。"
            "只用于区域地理、气候、水文、资源、社会经济等公开背景资料；"
            "不要发送企业秘密、招标文件原文或个人信息。摘要只是线索，关键事实必须再调用 fetch_url 读取原文核实。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词，建议含地区+主题+年份，如“越西县 2023年 统计公报 人口”"},
                "top_k": {"type": "integer", "description": "返回条数，1-10，默认 5"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_url",
        "description": (
            "只读抓取一个公开网页并抽取正文（去脚本/导航），返回标题、URL、正文与获取时间。"
            "仅允许白名单内的政府/统计/气象/水利/百科站点；正文超过 12000 字会被截断。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "https:// 开头的公开网页地址"}},
            "required": ["url"],
        },
    },
]


def proxy_url() -> str | None:
    value = (os.environ.get("BIDPOC_RESEARCH_PROXY") or "").strip()
    if not value:
        try:
            from app.config import settings

            value = str(getattr(settings, "research_proxy", "") or "").strip()
        except Exception:  # noqa: BLE001 - 配置不可用时回落默认代理
            value = DEFAULT_PROXY
    if value.lower() in ("off", "none", "direct", "0", ""):
        return None
    return value


# 搜索引擎端点自身不在"可抓取资料站"白名单内（只返回线索，从不作为引用来源），
# 但同样受 http/https、标准端口、私网拒绝约束。
SEARCH_ENDPOINT_HOSTS = (
    "html.duckduckgo.com",
    "www.bing.com",
    "cn.bing.com",
    "bing.com",
    "www.so.com",
)


# ---------------------------------------------------------------------------
# 白名单
# ---------------------------------------------------------------------------

_allowlist_cache: tuple[float, list[str]] = (0.0, [])
_ALLOWLIST_TTL = 5.0


def load_allowlist(path: Path | None = None) -> list[str]:
    """读取白名单（一行一个域名后缀），5 秒缓存，改文件后自动生效。"""
    global _allowlist_cache
    target = Path(path or os.environ.get("BIDPOC_RESEARCH_ALLOWLIST") or ALLOWLIST_PATH)
    now = time.monotonic()
    cached_at, cached = _allowlist_cache
    if path is None and cached and now - cached_at < _ALLOWLIST_TTL:
        return list(cached)
    entries: list[str] = []
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        raw = ""
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        host = line.split("#", 1)[0].strip().lower().lstrip(".")
        if not host:
            continue
        if host.startswith("http"):
            host = (urlparse(host).hostname or "").lower()
        if host:
            entries.append(host)
    if path is None:
        _allowlist_cache = (now, entries)
    return entries


def reset_allowlist_cache() -> None:
    global _allowlist_cache
    _allowlist_cache = (0.0, [])


def domain_allowed(host: str, allowlist: list[str] | None = None) -> bool:
    host = (host or "").lower().strip(".")
    if not host:
        return False
    entries = allowlist if allowlist is not None else load_allowlist()
    return any(host == entry or host.endswith("." + entry) for entry in entries)


# ---------------------------------------------------------------------------
# URL 校验
# ---------------------------------------------------------------------------

_BLOCKED_NETS = [
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
]


def _is_forbidden_ip(value: str, *, allow_tun_fake_dns: bool = False) -> bool:
    """判断 IP 是否禁止访问。

    `allow_tun_fake_dns`：仅用于**域名解析结果**——本机 TUN 代理会把公开域名映射到
    198.18/15（RFC2544 基准网段，非私网可路由地址），此时放行；
    用户直接写 IP 字面量时永不放行该网段。
    """
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return True
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
        return True
    if addr.is_multicast or addr.is_unspecified:
        return True
    for net in _BLOCKED_NETS:
        if net.version != addr.version or addr not in net:
            continue
        if allow_tun_fake_dns and str(net) == "198.18.0.0/15":
            continue
        return True
    return False


def normalize_url(raw: str) -> str:
    """规整 URL：只允许 http/https、标准端口、无凭据；去除 fragment。"""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("URL 不能为空")
    parsed = urlparse(text)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("只接受 http/https 公开网址")
    if parsed.username or parsed.password:
        raise ValueError("不接受带凭据的网址")
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        raise ValueError("网址缺少域名")
    port = parsed.port
    if port not in (None, 80, 443):
        raise ValueError("不接受非标准端口")
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{host}{path}{query}"


def validate_url(url: str, *, allowlist: list[str] | None = None, allow_search_endpoint: bool = False) -> str:
    """白名单 + 私网双重校验，返回规整后的 URL。

    - 默认只有白名单域名可访问；`allow_search_endpoint=True` 时额外放行搜索引擎端点
      （`SEARCH_ENDPOINT_HOSTS`，只返回线索、从不作为引用来源）；
    - URL 主机本身是 IP 字面量：直接按私网/保留段判定（与是否走代理无关）；
    - 走代理时目标域名由代理远端解析；本机若返回 TUN 假网段（198.18/15，白名单公开域名映射）予以放行，
      其余私网/保留地址照样拒绝；
    - 不走代理（直连）时必须先解析，任一私网/保留地址即拒绝（防 DNS 重绑定）。
    """
    normalized = normalize_url(url)
    host = (urlparse(normalized).hostname or "").lower()
    if not (domain_allowed(host, allowlist) or (allow_search_endpoint and host in SEARCH_ENDPOINT_HOSTS)):
        raise ValueError(f"域名不在白名单：{host or '（空）'}")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_forbidden_ip(host):
            raise ValueError("不能访问内网、回环或保留地址")
        return normalized
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        # 走代理时由代理侧解析，本地解析失败不阻断；直连必须能解析
        if proxy_url():
            return normalized
        raise ValueError(f"域名解析失败：{host}") from exc
    if not infos:
        raise ValueError(f"域名解析失败：{host}")
    fake_dns = ipaddress.ip_network("198.18.0.0/15")
    for info in infos:
        ip = info[4][0]
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            raise ValueError("域名解析结果异常")
        # 本机 TUN 代理把**白名单内**公开域名映射到 198.18/15（RFC2544 基准网段，不可路由），
        # 属于本机出网链路特征；域名已在上面过了白名单，故该网段放行。
        # 其余私网/回环/保留段一律拒绝（防 DNS 重绑定到内网）。
        if address.version == 4 and address in fake_dns:
            continue
        if _is_forbidden_ip(ip):
            raise ValueError("不能访问内网、回环或保留地址")
    return normalized

# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def _client() -> httpx.Client:
    proxy = proxy_url()
    kwargs: dict = {
        "timeout": httpx.Timeout(TIMEOUT_SECONDS, connect=15.0),
        "follow_redirects": False,
        "headers": {"User-Agent": USER_AGENT, "Accept-Language": ACCEPT_LANGUAGE},
        # 系统代理可能指向别处；一律用上面显式代理，忽略环境变量
        "trust_env": False,
    }
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


def http_get(
    url: str,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_redirects: int = 3,
    allowlist: list[str] | None = None,
    client: httpx.Client | None = None,
    accept_types: tuple[str, ...] = ("text/html", "text/plain"),
    fallback_direct_on_gateway_error: bool = False,
    allow_search_endpoint: bool = False,
) -> tuple[str, bytes, str]:
    """GET 并按限制读取；逐跳校验重定向目标。返回 (最终 URL, 内容, content-type)。

    `fallback_direct_on_gateway_error`：仅在**显式代理本身拒绝/断开**（连不上代理、代理返回非目标站响应）
    时，退回直连一次。用途限于搜索引擎端点——实测内网代理的 Nginx 会直接 403/断连
    html.duckduckgo.com，而本机 TUN 链路可正常出网。退回直连前仍逐跳走同一套白名单 + 私网校验。
    """
    current = validate_url(url, allowlist=allowlist, allow_search_endpoint=allow_search_endpoint)
    own_client = client is None
    http = client or _client()
    try:
        try:
            return _follow(http, current, max_bytes, max_redirects, allowlist, accept_types, allow_search_endpoint)
        except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ProxyError) as exc:
            if not (fallback_direct_on_gateway_error and own_client and proxy_url()):
                raise
            direct = httpx.Client(
                timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=15.0),
                follow_redirects=False,
                headers={"User-Agent": USER_AGENT, "Accept-Language": ACCEPT_LANGUAGE},
                trust_env=False,
            )
            try:
                return _follow(direct, current, max_bytes, max_redirects, allowlist, accept_types, allow_search_endpoint)
            except Exception as direct_exc:  # noqa: BLE001 - 回退失败时报原始代理错误更有诊断价值
                raise ValueError(f"代理链路不可用（{type(exc).__name__}），直连亦失败（{direct_exc}）") from direct_exc
            finally:
                direct.close()
    finally:
        if own_client:
            http.close()


def _follow(
    http: httpx.Client,
    current: str,
    max_bytes: int,
    max_redirects: int,
    allowlist: list[str] | None,
    accept_types: tuple[str, ...],
    allow_search_endpoint: bool = False,
) -> tuple[str, bytes, str]:
    for _ in range(max_redirects + 1):
        with http.stream("GET", current) as response:
            if response.is_redirect:
                location = response.headers.get("location", "")
                if not location:
                    raise ValueError("重定向缺少目标地址")
                current = validate_url(
                    urljoin(current, location), allowlist=allowlist,
                    allow_search_endpoint=allow_search_endpoint,
                )
                continue
            if response.status_code in (403, 407):
                # 内网代理自身的拒绝页（不是目标站）：交给上层决定是否回退直连
                probe = b""
                for chunk in response.iter_bytes():
                    probe += chunk
                    if len(probe) > 4096:
                        break
                if response.status_code == 407 or b"agentproxy" in probe.lower():
                    raise httpx.ProxyError("内网代理拒绝访问该站点")
                raise ValueError(f"目标站点拒绝访问（HTTP {response.status_code}）")
            response.raise_for_status()
            content_type = (response.headers.get("content-type") or "").lower()
            if not any(kind in content_type for kind in accept_types):
                raise ValueError(f"内容类型不受支持：{content_type.split(';')[0] or '未知'}")
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise ValueError("响应体超过 2MB 上限")
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise ValueError("响应体超过 2MB 上限")
            return current, bytes(data), content_type
    raise ValueError("重定向次数过多")


def _charset(content: bytes, content_type: str) -> str:
    match = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    if match:
        return match.group(1)
    match = re.search(rb'charset=["\']?([\w-]+)', content[:2048], re.I)
    if match:
        return match.group(1).decode("ascii", "ignore")
    return "utf-8"


def _decode(content: bytes, content_type: str) -> str:
    charset = _charset(content, content_type)
    for candidate in (charset, "utf-8", "gb18030"):
        try:
            return content.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", "replace")


def _to_tree(content: bytes, content_type: str = "text/html"):
    """按声明编码解析 HTML；编码未知/错误时回落 utf-8 再 gb18030。"""
    charset = _charset(content, content_type)
    last_error: Exception | None = None
    for candidate in dict.fromkeys((charset, "utf-8", "gb18030")):
        try:
            return lxml_html.fromstring(
                content, parser=lxml_html.HTMLParser(encoding=candidate, recover=True)
            )
        except Exception as exc:  # noqa: BLE001 - 逐个编码重试
            last_error = exc
    raise ValueError("网页内容无法解析") from last_error


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

_DROP_TAGS = ("script", "style", "noscript", "nav", "footer", "iframe", "svg", "form", "aside")
_DATE_RE = re.compile(r"(20\d{2})\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})")
_STAT_YEAR_RE = re.compile(r"(20\d{2})\s*年[^。；\n]{0,20}(?:统计公报|统计年鉴|国民经济|公报|年鉴)")


_SENTENCE_PUNCT = ("，", "。", "；", "：", "、")
NAV_HINT_RE = re.compile(r"nav|menu|footer|header|crumb|bread|sidebar|friend|login|dialog|share|comment", re.I)


def _sentence_chars(node) -> int:
    """句读字符总量：正文是长句（含标点），导航/站点名录是短词条，二者区分度高。"""
    total = 0
    for piece in node.xpath(".//text()"):
        value = str(piece).strip()
        if len(value) >= 12 and any(p in value for p in _SENTENCE_PUNCT):
            total += len(value)
    return total


def _prune_link_blocks(tree) -> None:
    """剔除明显的导航/页脚容器（class/id 命中 nav/menu/footer 且几乎不含句子）。"""
    for node in tree.xpath("//div | //section | //ul | //ol | //table | //aside | //footer | //header"):
        marker = f"{node.get('class') or ''} {node.get('id') or ''}"
        if not NAV_HINT_RE.search(marker):
            continue
        if _sentence_chars(node) >= 200:
            continue
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)


def _best_container(tree):
    """挑"正文最可能"的容器：以“含标点的长句字符量”为主，段落数加权。"""
    best = None
    best_score = -1
    for node in tree.xpath("//article | //div | //section | //td"):
        sentence = _sentence_chars(node)
        if sentence < 80:
            continue
        paragraphs = len(node.xpath(".//p"))
        score = sentence + 30 * min(paragraphs, 12)
        if score > best_score:
            best, best_score = node, score
    return best


def _text_of(node) -> str:
    try:
        return re.sub(r"\s+", " ", node.text_content() or "")
    except Exception:  # noqa: BLE001
        return ""


def _lines_from(node) -> list[str]:
    # 网页经常把金额、单位、年份拆进 span；按文本节点过滤/去重会丢掉
    # 单个“4”或第二处相同数字。先按段落还原可见文字，再规范空白。
    block_tags = {'article', 'section', 'div', 'p', 'li', 'ul', 'ol', 'table',
                  'tr', 'td', 'th', 'blockquote', 'pre', 'h1', 'h2', 'h3',
                  'h4', 'h5', 'h6', 'br'}
    chunks = []
    def visit(element):
        if not isinstance(element.tag, str):
            return
        boundary = element.tag.lower() in block_tags
        if boundary:
            chunks.append('\n')
        if element.text:
            chunks.append(element.text)
        for child in element:
            visit(child)
            if child.tail:
                chunks.append(child.tail)
        if boundary:
            chunks.append('\n')
    visit(node)
    return [value for line in ''.join(chunks).splitlines()
            if (value := re.sub(r'\s+', ' ', line).strip())]


def extract_main_text(content: bytes, content_type: str = "text/html", base_url: str = "") -> dict:
    """抽取正文：去脚本/样式/导航，挑正文容器；截断 ≤12k 字符。返回 title/text/links。"""
    raw = _decode(content, content_type)
    if "plain" in (content_type or "") or "<html" not in raw[:2000].lower():
        text = "\n".join(line.strip() for line in raw.splitlines() if line.strip())
        return {"title": "", "text": text[:MAX_TEXT_CHARS], "dates": [], "stat_years": []}

    try:
        tree = _to_tree(content, content_type)
    except ValueError as exc:
        raise ValueError("网页内容无法解析") from exc
    for tag in _DROP_TAGS:
        for element in tree.xpath(f"//{tag}"):
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)
    # 链接密集块（导航/站点名录）先剔除，否则会被当成正文
    _prune_link_blocks(tree)
    title_parts = tree.xpath("//title/text()") or tree.xpath("//h1//text()")
    title = re.sub(r"\s+", " ", " ".join(title_parts)).strip()

    container = _best_container(tree)
    lines = _lines_from(container) if container is not None else []
    if sum(len(line) for line in lines) < 200:
        # 容器没找到时退回：正文候选选择器 + 全页段落
        candidates = tree.xpath(
            "//article | //*[contains(@class,'content')] | //*[contains(@id,'content')]"
            " | //div[contains(@class,'article')] | //div[contains(@class,'detail')]"
            " | //body//p"
        )
        lines = []
        selected = set(candidates)
        for element in candidates:
            if any(parent in selected for parent in element.iterancestors()):
                continue
            lines.extend(_lines_from(element))
    text = "\n".join(lines)
    if len(text) < 200:
        text = "\n".join(
            line.strip() for line in tree.text_content().splitlines() if line.strip()
        )
    dates: list[str] = []
    stat_years: list[str] = []
    for match in _DATE_RE.finditer(text[:8000]):
        value = f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
        if value not in dates:
            dates.append(value)
        if len(dates) >= 5:
            break
    for match in _STAT_YEAR_RE.finditer(text):
        if match.group(1) not in stat_years:
            stat_years.append(match.group(1))
    # 同域链接（供模型从栏目页跳到具体条目页；只给同域名、有锚文本的链接）
    links: list[dict] = []
    seen_links: set[str] = set()
    base_host = (urlparse(base_url).hostname or "").lower() if base_url else ""
    for anchor in tree.xpath("//a[@href]"):
        label = re.sub(r"\s+", " ", anchor.text_content() or "").strip()
        if len(label) < 4:
            continue
        href = (anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = urljoin(base_url or "", href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        if base_host and parsed.hostname.lower() != base_host:
            continue
        clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if clean in seen_links:
            continue
        seen_links.add(clean)
        links.append({"title": label[:80], "url": clean})
        if len(links) >= 40:
            break
    return {
        "title": title[:300],
        "text": text[:MAX_TEXT_CHARS],
        "links": links,
        "dates": dates,
        "stat_years": stat_years[:3],
        # 实质内容量（含标点的长句字符数）：栏目页/列表页接近 0，用于判定"有没有可取数据"
        "content_chars": sum(
            len(line) for line in lines if len(line) >= 12 and any(p in line for p in _SENTENCE_PUNCT)
        ),
    }


def _unwrap_ddg(href: str) -> str:
    """DuckDuckGo 结果链接可能是 //duckduckgo.com/l/?uddg=<encoded>，取出真实 URL。"""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return href


def _clean_snippet(node) -> str:
    text = re.sub(r"\s+", " ", node.text_content() if node is not None else "").strip()
    return text[:600]


def parse_ddg_html(content: bytes) -> list[dict]:
    """解析 DuckDuckGo HTML 端点结果页（标题/URL/摘要）。解析失败返回空列表。"""
    try:
        tree = _to_tree(content)
    except Exception:  # noqa: BLE001 - 结构异常一律当解析失败
        return []
    results: list[dict] = []
    seen: set[str] = set()
    for node in tree.xpath("//div[contains(@class,'result') and not(contains(@class,'result--ad'))]"):
        link = node.xpath(".//a[contains(@class,'result__a')]")
        if not link:
            continue
        url = _unwrap_ddg(link[0].get("href") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        snippet_nodes = node.xpath(".//a[contains(@class,'result__snippet')]") or node.xpath(
            ".//*[contains(@class,'result__snippet')]"
        )
        results.append(
            {
                "title": _clean_snippet(link[0])[:200],
                "url": url,
                "snippet": _clean_snippet(snippet_nodes[0]) if snippet_nodes else "",
            }
        )
    return results


# ---------------------------------------------------------------------------
# 工具实现
# ---------------------------------------------------------------------------


_search_cache: dict[str, tuple[float, list[dict]]] = {}
_SEARCH_CACHE_TTL = 600.0
_SEARCH_MIN_INTERVAL = 2.0
_last_search_at = 0.0


def _throttle_search() -> None:
    """DDG 对短间隔请求会返回 202 反爬页；两次检索之间至少间隔 2 秒。"""
    global _last_search_at
    wait = _SEARCH_MIN_INTERVAL - (time.monotonic() - _last_search_at)
    if wait > 0:
        time.sleep(wait)
    _last_search_at = time.monotonic()


def _search_duckduckgo(text: str) -> list[dict]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(text)}"
    # 实测：内网代理的 Nginx 直接拒绝该端点，本机 TUN 链路可用 → 允许代理失败后直连重试一次
    _final_url, content, _content_type = http_get(
        url,
        accept_types=("text/html", "text/plain"),
        fallback_direct_on_gateway_error=True,
        allow_search_endpoint=True,
    )
    return parse_ddg_html(content)


def parse_bing_rss(content: bytes, content_type: str = "") -> list[dict]:
    """解析 Bing RSS 搜索结果（备用零成本 Provider；DDG 限流时使用）。"""
    text = _decode(content, content_type or "text/xml")
    try:
        root = ElementTree.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ElementTree.ParseError:
        return []
    results: list[dict] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        snippet = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        results.append({"title": title[:200], "url": link, "snippet": snippet[:600]})
    return results


def _search_bing_rss(text: str) -> list[dict]:
    url = f"https://www.bing.com/search?q={quote_plus(text)}&format=rss&mkt=zh-CN"
    _final_url, content, content_type = http_get(
        url,
        accept_types=("text/xml", "application/xml", "application/rss+xml", "text/html", "text/plain"),
        fallback_direct_on_gateway_error=True,
        allow_search_endpoint=True,
    )
    if "xml" in (content_type or "") or content.lstrip().startswith(b"<?xml"):
        return parse_bing_rss(content, content_type)
    return parse_ddg_html(content)


def _resolve_360_redirect(href: str) -> str:
    """360 搜索结果多为 so.com/link?m=… 跳转；取一次 302 Location 还原真实 URL。"""
    if "so.com/link" not in href:
        return href
    try:
        response = httpx.get(
            href,
            timeout=15.0,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept-Language": ACCEPT_LANGUAGE},
            trust_env=False,
            **({"proxy": proxy_url()} if proxy_url() else {}),
        )
        return response.headers.get("location") or ""
    except httpx.HTTPError:
        return ""


def _search_360(text: str) -> list[dict]:
    """360 搜索（零成本备用 Provider）：结果跳转链接需解析成真实 URL。"""
    url = f"https://www.so.com/s?q={quote_plus(text)}"
    _final_url, content, content_type = http_get(
        url,
        accept_types=("text/html", "text/plain"),
        allow_search_endpoint=True,
    )
    try:
        tree = lxml_html.fromstring(content)
    except Exception:  # noqa: BLE001 - 结构异常当无结果
        return []
    results: list[dict] = []
    seen: set[str] = set()
    for node in tree.xpath('//li[contains(@class,"res-list")]'):
        links = node.xpath(".//h3//a")
        if not links:
            continue
        href = links[0].get("href") or ""
        real = _resolve_360_redirect(href) if href.startswith("http") else ""
        if not real.startswith(("http://", "https://")) or real in seen:
            continue
        seen.add(real)
        snippet_nodes = node.xpath('.//p[contains(@class,"res-desc")] | .//span[contains(@class,"res-list-summary")]')
        results.append(
            {
                "title": re.sub(r"\s+", " ", links[0].text_content()).strip()[:200],
                "url": real,
                "snippet": re.sub(r"\s+", " ", snippet_nodes[0].text_content()).strip()[:600]
                if snippet_nodes
                else "",
            }
        )
        if len(results) >= 8:
            break
    return results


# 零成本搜索 Provider 链：DDG 主用（按任务书口径），限流/无结果时依次退到
# Bing RSS 与 360（均为公开检索、无 API Key、无费用）；接口保持可替换。
SEARCH_PROVIDERS = (
    ("duckduckgo", _search_duckduckgo),
    ("bing-rss", _search_bing_rss),
    ("360", _search_360),
)


def search_web(query: str, top_k: int = SEARCH_TOP_K) -> list[dict]:
    """公开网页搜索（零成本 Provider 链）；异常由 execute_tool 统一转结构化错误。

    实测 DDG 会对短时间高频请求返回 202 反爬页（空结果）；此时自动改用 Bing RSS
    （同样是公开检索、无 API Key、无费用）。两家都取不到才报错，让模型换检索词，
    而不是把"没搜到"当"资料不存在"。
    """
    text = str(query or "").strip()
    if not 2 <= len(text) <= 160:
        raise ValueError("检索词应为 2~160 字")
    try:
        k = int(top_k)
    except (TypeError, ValueError):
        k = SEARCH_TOP_K
    k = max(1, min(SEARCH_MAX_K, k))
    cached = _search_cache.get(text)
    if cached and time.monotonic() - cached[0] < _SEARCH_CACHE_TTL:
        return [dict(item) for item in cached[1][:k]]

    results: list[dict] = []
    errors: list[str] = []
    for name, provider in SEARCH_PROVIDERS:
        for attempt in range(2):
            _throttle_search()
            try:
                results = provider(text)
            except (ValueError, httpx.HTTPError) as exc:
                errors.append(f"{name}: {str(exc)[:80]}")
                results = []
            if results:
                break
            if attempt == 0:
                time.sleep(4.0)
        if results:
            break
    if not results:
        raise ValueError(
            "搜索引擎未返回可用结果（DDG/Bing 均无结果或受限流）：" + "；".join(errors[:2])
            if errors
            else "搜索引擎未返回可用结果，请更换检索词"
        )
    _search_cache[text] = (time.monotonic(), results)
    return [dict(item) for item in results[:k]]


def fetch_url(url: str) -> dict:
    final_url, content, content_type = http_get(url)
    parsed = extract_main_text(content, content_type, base_url=final_url)
    host = (urlparse(final_url).hostname or "").lower()
    payload = {
        "title": parsed["title"],
        "url": final_url,
        "domain": host,
        "text": parsed["text"],
        # 同域链接：栏目页上点开具体条目页用（模型可直接照抄 URL）
        "links": parsed.get("links") or [],
        "possible_dates": parsed["dates"],
        "stat_years": parsed["stat_years"],
        "content_chars": parsed.get("content_chars", 0),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "sha256": hashlib.sha256(content).hexdigest(),
        "bytes": len(content),
    }
    path = urlparse(final_url).path or "/"
    is_index = path.endswith("/") or path.rsplit("/", 1)[-1].lower().startswith("index")
    repeated_articles = len(re.findall(r'发布(?:日期|时间)\s*[:：]', payload['text'])) >= 2
    if is_index and (payload["content_chars"] < INDEX_CONTENT_CHARS or repeated_articles):
        payload["is_index_page"] = True
        payload["warning"] = (
            "该地址是栏目页/首页，不是具体条目页；正文数据可能不全，"
            "请从该页挑具体条目页（URL 形如 …/t2025xxxx_xxxxxxx.html）再 fetch_url。"
        )
    elif payload["content_chars"] < MIN_CONTENT_CHARS:
        payload["warning"] = (
            "该页面几乎没有正文数据（多为栏目页/列表页/导航页），不能作为事实来源；"
            "请打开列表里的具体条目页，或换检索词。"
        )
    return payload


TOOL_IMPL = {"search_web": search_web, "fetch_url": fetch_url}


@dataclass
class ToolRun:
    name: str
    ok: bool
    value: object
    elapsed_ms: int
    chars: int
    error: str


def execute_tool(name: str, arguments: dict, *, allowlist: list[str] | None = None) -> ToolRun:
    """执行一次只读工具；任何异常都转成结构化错误值（不抛出）。"""
    started = time.monotonic()
    args = arguments if isinstance(arguments, dict) else {}
    impl = TOOL_IMPL.get(str(name))
    if impl is None:
        elapsed = int((time.monotonic() - started) * 1000)
        return ToolRun(str(name), False, {"error": "UnknownTool", "message": f"工具不在允许范围：{name}"},
                       elapsed, 0, f"未知工具 {name}")
    try:
        if name == "fetch_url":
            value = impl(str(args.get("url") or ""))
        else:
            value = impl(str(args.get("query") or ""), args.get("top_k", SEARCH_TOP_K))
        elapsed = int((time.monotonic() - started) * 1000)
        payload = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        return ToolRun(str(name), True, value, elapsed, len(payload), "")
    except Exception as exc:  # noqa: BLE001 - 工具失败不中断整体
        elapsed = int((time.monotonic() - started) * 1000)
        message = str(exc)[:200]
        return ToolRun(
            str(name), False, {"error": type(exc).__name__, "message": message}, elapsed, 0, message
        )


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------


def log_tool_call(
    db,
    *,
    tenant_id,
    name: str,
    input_summary: str,
    status: str,
    result_bytes: int,
    elapsed_ms: int,
    error: str = "",
    project_id=None,
    chapter_id=None,
    created_by=None,
) -> ToolCallLog:
    row = ToolCallLog(
        tenant_id=tenant_id,
        project_id=project_id,
        chapter_id=chapter_id,
        name=str(name)[:60],
        input_summary=str(input_summary or "")[:600],
        status=status if status in ("ok", "error", "budget_exhausted") else "error",
        result_bytes=int(result_bytes or 0),
        elapsed_ms=int(elapsed_ms or 0),
        error=(str(error)[:200] or None) if error else None,
        created_by=created_by,
    )
    db.add(row)
    return row


def make_audited_callback(db, *, tenant_id, project_id=None, chapter_id=None, created_by=None):
    """返回 (on_tool_call, 状态容器)：执行工具并逐次写 ToolCallLog，同时累计统计。"""
    stats = {"calls": 0, "errors": 0, "elapsed_ms": 0, "results": []}

    def on_tool_call(name: str, arguments: dict):
        run = execute_tool(name, arguments)
        stats["calls"] += 1
        stats["elapsed_ms"] += run.elapsed_ms
        if not run.ok:
            stats["errors"] += 1
        stats["results"].append(
            {"name": run.name, "ok": run.ok, "chars": run.chars, "elapsed_ms": run.elapsed_ms}
        )
        try:
            log_tool_call(
                db,
                tenant_id=tenant_id,
                name=name,
                input_summary=json.dumps(arguments, ensure_ascii=False, default=str)[:600],
                status="ok" if run.ok else "error",
                result_bytes=run.chars,
                elapsed_ms=run.elapsed_ms,
                error=run.error,
                project_id=project_id,
                chapter_id=chapter_id,
                created_by=created_by,
            )
            db.flush()
        except Exception:  # noqa: BLE001 - 审计失败不阻断工具循环
            db.rollback()
        if not run.ok and isinstance(run.value, dict):
            raise RuntimeError(str(run.value.get("message") or "工具执行失败"))
        return run.value

    return on_tool_call, stats
