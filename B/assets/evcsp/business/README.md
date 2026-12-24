# EVCSP 业务规则与门禁资产（B 层）

状态：草案 · 最近更新：2026-12-24

本目录是 EVCSP 外部接口业务分析的结构化资产入口，内容与 `docs/07-外部接口业务分析/ledgers/` 保持一致并由 [business_assets.py](../../../analysis/business_assets.py) 校验：

| 文件 | 来源台账 | 内容 |
| --- | --- | --- |
| `interfaces.json` | `01-外部接口清单.json` | 10个已测接口详细契约草稿 + 23个未覆盖接口盘点 |
| `scenarios.json` | `02-测试场景清单.json` | 22个SF场景、6模板、JMX核对结果 |
| `rules.json` | `03-业务规则清单.json` | 92条规则条目（71业务规则+21现有源码检查项；含候选STATE-008渠道删除） |
| `gates.json` | `05-业务门禁清单.json` | 11个门禁、规则/接口/场景关联与成熟度 |
| `g03-decision-table.json`、`g03-scenarios.json`、`g03-requirements.json` | docs 08/21 | G03渠道删除与状态约束决策表(G03-C01~C25)、21个可执行模拟场景、独立必需断言/回读身份清单 |
| `review-history.json` | `04-人工确认清单.json` | 193复核53条记录（只读副本） |
| `baseline-issues.json` | 新增 | 挂账基线（ENTRY-002等），只拦新增/扩大违规 |
| `sf0003-flow-draft.json` | 新增 | G04主流程场景骨架（需受控样例/签名/DB后运行） |

## 使用边界

- `CANDIDATE`/`PENDING`/`SKIPPED`/`SOURCE_CHECK` 规则不得直接作为阻断门禁；`business_assets.enforceable()` 强制 gate 的 `enforcement=block` 仅允许全部关联业务规则为 `CONFIRMED`。
- 规则命中证据必须保留来源、版本与验证材料；基线挂账只抑制 `baseline-issues.json` 登记的同一位置，新位置按新增违规处理。
- 文件摘要算法（MD5/SM3）与计算对象尚未裁定（FILE-009）；`file_checks.digest_hex` 必须显式传入算法，不设默认。
- 修改规则/门禁/场景时同步更新 `docs/07-外部接口业务分析/ledgers/` 与本目录，然后运行：

```powershell
python B/analysis/business_assets.py
python -m unittest verification.test_business_toolkit -v
```
