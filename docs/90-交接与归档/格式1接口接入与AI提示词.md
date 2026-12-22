# 接口契约接入模板与 AI 提示词

> 归档于 2026-12-22，仅供格式 1 兼容接入参考。当前操作见[接入手册](../03-开发手册/接口契约接入模板与AI提示词.md)，下一代模型见[v5 设计](../02-架构与设计/v5通用接口契约模型.md)。

状态：历史参考
最近更新：2026-12-22

本手册用于接入云端源码预警。当前由人或 AI 辅助起草 YAML，维护人核对后发布。平台尚未实现自动生成完整契约。

## 按运行方式接入

- **内置预警**。将契约放入 [B/assets/contracts](../../B/assets/contracts)，在 [index.txt](../../B/assets/contracts/index.txt) 登记文件名，向[接口规则目录](../../B/assets/rules/interface-catalog.json)追加对应版本。重建云端 JAR，确认服务使用内置配置。
- **外部预警**。配置外部目录后会替代内置接口配置，按下表维护文件。两种方式都需在管理端发布绑定，用新运行的规则快照核对生效版本。
- **独立验收**。另行登记[入口与契约映射](../../B/assets/evcsp/impact.json)，核对制品中的方法签名、HTTP 样例和可执行断言。单版调用图可对账 `codeWatch`，可达方法仍需人工筛选。没有执行器的断言会留下覆盖缺口。见[独立验收流程](../02-架构与设计/B-C分层与独立验收.md)。

外部目录的文件布局如下。

| 文件 | 放在哪里 | 作用 |
| --- | --- | --- |
| `<产品>-<接口>.yml` | `PROCHECK_INTERFACE_DIR/contracts/<产品目录>/` | 接口契约：端点、响应字段、监控清单 |
| `<产品>-<接口>-catalog.json` | `PROCHECK_INTERFACE_DIR/rules/` | 接口规则：显式登记，供管理端发布绑定 |

模板：

- [接口契约模板](格式1接口模板/接口契约模板.yml)
- [接口规则模板](格式1接口模板/接口规则模板.json)

部署目录、权限和热加载说明见 [接口契约热加载部署](../05-部署与联调/接口契约热加载部署.md)。

## 关键约束

1. `interfaceId@version` 全局唯一；同一接口允许不同版本并存，旧版本保留给历史快照。
2. 行为变化必须升 `version`；同一版本的内容不可变，热加载会拒绝同版本改内容。
3. 规则文件里：
   - `source` 必须是 `INTERFACE_IMPACT`；
   - `detectorId` 必须是 `mr-code-change.<interfaceId>`；
   - `detectorVersion` 必须等于接口 `version`。
4. `file` 必须是仓库根目录相对路径，不能以 `/` 开头，不能包含 `..` 或反斜杠。
5. `symbol` 写 `类名` 或 `类名#方法名`。类级监控比较字段签名及受支持的注解。要跟踪方法体内的构建器调用和赋值，需显式登记方法。被调用方的内部变化可能漏报，见[下载接口反例](../06-验收与进度/2026-12-22-下载接口v4调用图核验.md)。
6. 响应模型要写 `responseLocation` 和 `responseLocationLabel`；契约的 `shape.response.trackedFields` 会进入预警和 AI 提示词。
7. 强烈建议写 `relatedSymbols`：声明解释变更时需要一起看的代码（响应模型、请求 DTO、被调用方、运行内容方法）。
   - `relation` 取值：`RESPONSE_MODEL`、`REQUEST_DTO`、`CALLER`、`CALLEE`、`PAYLOAD`、`RELATED`；
   - 它不参与触发判断，只用于给 AI 补上下文；
   - 文件缺失或符号找不到不会让契约失效，但会让该预警的 AI 置信度降为 `MEDIUM`；
   - 不写也能用，但跨文件配套改动（如 VO 改名 + Service 调用新 setter）容易被模型误判。
8. 如果接口依赖 SQL/映射脚本，可选写 `scriptWatch`：
   - `file` 是相对 `PROCHECK_SCRIPT_DIR` 的路径，不能以 `/` 开头或包含 `..`；
   - 当前 `source` 只支持 `LOCAL_DIRECTORY`；
   - `affects` 写表、键列、响应位置和可选凭证类型，供后续把脚本变化关联到接口；
   - 当前脚本只做本地目录检查并记录哈希，脚本变化转成运行预警的逻辑仍在待办中。
9. 新接口文件放好后，还要在管理端“产品与规则”里发布该规则的绑定，否则不会执行。

## 复制给 AI 工具的提示词

把尖括号占位符替换成实际值，连同仓库一起交给 AI 工具。

```text
你在为 Pro Check 生成接口变更预警契约。请根据当前仓库的真实代码生成两个文件，不要修改业务代码，不要编造不存在的路径或字段。

【输入】
- 仓库根目录：<仓库根目录>
- 产品 id：<产品id>
- 产品名称：<产品名称>
- 接口 id：<产品id>.<模块>.<接口>（全局唯一）
- 接口名称：<接口名称>
- 端点：<HTTP方法> <路径>
- 响应包装类：<Result 等>
- 响应模型类：<类名>
- 当前接口版本：<version>（新接口从 1 开始）
- 脚本根目录：<PROCHECK_SCRIPT_DIR>
- 数据库脚本主库：Oracle（如无特别说明）
- 与本接口相关的 SQL/映射脚本：<相对路径，可空，例如 电子凭证应用子平台/V3.1.0/oracle/7.初始化统一字段配置映射.sql>

【任务】
1. 在仓库中找到这个端点的 Controller、请求 DTO、响应模型、嵌套响应模型、核心 Service，以及决定响应内容、加密、序列化或字段映射的关键类。
2. 生成 codeWatch 监控清单，建议 8–20 项，优先覆盖：
   - Controller 入口方法（路由、请求校验、响应封装）
   - 请求 DTO / 查询条件类
   - 响应模型和嵌套模型（这些必须写 responseLocation）
   - 核心 Service 方法
   - 字段转换、加密、序列化、映射读取等关键类
   只写仓库相对路径；symbol 用 <类名> 或 <类名>#<方法名>。
3. 每个监控项写 observation（一句话说明职责）；响应模型写 responseLocation 和 responseLocationLabel；需要页面额外提示时写 attributes。
4. 根据响应模型生成 shape.response.trackedFields，键用响应 JSON 路径（例如 data.files[].fileBase64），值写类型（string/array/object/integer 等）。无法确定运行时的 Map、动态字段或条件字段，写进 toConfirm，不要猜。
5. 生成 relatedSymbols：把“解释这次变更必须一起看”的代码列出来。
   - 响应模型和嵌套模型写 relation: RESPONSE_MODEL；
   - 请求 DTO 写 relation: REQUEST_DTO；
   - 核心 Service 方法写 relation: CALLEE；
   - 加密、序列化、字段映射等运行内容相关方法写 relation: PAYLOAD；
   - 只列真正相关的，不要把所有引用都列上。
6. 如果接口依赖 SQL/映射脚本，生成 scriptWatch：
   - source 写 LOCAL_DIRECTORY；
   - file 写相对 <PROCHECK_SCRIPT_DIR> 的路径；
   - affects 写表名、键列、响应位置，以及能确定的凭证类型；
   - 不确定脚本是否会直接影响响应时，写进 toConfirm，不要硬加。
7. 生成规则文件：source 必须是 INTERFACE_IMPACT；detectorId 必须是 mr-code-change.<接口 id>；detectorVersion 必须等于接口 version。
8. 如果这个接口已有旧版本：
   - 不要修改旧版本文件，新建新 version 的契约文件；
   - 规则文件新增一条 ruleVersion 和 detectorVersion 都升级的条目；
   - 旧版本保留给历史快照。
9. 输出两个代码块：
   - <产品>-<接口>.yml（契约，按 docs/90-交接与归档/格式1接口模板/接口契约模板.yml 的结构）
   - <产品>-<接口>-catalog.json（规则，按 docs/90-交接与归档/格式1接口模板/接口规则模板.json 的结构）
10. 最后输出“未确认清单”：没找到的文件、无法确定的响应字段、可能需要人工确认的调用方影响、无法关联到表的脚本。不要编造调用方或下游系统。

【格式】
- 只输出这两个文件的内容和未确认清单，不要修改业务代码，不要输出与任务无关的解释。
```

## 生成后检查清单

- [ ] `interfaceId` 全局唯一；`version` 与规则里的 `detectorVersion` 一致。
- [ ] `detectorId` 正好是 `mr-code-change.<interfaceId>`。
- [ ] 规则 `source` 是 `INTERFACE_IMPACT`，`ruleId` 未与已有规则冲突。
- [ ] `file` 是仓库相对路径，路径在基线版本中存在。
- [ ] `symbol` 能在对应文件中找到；方法级符号写的是 `类名#方法名`。
- [ ] 响应模型有 `responseLocation` 和 `responseLocationLabel`。
- [ ] `trackedFields` 的路径和实际响应 JSON 一致，包含正确的 `data.` 前缀。
- [ ] 动态 Map、运行时字段、无法确认的调用方放在 `toConfirm`，没有硬猜。
- [ ] 如果升了版本，旧版本文件和旧规则条目仍然保留。
- [ ] `relatedSymbols` 覆盖响应模型、请求 DTO 和核心 Service；`relation` 取值合法。
- [ ] `scriptWatch.file` 相对 `PROCHECK_SCRIPT_DIR` 存在；`source` 与当前运行方式一致（本地目录或 Git）。
- [ ] `scriptWatch.affects` 的表、键列和响应位置能对应到实际代码和查询。
- [ ] 文件放到外部目录后，`GET /api/v1/interface-status` 和日志没有重复/缺失/脚本缺失告警。
- [ ] 在管理端发布了规则绑定，并触发一次扫描确认预警出现。

## 常见错误

| 现象 | 常见原因 |
| --- | --- |
| 规则显示 `MISSING_DETECTOR` | `detectorId` 或 `detectorVersion` 和契约不一致 |
| 热加载整批失败 | `interfaceId@version` 重复，或同一版本改了内容 |
| 文件改了但没有预警 | `file` 路径不是仓库相对路径，或该文件不在本次 MR 差异里 |
| 方法体改了但没有预警 | 核对实际变化的方法是否登记为 `类名#方法名`，尤其检查下游调用 |
| 字段类型没变但不再赋值 | 核对赋值所在方法的差异及实际响应。类级字段对比无法确认赋值行为，AI 解读仅作参考 |
| 规则可见但不执行 | 核对目标分支的发布快照、模块范围和检测器版本 |
| 接口状态里脚本是 `NOT_CONFIGURED` | 没有配置 `PROCHECK_SCRIPT_DIR`；只登记了脚本，未实际读取 |
| 接口状态里脚本是 `MISSING` | `scriptWatch.file` 相对脚本根目录不存在，或目录权限/挂载不对 |
| 脚本改了但运行明细没有预警 | 当前脚本变化只进入接口状态和日志；转成运行预警仍待办 O35 |
| `scriptChanges` 只有哈希变化、没有字段 | 脚本不是单条 `INSERT` 形式，或列清单/值数量不一致；当前会退回 `CONTENT_CHANGED` |
| 删除/新增映射后 `key` 不是预期字段 | 检查 `affects.keyColumns` 是否和 SQL 列名一致（大小写不敏感） |
