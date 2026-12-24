# Pro Check

Pro Check 检查外部产品仓库 A 的合并请求。B 负责检测和取证，C 负责云端运行与独立判定。当前 GitLab Webhook 只提示，不阻断合并。

**接手先看 [工程建设进度](docs/06-验收与进度/工程建设进度.md) 和 [B、C 分层与独立验收](docs/02-架构与设计/B-C分层与独立验收.md)。** [文档索引](docs/README.md)区分现行手册、设计和历史验收。

[v5 通用契约](docs/02-架构与设计/v5通用接口契约模型.md)已接入运行引擎。按[编译与验收手册](docs/05-部署与联调/v5契约编译与验收.md)生成监控、调用图和独立验收配置。默认加载清单仍保留 v1 至 v4。

## 一次变更如何检查

| 入口 | 输入与处理 | 如何解读结果 |
| --- | --- | --- |
| [云端 MR 扫描](C/cloud/README.md) | 固定 base/head 和规则快照，调用 [B 的源码检测器](B/review-engine)，按已发布的契约监控代码。 | 查看新增问题、接口预警和覆盖缺口。`COMPLETE` 表示扫描结束。IDEA 有 [HTTP 样例](B/demo/api-examples)，插件实机验收另计。 |
| [独立验收](C/governance/accept.py) | 单独准备两版制品、可信运行记录和隔离部署，结合 [调用图差分](B/analysis/graph.py) 与接口预警选择用例。 | 仅对配置范围给出 `PASS`、`BLOCK` 或 `INCOMPLETE`。[监督流程模板](verification/gitlab-ci.yml)需另行接入受保护的 CI。 |

凭证下载 v4 是试点。[调用图核验](docs/06-验收与进度/2026-12-22-下载接口v4调用图核验.md)记录了源码监控漏报的实际例子。[配置可信制品和策略](docs/05-部署与联调/MR调用图接入.md)后，MR 扫描自动分析调用路径，在运行详情单独展示。契约接入见[开发手册](docs/03-开发手册/接口契约接入模板与AI提示词.md)和[部署说明](docs/05-部署与联调/接口契约热加载部署.md)。

## 开发入口

- 规则交付范围见[规则执行进度](docs/06-验收与进度/规则执行进度.md)。扩展时查阅[规则执行器开发手册](docs/03-开发手册/规则执行器开发手册.md)和 [Java 开发规约](docs/03-开发手册/Java开发规约与设计模式.md)。
- 云端构建和启动见 [C/cloud/README.md](C/cloud/README.md)。现场演示、API 命令和期望结果见 [B/demo/README.md](B/demo/README.md)。
- 云端执行和复验从 [Runs.java](C/cloud/app/src/main/java/com/procheck/cloud/Runs.java) 入手，规则发布与模块适用判定位于 [Rules.java](C/cloud/app/src/main/java/com/procheck/cloud/Rules.java)，HTTP 接口位于 [Api.java](C/cloud/app/src/main/java/com/procheck/cloud/Api.java)。
- 检测器输入输出定义在 [Review.java](B/review-engine/java-static/src/main/java/com/procheck/engine/Review.java)，内置检测器登记在 [StaticDetectors.java](B/review-engine/java-static/src/main/java/com/procheck/engine/StaticDetectors.java)，业务接入见 [业务引擎说明](B/review-engine/business/README.md)。

## 云端构建与演示回归

从仓库根目录执行。调用图适配器需[单独编译和验证](docs/02-架构与设计/B-C分层与独立验收.md)。

```powershell
mvn -B -f pom.xml clean verify
python B/demo/verify.py
```

在上述合成样例中，预期首轮生成六条开发待办和五条依赖变更。修复后沿用六个原 `findingId`，状态更新为 `RESOLVED`，处理历史可追溯。当前样例的未解析依赖版本仍显示为未覆盖。[开发者列表](B/demo/api-examples/idea-findings.json) · [依赖明细](B/demo/api-examples/dependency-changes.json) · [复验后列表](B/demo/api-examples/idea-resolved.json) · [问题历史](B/demo/api-examples/resolved-finding.json)
