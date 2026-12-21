"""错误码、异常处理及日志语义的人工评审判项。"""

from songshan_review_checklists import criterion


CATCH_HANDLING_CHECKLIST = [
    criterion("propagation-or-recovery", "以失败场景的测试或可审计结果验证异常已传播，或已按调用契约成功恢复。"),
    criterion("transaction-outcome", "核对捕获后事务的实际终态，或证明该失败路径没有事务与持久化副作用。"),
    criterion("outer-boundary", "对照最终调用边界的实际输出，证明用户可理解失败并能定位责任；内部方法须说明由哪个调用边界处理。"),
]


ERROR_REVIEW_CHECKLISTS = {
    "SS-02-01-01": [
        criterion("origin", "沿错误产生点和码表追溯组件、类别与发生位置。"),
        criterion("shared-meaning", "用上下游契约和调用方动作核对同一码的共享语义。"),
    ],
    "SS-02-01-05": [
        criterion("central-registration", "提供中央编号登记和审批，能查到新增码的类别和含义。"),
        criterion("published-stability", "与已发布的字典对照，验证已有编号没有因组织或代码调整而改成其他语义。"),
    ],
    "SS-02-01-06": [
        criterion("existing-codes", "检索已登记错误码的业务原因和调用方的处理动作。"),
        criterion("reuse-decision", "等价场景复用已有编号，新增编号时给出实际语义差别和审批依据。"),
    ],
    "SS-02-01-08": [
        criterion("shared-catalog", "核对共享错误类别与枚举稳定映射，资源实例无需分别申请编号。"),
        criterion("context-description", "实例上下文进入脱敏的详情字段，确保调用方仍能区分发生对象与原因。"),
    ],
    "SS-02-01-10": [
        criterion("hierarchy-mapping", "说明具体错误在上级宏观类别和中间层的归属，确保类别定义一致。"),
        criterion("unknown-subcode", "对调用方不可识别的细分错误验证可按上层类别解释和处理。"),
    ],
    "SS-02-01-11": [
        criterion("protocol-mapping", "对照响应契约核对 HTTP 状态码由协议场景独立决定。"),
        criterion("business-code", "检查业务错误码的末三位未作为 HTTP 状态，也未据其反推响应状态。"),
    ],
    "SS-02-01-12": [
        criterion("cross-language-dictionary", "面向不同语言读者的文档仍可用同一错误码定位同一原因和组件。"),
        criterion("translation-stability", "核对调整说明或翻译时原有错误码和处理语义保持稳定。"),
    ],
    "SS-02-01-13": [
        criterion("meaningful-group", "从错误来源和日常沟通样例检查分组及命名能否直观理解。"),
        criterion("findability", "用跨团队故障演练或说明记录从编号定位类别的实际步骤和依据。"),
    ],
    "SS-02-02-02": [
        criterion("normal-path", "用业务输入、控制流及调用契约识别可预期的正常分支。"),
        criterion("exception-purpose", "确认异常由故障、传播或恢复需要触发。对可预期流程使用普通分支表达。"),
    ],
    "SS-02-02-03": [
        criterion("failure-sites", "列出 try 内可能抛错的调用及相应异常类型。"),
        criterion("bounded-catch", "核对捕获范围已收敛，并对实际失败有明确处理和定位能力。"),
    ],
    "SS-02-02-12": [
        criterion("exception-contract", "评审异常类型、名称、受检策略和领域语义是否符合调用约定。"),
        criterion("cause-chain", "核对新异常保留原因链，并区分通用抛出与框架边界统一捕获。"),
    ],
    "SS-02-03-09": [
        criterion("diagnostic-context", "核对异常场景使用足以追查的脱敏上下文，能定位业务操作和受影响范围。"),
        criterion("causality", "核对实际日志 Throwable 因果链，或验证当前异常通过既有路径向上传播。"),
    ],
    "SS-02-03-12": [
        criterion("input-and-failure", "用脱敏样例区分普通用户输入错误、系统故障和安全事件。"),
        criterion("log-level", "核对实际级别按系统告警口径反映用户错误及故障，普通非法输入按可解释路径记录。"),
    ],
    "SS-02-03-13": [
        criterion("log-context", "用脱敏日志及运维手册核对业务动作、上下文和失败原因是否能关联。"),
        criterion("readability", "确认专业术语和中英文表达能让实际维护人定位，记录歧义位置及改写后的含义。"),
    ],
}
