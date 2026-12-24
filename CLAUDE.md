# CLAUDE.md

本文件是 Claude Code 在本仓库的工作约定。开始任何对话或任务前，先读它和待办。

## 每次对话先做什么

1. 先读 [`docs/01-决策与待办/开放决策与待办.md`](docs/01-决策与待办/开放决策与待办.md)。
2. 看待定事项（`O*`）里是否有与当前任务相关的问题。相关时先向用户确认口径，不要把“当前倾向”当成已定结论直接实现。
3. 本轮讨论若产生新的架构级问题，按现有编号追加；若形成结论，改为 `D*` 并同步相关设计文档。

## 待办边界

待办文件只放**需要思考和讨论的架构级问题**，例如：

- 产品定位、范围与成功指标；
- 模块边界、数据契约、兼容性与信任模型；
- 通知、订阅和消费方影响机制；
- 试点到生产的架构取舍；
- 与现有工具（P3C、Sonar 等）的投入边界。

不要放：

- 具体 bug、实现任务、排期和进度（放 issue、提交记录或 `docs/06-验收与进度/`）；
- 一次性操作步骤或验收命令（放开发手册、部署文档）；
- 已在代码、README 或设计文档中写清楚的事实。

## 项目速览

Pro Check 在 GitLab MR 上运行代码规约与业务规则检查，记录证据，分发待办，支持云端复验；当前为提示模式，不阻断合并。

| 目录 | 职责 |
| --- | --- |
| `C/cloud/` | Spring Boot 3.5.8、H2、Flyway；REST API 与管理页 |
| `B/review-engine/java-static/` | 确定性 Java、SQL、Maven 扫描器 |
| `B/review-engine/business/` | 业务检测器接口 |
| `B/assets/` | 规则、接口契约和项目入口绑定 |
| `B/call-graph/`、`B/analysis/` | 字节码提取、图差分、监控对账和契约执行 |
| `C/governance/` | 在独立流程中汇总判定 |
| `verification/` | 外部取证、反例、边界检查和 CI 模板 |
| `B/demo/` | 合成 Git 仓库、HTTP 样例与验收脚本 |
| `docs/` | 按职责分层，入口见 `docs/README.md` |

交付状态见[工程建设进度](docs/06-验收与进度/工程建设进度.md)。产品 A 在外部仓库。涉及调用图、契约或判定时先读[分层与独立验收](docs/02-架构与设计/B-C分层与独立验收.md)，区分云端自动扫描与单独运行的验证流程。

## 构建与验收

从仓库根目录执行：

```powershell
mvn -B -f pom.xml clean verify
python B/demo/verify.py
python B/demo/verify_songshan.py
python B/demo/verify_interface_impact.py
python B/demo/verify_rule_progress.py
python -I verification/boundaries.py
```

需要 JDK 17/21、Maven 3.6.3+、Git 2.28+、Python 3.10+。仓库没有 Maven Wrapper；本机没有 `mvn` 时先说明无法本地构建，不要假装验证通过。

## 文档与代码约定

- 先读 `docs/README.md` 的目录职责和写作规则；决策只写进 `开放决策与待办.md`，其它文档只链接，不复制结论。
- 文档用中文，代码标识符用英文；注释解释“为什么”，不复述代码。
- 修改后运行与改动相关的验收命令；不能运行时明确报告未验证的部分。
- 设计结论写进 `docs/02-架构与设计/`，不要在待办里展开实现细节。
- 内部 GitLab（remote `abc`）推送统一使用工作项 `scrum -e 26095241`（用户 2026-12-24 指定，后续沿用）；提交到 `abc-pro` 分支时使用 `git push abc abc-pro:abc-pro`，提交说明包含该工作项以通过 pre-receive hook。
