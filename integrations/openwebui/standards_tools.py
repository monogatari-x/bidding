"""
title: 规范原文检索（内网库，版本待核）
author: 院内技术标平台
version: 1.0.0
description: 只读查询内网规范库及完整原段。检索命中不代表规范现行有效，不调用问答模型。
"""
# Generated from backend/app/services/standards_gateway.py; keep the client in sync.
"""Read-only adapter for the observed standards library API, not a status authority.

No RAG generation or mutation endpoints are exposed. Retrieved extracts remain
candidate evidence until source, edition, validity and applicability are checked.
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler


class StandardsGatewayError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise StandardsGatewayError('规范库返回重定向，未向其他地址发送请求。')


class StandardsGateway:
    def __init__(self, base_url='http://192.168.17.169:8000', timeout=20, max_bytes=4 * 1024 * 1024):
        parsed = urlsplit(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
            raise ValueError('规范库地址必须是管理员设置的服务 origin，不能含路径、账号或查询参数')
        self.base_url = base_url.rstrip('/')
        self.timeout = min(45, max(1, timeout))
        self.max_bytes = max_bytes

    def _json(self, path, payload=None):
        request = Request(self.base_url + path,
            data=json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None,
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
        # This is a configured intranet service. Never send it through ambient
        # internet proxies; never follow redirects to another service.
        try:
            with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=self.timeout) as response:
                raw = response.read(self.max_bytes + 1)
                if len(raw) > self.max_bytes:
                    raise StandardsGatewayError('规范库响应超过读取上限，未截断为可引用原文。')
                data = json.loads(raw.decode('utf-8'))
                if not isinstance(data, dict):
                    raise ValueError('Expected JSON object')
                return data
        except StandardsGatewayError:
            raise
        except Exception as exc:
            # Avoid echoing response bodies or infrastructure credentials.
            raise StandardsGatewayError('规范库调用失败：' + type(exc).__name__) from exc

    @staticmethod
    def _code(value):
        return re.sub(r'\s+', '', value or '').translate(str.maketrans({'∕': '/', '／': '/', '—': '-', '－': '-'})).upper()

    def search(self, query, *, standard_number='', limit=3):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise ValueError('检索词须为1至200字符；仅发送规范关键词，不发送项目原文或企业材料')
        limit = min(5, max(1, int(limit)))
        data = self._json('/api/search', {'q': query.strip(), 'limit_files': limit, 'limit_paras': 5,
                                        'mode': 'para', 'sort_by': 'relevance'})
        files = []
        for item in data.get('files', []):
            if standard_number and self._code(item.get('std_no')) != self._code(standard_number):
                continue  # A mention in another standard is not the target code.
            if type(item.get('file_id')) is not int or not isinstance(item.get('paragraphs'), list):
                continue
            files.append({k: item.get(k) for k in ('file_id', 'filename', 'std_no', 'std_name', 'year', 'std_type')}
                         | {'matches': [{k: p.get(k) for k in ('seg_id', 'seg_type', 'para_no')}
                                        for p in item['paragraphs'][:5]],
                            'content_url': f"{self.base_url}/api/files/{item['file_id']}/content"})
            if len(files) == limit:
                break  # Upstream was observed returning more than limit_files.
        return {'status': 'candidate', 'validity_verified': False, 'files': files,
                'warning': '检索命中不证明规范现行有效；须用get_clause读取完整原段，核对正文/条文说明及适用范围。'}

    def get_clause(self, file_id, seg_id):
        if type(file_id) is not int or type(seg_id) is not int or min(file_id, seg_id) < 1:
            raise ValueError('file_id与seg_id须为检索返回的正整数')
        path = f'/api/files/{file_id}/content'
        data = self._json(path)
        if data.get('file_id') != file_id:
            raise StandardsGatewayError('规范库返回的文件身份不一致')
        paragraphs = data.get('paragraphs')
        if not isinstance(paragraphs, list):
            raise StandardsGatewayError('规范库缺少完整段落列表')
        matches = [p for p in paragraphs if p.get('seg_id') == seg_id]
        if len(matches) != 1 or not isinstance(matches[0].get('content'), str) or not matches[0]['content'].strip():
            raise StandardsGatewayError('目标原文段不存在或不唯一，不能用搜索摘要代替')
        paragraph = matches[0]
        text = paragraph['content']  # Retain exactly; no highlight/HTML rewriting.
        return {'status': 'candidate', 'validity_verified': False,
            **{k: data.get(k) for k in ('file_id', 'filename', 'std_no', 'std_name', 'year', 'std_type')},
            'seg_id': seg_id, 'clause': paragraph.get('para_no'), 'segment_type': paragraph.get('seg_type'),
            'text': text, 'content_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'source_url': self.base_url + path, 'page': None,
            'fetched_at': datetime.now(timezone.utc).isoformat(),
            'warning': '这是内网库原段，未核验官方原件、现行状态、生效/废止日期和工程适用性；可能为条文说明。'}

    def retrieve(self, query, *, standard_number='', limit=2):
        """At most three source reads, one complete paragraph per matched file."""
        results, errors = [], []
        found = self.search(query, standard_number=standard_number, limit=min(3, max(1, limit)))
        for file in found['files']:
            matches = sorted(file['matches'], key=lambda m: m.get('seg_type') != 'provision')
            match = next((m for m in matches if type(m.get('seg_id')) is int), None)
            if not match:
                continue
            try:
                item = self.get_clause(file['file_id'], match['seg_id'])
                if self._code(item.get('std_no')) != self._code(file.get('std_no')):
                    raise StandardsGatewayError('检索与原文版本不一致')
                results.append(item)
            except StandardsGatewayError as exc:
                errors.append({'file_id': file['file_id'], 'error': str(exc)})
        return {'status': 'candidate', 'validity_verified': False, 'extracts': results, 'errors': errors}


import asyncio
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        BASE_URL: str = Field(default="http://192.168.17.169:8000", description="管理员配置的内网规范服务地址")
        TIMEOUT: int = Field(default=20, ge=1, le=45, description="单次请求超时秒数")

    def __init__(self):
        self.valves = self.Valves()

    async def search_norms(self, query: str, standard_number: str = "", limit: int = 3) -> str:
        """检索规范关键词，返回规范编号及可回查的file_id/seg_id；须再读取完整原段。
        :param query: 规范编号或专业关键词；仅传规范关键词，不传项目原文、人员资料或企业秘密。
        :param standard_number: 可选完整规范编号（含年份），过滤仅提及该编号的其他规范。
        :param limit: 最多返回1至5个文件。
        """
        try:
            client = StandardsGateway(self.valves.BASE_URL, timeout=self.valves.TIMEOUT)
            result = await asyncio.to_thread(client.search, query, standard_number=standard_number, limit=limit)
            return json.dumps(result, ensure_ascii=False)
        except (ValueError, StandardsGatewayError) as exc:
            return json.dumps({"error": str(exc), "validity_verified": False}, ensure_ascii=False)

    async def get_norm_clause(self, file_id: int, seg_id: int) -> str:
        """读取检索命中的完整原文段。回答应引用规范编号、条号及file_id/seg_id，不将条文说明冒充强制条文。
        :param file_id: search_norms返回的file_id，不猜测。
        :param seg_id: 同一文件search_norms返回的seg_id，不猜测。
        """
        try:
            client = StandardsGateway(self.valves.BASE_URL, timeout=self.valves.TIMEOUT)
            result = await asyncio.to_thread(client.get_clause, file_id, seg_id)
            return json.dumps(result, ensure_ascii=False)
        except (ValueError, StandardsGatewayError) as exc:
            return json.dumps({"error": str(exc), "validity_verified": False}, ensure_ascii=False)
