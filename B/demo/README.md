# Pro Check v0.1 演示

先按 [云端启动说明](../../C/cloud/README.md) 构建并启动。初始化会创建可在 IDEA 打开的真实 Git 仓库，分支为 `main` 和 `demo/review`。合成 remote 仅用于仓库识别。首轮违规的作者为 `demo-dev`，MR 最后一条无关提交来自另一作者。

## 管理页验收

1. 用管理员令牌进入 [本地管理页](http://127.0.0.1:18080/)。在「产品与规则」保存、预览并发布草稿。展开 MyBatis 规则，查看接口绑定模块和 JDBC 模块的判定。
2. 在「合并请求与运行」点击「扫描演示分支」，待运行结束后查看六条新增命中。旧 `.do` 只出现在原始命中。依赖表列出五条变更，只有禁用依赖派发待办。未解析依赖让运行整体显示「部分覆盖」。
3. 用开发者令牌查看「我的待办」。用管理员令牌在「评审工作列表」展开问题可作人工指派。产品账号对应的业务待验证分发由扩展测试覆盖。
4. 在仓库根目录执行 `python B/demo/init.py --repo B/demo/fixture-repo --fix`，脚本提交六处修复。回管理页扫描演示分支，或先从开发者问题详情请求复扫。
5. 在开发者列表开启「显示已处理」，可见六个原问题及历史。复验运行仍展示剩余的合规依赖变更和未解析版本。

## IDEA 联调与真实响应

在另一 PowerShell 窗口运行。令牌与启动时一致，先在管理员页面完成首轮扫描。

```powershell
$api = 'http://127.0.0.1:18080/api/v1'
$dev = @{ Authorization = 'Bearer local-dev' }
$admin = @{ Authorization = 'Bearer local-admin' }
Invoke-RestMethod "$api/me" -Headers $dev
$remote = [Uri]::EscapeDataString('https://gitlab.example.test/pro-check/demo-fixture.git')
$repo = Invoke-RestMethod "$api/repositories/resolve?remote=$remote" -Headers $dev
$itemsUri = "$api/me/findings?repositoryId=$($repo.repositoryId)&recipientRole=DEVELOPER"
$items = Invoke-RestMethod $itemsUri -Headers $dev
Invoke-RestMethod "$api/findings/$($items.items[0].findingId)" -Headers $dev
$runId = $items.mergeRequests[0].currentRunId
Invoke-RestMethod "$api/runs/$runId/dependency-changes" -Headers $admin
Invoke-RestMethod "$itemsUri&includeResolved=true" -Headers $dev
```

真实响应位于 [开发者列表](api-examples/idea-findings.json)、[直接依赖明细](api-examples/dependency-changes.json)、[复验后列表](api-examples/idea-resolved.json) 和 [已解决问题历史](api-examples/resolved-finding.json)。生成时使用实际 Git SHA、路径、行和文本摘要。运行与发现 ID 每次生成新值。

## 自动复验

```powershell
mvn -B -f pom.xml clean verify
python B/demo/verify.py --examples B/demo/api-examples
```

脚本在临时目录建仓和启动打包后的 JAR，验证授权、草稿保存、规则发布、受控事件、去重、开发作者匹配、手工指派、IDEA DTO、问题复验和重启持久化。另测 profile、纯格式变化、旧路由移行、JDBC 范围、JAR 替换与删除、规则停用、动态路由和 XML 解析错误。输出包含首轮与复验的 SHA 和 runId。去掉 `--examples` 可只跑验证。

## 嵩山版独立样例

`python B/demo/verify.py` 同时运行嵩山版验收，单独执行使用 `python B/demo/verify_songshan.py`。如需在管理页手动展示，执行 `python B/demo/songshan_fixture.py --repo B/demo/.work/songshan-demo`，用这个仓库及独立数据目录启动演示实例。在「规则目录」检索并发布 `SS-01-08-03`、`SS-01-04-12`、`SS-01-07-04` 和 `SS-02-02-07`，模块选 `app-web`。可设置 `PROCHECK_DEMO_SECOND_DEV_TOKEN` 登记第二位样例开发者。

第一次扫描后执行 `python B/demo/songshan_fixture.py --repo B/demo/.work/songshan-demo --fix`，在原规则快照上复扫。首轮四个原问题在复验后应显示已解决。真实规则快照、待办与复验记录见 [嵩山版验收响应](api-examples/songshan-acceptance.json)。
