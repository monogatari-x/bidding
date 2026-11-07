"""Record the final export pages actually inspected by GPT; no business text edits."""
from pathlib import Path
import hashlib
import json
from datetime import datetime, timezone

root = Path(__file__).resolve().parents[1] / 'var/quality/s2-implementation-2026-10-29/d51-review/export-1552-final'
job = json.loads((root / 'export-job.json').read_text('utf-8'))
audit = json.loads((root / 'page-audit.json').read_text('utf-8'))
pages = sorted({2, 8, 219, *range(40, 49), *range(150, 159), *range(166, 194)})
sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
assert audit['page_count'] == 225
assert job['id'] == '6de618b0-9546-4716-89ce-2212b38dcf5e'
assert sha(root / 'product-export.docx') == job['sha256']
data = {
    'reviewer': 'GPT', 'reviewed_at': datetime.now(timezone.utc).isoformat(),
    'export_job_id': job['id'], 'docx_sha256': job['sha256'],
    'pdf_sha256': sha(root / 'rendered/product-export.pdf'),
    'page_count': 225, 'render_dpi': 100, 'reviewed_pages': pages,
    'target_pages_complete': True, 'whole_book_visual_review': False,
    'blocking_layout_findings': [],
    'scope': {
        'measures': [150, 158], 'difficulty': [166, 173],
        'suggestions': [174, 181], 'followup': [182, 190],
        'organization_chapter_layout_only': [40, 48],
        'toc_samples': [2, 8], 'coverage_appendix': [191, 193],
        'paragraph_anchor_sample': [219],
    },
    'observations': [
        '四章最终正文、图表及当前问题状态逐页查看，无截字、表格越界、图表遮挡或孤立图题。',
        '第41/151/184页组织关系图与对应表内父节点一致；不同父节点没有连接到错误的公共总线。',
        '第153/187页流程图节点和箭头清晰完整；跨页表头重复，内容可读。',
        '第158页旧关键线路偏差问题为复核通过；实际资料缺项仍保留，未伪造业务确认。',
        '第219页表格0004/0005用原文段落锚点并明确非页码；没有伪造2601/2690页。',
    ],
    'known_limits': [
        '审阅草稿含问题清单及来源附录，不能直接作为正式投标文件。',
        '只看上述49页，不宣称全225页视觉验收。',
        '目录有156项标题与导航缓存，没有页码缓存；Word更新目录域仍需另验。第8页是目录尾页，非空白页。',
        '第175/176页八列表可读，但长事实依据列较窄，后续可优化表宽；本轮未改变业务表格文本。',
        '第4章正文/sidecar不是本轮四章验收对象。其三级职能分类与两级父子表的表达、已出图后旧问题仍称仅有表格，以及第47/48页历史检查状态，留作该章后续审读任务，不算已修。',
        '第192页覆盖数是既有结构映射结果，不能视为真实正文评分满足度；内容聚合覆盖另列待办。',
    ],
    'image_sha256': {str(n): sha(root / f'rendered/page-{n}.png') for n in pages},
}
assert len(pages) == 49
target = root / 'visual-review.json'
assert not target.exists(), 'Do not overwrite a completed visual review'
target.write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'reviewed_pages': len(pages), 'page_count': 225, 'blocking_layout_findings': []}))
