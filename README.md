# Pro Check

Pro Check 在合并请求上运行代码规约检查，记录证据并分发待办，支持开发者在 IDEA 查看问题以及评审人在云端跟踪复验。

## 工程入口

产品仓库 A 独立交付。B 保存 [规则和接口契约](B/assets)、[源码检测器](B/review-engine)、[调用图适配器](B/call-graph) 和 [验收样例](B/demo)。C 提供 [云端服务](C/cloud/README.md) 和 [独立判定入口](C/governance/accept.py)。[外部监督](verification) 从受保护的版本运行。

从根目录使用 `mvn -B clean verify` 构建云端。原 `cloud/pom.xml` 已移至根目录。调用图和独立验收是可选的第二条 CI 流程，接入方法见 [B、C 分层与独立验收](docs/02-架构与设计/B-C分层与独立验收.md)。现有 GitLab Webhook 仍只提示。

## 初始验收范围 · 2026-12-01

**v0.1 云端、六条项目规约和嵩山版首批四条规约已完成本地验收。开发环境已部署 v0.1 演示实例。** 当前采用提示模式。下一阶段是 IDEA 实机联调、公司 GitLab 试点和依据证据扩充检查能力。

| 范围 | 现在的状态 |
| --- | --- |
| 云端 | 可运行的 Spring Boot 服务、管理页、H2 持久化、规则草稿与发布、MR 运行明细、权限、指派和复验已实现。 |
| 规约扫描 | 六条项目规约继续可用。嵩山版 1.7.0 收录 315 条记录，首批实现控制体花括号、BigDecimal 构造、Executors 线程池工厂和 finally 返回。扫描只读固定 base/head 的 Git 对象与规则快照。 |
| IDEA | HTTP DTO 和真实响应样例已可用。插件实现及目标 IDEA 沙箱验收由 IDEA 端继续。 |
| 业务规则 | 统一接口、检测器注册、业务元数据和人工验证流程已通过测试适配器验收。默认演示启用六条规约。 |
| 开发环境 | 演示实例由 systemd 的 `pro-check.service` 管理，部署目录为 `/home/pro-check`。已验证内网访问、远程扫描和重启后保留运行结果。实例地址、令牌和团队策略从开发环境配置获取。 |

## 接手入口

- 文档目录、分层和写作规则见 [docs/README.md](docs/README.md)。
- 从[代码架构图](docs/02-架构与设计/代码架构图.html)查看模块关系、关键类和一次扫描的执行链。
- **接手规则扩展**从[嵩山版规则扩展开发提示词](<docs/00-想法与提示词/Pro Check 嵩山版规则扩展开发提示词.md>)开始。Java 开发与自审遵循[项目 Java 开发规约与设计模式](docs/03-开发手册/Java开发规约与设计模式.md)，条款按[嵩山版逐条索引](docs/04-参考资料/嵩山版规则索引.md)查阅。
- 嵩山版的规则编号、既有功能映射、取证边界、浏览器和 HTTP 验收见[扩展验收](docs/06-验收与进度/嵩山版扩展验收.md)。
- 核对当前六条规约和业务扩展接口的交付范围时，阅读[v0.1 开发提示词](<docs/00-想法与提示词/Pro Check v0.1 开发提示词.txt>)、[整体设计](docs/02-架构与设计/整体设计.md)、[云端详细设计](docs/02-架构与设计/云端详细设计.md)和[IDEA 端详细设计](docs/02-架构与设计/IDEA端详细设计.md)。
- 云端构建和启动见 [C/cloud/README.md](C/cloud/README.md)。现场演示、API 命令和期望结果见 [B/demo/README.md](B/demo/README.md)。
- 云端执行和复验从 [Runs.java](C/cloud/app/src/main/java/com/procheck/cloud/Runs.java) 入手，规则发布与模块适用判定位于 [Rules.java](C/cloud/app/src/main/java/com/procheck/cloud/Rules.java)，HTTP 接口位于 [Api.java](C/cloud/app/src/main/java/com/procheck/cloud/Api.java)。
- 检测器输入输出定义在 [Review.java](B/review-engine/java-static/src/main/java/com/procheck/engine/Review.java)，内置检测器登记在 [StaticDetectors.java](B/review-engine/java-static/src/main/java/com/procheck/engine/StaticDetectors.java)，业务接入见 [业务引擎说明](B/review-engine/business/README.md)。

从仓库根目录复跑交付验收。

```powershell
mvn -B -f pom.xml clean verify
python B/demo/verify.py
```

预期首轮生成六条开发待办和五条依赖变更。修复后沿用六个原 `findingId`，状态更新为 `RESOLVED`，处理历史可追溯。当前样例的未解析依赖版本仍显示为未覆盖。[开发者列表](B/demo/api-examples/idea-findings.json) · [依赖明细](B/demo/api-examples/dependency-changes.json) · [复验后列表](B/demo/api-examples/idea-resolved.json) · [问题历史](B/demo/api-examples/resolved-finding.json)

## 下一阶段

1. **IDEA 实机联调。** 先用已提交的 JSON 样例核对 DTO，再接演示 API，验证仓库识别、个人列表、定位与重定位、权限变化和复验后的历史。最终在目标 IDEA 沙箱验证插件。
2. **公司 GitLab 试点。** 选择一个项目，配置仓库登记、HTTPS、事件凭据和身份映射。用真实 MR 验证事件重放、`diff_refs`、普通与 fork MR 对象同步，以及作者和问题归属。沿用提示模式，记录现场反馈。
3. **校准团队策略。** 确认项目模块的技术栈、规则适用范围、Util 包边界、JAR 路径例外和 Maven 坐标策略。演示策略使用虚构坐标。
4. **业务规则接入。** 待产品确认业务场景、通过条件和证据要求后，按现有业务检测器接口实现首条规则，并验收人工核验闭环。
