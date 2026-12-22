# Pro Check IDEA 端详细设计

> 历史参考 · v0.1 初版开发交接 ｜ 2026-12-01
>
> 本文记录插件目标行为，仓库提供 [HTTP 样例](../../B/demo/api-examples)，实机交付待核实。当前模块与运行边界见[分层与独立验收](B-C分层与独立验收.md)。

插件在 IDEA 中提供「我的审查问题」。开发者配置服务地址、同步本人待办、打开本地代码并提交修改，再同步确认云端复验结果。云端按已发布规则的接收角色分发。开发待办优先按引入命中代码的提交作者确定，插件只读取云端已指派给本人的开发待办。产品侧人工指派和产品个人待办使用云端页面。公开接口及 JSON 示例见 [云端详细设计](云端详细设计.md#v1-http-接口)。

## 目标环境和交付物

本机 IDEA 启动日志显示版本构建号为 `IU-261.26222.65`，对应 IntelliJ IDEA 2026.1.4。首版就用该版本联调。IDEA 端用 Java 21 与 IntelliJ Platform Gradle Plugin 2.x，Gradle Wrapper 按选定插件版本要求固定。目标 SDK 固定为 `intellijIdea("2026.1.4")`，可选用相同版本的本地 IDE 安装。首版声明 `sinceBuild=261.26222`、`untilBuild=261.*`，验收时对实际目标版本执行验证。 [IDEA 2026.1 构建列表](https://youtrack.jetbrains.com/projects/GO/articles/IDEA-A-2100662608/IntelliJ-IDEA-2026.1-Latest-Builds) · [平台构建号和 Java 版本](https://plugins.jetbrains.com/docs/intellij/build-number-ranges.html) · [Gradle 插件要求](https://plugins.jetbrains.com/docs/intellij/tools-intellij-platform-gradle-plugin.html)

在 `idea-plugin/` 内放 Gradle 构建文件、Wrapper、插件描述、源码和测试。插件 ID 统一为 `com.procheck.idea`。实现后在该目录的 PowerShell 执行 `.\gradlew.bat runIde` 打开沙箱，执行 `.\gradlew.bat buildPlugin` 得到可安装 ZIP，执行 `.\gradlew.bat verifyPlugin` 检查目标 IDE 兼容性。 [IntelliJ Platform 构建与校验任务](https://plugins.jetbrains.com/docs/intellij/tools-intellij-platform-gradle-plugin-tasks.html)

## 用户看到的界面

工具窗口命名为「Pro Check」，放在 IDEA 侧栏。通过 `ToolWindowFactory` 注册。首版用标准 IDE 列表与详情组件。 [IDEA Tool Windows](https://plugins.jetbrains.com/docs/intellij/tool-windows.html)

| 区域 | 内容与操作 |
| --- | --- |
| 窗口顶部 | 当前项目仓库、合并请求选择、最新提交摘要、「同步」及「显示已处理」开关。未配置服务器时显示配置入口。 |
| 问题列表 | 默认显示待处理、待验证、待复扫。每条显示标题、状态、文件名和行号。正在扫描时带当前提交及进度。 |
| 问题详情 | 展示检查项名称或规则编号、发现的现象、影响、可验证条件、证据位置、处理人、指派依据及历史。自动指派时可查看归属提交，人工指派时显示指派记录。业务问题可以有多个证据位置。 |
| 可用动作 | 「打开本地代码」「查看原始证据」「查看 MR」「请求复扫」「反馈误报」。有相关 URL 或权限的动作才可用。 |
| 设置 | 服务地址及个人访问令牌，提供「测试连接」。演示使用 `http://127.0.0.1:18080`。正式服务使用 HTTPS。 |

详情使用文本组件展示服务端说明。对于 `DEMO_EVIDENCE` 标注「演示证据」，对于未完成的扫描和过期数据展示原因。列表中的「没有待处理问题」只在当前仓库取得了已完成的覆盖结果时显示，执行中、失败或未覆盖时显示相应状态。

## 账号与仓库识别

1. 首次配置后调用 `GET /api/v1/me` 验证身份并显示登录名称。将令牌交给 IntelliJ `PasswordSafe`。普通组件配置只存服务地址、选中仓库偏好和显示选项。切换账号或服务地址时丢弃原会话的问题缓存。 [IntelliJ 凭据存储](https://plugins.jetbrains.com/docs/intellij/persisting-sensitive-data.html)
2. 读取当前项目中已配置的 Git 根。对每个根优先取 `origin`，去掉 URL 的用户凭据、查询参数和片段。支持 HTTPS、SSH 和 Git 常见的 SSH 短写。把解析后的地址传给 `GET /api/v1/repositories/resolve`。云端通过已登记别名映射到 `repositoryId`。多 Git 根时显示候选供选择。Git 读取可用后台进程调用 `git`，参数分别传入，工作目录固定在已识别的 Git 根。
3. 选定仓库后，按 `repositoryId` 和 `recipientRole=DEVELOPER` 拉取个人问题。用户可按 `mrIid` 过滤。演示仓库的固定 remote 为 `https://gitlab.example.test/pro-check/demo-fixture.git`，它只用于匹配，演示文件读取来自本地 Git。
4. 默认用「全部本人 MR」拉取。若当前源分支与一个 MR 匹配，可以优先选中该 MR。存在多个匹配时由用户选。仓库无法匹配时提示核对 remote 或在管理端登记别名。

令牌仅用于用户配置的同源服务。服务端返回的工作项或源代码链接在浏览器打开时使用目标地址，无须携带插件凭据。切换分支后仍按所选 MR 展示，可同时看到待审提交和本地分支。

## 同步和状态映射

| 操作 | 调用或处理 |
| --- | --- |
| 刷新个人待办 | 调 `GET /api/v1/me/findings?repositoryId=...&recipientRole=DEVELOPER`，按需传 `mrIid`、`includeResolved`；跟随 `nextCursor` 直到为空。 |
| 展开详情 | 调 `GET /api/v1/findings/{findingId}` 更新证据与历史。选中对象改变时，丢弃旧对象的迟到返回。 |
| 请求复扫 | 提示先提交并更新 MR。在需要复核当前 MR 版本时提交动作 `REQUEST_RESCAN`，附 `expectedVersion` 和说明。 |
| 反馈误报 | 提交动作 `REPORT_FALSE_POSITIVE`，附 `expectedVersion` 和说明。界面提示已交评审处理。 |
| 提交后的更新 | 再次点击同步，读取当前 MR 的 `headSha` 和执行状态。运行期间原问题可见并显示其证据所属版本。 |
| 查看已处理 | 使用 `includeResolved=true`，展示原问题及处理结果。 |

写操作统一走 `POST /api/v1/findings/{findingId}/actions`。云端响应决定状态。插件记录的本地编辑状态只用于当前 IDE 展示。状态中文含义如下。

| 服务端值 | 插件显示 |
| --- | --- |
| `OPEN` | 待处理 |
| `NEEDS_VERIFICATION` | 待验证 |
| `AWAITING_RESCAN` | 待复扫 |
| `RESOLVED` | 已解决 |
| `DISMISSED` | 已驳回或按例外处理，详情展示原因 |

同一个项目的刷新由单一会话协调。更换仓库、改筛选条件或重新登录时递增请求序号，只应用与当前会话和选择相符的最新结果。游标失效时从第一页重新拉取。窗口内缓存只保存在内存，短时网络失败保留上次数据并带「未同步」标识。收到 `401` 时提示重新配置令牌。收到 `403` 时清理失去访问权的数据。收到 `409` 时刷新并提示操作需要重新确认，保留用户未提交的反馈文本。

网络、Git 读取和文件摘要等工作在后台执行。UI 更新放到 EDT。窗口销毁或项目关闭时取消本会话任务。索引期间可用同步与精确行跳转，依赖索引的定位策略可以延后。 [IntelliJ 线程模型](https://plugins.jetbrains.com/docs/intellij/threading-model.html) · [IDEA Tool Windows](https://plugins.jetbrains.com/docs/intellij/tool-windows.html)

## 点击问题怎样打开代码

1. 选择证据列表中的具体位置。用 `repositoryId` 锁定当前本地 Git 根。校验证据的相对路径在该根内，解析符号链接后的实际位置也必须在该根内。
2. 读取当前编辑器内容，含未保存改动。按照云端约定去开头 BOM、统一换行后计算 `fileDigest`。摘要相同时，在当前文件的 `startLine - 1` 打开对应行。就算检出的提交不同，同一文件内容仍可使用相同行号。
3. 摘要不同则尝试用 `symbol` 与 `anchorText` 在当前文件定位。仅有一个可靠匹配时跳到新行并提示「已按当前文件重定位」。索引不可用时先尝试唯一上下文匹配。
4. 文件已移走、匹配不唯一或没有证据摘要时，展示原提交、原路径和行号。存在 `sourceUrl` 时提供原始证据链接。没有链接时保留可复制的定位信息。
5. 通过 IDEA 编辑器导航能力打开已确认的文件位置。跳转、同步、反馈均由用户触发。 [IntelliJ 编辑器导航](https://plugins.jetbrains.com/docs/intellij/explore-api.html#navigating-to-files-in-the-editor-from-another-editor-console-and-other-places)

## 插件验收

| 场景 | 通过条件 |
| --- | --- |
| 首次使用 | 在沙箱配置演示地址和开发者令牌，打开演示仓库，能同步按引入提交作者指派给本人的两条静态问题。产品向的邮箱问题在指派前后均不进入开发待办。 |
| 跳转定位 | 点击新路由或 Mapper 问题打开正确文件和行。插入空行后按上下文跳转。切错仓库、文件删除或匹配不唯一时显示原位置。 |
| 多文件证据 | 使用明确配置为开发接收的多证据样例，可切换远端调用、写入或异常处理位置并阅读验证方法。 |
| 修复闭环 | 修改并提交两个静态问题，对演示分支重新扫描。IDEA 同步后开发待办清空，开启「显示已处理」可见两条已解决记录。云端产品待办中的邮箱问题仍为待验证。 |
| 接口异常 | 快速切换 MR、断网、旧响应晚到、令牌失效和问题版本冲突时界面保持当前仓库身份与正确状态。 |
| 可安装 | 目标 IDEA 沙箱运行、插件验证与 ZIP 构建通过。ZIP 可以在约定目标版本用「从磁盘安装插件」加载。 |

可先将云端详细设计的 JSON 示例作为测试响应，验证 UI、错误和定位逻辑。最终验收切到真实本地云端服务与合成 Git 仓库。项目级演示步骤见 [整体设计](整体设计.md#初版演示验收)。
