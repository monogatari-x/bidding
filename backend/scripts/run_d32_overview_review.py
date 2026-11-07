"""D32全文审读后的有限修正；配置DeepSeek写正文，不手工拼稿。"""
from pathlib import Path
from datetime import datetime
import json, sys, logging, argparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, ChapterRevision
from uuid import UUID
from app.services import chapter_generation as cg, professional_repair, skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
BASE = 'fba67a6f-10fa-45e2-b54d-a03ec27533b7'
FINDINGS = {
    key: '区域综述应客观介绍地方本身。保留有据的人口、文化、资源、产业政策和民生信息，省去段末机械附会的防洪保护意义；不另加评价、资料边界或免责句。保留原块及其正确引用。'
    for key in ('s1b2','s1b4','s1b5','s1b6','s1b7','s1b8','s1b9','s1b10')
}
FINDINGS['s1b5'] += '苹果等种植规模与同章较新统计公报不一致；综述写产业特色和已有品牌，省去冲突的可选旧面积，不把不同口径合成同一指标。'
FINDINGS['s1b8'] += '本段粮食48.7万亩/14.5万吨与同年度社会经济专题的47.75万亩/14.17万吨不同。核对给定来源统计期和发布日期，采用较新完整统计公报，或综述省去重复旧数，不能两套并列作同年度现值；不要向读者解释内部取数。'
FINDINGS.update({
    's1b26': '给定旧参考不是经核验的现行保护名录，不能直接抄其国家一类二类等级。仅保留有据物种和保护区，不输出未核等级；无须补免责声明。',
    's1b28': '县域面积当前已统一2256.47，旧土地段里的2256.56是可选旧值；省去旧总面积，不将当前面积反填2010统计。保留其余有据土地指标及原年代，不作各版差异说明。',
    's1b32': '矿产与河谷空间基本分离、矿业影响有限均无本项目调查支撑，删除这类结论；料场论证流程不属矿产背景。改写给定政府原文确实记载的矿业开发概况，不编料源位置、审批或储量。',
    's1b34': '与后段共同核清水能指标：本章综述已写较新县情可开发约70万千瓦，不能同时把旧17.93万千瓦当当前量。按给定原文年度、统计定义和发布时间选择；保留有据水资源信息，不自行推断年度或换算新比例，不写取数过程。',
    's1b35': '本段各河可开发量占比沿用旧全县17.93分母，与较新70万千瓦不同；原文5.026/17.93也不能直接支持28.9%。不把未校清的旧占比当现值。仅写给定材料支持且年度定义明确的信息，缺少适用分河统计时写有据水系和水资源特征，不新算比例，不加资料不足说明。',
    's1b39': '社会经济专题应完整写居民收入水平，不只写增长率。给定县情已有2024城乡居民人均可支配收入35742元和15154元，核对原文并关联确切来源；与统计公报的更精确增长率按相同指标年份组织，不误把收入绝对值引到没有它的来源。其他就业消费事实保留。',
    's4b3': '“灞岸不断蚕食两岸农田”存在错字，核对原调查关于岸坡崩塌、耕地受损的事实修正，不增添新灾害或设计效果承诺。',
})


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument('--followup', action='store_true')
    parser.add_argument('--final-review', action='store_true')
    args = parser.parse_args()
    base, findings, forbidden = BASE, FINDINGS, None
    if args.followup:
        base = '6e57afc5-183e-4301-b4ad-1f52fb147f91'
        findings = {
            's1b32': '上一轮明确指出的问题本段完全未改，仍须修正。给定政府县情已有磅礴矿业等建设信息；本段仅据原文介绍矿业开发概况。空间基本分离、直接影响有限没有调查依据，料场论证不属区域矿产背景，均不保留；不能仅改引用后原样交回。',
            's1b35': '只写县域真实水资源特点，取给定原文中的水系和开发情况，避免与上段重复。不写理论量与可开发量的概念教学或二者不可混同等面向编写者的提醒，不编数据，不补资料声明。',
            's4b3': '上轮把错字改成岸坡不断蚕食两岸农田，主语仍不妥。原调查描述的是岸坡崩塌造成沿岸耕地受损，按这一事实写通顺；同时效果论述不作从根本上保证的无条件承诺。其余正确事实和拟治理内容保留。',
        }
        forbidden = {'s1b32': ['空间在平面上基本分离', '直接影响有限', '另行论证确定'],
                     's1b35': ['二者不可混同', '分别反映水能资源'],
                     's4b3': ['岸坡不断蚕食', '从根本上遏制']}
    if args.final_review:
        base = '809a7374-3abc-4563-9788-86edc0ab443e'
        findings = {
            's1b32': '本段矿产空间分离、对治理影响有限没有调查依据，料场论证流程也不属矿产背景。改写给定政府县情确实记载的矿业发展和重点建设项目，不自行添加任何新数据、影响判断或料场结论；逐项核对原文并绑定来源。',
            's1b35': '本章区域综述已采用较新政府县情的可开发水电约70万千瓦；本段又写全县64.16/17.93，是同指标旧版混用。只保留能与当前所选县情和相应年度一致的有据水能开发信息；旧分河水能量无法核清统一年度时省去，改为来源已有的资源开发概况。不解释资料取舍，不写未核实或二者不可混同，不自行补年份和比例。',
        }
        forbidden = {'s1b32':['基本分离','直接影响有限','另行论证确定'],
                     's1b35':['64.16','17.93','二者不可混同','分别反映水能资源']}
    skill = skills.load_skill()
    assert skill['version'] == '1.5.24'
    assert skill['content_hash'] == 'ff7b7cba136cda3689d5e020eba84e92fea4a0cecdf834b52cf316c101122c2a'
    run = OUT / ('d32-overview-review-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    (run/'findings.json').write_text(json.dumps({'base_revision_id':base,'findings':findings,'forbidden_by_block':forbidden}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('REVIEW_START', run, len(findings), flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        baseline = db.get(ChapterRevision, UUID(base))
        expected = {block['id']:block for block in baseline.content_json['blocks']}
        assert all(expected[key]['type']=='paragraph' for key in findings), 'Review targets must be the reviewed paragraphs'
        revision = professional_repair.repair(db, user, base, skill['root'].parent, findings, forbidden,
            checkpoint_dir=OUT/('d32-overview-review-1524-'+base+'-checkpoints'))
        db.commit()
        result = {'revision': cg.serialize_revision(revision)}
    (run/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    print('REVIEW_DONE', revision.revision, revision.id, 'business_accepted=False', flush=True)


if __name__ == '__main__':
    main()
