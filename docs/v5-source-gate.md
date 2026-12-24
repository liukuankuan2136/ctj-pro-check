# v5 凭证下载源码门禁

独立验收任务安装 B/analysis/requirements.txt 中的依赖，把 PC_PRODUCT_GIT 指向包含两个提交的只读产品 Git 仓库。PC_POLICY 指向已批准的 v5 编译目录下的 impact.json，保留同目录的 resolved.json 和 contracts/interfaces.yml。C/governance/accept.py 使用清单绑定的两个 SHA，直接读 Git 对象。缺少仓库、解析失败或不支持的代码形态会留下验收缺口。

在 Pro Check 根目录可以单独复核源码结果。

```sh
python -m B.analysis.source_gate "$PC_POLICY" "$PC_PRODUCT_GIT" "$PC_BASE_SHA" "$PC_HEAD_SHA"
```

退出码 0 表示源码检查通过，1 表示存在新增阻断，2 表示证据不足，3 表示需要确认业务标准。完整验收仍需云端记录、调用图和实际接口响应。独立监督项目需将验收任务设为合并必需任务才能阻止 GitLab 合并。

## 三项能力的源码回放

单笔下载的 v5 编译包配合 B/assets/evcsp/capabilities.yml 使用。登记表绑定三个控制器、预期路径、共享检查和待复核规则。按 ID 查询详情和单笔下载共用三参数 convert 检查，批量下载单独检查 ZIP 输出和批量查询条件。详情与批量目前只有源码适配，未加入云端 HTTP 用例。批量查询传入空单位参数，需要核验上游是否完成授权，基线也可能存在证据缺口。

```sh
python verification/voucher_replay.py "$PC_POLICY" "$PC_PRODUCT_GIT" "$OUTPUT" "$PC_BASE_SHA" "$PREVIOUS_SHA" "$PC_HEAD_SHA"
```

该命令生成 three.html 和 three.json。合并判定取 full，增量定位看 increment 的 changed 字段。回放命令仅生成报告，流水线应使用独立验收程序的退出码。

路径、参数、响应字段及分支条件取自 v5 契约。凭证下载专用适配器另外检查文件排除方向、摘要来源和最后一个下划线的取值规则。适配器假定当前 Java 声明、构造器和方法调用形式，重构或自定义序列化时需复核。组织条件、草稿过滤和载荷字段变更保留为待核验。其他接口不自动继承凭证规则。
