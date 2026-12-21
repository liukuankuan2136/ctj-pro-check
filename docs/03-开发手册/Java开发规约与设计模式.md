# Pro Check Java 开发规约与设计模式

**适用范围。** 产品规则库的文档基线采用《Java 开发手册（嵩山版）》1.7.0 正文全部条款。维护 Pro Check 本身的开发者、评审人及 AI 开发智能体也按同一基线编写和审查 Java。检查被审仓库时，按其技术栈、模块和已发布绑定决定适用范围。当前可运行的六条项目规约继续以运行目录为准。

| 要做的事 | 从哪里开始 |
| --- | --- |
| 找某条规则的编号、级别、章节和页码 | [嵩山版逐条索引](../04-参考资料/嵩山版规则索引.md) |
| 查看完整要求、例外、子项、示例和附录 | [原版 PDF](../04-参考资料/规范来源/p3c-1.7.0/Java开发手册（嵩山版）.pdf) |
| 确认现有扫描器覆盖到哪一步 | [运行规则目录](../../B/assets/rules/catalog.json)与下文映射 |
| 给工程增加规则或调整架构 | 先阅读下文的取证、设计模式和本仓库自审约定 |

### 版本与完整性

上游作者为阿里巴巴集团技术团队与 Java 社区开发者。固定版本发布日期为 2020-08-03。随附 PDF 保留上游原文件与许可证。正文七章、24 个编号组，共 310 个主编号。命名第 17 条和 OOP 第 13 条分别有 2 个和 3 个独立分级子项。按独立级别计共 313 项，其中强制 184 项、推荐 93 项、参考 36 项。索引同时给出父编号和子编号，普通说明、示例及附录随对应条款一并阅读。

上游 Git 提交为 `5fb5777aed30728e7cd0e9811ae61c9c5032c30f`。随附 PDF 的 SHA-256 为 `094d541cc2fe09137a4f44a2ca31fd9c4d732f25b62a61f3c2a499b29a41d587`。后续采纳其他版本时，逐条记录新增、修订和删除，原运行使用的规则快照继续可查。[阿里云嵩山版入口](https://developer.aliyun.com/ebook/394) · [阿里官方仓库固定版本](https://github.com/alibaba/p3c/tree/5fb5777aed30728e7cd0e9811ae61c9c5032c30f) · [Apache License 2.0](../04-参考资料/规范来源/p3c-1.7.0/LICENSE.txt)

## 从手册条款到 Pro Check 审查结果

原级别回答“这条约定的约束力有多强”，证据回答“当前提交能否支持这个结论”。强制条款同样可能需要人工核验；推荐和参考条款保留原级别。当前产品沿用提示模式。自动待办的创建和归属继续通过规则快照、差异命中和接收角色决定。

| 情况 | 维护与判定要求 |
| --- | --- |
| 已收录 | 使用索引编号和原书页定位，注明适用技术栈、所需材料，以及是否有对应检测器。只有文档时，规则状态为“已收录”。 |
| 拟自动检查 | 定义检查对象、精确触发条件、命中与通过依据、跳过条件、材料不足时的理由。给出应命中、应通过、存量移行和证据不足样例。从固定提交解析，报告原始证据位置。 |
| 拟辅助评审 | 系统可定位值得核对的代码、配置或文档，评审人依据具体用例或实测结果给出结论。例如数据访问层有一个接口，仅凭接口数量无法判断其职责是否单一。 |
| 可触发 | 检测器版本已登记、样例已验证、发布绑定在当前模块生效。规则页显示版本、范围与原因。未接入检测器时保留收录状态与待补证据。 |
| 不适用或未覆盖 | 仓库只有 H2 且无 MySQL 模块时，MySQL 专属条款标记不适用。MySQL 模块有 SQL 却没有执行计划时，其索引效果属于未覆盖。原因写入结果。 |
| 与既有契约冲突 | 记录适用版本、原条款、现有调用方和取舍。例如当前客户端使用 `/api/v1` 和带时区的时间字段，前后端约定 SS-01-10-13/14 需走接口兼容性评审。记录有依据的例外，协议迁移另行发布。 |

### 六条在用规则如何对照

| 当前能力 | 与嵩山版的关系 | 已有证据的边界 |
| --- | --- | --- |
| CR-03 MVC 路由后缀 | 项目自有路由约定 | 能检查静态可解析的路径末段，本项继续单独编号。 |
| CR-07 MyBatis Mapper 一致性 | 与第五章 ORM 同属数据映射领域 | XML 语句与接口的静态匹配，不能据此证明 SQL 参数安全或更新字段完整。 |
| CR-08 空 catch | 部分支持 SS-02-02-04 | 能发现无有效语句的 catch。写了一行日志或赋值后是否已妥善处理异常，还要结合传播和恢复契约。 |
| CR-09 公共 Util 内部包导入 | 项目包边界约定，可辅助第六章分层评审 | 当前只检查已配置前缀的普通单类型导入。 |
| CR-10 Maven 直接依赖 | 可为第六章二方库评审提供声明变更材料 | 当前提供直接依赖摘要和坐标策略，完整依赖仲裁、发布环境及兼容性仍需另取证。 |
| CR-11 随仓库提交 JAR | 项目自有二进制交付约定 | 固定 Git 对象的文件变化能定位 JAR；许可证、漏洞和传递依赖各需要独立证据。 |

### 三个可复用的判定样例

| 来源 | 对本项目有意义的正反例 | 可以怎样验证 |
| --- | --- | --- |
| SS-02-02-07，finally 返回 | finally 中直接返回将覆盖待传播的结果；仅在 try 中返回、finally 负责释放资源属于另一种情况。 | 用语法树区分 return 所属的方法或 lambda，报告 finally 所在方法的控制流。新增违规与原文件仅换行分别测试。 |
| SS-01-07-04，线程池创建 | 原来的 `Runs.worker` 使用 `Executors.newSingleThreadExecutor`，嵩山版首批检测器可定位该工厂。当前实现使用有界的 `ThreadPoolExecutor`。 | 符号解析核对创建方式。数据库继续承载排队任务，队列容量和饱和行为结合调度代码与运行场景核对。 |
| SS-07-01-03，多状态业务对象 | 审查运行有排队、执行、完成、部分覆盖、失败及被替代等状态。新提交到达后，旧任务晚完成仍应保留为历史。 | 评审状态图与迁移条件，对照“旧任务晚完成”“中断后恢复”用例。发现枚举只能定位对象，不能证明状态迁移正确。 |

## 工程中的设计模式

模式选择从具体变化出发。下表区分已有结构与可采用的演进方案。开发者先在设计说明里写清变化点、参与者和不变量，然后决定是否新增抽象。模式角色确实存在时，在新增类型或文档命名中体现职责，参考 SS-01-01-15 及设计规约的单一职责、组合、依赖倒置和扩展原则。

| 工程场景 | 模式及当前落点 | 后续开发约定与验收 |
| --- | --- | --- |
| 增加第七种乃至更多检测器 | **策略模式，已有。** `Review.Detector` 定义执行契约，MVC、Mapper、POM、JAR 等具体策略完成各自分析。业务策略复用同一审查输入输出。 | 用一个新策略和目录项证明可独立加入调度。检测器只报告覆盖和证据，接收人、事务及问题状态归应用层管理。[引擎契约](../../B/review-engine/java-static/src/main/java/com/procheck/engine/Review.java) |
| 按版本找到执行策略 | **注册表与依赖注入，已有。** 云端装配内置与扩展检测器，规则计划以检测器 ID 和版本选取实现。 | 新规约依靠注册和发布绑定接入。缺少指定版本时显示未覆盖，不静默改用另一个版本。[装配入口](../../C/cloud/app/src/main/java/com/procheck/cloud/Cloud.java) · [规则计划](../../C/cloud/app/src/main/java/com/procheck/cloud/Rules.java) |
| 多个 Java 检查共用前后版本解析 | **模板方法，已有。** `JavaRules.JavaDetector.scan` 负责遍历、解析和比较，具体类实现 `check`。 | 只在前后提交的读取与比较流程确实一致时复用。POM 声明变更、二进制 JAR 仍保留独立策略。[Java 规则骨架](../../B/review-engine/java-static/src/main/java/com/procheck/engine/JavaRules.java) |
| 在语法树上定位类、方法、catch | **访问者，已有。** 通过 JDK 的 `TreeScanner` 覆写节点访问方法；`Symbols` 携带类型和方法上下文。 | 新语法规则只访问相关节点，用嵌套类、重载方法和存量代码移行验证证据归属。[访问者实现](../../B/review-engine/java-static/src/main/java/com/procheck/engine/JavaRules.java) |
| Git 数据与检测器隔离 | **适配器，已有。** `GitSnapshot` 将 Git 对象和差异转换成 `Review.Snapshot`。 | 将来接入其他代码来源时保持固定提交读取、相对路径和缺失原因一致；用相同检测器样例验证适配结果。[Git 适配器](../../C/cloud/app/src/main/java/com/procheck/cloud/GitSnapshot.java) |
| 首次扫描、复扫、重启恢复、晚到结果 | **状态机，已有状态与迁移逻辑；状态模式按需引入。** `Runs` 负责领取、执行和结果发布。 | 先维护迁移表，标出触发事件、守卫条件、事务和终态。仅在各状态行为持续分化时提取状态对象。保留“只有当前期望运行能修改当前待办”的原子性。[运行管理](../../C/cloud/app/src/main/java/com/procheck/cloud/Runs.java) |
| 处理指派、误报反馈、人工核验 | **命令模式，演进方案。** 当前由 `Api.applyAction` 按动作分派。动作继续增长时，可将参数、角色检查和处置封装为命令处理器。 | 公共入口保留仓库授权、问题版本比较和事务边界；成功动作与历史同事务提交。用旧版本、错误接收角色、旧提交分别验证拒绝行为。[问题动作](../../C/cloud/app/src/main/java/com/procheck/cloud/Api.java) |
| 组合模块、技术栈、时间例外及能力判定 | **规格模式，演进方案。** 当前条件集中在 `Rules.plan`。跨页面、调度或历史回放复用条件时，可提取返回“是否适用＋原因”的规格。 | 预览和执行共享判定逻辑，显式传入判定时刻；保留“不适用、缺少能力、可执行”三个不同结果。用例外到期前后和同一快照做对照。[适用性判定](../../C/cloud/app/src/main/java/com/procheck/cloud/Rules.java) |
| SQL 与领域操作逐渐分散 | **仓储模式，演进方案。** 当前 `Datastore` 提供 JDBC 与事务操作，`Runs` 等仍持有查询。 | 当运行、问题、发布快照的查询各自演进时按领域拆仓储；跨实体的状态更新仍由同一应用事务编排。优先保证重试、并发和历史记录的一致性。[持久化入口](../../C/cloud/app/src/main/java/com/procheck/cloud/Datastore.java) |
| 运行排队、去重与重试 | **命令/队列 + 幂等键，已有。** `Runs.queue` 用 `task_key` 和 `attempt` 区分同一版本与重试，数据库表承载排队。 | 用重复 Webhook、手动重审、旧提交晚到验证复用与历史保留；重试必须生成新尝试而不是覆盖原结果。[运行编排](../../C/cloud/app/src/main/java/com/procheck/cloud/Runs.java) |
| 单实例串行执行 | **单飞 + 轮询调度，已有。** `@Scheduled` 定时领取一条运行，单线程 `procheck-scan` 执行，`busy` 防止重入。 | 用并发触发验证同时只有一个运行在执行；多实例部署时需另行引入外部队列或分布式锁。[运行调度](../../C/cloud/app/src/main/java/com/procheck/cloud/Runs.java) |
| 固定审查版本 | **快照/不可变对象，已有。** `GitSnapshot` 固定 base/head；规则发布生成不可变 `snapshots`，`branch_state` 指向当前版本。 | 发布后再次修改规则，旧运行仍须引用原快照；运行明细保留 `snapshotId` 供历史回放。[Git 快照](../../C/cloud/app/src/main/java/com/procheck/cloud/GitSnapshot.java) · [规则快照](../../C/cloud/app/src/main/java/com/procheck/cloud/Rules.java) |
| 契约驱动新增接口预警 | **工厂 + 配置即代码，已有。** `InterfaceContractLoader` 读取打包的 YAML 契约，构造 `InterfaceChangeDetector` Bean。 | 修改 `codeWatch` 后重新构建即可调整监控范围；代码路径或符号变化时同步升契约版本。[契约装配](../../C/cloud/app/src/main/java/com/procheck/cloud/InterfaceContractLoader.java) |
| 多份证据合成一个结论 | **组合/汇总，已有。** `EvidenceRollup.evaluate` 聚合分项 `evidenceReviews`；`EvidenceChecks.PROFILES` 按 profile 查找验证策略。 | 用缺证据、冲突、过期三类材料验证汇总结论和未覆盖原因。[证据汇总](../../C/cloud/app/src/main/java/com/procheck/cloud/EvidenceRollup.java) |
| 问题变更与审计 | **事务脚本 + 乐观锁 + 追加历史，已有。** `Datastore.atomic` 串行化写入；`expectedVersion` 拒绝并发覆盖；`finding_history` 追加动作和运行信息。 | 用旧版本号、重复动作、并发操作验证冲突和历史完整性。[持久化](../../C/cloud/app/src/main/java/com/procheck/cloud/Datastore.java) · [问题动作](../../C/cloud/app/src/main/java/com/procheck/cloud/Api.java) |
| 仓库级权限与 Webhook 鉴权 | **RBAC 守卫 + 常量时间比较，已有。** `Access.require` 校验仓库角色；`equalSecret` 用 `MessageDigest.isEqual` 比较令牌。 | 用错误角色、错误令牌、跨仓库访问验证拒绝路径。[访问控制](../../C/cloud/app/src/main/java/com/procheck/cloud/Access.java) |
| 审查前补齐 Git 对象 | **适配器 + 按仓库锁 + 惰性同步，已有。** `MirrorSync` 在运行前检查固定提交，缺失时按受限 refspec fetch；每仓库一把锁，避免并发写同一镜像。 | 用对象已存在、缺失、强制推送、只读镜像四类用例验证快路径、同步和失败原因。[自动同步](../../C/cloud/app/src/main/java/com/procheck/cloud/MirrorSync.java) |
| 错误统一表达 | **集中异常映射，已有。** `Problem` 携带 HTTP 状态、业务码和详情，`Api` 统一输出 `{code,message,traceId,details}`。 | 用 401/403/404/502/503 分支验证错误码稳定，避免把内部异常文本直接暴露。[错误模型](../../C/cloud/app/src/main/java/com/procheck/cloud/Problem.java) |

### 提交 Pro Check 自身 Java 变更时

1. 标明改动所属模块和涉及的条款编号。例如修改任务执行器时，同时检查线程创建、关闭、异常路径和中断恢复。
2. 给变化点选择上表已有的扩展入口。在评审说明中写明为何采用该模式，以及新增规则时预计修改哪些类；简单的数据转换、单一查询保留直接实现。
3. 对强制条款提供代码、测试、运行配置或评审依据。技术前提不成立时注明不适用；缺少证据时保留待核验状态。项目采用 H2，不能用 H2 测试结果声称已验证 MySQL 执行计划。
4. 以公开接口、既有调用方及真实提交验证兼容性。已有的 Maven 构建和 HTTP 演示验收继续作为功能验证入口；通过这些用例只代表对应行为得到验证。

## 核心类与方法设计图

本节描述当前实现的结构。类图只列承担运行时职责的核心类型，方法按“入口—编排—适配”缩写；修改这些类型或职责时同步更新本节。图中 `ReviewSnapshot` / `ReviewDetector` 分别对应代码中的 `Review.Snapshot` / `Review.Detector`。

### 分层与依赖

```mermaid
flowchart TB
    subgraph ACCESS["接入层"]
        API["Api 控制器"]
    end
    subgraph APP["应用层"]
        RUNS["Runs 运行编排"]
        RULES["Rules 规则发布与计划"]
        EVID["EvidenceReports 证据"]
        GLAB["GitLab 事件适配"]
    end
    subgraph INFRA["基础设施"]
        DB["Datastore H2/JDBC"]
        MIRROR["MirrorSync Git 镜像"]
        SNAP["GitSnapshot 固定版本读取"]
    end
    subgraph ENGINE["审查引擎"]
        DET["Review.Detector SPI"]
        IMPACT["InterfaceChangeDetector"]
        OTHERS["内置与扩展检测器"]
    end
    API --> RUNS
    API --> RULES
    API --> EVID
    API --> GLAB
    GLAB --> RUNS
    RUNS --> RULES
    RUNS --> EVID
    RUNS --> MIRROR
    RUNS --> SNAP
    RUNS --> DB
    RULES --> DB
    RULES --> DET
    IMPACT -. 实现 .-> DET
    OTHERS -. 实现 .-> DET
    EVID --> DB
```

### 核心类图

```mermaid
classDiagram
    direction LR

    class Api {
        +webhook(token, event, body)
        +rescan(repo, iid)
        +publish(repo, request)
        +applyAction(findingId, request)
        -problem(Problem)
    }
    class Access {
        +authenticate(header)
        +require(user, repo, roles)
        -loadRegistry(json)
    }
    class Runs {
        +enqueue(repo, revision, retry)
        +schedule()
        -execute(run)
        -queue(repo, revision, retry, currentRunId)
        -complete(run, scan, assignments, followPaths)
    }
    class Rules {
        +currentId(repo, branch)
        +plans(snapshot, at)
        +publish(repo, user, request)
        -plan(definition, binding, module, at)
        -validate(bindings)
    }
    class Datastore {
        +atomic(work)
        +one(sql, args)
        +many(sql, args)
        +encode(value)
    }
    class GitLab {
        +accept(token, event, body)
        +refresh(repo, iid, retry)
        -fetch(repo, iid)
    }
    class MirrorSync {
        +ensureMr(repo, iid, target, base, head)
        +ensureBranch(repo, branch)
        -fetch(repo, remote, refspecs)
    }
    class GitSnapshot {
        +base()
        +head()
        +changes()
        +read(revision, path)
        +commitFor(path, line)
    }
    class ReviewSnapshot {
        <<interface>>
        +base()
        +head()
        +changes()
        +read(revision, path)
    }
    class ReviewDetector {
        <<interface>>
        +id()
        +version()
        +scan(input)
    }
    class InterfaceChangeDetector {
        +scan(input)
        -compare(git, change, watches, output)
        -inspect(source, revision, path, symbol)
    }
    class InterfaceContractLoader {
        +voucherDownloadChangeDetector()
    }
    class EvidenceReports {
        +submit(actor, repo, request)
        +freeze(repoId, base, head, plans, at)
        +evaluate(plan, input, reviews)
    }
    class EvidenceChecks {
        +find(definition)
    }
    class Cloud {
        +main(args)
        +rules(detectors, catalogs, db, access)
    }

    Api --> Access
    Api --> Rules
    Api --> Runs
    Api --> GitLab
    Api --> Datastore
    Api --> EvidenceReports
    Runs --> Datastore
    Runs --> Access
    Runs --> Rules
    Runs --> EvidenceReports
    Runs --> MirrorSync
    Runs ..> GitSnapshot : 构造固定快照
    GitLab --> Access
    GitLab --> Runs
    GitLab --> Datastore
    MirrorSync --> Access : 使用 Repo 登记
    Rules --> Datastore
    ReviewSnapshot <|.. GitSnapshot : 实现
    ReviewDetector <|.. InterfaceChangeDetector : 实现
    Rules ..> ReviewDetector : 按 id 和 version 查找
    InterfaceContractLoader ..> InterfaceChangeDetector : 由 YAML 契约创建
    Cloud ..> Rules : 装配内置与扩展检测器
    EvidenceReports --> EvidenceChecks : 按 profile 查找
```

### 运行状态

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING
    QUEUED --> SUPERSEDED : 新提交或恢复时已过期
    RUNNING --> COMPLETE
    RUNNING --> PARTIAL
    RUNNING --> FAILED
    RUNNING --> SUPERSEDED : 已不是当前期望运行
    COMPLETE --> [*]
    PARTIAL --> [*]
    FAILED --> [*]
    SUPERSEDED --> [*]
```

### 方法级时序

MR 审查包含自动镜像同步：Webhook 只负责入队并立即返回 202，后台执行前才检查并补齐固定提交。

```mermaid
sequenceDiagram
    autonumber
    participant GL as GitLab
    participant API as Api
    participant LAB as GitLab适配器
    participant RUN as Runs
    participant MIR as MirrorSync
    participant SNAP as GitSnapshot
    GL->>API: POST /integrations/gitlab/webhook
    API->>LAB: accept(token, event, body)
    LAB->>GL: GET /projects/:id/merge_requests/:iid
    GL-->>LAB: diff_refs.base_sha / head_sha
    LAB->>RUN: enqueue(repo, Revision)
    RUN-->>API: 202 runId
    RUN->>RUN: schedule() 领取并标记 RUNNING
    RUN->>MIR: ensureMr(repo, iid, target, base, head)
    alt 本地已有两个提交
        MIR-->>RUN: 直接返回
    else 提交缺失
        MIR->>GL: git fetch 受限 refspec
        MIR->>MIR: cat-file 校验 base/head
    end
    RUN->>SNAP: new GitSnapshot(mirror, base, head)
    RUN->>RUN: scan() 执行规则并 complete()
```

规则发布与运行计划：发布写入不可变快照，运行按目标分支读取当前快照，再按模块生成 `Plan`。

```mermaid
sequenceDiagram
    autonumber
    participant UI as 管理页
    participant API as Api
    participant RULES as Rules
    participant DB as Datastore
    participant RUN as Runs
    UI->>API: POST /repositories/{repo}/rule-releases
    API->>RULES: publish(repo, user, request)
    RULES->>RULES: validate(bindings) 与 plan()
    RULES->>DB: atomic(saveSnapshot + branch_state)
    RULES-->>API: snapshotId
    RUN->>RULES: currentId(repo, branch)
    RUN->>RULES: plans(snapshot, now)
    RULES-->>RUN: List<Plan>
```

### 核心方法职责

| 类 | 关键方法 | 职责 |
| --- | --- | --- |
| `Api` | `webhook` / `rescan` / `publish` / `applyAction` | HTTP 入口、鉴权、参数校验和统一错误映射；不承载业务编排。 |
| `Access` | `authenticate` / `require` / `loadRegistry` | 解析 Bearer 令牌、仓库级角色校验、登记文件加载和演示管理员增强。 |
| `GitLab` | `accept` / `refresh` / `fetch` | 校验 Webhook 密钥与事件类型，读取 MR 元数据和 `diff_refs`，串行入队。 |
| `Runs` | `enqueue` / `schedule` / `execute` / `complete` | 运行去重、排队、单线程执行、规则评估、问题合并与状态发布。 |
| `Rules` | `publish` / `currentId` / `plans` / `plan` | 草稿校验、发布不可变快照、按模块与例外判定规则是否可触发。 |
| `MirrorSync` | `ensureMr` / `ensureBranch` / `fetch` | 固定提交存在性检查、受限 refspec 自动同步、每仓库锁和失败原因脱敏。 |
| `GitSnapshot` | `base` / `head` / `changes` / `read` / `commitFor` | 把 Git 对象和差异适配成引擎快照，固定提交读取和行归属定位。 |
| `Datastore` | `atomic` / `one` / `many` / `encode` / `parse` | 单写事务、JSON 文档持久化和查询封装。 |
| `EvidenceReports` | `submit` / `freeze` / `evaluate` | 证据提交、入队冻结和按 profile 解释结构化材料。 |
| `Review.Detector` | `id` / `version` / `scan` | 检测器 SPI；以 `id@version` 注册，输入固定快照和模块，输出覆盖与命中。 |
| `InterfaceChangeDetector` | `scan` / `compare` / `inspect` | 契约登记的类/方法在 base→head 间比较 AST，生成接口变更预警。 |
| `InterfaceContractLoader` | `voucherDownloadChangeDetector` | 启动时读取 YAML 契约并构造检测器 Bean，实现配置即代码。 |
| `Cloud` | `rules` | 组合根：合并内置与扩展检测器、加载规则目录。 |
