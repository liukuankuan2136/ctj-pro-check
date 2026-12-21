# 公司 GitLab 联调配置说明

适用于 193 上的 Pro Check 和公司 GitLab 项目 `dataapp/evcsp/evcsp-be`。首次验收使用 MR 目标分支 `evcsp-3.1.3`，该分支已发布凭证下载变更预警规则 `API-01.voucher-download-change`。

GitLab 发来 MR 事件后，Pro Check 调用 GitLab API 取得 `base_sha` 和 `head_sha`，在运行前自动把缺失的提交同步到 193 的本地 Git 镜像，再读取这两个版本并执行已发布的规则。**API 能读到 MR、镜像能读到两个提交、GitLab 能送达 Webhook，三项都要满足。**

## 1. 确认网络和项目 ID

| 方向 | 要验证的地址 | 验证方式 |
| --- | --- | --- |
| 193 → 公司 GitLab | 内网 API 根地址 `http://172.16.22.90:8888` | 从 **193** 请求实际 MR 接口，带只读凭据验证 HTTP 200 |
| GitLab → Pro Check | 公司的 HTTPS 入口加 `/api/v1/integrations/gitlab/webhook`，后端转发到 193 的 `18080` | 从 **GitLab 服务端** 检查路由和证书，再用 GitLab 项目中 Webhook 的投递记录验证 |
| 镜像同步端 → GitLab | `http://172.16.22.90:8888/dataapp/evcsp/evcsp-be.git`，也可用公司已配置的 SSH | 能读取 `refs/heads/evcsp-3.1.3` 及试点 MR 的 `refs/merge-requests/<IID>/head` |

从 193 实测，新内网地址的登录页返回 200，匿名请求版本 API 返回 401，已确认网络可达。实际 MR API 仍需用只读凭据验收。Pro Check 接受内网 IPv4 地址的 HTTP，以及使用常规证书校验的 HTTPS。HTTP 上的 API 令牌在内网明文传输，访问范围限定在已授权的内网链路。

193 的现有管理页地址是 `http://172.16.101.193:18080/`。Webhook 使用 GitLab 服务端能访问的入口。GitLab 若拦截发往内网地址的 Webhook，请 GitLab 管理员按公司策略为这个具体地址配置出站允许项。[GitLab 出站请求设置](https://docs.gitlab.com/security/webhooks/)

从 GitLab 项目概览复制数字 **Project ID**。例如 `!42` 表示 MR 的 IID 是 `42`，Project ID 则来自项目本身。首次建议选同一项目内、目标为 `evcsp-3.1.3` 的 MR。

## 2. 在 193 配置凭据和仓库登记

请项目 Maintainer 或 Owner 创建项目访问令牌，权限以能读取该项目 MR 和仓库对象为准。可从 **Reporter + `read_api` + `read_repository`** 开始验证。镜像拉取复用这枚令牌，也可另用只读部署密钥。Webhook 密钥单独生成，用于校验 GitLab 发来的事件。三个用途分别是读取 MR 元数据、读取 Git 对象和校验入站事件。[GitLab 项目访问令牌](https://docs.gitlab.com/user/project/settings/project_access_tokens/) · [GitLab 令牌权限](https://docs.gitlab.com/security/tokens/access_token_scopes/)

编辑 `/home/pro-check/pro-check.env`，保留已有配置，追加或更新以下五项，从受控凭据存储填写真实令牌和密钥。

```dotenv
PROCHECK_GITLAB_INSTANCE=http://172.16.22.90:8888
PROCHECK_GITLAB_API_TOKEN=<GitLab 只读 API 令牌>
PROCHECK_GITLAB_WEBHOOK_TOKEN=<单独生成的 Webhook 密钥>
PROCHECK_GIT_BIN=/usr/bin/git
PROCHECK_GIT_FETCH_TIMEOUT_SECONDS=30
```

`PROCHECK_GITLAB_API_TOKEN` 同时用于读取 MR 元数据和 Git HTTP 拉取（Basic 认证用户名 `oauth2`），权限需要 `read_api` 与 `read_repository`。193 自带的 `/home/pro-check/runtime/git` 是精简版，没有 HTTP 传输模块，因此自动同步和手动同步都使用 `/usr/bin/git`；若该文件不存在，先执行 `yum install -y git`。服务账号 `pro-check` 必须对镜像目录、引用和对象可写。

服务单元使用 `ProtectSystem=full` 时，`/home` 在服务命名空间内是只读的。193 当前单元只放开了 `/home/pro-check/data`，需要为镜像目录增加可写路径：

```ini
# /etc/systemd/system/pro-check.service.d/30-mirror-sync.conf
[Service]
ReadWriteDirectories=/home/pro-check/repos
```

保存后执行 `sudo systemctl daemon-reload && sudo systemctl restart pro-check.service`。否则自动同步会报 `Read-only file system`。

编辑 `/home/pro-check/repository-registry.json`，更新 `repositories` 中 `repositoryId` 为 `evcsp-be` 的条目。将新 Git 地址写入 `aliases`，保留仓库需要的其他别名。实例地址与环境变量一致。下面的 `12345` 是示例，替换为真实 Project ID，保持 JSON 数字类型。

```json
{
  "aliases": ["http://172.16.22.90:8888/dataapp/evcsp/evcsp-be.git"],
  "gitlabInstance": "http://172.16.22.90:8888",
  "gitlabProject": 12345
}
```

该条目的 `targetBranches` 已含 `evcsp-3.1.3`，`git` 已指向 `/home/pro-check/repos/evcsp-be.git`。保留现有模块、用户和权限。193 目前使用 `demo` profile，已登记的 `evcsp-be` 仍走真实 GitLab API。首次联调可沿用现有登录方式；切换为公司正式身份时再为试点人员登记独立的 Pro Check 用户、已验证的提交邮箱和仓库角色。

重启前在 193 验证实际 MR 接口。下面的命令由有权使用令牌的管理员运行，按提示输入令牌。

```bash
GITLAB_URL='http://172.16.22.90:8888'
PROJECT_ID=12345
MR_IID=42
read -rsp 'GitLab API token: ' gitlab_api_token
printf '\n'
printf 'header = "PRIVATE-TOKEN: %s"\n' "$gitlab_api_token" |
  curl --config - --fail --silent --show-error --max-time 10 \
    "$GITLAB_URL/api/v4/projects/$PROJECT_ID/merge_requests/$MR_IID"
unset gitlab_api_token
```

核对响应中的 `iid`、`target_project_id`、`target_branch` 与试点一致，记录 `diff_refs.base_sha` 和 `diff_refs.head_sha`。新建 MR 后 GitLab 可能稍晚生成 `diff_refs`，等它出现后再验收。保存配置后执行 `sudo systemctl restart pro-check.service`，用 `sudo systemctl is-active pro-check.service` 检查状态。[GitLab 单条 MR API](https://docs.gitlab.com/api/merge_requests/#retrieve-a-merge-request)

## 3. 镜像自动同步与首次审查

Pro Check 在运行开始前检查 `base_sha` 和 `head_sha` 是否已在本地镜像中。两个提交都存在时直接执行，不访问网络；缺失时按登记的远程地址执行受限 `git fetch`：

- MR 运行拉取 `refs/merge-requests/<IID>/head` 和目标分支；
- 「审查最新提交」在请求内拉取目标分支并更新本地 `refs/heads/<分支>`，因此该操作会等待一次 fetch。

自动同步失败会在运行明细记录具体原因（例如凭据、网络、超时、镜像权限或强制推送导致提交不可达），修正后点「重新审查」即可重试；Webhook 仍立即返回 202，同步和执行都在后台完成。收到事件后不需要先手动同步。

镜像要求：服务账号 `pro-check` 可写引用和对象；建议使用完整裸仓库，浅克隆也能同步和审查，但跨较深历史范围的分析可能不完整。以下命令用于首次搭建镜像或排查时手动补偿；URL、IID 和 SHA 替换为实际值，并使用 `/usr/bin/git`。

```bash
GIT_BIN=/usr/bin/git
MIRROR=/home/pro-check/repos/evcsp-be.git
GIT_REMOTE='http://172.16.22.90:8888/dataapp/evcsp/evcsp-be.git'
TARGET_BRANCH=evcsp-3.1.3
MR_IID=42

"$GIT_BIN" --git-dir="$MIRROR" fetch --no-tags "$GIT_REMOTE" \
  "+refs/heads/$TARGET_BRANCH:refs/remotes/gitlab/$TARGET_BRANCH" \
  "+refs/merge-requests/$MR_IID/head:refs/procheck/merge-requests/$MR_IID/head"

BASE_SHA='<diff_refs.base_sha>'
HEAD_SHA='<diff_refs.head_sha>'
"$GIT_BIN" --git-dir="$MIRROR" cat-file -e "${BASE_SHA}^{commit}"
"$GIT_BIN" --git-dir="$MIRROR" cat-file -e "${HEAD_SHA}^{commit}"
```

这组 refspec 将获取的引用写入独立命名空间，保留现有「审查最新提交」所用的本地分支。手动补偿后确认服务账号 `pro-check` 能读取镜像、两个提交及其树和文件对象；若 GitLab API 已返回更新后的 `head_sha`，同步也要跟到同一个版本。GitLab 的 MR head 引用也适用于 fork；接入 fork 时单独验证目标项目端能取得相应对象。[GitLab MR head 引用](https://docs.gitlab.com/user/project/merge_requests/merge_request_troubleshooting/#check-out-merge-requests-locally-through-the-head-ref)

若关闭自动同步（未配置 `PROCHECK_GITLAB_API_TOKEN` 或使用不支持 HTTP 的 git），才需要沿用「先手动同步、再触发审查」的旧流程。

## 4. 在 GitLab 添加项目 Webhook

项目维护员进入 `evcsp-be → Settings → Webhooks`。URL 使用第 1 步确认的 HTTPS 入口和下方路径。**Secret token** 填与 `PROCHECK_GITLAB_WEBHOOK_TOKEN` 相同的值。勾选 **Merge request events**，保留 SSL 验证。当前应用通过 `X-Gitlab-Token` 校验密钥，并读取 `X-Gitlab-Event: Merge Request Hook`。若有反向代理，保留这两个请求头及原始 JSON 请求体。[GitLab Webhook 配置](https://docs.gitlab.com/user/project/integrations/webhooks/) · [GitLab MR 事件](https://docs.gitlab.com/user/project/integrations/webhook_events/#merge-request-events)

```text
https://<GitLab 能访问的 Pro Check 域名>/api/v1/integrations/gitlab/webhook
```

## 5. 验收和排查

1. 确认「产品与规则」中 `evcsp-be / evcsp-3.1.3` 的规则 `API-01.voucher-download-change` 显示可触发。
2. 从 `evcsp-3.1.3` 建测试分支，在 `VoucherInfoExternalVO` 修改一个字段声明并提交，创建指向该目标分支的 MR。可用 `entryStatus` 的 `Integer → String` 验证字段明细。
3. 在 GitLab Webhook 的投递记录查看响应。HTTP 202 且返回 `runId` 表示已入队；运行会自动检查并同步镜像中的两个提交。等该运行完成，在「合并请求与运行」选中实际 MR 编号，看「接口变更预警」的文件、行号和前后类型。
4. 如果界面已有失败运行，先看运行明细的失败原因：同步相关原因按下方排查表处理，修正后在对应 MR 面板点「重新审查」生成新尝试。对于已入队的同一版本，普通重投可能复用已有运行。管理员或评审员也可调用 `POST /api/v1/repositories/evcsp-be/merge-requests/<IID>/rescan`，使用 Pro Check 登录令牌。

| 现象 | 检查项 |
| --- | --- |
| GitLab 投递超时，或提示内网地址受限 | 从 GitLab 服务端查路由、HTTPS 入口和出站允许项 |
| Webhook 返回 `401` | Secret token 是否一致，代理是否透传 `X-Gitlab-Token` |
| Webhook 返回 `404` | 路径和反向代理路由是否正确，登记的实例和数字 Project ID 是否匹配，MR 是否指向已登记分支，API 凭据是否能看见该 MR |
| 返回 `502 GITLAB_UNAVAILABLE` | 从 193 重试实际 MR API，核对实例地址、路由和只读令牌。使用 HTTPS 时也核对 JDK 信任链 |
| 返回 `503 SNAPSHOT_UNAVAILABLE` | 在 GitLab 等待 `diff_refs` 出现后重投；自动同步会重新读取 |
| 返回 `202`，运行失败原因为 `Git 镜像自动同步失败` 或 `超时` | 核对 `PROCHECK_GIT_BIN` 是否指向 `/usr/bin/git`、网络、镜像目录写权限和 `read_repository` 权限；必要时调大 `PROCHECK_GIT_FETCH_TIMEOUT_SECONDS`，修正后重新审查 |
| 运行失败原因为 `Git HTTP 凭据未配置` | Linux 上确认 `PROCHECK_GITLAB_API_TOKEN` 非空；需要时用 `PROCHECK_GIT_ASKPASS` 指定凭据脚本 |
| 同步失败原因含 `Read-only file system` | 服务 `ProtectSystem=full` 下把镜像目录加入 `ReadWriteDirectories`，`daemon-reload` 后重启服务 |
| 运行失败原因为 `仍缺少待审提交` / `基准提交` | 可能发生强制推送或镜像不完整；点「重新审查」重新读取 `diff_refs`，仍失败时按第 3 步手动同步排查 |
| 运行完成但无预警 | 核对目标分支快照中规则是否启用，以及本次 `base_sha → head_sha` 的差异是否改变了 YAML 登记的 Java 类或方法。只改注释和未登记的方法不会命中 |

应用配置和状态码可在 [GitLab 接入代码](../../C/cloud/app/src/main/java/com/procheck/cloud/GitLab.java) 和 [HTTP 入口](../../C/cloud/app/src/main/java/com/procheck/cloud/Api.java) 核对。
