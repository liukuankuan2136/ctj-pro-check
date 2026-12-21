# 业务检测器接入

`BusinessDetector` 使用与静态审查一致的 `Review.Detector` 契约。适配器只读运行固定的 base/head，返回可复查的路径、提交、符号、证据，以及人工验证还缺什么。

在云端注册实现 Bean，并注册包含业务元数据的目录条目。配置生效后，新的风险可生成 `NEEDS_VERIFICATION` 待办。接收角色为产品的待办由评审人工指派。评审核验时在 `CONFIRM_VERIFIED` 提交 `reviewedHeadSha` 和文字依据。

BR-05 作为目录样例保留，默认演示仅启用六条规约。业务行为和未安装检测器两条路径由 [扩展测试](../../../C/cloud/app/src/test/java/com/procheck/cloud/ExtensionTest.java) 验证。
