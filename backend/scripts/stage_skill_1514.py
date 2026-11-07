"""Complete atlas planning from the actual reference, without altering frozen predecessors."""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    parent=OUT/'candidate-1.5.14'
    if parent.exists():raise RuntimeError('Frozen candidate exists')
    old=skills.load_skill(root=OUT/'candidate-1.5.13');target=parent/'water_design_v1';shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'));m.update(version='1.5.14',description_notes='D25 reference atlas p2602-p2644: grouped drawing deliverables, inputs, stage depth and selection conditions; awaiting final acceptance');p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),encoding='utf-8')
    note=('图册是单独需要组织的交付维度，不能仅以成果矩阵里的“图纸”二字代替。按工程任务、阶段和设计对象列分组图册目录，'
          '各组明确图种、需要表达的内容、输入依赖和出图深度/采用条件。河道工程按实际对象考虑水文、工程地质、工程总体与河势、'
          '堤防结构及地基、疏浚与穿堤排水、施工组织导流、监测管理、水保环保及用地；对象不存在或不属实际任务时不机械照搬参考图种，'
          '独立专项成果按真实采购边界。已有方案示意与履约后形成的工程图分层：方法示意不声称为已完成的工程布置；'
          '工程图须有统一坐标高程、桩号、图例和与计算/工程量一致的表达，比例与图幅按测量精度、设计阶段及表达需要确定，'
          '无依据不填固定比例、图号、尺寸、地层或水位。图册清单可为分组清单或目录表，需与正文、成果矩阵和设备成图能力核对。')
    p=target/'river_methods.yaml';d=yaml.safe_load(p.read_text('utf-8'));d['专业接口与成果校审交付']+='\n'+note+'\n';d['勘察设计设备配置与使用安排']+='\n设备疑点检查须覆盖全章表格与使用/检校说明。已在表内保留疑点，不代表段落可继续假定信号类型或把陌生设备与已知设备组成未获证明的联动试验。\n';p.write_text(yaml.safe_dump(d,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'professional_sections.yaml';d=yaml.safe_load(p.read_text('utf-8'));next(x for x in d['river'] if x['title']=='专业接口与成果校审交付')['point']+=' '+note;p.write_text(yaml.safe_dump(d,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'river_methods_sources.json';d=json.loads(p.read_text('utf-8'));d['version']='1.5.14';d['atlas_review_1514']={'reference_sha256':'6309c1626c3f4c5f079f15b55600869b86b5a59fa6e474dbcdb9923d0bd9d161','anchors':['p2602-p2644'],'finding':'Distributed drawing mentions do not replace grouped atlas planning; do not import reservoir drawings or real dimensions blindly','status':'candidate; actual output and final acceptance pending'};p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
    s=skills.load_skill(root=parent);record={'root':str(parent.resolve()),'version':s['version'],'content_hash':s['content_hash'],'files':s['files'],'business_accepted':False};(OUT/'candidate-1.5.14.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])

if __name__=='__main__':main()
