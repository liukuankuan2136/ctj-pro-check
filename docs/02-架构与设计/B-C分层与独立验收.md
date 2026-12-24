# Pro Check 的 B、C 分层与独立验收

更新日期 2026-12-22。此流程可单独在 CI 复跑。现有云端运行状态、GitLab 提示模式及数据库结构保持兼容。独立验收不会自动回写 GitLab。

## 两条执行路径

```mermaid
flowchart TD
    A["A 产品仓库 MR"] -->|Webhook| C["C 云端固定提交与规则快照"]
    C --> B["B 源码与契约监控"]
    B --> R["C 运行记录、待办与接口预警"]
    A -->|独立构建| J["base 和 head 两版制品"]
    J --> G["B 调用图差分"]
    R -->|已配置时异步分析| M["MR 详情展示调用路径与缺口"]
    J -->|按提交提取两版调用图| M
    R -->|独立取证| V["C 选择受影响的契约"]
    G --> V
    V --> T["B 在隔离部署执行 HTTP 断言"]
    T --> P["C 汇总判定"]
    S["受保护的监督流程"] -->|核对版本与输入| P
```

**日常 MR** 走上方的源码扫描路径。规则新增命中按派发策略生成待办，接口预警单列在 `interfaceAlerts`。`codeWatch` 指定触发范围，`relatedSymbols` 补充 AI 上下文，`scriptWatch` 的脚本变化只进入状态和日志。

[可选的 MR 调用图](../05-部署与联调/MR调用图接入.md)由 C 的 `GraphJobs` 调度 B 的 `mr_impact.py`。它复用 `graph.compare`，按已启用的契约映射取证。异步结果写回同一运行的 `graphImpact`。源码预警为空也会执行，分支审查不触发。

**独立验收** 由额外任务启动。独立流程仍会重新计算图差分。C 的判定程序与 B 同仓，实际独立性取决于谁能修改运行版本、输入与执行环境。若候选分支能同时改判定程序和验收依据，结果仍可被自行改写。监督方需要从受保护版本运行，独立获取证据并用已知负例检查判定行为。接入状态见[工程建设进度](../06-验收与进度/工程建设进度.md)。

## 分工

| 位置 | 提供什么 | 信任边界 |
| --- | --- | --- |
| 产品仓库 A | Git 提交、CI 构建的普通 Java JAR 和隔离部署 | 检查器不执行 MR 中的脚本，不加载产品类 |
| B/assets | 规则目录、契约、项目的入口方法和必查规则清单 | 项目维护人确认，受保护的版本参与验收 |
| B/review-engine、B/analysis、B/call-graph | 源码检测、字节码关系、契约执行与证据 | 生产事实，不能决定最终放行 |
| C/cloud | 原有 MR 服务、证据接收、快照与待办 | 仅提供当前运行记录，COMPLETE 表示扫描完成 |
| C/governance | 匹配影响与用例，校验版本、覆盖并汇总 | 输出当前范围的 PASS、BLOCK、INCOMPLETE，AI 无投票权 |
| verification | 受保护版本对账、黑盒反例、独立取证、CI 模板 | 应由独立权限的监督项目执行 |

云端构建入口移到根 pom.xml。C/cloud/app/target/pro-check-cloud.jar 为原服务。规则 JSON 从 B/assets/rules 打包到 rules/，YAML 从 B/assets/contracts 打包到 interface-contracts/。内置契约需在同目录 index.txt 登记，缺失或重复将报错。外部目录热加载逻辑保持原样。B/demo 中的历史样例属于本地回归材料，不作为当前产品的运行凭据。

## R3 摘要职责与证据复核

各类摘要的保护对象、计算/比较时机、可信参照、审批与失败处理见[摘要职责与独立监督](摘要职责与独立监督.md)。分层要点：

- C 不硬编码产品/接口/候选资源/能力组合/报告范围/历史映射；`C/governance/accept.py` 按 B 受保护 `acceptance-adapter.json` 与受控检查器注册表调度（`source_gate`、`knowledge_baseline`），缺配置或未知检查器为显式缺口；`C/cloud/.../GateReviews.java` 按 `gate-review.json` 通用加载候选资源。
- `B/analysis/knowledge_baseline.py` 从不可变 Git 原始 blob 生成/比较源码知识基线；`B/analysis/release_manifest.py` 只生成候选清单并只读比较独立批准清单；`B/analysis/change_selection.py` 合并源码预警、调用图、知识基线与规则依赖，只输出静态选检，不作为执行证据。
- `C/governance/evidence_review.py` 按受保护执行计划复核实际步骤/断言/回读身份/版本/运行ID/清单摘要；`verification/gitlab-ci.yml` 在成功/失败时归档脱敏证据、清单、守卫差异与结论；未验证现场 CI 权限和真实联调。

## 本地复跑

在干净的根目录使用 JDK 17 或 21、Maven、Git 和 Python 3.10+。建议使用专用 Python 虚拟环境。验收依赖 PyYAML，独立编译调用图适配器，避免向 Spring Boot 引入分析工具的依赖。

```sh
python -m pip install -r B/analysis/requirements.txt
mvn -B clean verify
mvn -B -f B/call-graph/pom.xml clean compile
python -I verification/boundaries.py
python verification/test_watch_audit.py -v
python verification/test_mr_impact.py -v
python verification/test_acceptance.py -v
python verification/test_cloud.py -v
python B/demo/verify_rule_progress.py
python B/demo/verify_interface_impact.py
python B/demo/verify.py
```

`test_watch_audit.py` 检查单版监控对账逻辑。真实制品准备和隔离反例另见[下载接口 v4 调用图核验](../06-验收与进度/2026-12-22-下载接口v4调用图核验.md)。

`test_acceptance.py` 编译两个小型 JAR，通过本机 HTTP 测试服务注入正反例。测试中使用简化契约验证 PASS 分支，完整 v4 检查仍报告三项未覆盖。测试结果只证明验收工具在这些输入上的行为。test_cloud.py 启动打包后的演示服务，检查独立采集及无效凭据拒绝。

## 从改动到用例

1. 构建系统为 base/head 分别产出一个普通 JAR。B/call-graph 独立 JVM 用 java-callgraph2 4.2.0 提取方法、指令摘要和启用的调用边，用 java-all-call-graph 4.2.0 解析方法签名。代码未调用 JACG 数据库或 JarDiff runner。
2. B/analysis/graph.py 对比两侧方法、返回类型、修饰符、指令摘要及调用边。分别在各自的图上找上下游，输出每个入口到每个变更方法的一条最短路径，防止拼出跨版本的虚假路径。入口可用完整方法签名或不带括号的类名:方法名，后者覆盖所有重载。
3. B/assets/evcsp/impact.json 是试点示例。它绑定 v4 下载契约及 Controller 入口，CR-08 是演示必查项，API-01 预警用于补选契约。仓库 ID、必查清单、实际 HTTP 协议、可信快照及环境需要在项目审批时核实。未修改任何在线规则。
4. 按契约向独立部署的测试环境发送三次 JSON POST。业务成功字段由测试夹具明确给定。按 includes 校验非空及声明类型，按 omitsContent 校验缺省或 null。v4 的 requestEcho 核对响应凭证 ID，requiredChildren 校验密钥和每个文件的子字段，类型取自 trackedFields。仅使用字段齐全的合成样例。云端 interfaceAlerts 也可触发验收，预警版本与验收契约不一致时记录覆盖缺口。日志仅保留响应摘要和差异字段，不保存正文。解密、票种结构、业务含义尚无执行器，逐条标记 NO_EXECUTOR。
5. C/governance/accept.py 将云端运行与受保护输入核对后汇总。必查规则出现新增违规或断言失败返回 BLOCK（退出码 1）。缺材料、旧记录、缺入口、未映射改动、无适用用例、模拟环境或未执行断言返回 INCOMPLETE（2）。仅全部满足返回 PASS（0）。同时有违规和缺口时保留缺口并优先报 BLOCK。退出码只代表配置范围。

当前一侧支持单个普通 JAR。多模块可以由独立构建方按下节合并字节码。反射、动态代理、RPC、消息、配置数据、注解及 Mapper XML 的影响无法仅靠调用边判定。源码预警继续运行。分析结果不能证明运行时一定执行了某个方法。无匹配不自动放行。运行使用受限临时目录和隔离 runner，需给 runner 配置磁盘及内存配额。

## 单版本调用图与 codeWatch 对账

独立构建方在全新检出目录中编译产品。先核对 Git 提交及构建日志，确保目标模块和依赖完整，避免复用历史 target。下例中的 PRODUCT 指向产品检出根，OUT 指向全新的私有工作目录。按前面的命令编译 B/call-graph 后，在 Pro Check 根目录执行。

```powershell
$revision = git -C $PRODUCT rev-parse HEAD
python B/analysis/merge_classes.py $PRODUCT "$OUT/application.jar"
python B/analysis/audit_watch.py --policy B/assets/evcsp/impact.json --commit $revision --jar "$OUT/application.jar" --output "$OUT/audit.json"
python verification/test_watch_audit.py
```

合并器只选有 pom.xml 模块的 target/classes 字节码，遇到同路径类会停止。审计器先按入口向下遍历，再用全限定类名对照 codeWatch。入口重载需要显式签名。类级登记含内部类，方法级按名字涵盖重载，与现有源码监控粒度一致。审计结果保留具体参数签名。

| 结果 | 判读 |
| --- | --- |
| REACHABLE | 图中能沿启用的调用边抵达该对象。入口自身路径长度为零 |
| TYPE_ONLY | 类仅在可达方法的参数或返回类型中被识别 |
| NO_PATH | 发现定义，本次调用图没有抵达 |
| MISSING_DEFINITION | 方法表未收录目标定义，先核对构建范围和符号 |
| candidates | 可达但没有直接登记的符号，含生成代码、接口与实现；partlyWatched 标记同类已登记其他方法的情况 |

结果用于评审，不会写回 YAML 或参与合并放行。调用图只提供静态关联。方法表未收录的外部目标单独计数，不能直接当作漏检。在受控目录保存 JAR 和完整路径清单，避免公开业务字节码。

## 外部监督接入

使用 [GitLab 模板](../../verification/gitlab-ci.yml) 在独立受保护的监督项目中配置两个作业。示例采用 Linux shell runner，预装以上依赖。CI 入口、工具链、批准版本、制品来源和部署证明由受保护的系统提供，产品 MR 无权改写。禁用来自 MR 的缓存、脚本及凭据继承。模板需要按现场 runner 和制品系统配置后启用。

- PC_APPROVED 指向只读、已审批版本。PC_CANDIDATE 指向待检查的 Pro Check 干净副本。PC_TRUSTED_WORK 是已审批版本的另一份干净、可写副本。三者应使用一致的检出换行策略。
- 监督者从 PC_APPROVED 执行 guard.py，比较根 POM、B、C、verification 和打包的规范来源，报告新增、缺失、修改。排除 target、Python 缓存和演示运行目录。禁止同路径自证。变更后需外部评审更新批准版本。这个比较检查字节一致性，正确性由独立回归与人工评审补充。
- PC_CLOUD 是受信任的 Pro Check HTTPS 源站，PC_RUN_ID 来自待验收的 MR，PC_READ_TOKEN 使用受保护只读凭据。PC_BASE_SHA、PC_HEAD_SHA 从 GitLab 当前 MR 独立读取。合并前应重新核对当前提交、目标分支和批准的快照，禁止复用过期报告。
- PC_INPUTS 是由受保护的构建及部署作业交付的全新私有目录，包含 base.jar、head.jar、metadata.json。不要从被审仓库读取元数据或让 MR 控制测试目的地址。目录不得作为公开 CI 制品。

metadata.json 的示意结构如下。字段值均为占位，code 的成功值和请求体以试点环境确认结果为准。部署清单将测试地址与 head 的真实制品关联，这项证明需要独立部署系统提供。

```json
{
  "repositoryId": "evcsp-be", "mrIid": 12, "snapshotId": "<批准的快照>",
  "baseSha": "<base提交>", "headSha": "<head提交>",
  "base": {"file": "base.jar", "commit": "<base提交>", "sha256": "<基准制品摘要>"},
  "head": {"file": "head.jar", "commit": "<head提交>", "sha256": "<候选制品摘要>"},
  "origin": "https://isolated.example.invalid",
  "deployment": {"kind": "integration", "commit": "<head提交>", "sha256": "<候选制品摘要>"},
  "fixtures": {
    "evasp.voucher.download-by-id": {"body": {"vouId": "<合成凭证ID>"}, "success": {"code": 0}}
  }
}
```

collect.py 从云端直接读取 /api/v1/runs/{runId}，核对仓库、MR、提交、快照并生成 run.json 和 manifest.json。后者的 SHA-256 传给独立判定进程。摘要只校验输入在两个步骤间的一致性。若同一人可以修改部署元数据、CI 作业和审批版本，无法建立外部信任。

保留 verdict.json 作为受限审计记录。它包含版本、清单和调用图摘要、运行引用、调用路径、断言、缺口和判定，可能暴露内部类名。独立 CI 的配置、真实产品部署和分支保护均不在本仓库内。
