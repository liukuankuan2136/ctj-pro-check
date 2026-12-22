# MR 调用图接入

适用于已启用 GitLab MR 源码扫描、能从可信 CI 取得两版 Java 制品的项目。当前一个云端实例可指定一份项目策略。未配置时保留原有行为。

## 1. 准备策略与工具

云端部署经过审核的 Pro Check 版本，保留 B 的目录结构。从仓库根目录执行下列命令，使用 JDK 17 或 21、Python 3.10+。

```sh
mvn -B clean verify
mvn -B -f B/call-graph/pom.xml clean compile
python -m venv .graph-venv
.graph-venv/bin/python -m pip install -r B/analysis/requirements.txt
```

以[下载试点](../../B/assets/evcsp/impact.json)为例，`repositoryId` 必须等于云端登记 ID。`entries` 把接口 ID 映射到 Java 入口，`alertRules` 把发布的规则映射到接口，`contracts` 指向 B 内的 YAML。保持策略与已发布契约内容一致。当前按规则 ID、检测器 ID 和两个版本号匹配，规则版本与契约版本须相同。外部热加载不会改写 B 的策略和契约文件。目标分支需显式启用对应版本，建议覆盖涉及的全部模块。

## 2. 让可信 CI 按提交交付制品

为这个仓库单独分配一个只允许可信 CI 写入的制品目录。对 MR 的 base 和 head 完整提交分别在干净环境编译，使用一致的依赖、编译器和模块范围。云端只读制品，禁止从候选分支加载检查脚本或直接使用候选提交自带的清单。

每个提交目录包含 `application.jar` 和 `manifest.json`。JAR 使用普通类路径布局，多模块可以用[合并工具](../../B/analysis/merge_classes.py)合并生产类。以下 Linux 示例在已编译的独立检出上执行，`PRODUCT` 来自可信构建任务，`PC` 指向审核过的 Pro Check 目录。示例仅用于首次发布该提交。

```sh
set -eu
sha=$(git -C "$PRODUCT" rev-parse HEAD)
out="/srv/procheck-artifacts/evcsp-be/$sha"
mkdir "$out"
python "$PC/B/analysis/merge_classes.py" "$PRODUCT" "$out/application.jar"
digest=$(sha256sum "$out/application.jar" | cut -d' ' -f1)
printf '{"repositoryId":"evcsp-be","commit":"%s","sha256":"%s"}\n' "$sha" "$digest" > "$out/manifest.tmp"
mv "$out/manifest.tmp" "$out/manifest.json"
```

先交付 JAR，最后原子发布清单。制品发布后保持不可变。清单与文件一起被替换时，摘要无法证明来源，必须依靠 CI 权限和存储隔离。解析字节码会消耗 CPU 和内存，需限制服务权限、磁盘与资源使用。分析子进程和云端共用操作系统账号。

## 3. 配置云端

将以下示例写入服务环境，按实际部署目录调整后重启。确保服务账号可以读取文件，PATH 中有兼容的 java。Windows 虚拟环境解释器位于 `Scripts/python.exe`。

```ini
PROCHECK_GRAPH_POLICY=/opt/pro-check/B/assets/evcsp/impact.json
PROCHECK_GRAPH_WORKER=/opt/pro-check/B/analysis/mr_impact.py
PROCHECK_GRAPH_PYTHON=/opt/pro-check/.graph-venv/bin/python
PROCHECK_GRAPH_ARTIFACTS=/srv/procheck-artifacts/evcsp-be
PROCHECK_GRAPH_WAIT_SECONDS=300
```

不配置 `PROCHECK_GRAPH_POLICY` 即关闭新任务。策略文件在启动时读取仓库 ID，应确认文件存在且 JSON 有效。每次升级策略、契约或工具应一起部署，避免任务跨版本执行。

## 4. 核对结果

在“合并请求与运行”打开新 MR 运行详情，展开“调用图与接口影响”。也可查看 `GET /api/v1/runs/{runId}`，用同一运行的 `baseSha`、`headSha`、`snapshotId` 解释 `graphImpact`。分支审查、未配置的仓库和未成功进入分析阶段的运行没有该字段。源码扫描先结束，调用图随后单独写回。

| graphImpact.status | 含义与处理 |
| --- | --- |
| PENDING | 排队、等待制品或分析中。缺制品时约每 10 秒重试，默认等待窗口为 300 秒。 |
| ANALYZED | 图差分完成。按版本展开入口到变化方法的路径，核对契约版本和制品摘要。路径数按两版合计，同一接口可有多条。 |
| PARTIAL | 存在入口缺失、未关联方法或未匹配的绑定。已有路径仍保留。 |
| NO_BINDING | 核对已发布快照、规则及检测器版本，确认接口启用。 |
| MISSING_ARTIFACT | 等待后仍缺少 JAR 或清单。检查两版提交目录，补齐后重新扫描。 |
| ERROR | 检查清单仓库、提交、摘要、JAR 格式、解释器依赖与适配器构建。 |
| TIMEOUT / BUSY / INTERRUPTED | 分析超时、队列已满或服务重启。资源恢复后重新扫描。 |

报告保存变化方法总数、路径总数、每个接口在各版本上的代表路径及部分额外路径。变化方法较多时只列部分样例。分析结果供复验选项参考，不自动生成开发待办、不执行 HTTP 断言、不改变合并策略。重发相同事件可能复用旧运行，需要新结果时使用 MR 重新扫描。

复现步骤见[下载接口核验](../06-验收与进度/2026-12-22-下载接口v4调用图核验.md)。运行回放脚本请使用装有 PyYAML 的独立虚拟环境，子进程忽略 PYTHONPATH 和用户级包。
