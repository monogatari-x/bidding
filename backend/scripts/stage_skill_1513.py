"""把已发现的反复错分，转为可执行的正面分层方法；保留旧候选。"""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent=OUT/'candidate-1.5.13'
    if parent.exists():raise RuntimeError('Frozen candidate exists')
    old=skills.load_skill(root=OUT/'candidate-1.5.12');target=parent/'water_design_v1';shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';manifest=yaml.safe_load(p.read_text('utf-8'))
    manifest.update(version='1.5.13',description_notes='D25: positive construction diversion decision axes after independent review; candidate awaiting actual DeepSeek validation')
    p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    p=target/'river_methods.yaml';methods=yaml.safe_load(p.read_text('utf-8'))
    methods['施工组织与导流设计']+='''
分层组织的正面写法：先逐条说明三个维度的选择依据，再组合验证。导流布置与分期维度写河段/工作面、导流通道和施工时段如何组织；围堰材料与结构维度按料源、地基、挡水高度、施工拆除条件选择适用结构，若列候选可比较经条件筛选的土石、钢板桩等材料结构类别，不预定本项目全部适用；堰顶过水性维度仅比较是否允许堰顶过水及防护、工况要求。三者组合后核过流、稳定、防渗、占用及拆除衔接。
分类关系：土石围堰可再按是否允许堰顶过水细分，因此“土石围堰（含不过水）”与“过水土石围堰”存在包含关系，不能作为互斥材料候选；“分段过流”是导流组织方式，不是围堰材料型式。允许堰顶过水与河床/导流通道能过流也不是同一条件。材料未知时可写筛选依据而不硬列方案，但须保留每一维度的操作、采用条件和复核内容。
'''
    p.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'river_methods_sources.json';provenance=json.loads(p.read_text('utf-8'));provenance.update(version='1.5.13',positive_comparison_axes='D25 rev20/rev21 independent review: inclusion and decision-axis errors retained after negative-only repairs; no project parameter transferred')
    p.write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
    skill=skills.load_skill(root=parent)
    record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True}
    (OUT/'candidate-1.5.13.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(skill['version'],skill['content_hash'])


if __name__=='__main__':main()
