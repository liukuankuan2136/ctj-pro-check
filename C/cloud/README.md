# Pro Check 云端服务

本页说明 C/cloud 的构建与 MR 扫描。`COMPLETE` 表示本次扫描完成。按 [MR 调用图接入](../../docs/05-部署与联调/MR调用图接入.md)配置后，Webhook 触发异步分析。运行详情的 `graphImpact` 单独记录调用路径及覆盖缺口。[独立验收](../../docs/02-架构与设计/B-C分层与独立验收.md)仍由受保护的流程启动。

云端由 Spring Boot 3.5.8、H2 文件库和两个审查引擎库组成。管理页使用 REST 服务，IDEA 联调可参考 [DTO 样例](../../B/demo/api-examples)。演示和测试需要 JDK 17 或 21、Maven 3.6.3+、Git 2.28+、Python 3.10+。本地启动使用 JDK，其中的 Java 编译器仅用于源码语法树解析。

在仓库根目录打开 PowerShell。

```powershell
mvn -B -f pom.xml clean verify
python B/demo/init.py --repo B/demo/fixture-repo
$env:PROCHECK_DEMO_REPO = (Resolve-Path B/demo/fixture-repo).Path
$env:PROCHECK_DATA_DIR = Join-Path (Get-Location) 'B/demo/.work/data'
$env:PROCHECK_DEMO_ADMIN_TOKEN = 'local-admin'
$env:PROCHECK_DEMO_DEV_TOKEN = 'local-dev'
$env:PROCHECK_DEMO_PRODUCT_TOKEN = 'local-product'
$env:PROCHECK_GITLAB_WEBHOOK_TOKEN = 'local-webhook'
java -jar C/cloud/app/target/pro-check-cloud.jar --spring.profiles.active=demo
```

访问 [本地管理页](http://127.0.0.1:18080/)。演示账号以运行环境指定的三枚令牌登录。相同数据目录保留已发布规则、首次启动记录的演示 base 和处理历史。需要重做首轮发现时选用新演示仓库与新数据目录。完整验收及 IDEA 请求见 [演示说明](../../B/demo/README.md)。

## 运行和复验

Flyway 迁移创建分支发布指针、规则快照、个人草稿、MR、持久化运行、当前问题及历史。单实例启动恢复仍被 MR 引用的中断任务。每次最多执行一个任务，其余在库中排队。发布运行结果时在同一事务比较 MR 的当前运行，只有当前结果能更新待办。发布快照固定规则、检测器版本、模块范围和参数。例外按运行入队时间判断。

运行明细显示原始命中、新增或扩大命中和每项覆盖。已完整覆盖的规则和文件可以独立确认修复。复验按原口径、原模块和问题路径判断，仍命中时保留问题及接收人。缺少检测器的已发布绑定报告未覆盖。预览标出缺少能力，允许登记预期启用的绑定。无效参数和冲突绑定拒绝发布。

`GET /api/v1/runs/{runId}` 返回运行的规则快照与 `dependencyChanges`。`GET /api/v1/runs/{runId}/dependency-changes` 单独返回依赖明细。`policyDecision` 为 `DENIED`、`APPROVED` 或 `REVIEW`，版本覆盖与坐标策略分别记录。变更口径包含项目顶层和命名 profile 的直接依赖，采用 Maven 默认 jar 和 compile。支持本 POM 属性和管理值，外部 BOM 与父级未解析的值保留缺口。依赖策略样本在 [demo-policy.json](../../B/assets/rules/demo-policy.json)，使用虚构坐标。实际发布绑定保存团队确认的策略值。

## 嵩山版规则目录

在「产品与规则 → 规则目录」按编号或标题检索，也可选章、节、原级别及检测能力。展开条款可查看原版 PDF 页、模块适用性、发版状态、所需材料和验证方法。管理员可将条款加入草稿。父条用于进入有独立级别的分项。

`GET /api/v1/repositories/{repo}/rule-catalog?targetBranch=main` 按仓库鉴权。筛选参数为 `q`、`chapter`、`section`、`level`、`capability` 和 `handbookOnly`，分页参数为 `limit` 与 `cursor`。响应包含原版元数据 `handbook`、证据类型 `evidenceKinds`、模块判定 `moduleReadiness` 及当前 `snapshotId`。运行覆盖记录用 `activationStatus` 和 `detectorExecuted` 区分生效与实际检查，`newHits[].findingDisposition` 和 `createdFindingCount` 记录派发结果。

新安装的演示种子继续启用六条项目规约。四条嵩山版规则可以通过独立发布绑定启用。预览显示当前模块可触发、技术栈不适用、例外生效、缺少检测能力和需补证据等原因。同一例外到期后，旧运行继续保留原报告，后续扫描按新的生效状态排队。[开发与验收说明](../../docs/06-验收与进度/嵩山版扩展验收.md)

## 扩展检测器

1. 在引擎中实现 `Review.Detector`，独立设置 `id()` 与 `version()`。在应用配置中将检测器注册为 Spring Bean，或在静态库的 `StaticDetectors` 中登记内置检测器。
2. 提供含稳定 ID、规则版本、检测器版本、适用范围、参数定义、判定说明和正反样例的 JSON 目录。扩展模块可注册 `RuleCatalog` Bean 提供 classpath 资源路径。参数定义支持 `TEXT`、`PACKAGE_PREFIXES`、`PATHS`、`POLICY_SET`、`LIBRARY_GROUPS` 与 `DIRECT_DEPENDENCIES_BY_POM`。
3. 通过同一草稿、预览和发布流程选用新规则。检测器输入由固定 Git 对象、Git 变更、模块和参数组成。用 `Review.Output` 保存路径级覆盖、原始及新增命中。需要随运行保存的结构化明细通过 `summaries` 返回。
4. 业务侧实现 `BusinessDetector`，在目录标注 `source: BUSINESS`，并提供业务场景、通过标准、证据要求和人工验证条件。证据不足的风险填写 `insufficientEvidenceReason`，缺少材料无法得出风险判断时返回 `NOT_COVERED`。产品待验证问题由评审在当前提交上记录依据后确认。

样例见 [扩展集成测试](app/src/test/java/com/procheck/cloud/ExtensionTest.java) 和 [业务接入说明](../../B/review-engine/business/README.md)。

## 提交并验证证据

在规则发布时绑定具体模块，并填入 `evidenceSubject`（仓库相对路径）、`evidenceEnvironment`（受控运行环境或评审范围标识）和 `evidenceTarget`（测试用例、JVM 实例或设计范围）。用 `POST /api/v1/repositories/{repositoryId}/evidence` 提交 `ruleId`、`ruleVersion`、`headSha`、`moduleKey`、`subjectPath`、`environment`、`sourceRef`、`collectedAt`、`validUntil` 和对应的 `material`。时间字段使用 ISO-8601。测试和人工证据可省略有效期，环境证据应提供有效期。

Maven 生产制品证据 `SS-06-02-03` 以实际构建锁定和发布记录为材料。记录有效版本、请求版本、SHA-256 和已登记发布摘要。安全包快照例外应随同确切锁定项提供审批引用，由仓库管理员提交，并受证据有效期约束。仲裁证据 `SS-06-02-04` 还需顶层字段 `comparisonBaseSha`，两侧提交须与运行快照一致。CI 报告中的功能范围记录、有效依赖、影响评估和回归引用可用于复核，预览与运行使用发布绑定的环境和构建目标。

测试证据使用 `material.testCase` 匹配发布目标，并登记 `scenario`、`inputBoundary` 与 `assertion` 以核对基准和待审样本的可比性。

`SS-01-03-10` 分别显示 Java 文件的 Git 原始字节检查和实际编辑器设置证据。编辑器报告以 `material.editorProfile` 匹配发布目标，携带配置来源、生效编码和换行符，以及保存后尚未经 Git 转换的样本。[编码与换行验收](../../B/demo/api-examples/rule-executors-37-editor-format.json)

核心增量测试 `SS-03-01-06` 要求请求提供 `comparisonBaseSha`，报告引用模块核心范围登记、变更至用例的映射和待审提交 CI 执行清单。执行清单缺少必要用例时显示未覆盖。另可为单测目录检查 `SS-03-01-07` 配置已批准的仓库相对源码根 `approvedTestSourcePaths`。[两条规则的完整验收](../../B/demo/api-examples/rule-executors-26-test-scope.json)

| 规则 | CI 提交的材料 |
| --- | --- |
| `SS-03-01-04` | `isolationManifestRef` 指向外部服务、时钟、随机种子和状态控制记录。`executions` 提供不同任务的制品引用、受控输入 SHA-256、断言结果 SHA-256、隔离状态与执行结论。 |
| `SS-03-01-10` | `cleanExecution` 提供初始目标行计数及查证、数据准备程序或导入引用、任务、受控输入和结论。若以空库失败证明依赖预存数据，还需缺失记录的引用与输入一致的 `prepopulatedExecution`。 |
| `SS-03-01-11` | `executions` 分别提供正常及异常退出、同一清单范围、隔离和清单完整性。每项 `before`、`after` 都按表和键记录行摘要。允许保留的新增记录须以 `testDataMarker` 为前缀或后缀，并提供 `cleanupPlanRef`。 |

| 规则 | 质量或环境材料 |
| --- | --- |
| `SS-03-01-08` | 发布模块的 `evidenceTarget` 选 `GENERAL` 或 `CORE`。CI 报告以 `coverageScope` 声明相同口径，随任务、测量器及完整清单提供语句和分支的 `covered`、`total`。按行测量时另给经核验的 `statementMapping` 和映射引用。 |
| `SS-03-01-14` | 以候选提交的 `releaseGate` 匹配发布目标，提供 `handoffAt`、提测记录、任务历史和 `successfulUnitTest.completedAt`。晚到样本若想确认违规，需要完整的提测前任务历史。 |
| `SS-06-03-03` | 提供目标实例、实际 JVM 或受控演练引用、生效的堆转储开关，以及 `targetDirectory` 的写入、授权和可用容量。容量判定使用报告引用的运维策略。 |

日志环境证据以 `material.logScope` 匹配发布目标。`SS-02-03-02` 接受实际活动目录、活动文件、归档清单及生效留存天数。`SS-02-03-04` 接受实际扩展文件、登记类型和用途。`SS-02-03-07` 接受实际 logger 拓扑及单次事件的输出记录，目标使用稳定的 `destinationKey`，记录位置使用唯一的 `recordRef`。

`SS-02-03-03` 接受合规登记、带时区的实际归档窗口、异机备份与恢复抽检，以及生效访问控制的观察。`SS-02-03-11` 读取实际生效级别、代表性事件、同周期磁盘预算，以及临时 WARN 的负责人、配额和撤销观察。[生产日志证据验收](../../B/demo/api-examples/rule-executors-31-production-log-evidence.json)

两条日志源码规则 `SS-02-03-01` 和 `SS-02-03-08` 默认检查模块的 `src/main/java` 源码。可用 `productionSourcePaths` 登记仓库相对的生产源码根，或用 `sourceExceptions` 登记获批的 CLI 和适配层文件的确切路径。[源码扫描和复验样例](../../B/demo/api-examples/rule-executors-25-java-logging.json)

同一源码范围可启用 `SS-02-03-05` 的日志消息拼接检查与 `SS-02-03-09` 的异常参数检查。后者的评审分项接受已脱敏诊断上下文与 Throwable 原因链或上抛路径的材料。[消息和异常上下文验收](../../B/demo/api-examples/rule-executors-30-java-log-messages.json)

MySQL 环境证据使用 `material.databaseScope` 匹配发布的数据库范围，并提供 `mysqlVersion`。`SS-05-01-14` 使用目标表的实际行数、容量、采集时间及统计口径。`SS-05-02-03` 使用索引元数据、脱敏聚合计数、选择性门槛及查询覆盖结论。`SS-05-02-08` 使用实际 EXPLAIN、查询参数和各表访问结果。采集、查询与分析均由提交证据的受控流程完成。[请求和响应样例](../../B/demo/api-examples/rule-executors-24-mysql-plan-evidence.json)

MySQL 索引计划可提交 `SS-05-02-05` 的实际排序和有效索引顺序、`SS-05-02-06` 的覆盖标志与实际回表次数、`SS-05-02-09` 的同样本列区分值和谓词分布。小数据排序例外附批准的行数范围，其他列序取舍附对照计划和审批引用。[索引计划验收](../../B/demo/api-examples/rule-executors-28-mysql-index-evidence.json)

MySQL 查询测试证据可核对 `SS-05-03-02` 的去重计数和 NULL 组、`SS-05-03-03` 的 SUM 与 Java 映射，以及 `SS-05-03-05` 总数为零的查询轨迹。测试材料引用实际目标环境和测试制品。验收使用受控报告模拟各类观测。[查询测试验收](../../B/demo/api-examples/rule-executors-29-mysql-query-evidence.json)

`SS-05-04-01` 检查 SQL 文件和可静态读取的 Mapper 查询投影。`SS-05-04-03` 可配置 `entityResultTypes` 登记查询实体类型及别名，并通过评审提供投影、实体字段与业务表的映射依据。[SQL 投影和映射样例](../../B/demo/api-examples/rule-executors-35-mysql-projection.json)

MySQL 保留字规则 `SS-05-01-04` 在发布时登记 `mysqlKeywordVersion`、`mysqlKeywordSource` 和 `mysqlReservedWords`，按目标版本的材料核对 DDL 中的标识符。外键规则 `SS-05-03-06` 可通过 `externalSchemaTables` 登记经评审的外部模式物理表，参数使用确切的 `schema.table`，评审材料记录关联维护策略、适用范围和批准依据。[固定快照验收](../../B/demo/api-examples/rule-executors-27-mysql-constraints.json)

人工评审规则的目录与发布预览提供 `reviewChecklist`。评审报告以 `material.reviewScope` 匹配发布目标，以 `reviewRef` 指向完整评审。每项 `observations` 使用目录中的 `criterionId`、`observedFact`、`decision` 和对应的材料 `reference`。允许的结论为 `SATISFIED`、`VIOLATED`、`INSUFFICIENT`。目录有登记例外条件时还可提交 `APPROVED_EXCEPTION`，并提供 `approvalRef`。缺少判项保持未覆盖，只有有依据的明确违规进入待办。

管理员可以提交三类报告。CI、环境采集和人工评审账号在仓库权限登记中分别使用 `EVIDENCE_CI`、`EVIDENCE_ENVIRONMENT` 和 `REVIEWER`。系统记录认证后的提交人，依据已登记验证器解释结构化结果。报告引用由提交方保留，系统只读取已提交的字段和固定 Git 对象。原始报告可由提交人、仓库管理员或评审调用 `GET /api/v1/repositories/{repositoryId}/evidence/{evidenceId}` 查看。

新的运行按实际提交、规则版本、模块、路径和环境取证。前端运行明细的「证据验证」表展示基准和目标报告 ID 及判定原因。证据缺失、过期、冲突或不足时记录未覆盖。样例请求和失败后复验用例见 [证据验收](../../B/demo/verify_songshan.py)。

## 公司 GitLab 联调

193 上对接 `evcsp-be` 的具体配置、镜像同步和验收步骤见 [公司 GitLab 联调配置说明](<../../docs/05-部署与联调/公司 GitLab 联调配置说明.md>)。

非演示启动使用 `PROCHECK_REGISTRY` 指向本地 JSON 授权登记文件。文件仅由管理员配置，`repositories` 数组提供 `repositoryId`、`productName`、`repositoryName`、`targetBranches`、`aliases`、`git`、`modules`、`gitlabInstance` 和数字 `gitlabProject`。每个模块提供 `moduleKey`、仓库相对目录 `pathPrefix` 和 `stacks`。根模块前缀为空字符串。技术栈选用 `SPRING_MVC`、`MYBATIS_INTERFACE`、`JDBC` 等实际值，未确认可使用 `UNKNOWN`。

`users` 数组提供 `userId`、`displayName`、`token`、已验证的 `emails` 和 `memberships`，其中 `memberships` 是以仓库 ID 为键、角色数组为值的对象。管理员通过规则页为允许的目标分支初次发布。

设置 `PROCHECK_GITLAB_INSTANCE` 为 GitLab 根地址，支持 HTTPS 或内网 IPv4 地址的 HTTP。公司内网实例使用 `http://172.16.22.90:8888`。`PROCHECK_GITLAB_API_TOKEN` 为可读取目标 MR 元数据的凭据，`PROCHECK_GITLAB_WEBHOOK_TOKEN` 与项目 webhook 的密钥一致。事件使用 `X-Gitlab-Token` 和 `X-Gitlab-Event: Merge Request Hook`。按登记的实例与项目定位仓库，串行从上游读取 MR 的 `diff_refs.base_sha` 与 `diff_refs.head_sha` 后入队。运行开始前，应用检查本地镜像是否已有这两个提交，缺失时用同一令牌（需 `read_api` 与 `read_repository`）通过受限 refspec 自动拉取；失败会记录为该运行的失败原因，可重新审查重试。「审查最新提交」在请求内同步目标分支。自动同步使用 `PROCHECK_GIT_BIN` 指定的 git（193 为 `/usr/bin/git`，自带精简 git 没有 HTTP 传输模块），超时由 `PROCHECK_GIT_FETCH_TIMEOUT_SECONDS` 控制（默认 30 秒）。镜像服务账号需可写；使用 `ProtectSystem=full` 的服务单元要把镜像目录加入 `ReadWriteDirectories`。建议使用完整裸仓库，浅克隆可同步但跨较深历史范围的分析可能不完整。扫描器按对象读取源码，Git 镜像无需检出被审分支。

现场需要核对真实 webhook、fork MR 的自动同步及凭据权限、公司身份源与已验证邮件映射、HTTPS 部署、真实仓库的模块技术栈和团队策略。本地测试使用受控 webhook 和实际 Git 对象。

## 凭证下载接口变更预警

在「产品与规则」为 EVASP 后端仓库的目标分支添加 `API-01.voucher-download-change`，选择整分支范围并发布，覆盖下载接口涉及的各模块。GitLab MR 进入审查后，在「合并请求与运行」的运行明细查看「接口变更预警」。同一接口的多处变化集中展示，响应字段类型变化同时展示前后声明。

已登记的仓库也可以在「合并请求与运行」选择「审查最新提交」。这会读取服务器 Git 镜像中该分支的最新提交和它的第一父提交，使用该分支已发布的规则生成报告。

内置版本由 [契约清单](../../B/assets/contracts/index.txt) 登记。新试点使用[接口契约 v4](../../B/assets/contracts/电子凭证接口契约-v4.yml)，v1 至 v3 保留给历史快照。外部热加载时按[部署手册](../../docs/05-部署与联调/接口契约热加载部署.md)保留历史版本并同步部署 v4 YAML 和配套规则，显式发布第 4 版后才切换。代码路径或监控符号随接口迁移时，更新契约版本和规则目录对应版本。v2 补充了查询、文件、密钥、响应模型和 `scriptWatch` 监控。`scriptWatch` 当前从 `PROCHECK_SCRIPT_DIR` 读取本地脚本，按 `affects.keyColumns` 从单条 `INSERT` 提取 `ADDED/REMOVED/CHANGED` 字段级差异；无法解析时退回 `CONTENT_CHANGED`。当前不支持 `GIT` 来源，脚本变化仅进入接口状态和日志。可选 AI 解读供人工复核。云端尚未自动分析跨仓调用方影响。

构建后执行 `python B/demo/verify_interface_impact.py`，使用真实的临时 Git 提交核验规则发布、Webhook 触发、变更证据、去重和历史结果。[源码预警结构图（历史参考）](../../B/assets/contracts/凭证下载变更预警结构图.html)
