"""分层与系统设计评审所需的逐条证据。"""

from songshan_review_checklists import criterion


DESIGN_REVIEW_CHECKLISTS = {
    "SS-06-01-02": [
        criterion("layer-trace", "沿实际入口标记 DAO、Manager、Service 和对外接口的异常传递路径。"),
        criterion("logging-and-mapping", "核对层间转换和日志责任，保持根因与上下文并避免重复记录。"),
    ],
    "SS-06-01-03": [
        criterion("model-ownership", "以实际持久化、传输、业务、查询和展示边界核对 DO、DTO、BO、Query、VO 的职责。"),
        criterion("query-model", "超过两个查询参数时核对明确的 Query 模型和字段语义，检查用 Map 隐藏查询契约的情况。"),
        criterion("external-boundary", "在对外接口核对模型转换与数据边界，识别直接暴露持久化属性的路径。"),
    ],
    "SS-07-01-02": [
        criterion("actor-and-case-count", "从批准的需求清单统计与系统交互的角色类别和相关用例，给出两项计数。"),
        criterion("use-case-diagram", "当角色超过一类且相关用例超过五个时，用例图覆盖角色、用例及关系。",
                  "需求清单证明角色仅一类或相关用例最多五个，评审确认图示子项不适用。"),
    ],
    "SS-07-01-03": [
        criterion("state-inventory", "按业务对象枚举状态，并记录事件和终态的实际口径。"),
        criterion("state-diagram", "对象状态超过三个时，核对状态图覆盖触发条件、守卫、迁移、失败和终态。",
                  "所评审业务对象最多有三个状态，记录枚举依据和批准结论。"),
    ],
    "SS-07-01-04": [
        criterion("participants", "按实际功能调用链列出参与对象和各段请求、返回及失败点。"),
        criterion("sequence-diagram", "涉及对象超过三个时，核对时序图包含每段输入、输出和异常交互。",
                  "调用链参与对象最多三个，已有按场景划分的评审依据。"),
    ],
    "SS-07-01-05": [
        criterion("model-count", "列出相关模型类、数量和依赖复杂性，以具体依赖边为依据。"),
        criterion("class-diagram", "模型类超过五个且存在复杂依赖时，类图标注依赖、关联和继承关系。",
                  "模型类最多五个或无复杂依赖，评审已留存核对依据。"),
    ],
    "SS-07-01-06": [
        criterion("collaboration", "按被审流程标出协作对象数量、复杂分支、回退和并行活动。"),
        criterion("activity-diagram", "超过两个对象且流程复杂时，活动图能够追踪并行、分支、回退和责任分工。",
                  "只有两个及以下协作对象，或能用简单交接完整表达流程，已留评审依据。"),
    ],
    "SS-07-01-07": [
        criterion("system-boundary", "明确系统上下文、调用方及系统边界。"),
        criterion("module-contract", "提供模块依赖、宏观输入和输出，以及失效时承担责任的模块。"),
        criterion("evolution", "解释系统演进原则、可变化边界与有意保留的取舍。"),
        criterion("quality-targets", "列出非功能要求及其可核对的验收标准，例如容量或失败约束。"),
    ],
    "SS-07-01-08": [
        criterion("alternate-scenarios", "在同版需求中覆盖异常、超时、重复请求、补偿及业务边界。"),
        criterion("responsibility", "为关键失败及不可恢复路径注明负责方和可接受结果。"),
    ],
    "SS-07-01-09": [
        criterion("responsibilities", "依据类的接口和历史列出业务职责及独立的变更原因。"),
        criterion("separation", "核对类承担的职责能合理拆分或共享同一不变量。",
                  "确有共同事务不变量，已记录必须放在同一职责边界的理由。"),
    ],
    "SS-07-01-10": [
        criterion("substitutability", "对照新增继承关系检查 is-a 关系、基类扩展契约和可替换性。"),
        criterion("composition", "比较组合或聚合是否能将变化隔离并保留协作语义。",
                  "框架通过既定基类模板提供功能，已证明该扩展关系及替换契约。"),
    ],
    "SS-07-01-11": [
        criterion("dependency-direction", "定位高层业务对基础设施和供应商实现的依赖方向。"),
        criterion("abstraction", "依据接口、端口或替换测试核对可变实现与业务逻辑的隔离。",
                  "直接依赖的对象只承载稳定值语义，已说明为何抽象无助于变化隔离。"),
    ],
    "SS-07-01-12": [
        criterion("extension-scenario", "用具体的新能力样例列出需要改动的模块、插件和策略。"),
        criterion("extension-boundary", "验证扩展点能承载变化并保留既有核心分发和契约。"),
    ],
    "SS-07-01-13": [
        criterion("shared-behavior", "对照重复片段的业务规则、归属及变化节奏，确认实际共同点。"),
        criterion("reuse-ownership", "核对共同行为的归属和复用边界，并解释表面相似但需要独立的行为。"),
    ],
    "SS-07-01-14": [
        criterion("delivery-record", "从实际增量追溯需求澄清、设计、验证、评审和反馈活动。"),
        criterion("feedback-action", "确认活动留下可检索的设计决定和验证结果，说明缺失活动的影响。"),
    ],
    "SS-07-01-15": [
        criterion("reader-needs", "核对设计文档面向实际评审和维护读者，并覆盖需求及关键业务逻辑。"),
        criterion("maintenance-scenario", "选一项后续维护或故障场景，确认文档提供足够的判断与操作依据。"),
    ],
    "SS-07-01-16": [
        criterion("change-points", "从设计或真实变更区分政策、协议、基础设施等可单独变化的项。"),
        criterion("isolated-boundary", "沿具体变更路径确认可在模块或接口内局部替换。"),
    ],
    "SS-07-01-17": [
        criterion("hard-constraints", "标明设计最难解决的业务或技术约束以及风险。"),
        criterion("decision-evidence", "将方案对比、选择原因以及验证结果关联到同一项关键取舍。"),
    ],
    "SS-07-01-18": [
        criterion("non-code-knowledge", "列出仅看代码难以获取的协议、迁移决定、运行预案和设计原因。"),
        criterion("versioned-references", "验证代码和设计记录能够追溯受版本控制的交接及操作说明。"),
    ],
}
