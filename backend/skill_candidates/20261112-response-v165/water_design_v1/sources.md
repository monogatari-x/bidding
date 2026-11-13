# 来源、许可证与吸收内容说明

本专业包为 POC 自建能力包，**未复制任何第三方正文**。只吸收方法原则、流程结构和检查框架，具体表述均按本项目场景重写。

| 来源 | 许可证 | 吸收内容 | 未吸收内容 |
|---|---|---|---|
| water-engineering（本地技能包，WhOleit-hub） | MIT | 先核实水流路径/资料/规范再计算的工作流；不虚构 D50、糙率、渗透系数、断面、稳定系数的数据纪律；设计/校核工况、永久/临时工程分开；报告“事实—方法—结果—评价—措施—结论”结构 | 未复制其具体规范条文、计算示例或项目案例 |
| BiaoShu-SKILL（Get00） | Apache-2.0 | 标书生成流程、按评分项拆解目录、占位符与字数控制的流程思想 | 未复制其脚本、模板正文或行业指南 |
| claude-bid-gen（tiettuo） | MIT | “章节锚点=评标评分表∪编制大纲”、骨架优先提取、闭环校验与来源页码可追溯的原则 | 未复制其提取 schema 原文、命令文档或示例项目数据 |
| tender-writer-v4（Hugin-Z） | MIT | 五阶段主干（解析—评分矩阵—提纲—撰写—合规终审）、评分项逐行追踪、合规检查清单的组织方式 | 未复制其 SKILL 正文、脚本、话术库或素材 |

## 排除来源

- BidPilot-AI：AGPL-3.0，未使用。
- 无 LICENSE 的仓库：未使用。

## 自建内容

以下内容为本项目按水利勘察设计技术标场景自行编写：

- `system.md` 的写作边界、工况口径、审查规则；
- `chapters/*.md` 的章节目标、问题清单、结构名、措施类型、禁止编造清单与审查清单；
- `rules/review_rules.yaml` 的确定性规则；
- `terminology.md` 的术语与单位约定。

## 维护约定

1. 新增来源必须先在 `manifest.yaml.sources` 登记名称、许可证、用途。
2. 只允许 Apache-2.0、MIT 等宽松许可证来源；AGPL 与无许可证来源禁止使用。
3. 候选规则必须能追溯到反馈 ID，经人工审批后才写入 `rules/learned_rules.yaml` 或 `learned/` 目录。
4. 客户项目原文、项目名、具体数字不得进入本专业包。


## 用户提供参考方案的方法提炼

river_methods.yaml 的方法卡来自本次用户指定参考DOCX，经DeepSeek候选提炼和GPT复核编辑，未复制项目事实、企业资源和计算参数。来源文件哈希与段落区间记录于 river_methods_sources.json。该来源不属于前述开源软件许可清单，不将用户文档标为MIT或Apache来源。方法卡仍须经实际生成与专业适用性验收。

## 1.5.1修订

保留1.5.0历史快照，当前draft修正糙率/坡降及渐变流/急变流边界，按实际对象筛选工况；新增稳定/渗流专用方法，补概况范围和原稿矛盾处理纪律。专业解释核对USACE HEC-RAS官方技术手册的动量方程及其应用页面，只改写所需方法判断，不复制其正文或图件；它们不是中国规范条文和本项目设计参数的授权依据。

- https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.4/theoretical-basis-for-one-dimensional-and-two-dimensional-hydrodynamic-calculations/1d-steady-flow-water-surface-profiles/applications-of-the-momentum-equation
- https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.0/theoretical-basis-for-one-dimensional-and-two-dimensional-hydrodynamic-calculations/1d-unsteady-flow-hydrodynamics/momentum-equation

编制方案可使用已核验的通用公式、变量和适用条件；本次仍未接入项目参数代入或正式计算成果。三项目的实际生成验证范围单独记录，draft不等于已验收。


## 2026-11-12 方法边界复核

恒定流与非恒定流输入边界参考 HEC-RAS 官方 Hydraulic Reference Manual 的 Steady Flow Data：
https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.1/basic-data-requirements/steady-flow-data
仅吸收方法适用边界并自行表述，不据此核定本项目参数或中国规范的现行状态。
