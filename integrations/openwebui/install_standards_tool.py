"""Create just the reviewed standards tool through native OpenWebUI APIs.

Dry-run by default. Run where OpenWebUI is reachable; provide an admin bearer
token through PORTAL_ADMIN_TOKEN, never a command-line credential. Existing ID
with different code or grants aborts rather than overwriting user changes.
"""
import argparse
import ast
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.parse import quote

TOOL_ID = 'institute_standards_lookup_v1'
READ_GRANT = {'principal_type': 'user', 'principal_id': '*', 'permission': 'read'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError('Refusing API redirect')


MODEL_FIELDS = ('id', 'base_model_id', 'name', 'meta', 'params', 'access_grants', 'is_active')


def model_form(model):
    if any(k not in model for k in MODEL_FIELDS):
        raise RuntimeError('Model response lacks fields needed to preserve its configuration')
    form = deepcopy({k: model[k] for k in MODEL_FIELDS})
    form['access_grants'] = sorted(
        [{k: grant.get(k) for k in READ_GRANT} for grant in form['access_grants'] or []],
        key=lambda grant: json.dumps(grant, sort_keys=True))
    return form


def model_fingerprint(model):
    return hashlib.sha256(json.dumps({'form': model_form(model), 'version_id': model.get('version_id')},
                                    sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def model_binding(model):
    form = model_form(model)
    old = form['meta'].get('toolIds', [])
    if not isinstance(old, list) or any(not isinstance(x, str) for x in old):
        raise RuntimeError('Invalid existing model toolIds; inspect before modifying')
    form['meta']['toolIds'] = [*old] if TOOL_ID in old else [*old, TOOL_ID]
    return form


def install(base, token, content, *, apply=False, bind_model=None):
    ast.parse(content)
    digest = hashlib.sha256(content.encode()).hexdigest()
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def api(path, payload=None):
        request = Request(base.rstrip('/') + path,
            data=json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None,
            headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        with opener.open(request, timeout=30) as response:
            return json.load(response)

    user = api('/api/v1/auths/')
    if user.get('role') != 'admin':
        raise RuntimeError('An administrator is required')
    model, binding = None, None
    if bind_model:
        if bind_model != 'preset-water-scheme':
            raise RuntimeError('This installer only binds the reviewed water-scheme preset')
        model = api('/api/v1/models/model?id=' + quote(bind_model, safe=''))
        if model.get('id') != bind_model:
            raise RuntimeError('Unexpected model identity')
        binding = model_binding(model)
    listing = api('/api/v1/tools/')
    rows = listing.get('items', []) if isinstance(listing, dict) else listing
    existing = next((row for row in rows if row.get('id') == TOOL_ID), None)
    if existing:
        tool = api('/api/v1/tools/id/' + TOOL_ID)
        if tool.get('content') != content or READ_GRANT not in [
            {k: grant.get(k) for k in READ_GRANT} for grant in tool.get('access_grants', [])]:
            raise RuntimeError('Existing tool ID conflicts with reviewed code or sharing; no change made')
        result = {'status': 'already_installed', 'id': TOOL_ID, 'sha256': digest}
    else:
        result = {'status': 'created' if apply else 'ready_to_create', 'id': TOOL_ID,
                  'sha256': digest, 'access_grants': [READ_GRANT]}
    if binding:
        result['model'] = {'id': bind_model, 'old_toolIds': model['meta'].get('toolIds', []),
                           'new_toolIds': binding['meta']['toolIds'], 'preserved_fields': list(MODEL_FIELDS)}
    if not apply:
        return result
    if not existing:
        api('/api/v1/tools/create', {'id': TOOL_ID, 'name': '规范原文检索（版本待核）',
            'content': content, 'meta': {'description': '查询院内规范库完整原段；现行状态和工程适用性需核验。'},
            'access_grants': [READ_GRANT], 'commit_message': '新增院内规范原文只读查询工具，不调用问答模型'})
        tool = api('/api/v1/tools/id/' + TOOL_ID)
        if tool.get('content') != content or READ_GRANT not in [
                {k: grant.get(k) for k in READ_GRANT} for grant in tool.get('access_grants', [])]:
            raise RuntimeError('Created tool verification failed; inspect this tool only')
    if binding and model['meta'].get('toolIds', []) != binding['meta']['toolIds']:
        current = api('/api/v1/models/model?id=' + quote(bind_model, safe=''))
        if model_fingerprint(current) != model_fingerprint(model):
            raise RuntimeError('Model changed since preflight; tool may be installed, model was not overwritten')
        api('/api/v1/models/model/update', binding | {'commit_message': '仅追加规范原文只读工具，保留原模型设置'})
        after = api('/api/v1/models/model?id=' + quote(bind_model, safe=''))
        if model_form(after) != binding:
            raise RuntimeError('Model binding verification differs; inspect before further action')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--source', type=Path, default=Path(__file__).with_name('standards_tools.py'))
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--bind-model', choices=['preset-water-scheme'])
    args = parser.parse_args()
    result = install(args.base_url, os.environ['PORTAL_ADMIN_TOKEN'], args.source.read_text('utf-8'),
                     apply=args.apply, bind_model=args.bind_model)
    print(json.dumps(result, ensure_ascii=False))
