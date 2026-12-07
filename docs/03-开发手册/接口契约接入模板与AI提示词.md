# 接口契约接入模板与 AI 提示词

状态：现行
最近更新：2026-12-07

用于给 Pro Check 增加一个新接口。每个接口需要两个文件：

| 文件 | 放在哪里 | 作用 |
| --- | --- | --- |
| `<产品>-<接口>.yml` | `PROCHECK_INTERFACE_DIR/contracts/<产品目录>/` | 接口契约：端点、响应字段、监控清单 |
| `<产品>-<接口>-catalog.json` | `PROCHECK_INTERFACE_DIR/rules/` | 接口规则：显式登记，供管理端发布绑定 |

模板：

- [接口契约模板](../04-参考资料/接口契约/模板/接口契约模板.yml)
- [接口规则模板](../04-参考资料/接口契约/模板/接口规则模板.json)

部署目录、权限和热加载说明见 [接口契约热加载部署](../05-部署与联调/接口契约热加载部署.md)。

## 关键约束

1. `interfaceId@version` 全局唯一；同一接口允许不同版本并存，旧版本保留给历史快照。
2. 行为变化必须升 `version`；同一版本的内容不可变，热加载会拒绝同版本改内容。
3. 规则文件里：
   - `source` 必须是 `INTERFACE_IMPACT`；
   - `detectorId` 必须是 `mr-code-change.<interfaceId>`；
   - `detectorVersion` 必须等于接口 `version`。
4. `file` 必须是仓库根目录相对路径，不能以 `/` 开头，不能包含 `..` 或反斜杠。
5. `symbol` 写 `类名` 或 `类名#方法名`。类级监控只比较字段声明；方法级监控才能覆盖方法体、构建器调用和赋值变化。
6. 响应模型要写 `responseLocation` 和 `responseLocationLabel`；契约的 `shape.response.trackedFields` 会进入预警和 AI 提示词。
7. 如果接口依赖 SQL/映射脚本，可选写 `scriptWatch`：
   - `file` 是相对 `PROCHECK_SCRIPT_DIR` 的路径，不能以 `/` 开头或包含 `..`；
   - 当前 `source` 只支持 `LOCAL_DIRECTORY`，脚本迁移 Git 后改为 `GIT`；
   - `affects` 写表、键列、响应位置和可选凭证类型，供后续把脚本变化关联到接口；
   - 当前脚本只做本地目录检查并记录哈希，脚本变化转成运行预警的逻辑仍在待办中。
8. 新接口文件放好后，还要在管理端“产品与规则”里发布该规则的绑定，否则不会执行。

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
5. 如果接口依赖 SQL/映射脚本，生成 scriptWatch：
   - source 写 LOCAL_DIRECTORY（脚本迁移 Git 后改 GIT）；
   - file 写相对 <PROCHECK_SCRIPT_DIR> 的路径；
   - affects 写表名、键列、响应位置，以及能确定的凭证类型；
   - 不确定脚本是否会直接影响响应时，写进 toConfirm，不要硬加。
6. 生成规则文件：source 必须是 INTERFACE_IMPACT；detectorId 必须是 mr-code-change.<接口 id>；detectorVersion 必须等于接口 version。
7. 如果这个接口已有旧版本：
   - 不要修改旧版本文件，新建新 version 的契约文件；
   - 规则文件新增一条 ruleVersion 和 detectorVersion 都升级的条目；
   - 旧版本保留给历史快照。
8. 输出两个代码块：
   - <产品>-<接口>.yml（契约，按 docs/04-参考资料/接口契约/模板/接口契约模板.yml 的结构）
   - <产品>-<接口>-catalog.json（规则，按 docs/04-参考资料/接口契约/模板/接口规则模板.json 的结构）
9. 最后输出“未确认清单”：没找到的文件、无法确定的响应字段、可能需要人工确认的调用方影响、无法关联到表的脚本。不要编造调用方或下游系统。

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
| 方法体改了但只报“方法变化” | 监控是类级；改成 `类名#方法名` |
| 字段类型没变但不再赋值 | 方法级监控会触发；AI 解读会指出变更行，但类级字段差异不会 |
| 规则发布了但不执行 | 绑定没有发布，或接口/规则文件未加载 |
| 接口状态里脚本是 `NOT_CONFIGURED` | 没有配置 `PROCHECK_SCRIPT_DIR`；只登记了脚本，未实际读取 |
| 接口状态里脚本是 `MISSING` | `scriptWatch.file` 相对脚本根目录不存在，或目录权限/挂载不对 |
| 脚本改了但运行明细没有预警 | 当前脚本变化只进入接口状态和日志；转成运行预警仍待办 O35 |
| `scriptChanges` 只有哈希变化、没有字段 | 脚本不是单条 `INSERT` 形式，或列清单/值数量不一致；当前会退回 `CONTENT_CHANGED` |
| 删除/新增映射后 `key` 不是预期字段 | 检查 `affects.keyColumns` 是否和 SQL 列名一致（大小写不敏感） |
