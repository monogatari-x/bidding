"""Apply explicitly requested forward writing preferences; no chapter acceptance claim."""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,SkillVersion
from app.services import skills,audit


def main():
    out=Path('var/quality/s2-implementation-2026-10-29')
    old=skills.load_skill()
    assert old['version']=='1.5.14' and old['content_hash']=='a93f3533e85cee5ef4d7346ce5b60f9ea3fad490afa3e04c587021dcb07a354e'
    prior=json.loads((out/'candidate-1.5.23.json').read_text('utf-8'))
    assert skills.load_skill(root=prior['root'])['content_hash']==prior['content_hash']
    candidate=out/'candidate-1.5.24'
    if candidate.exists():raise RuntimeError('Do not overwrite an existing candidate')
    shutil.copytree(prior['root'],candidate);package=candidate/'water_design_v1'
    path=package/'manifest.yaml';manifest=yaml.safe_load(path.read_text('utf-8'))
    manifest.update(version='1.5.24',status='draft',description_notes='D32 user-requested forward writing preferences enabled; whole-chapter acceptance pending; personnel candidate remains unaccepted')
    path.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    path=package/'system.md';lines=path.read_text('utf-8').splitlines()
    replacement='6. 工程合同数量的原始实质冲突一处完整写出总量、分段、合计、差值和已确定采用办法，不写编写或采用过程；不得杜撰发包人澄清。末位精度内差异按已校验总量书写，分段保留原值。区域背景的可选指标按适用较近的权威来源统一选取，只写选定事实，不把各版资料比较、差值或取数理由写进正文。'
    assert sum(line.startswith('6. 数值差异') for line in lines)==1
    path.write_text('\n'.join(replacement if line.startswith('6. 数值差异') else line for line in lines)+'\n',encoding='utf-8')
    path=package/'chapters/00-overview.md'
    with path.open('a',encoding='utf-8')as stream:
        stream.write('\n## 位置专题的正面写法\n“[县名]位于[行政位置]，东邻[地区]、南接[地区]、西界[地区]、北连[地区]，县域面积[统一选取值]。[河流]属[水系]，流域面积[有据数值]。本工程包括[招标载明的分段]。”直接列事实，行政范围和流域范围由各自指标名称表明；资料取舍留在内部，不写“各版资料存在两个数值”“本方案采用某值”及背景面积的差额。\n')
    skill=skills.load_skill(root=candidate)
    allowed={'manifest.yaml','system.md','chapters/00-overview.md','overview_sections.yaml'}
    assert set(old['files'])==set(skill['files'])
    assert all(old['files'][rel]==skill['files'][rel]for rel in old['files']if rel not in allowed)
    record={'root':str(candidate.resolve()),'version':skill['version'],'content_hash':skill['content_hash'],'files':skill['files'],
            'business_accepted':False,'basis':'User-directed writing configuration, not completed chapter validation'}
    (out/'candidate-1.5.24.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=skills.snapshot_current(old)
    assert skills.hash_file_index(skills.file_index({'root':archive}))==old['content_hash']
    assert not (old['root']/'versions'/skill['version']).exists()
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        active=skills.active_version_row(db)
        assert active.version==old['version'] and active.content_hash==old['content_hash']
        assert not db.query(SkillVersion).filter_by(skill_name=skill['name'],version=skill['version']).first()
        try:
            for rel in skill['files']:shutil.copy2(skill['root']/rel,old['root']/rel)
            installed=skills.load_skill();assert installed['content_hash']==skill['content_hash']
            row=skills.ensure_initial_version(db,installed,user)
            row.change_summary='D32按用户明确反馈启用生成前文风与正面段落范式：承接GLM的直接写作方向，撤销旧冲突说明强制句，背景综述/规模/现状前置指引。仅为用户要求的draft配置更新，不宣称工程概况验收；人员候选未采纳。'
            saved=skills.snapshot_current(installed);assert skills.hash_file_index(skills.file_index({'root':saved}))==installed['content_hash']
            detail={'from_version':old['version'],'version':installed['version'],'content_hash':installed['content_hash'],
                    'action':'user_directed_forward_writing_configuration','chapter_accepted':False,'whole_project_approved':False,
                    'personnel_candidate_accepted':False,'status':'draft','source_document':'docs/transfer/2026-10-30-D32-文风候选优化与工程概况对齐-GPT.md'}
            audit.record(db,user,'skill.apply_user_writing_policy','skill_version',row.id,detail);db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:shutil.copy2(archive/rel,old['root']/rel)
            raise
    (out/'d32-user-writing-policy-applied.json').write_text(json.dumps(detail,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(detail,ensure_ascii=False))


if __name__=='__main__':main()
