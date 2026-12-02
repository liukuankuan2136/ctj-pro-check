"""为需要阅读上下文的编程规约登记人工评审判项。"""

from songshan_review_checklists import criterion


CODE_REVIEW_CHECKLISTS = {
    "SS-01-03-13": [
        criterion("logical-sections", "按准备、执行、结果转换或异常处理职责定位阅读段落。"),
        criterion("spacing", "核对不同职责之间的空行，以及同一职责内部是否因重复空行破坏阅读。"),
    ],
    "SS-01-04-03": [
        criterion("variable-arity-type", "对照声明和调用确认可变形参的类型一致，核对 Object 可变参数是否混装不同类型。"),
        criterion("business-purpose", "确定可变形参表达同一业务含义。不同概念需要独立参数或可识别的请求对象。"),
    ],
    "SS-01-04-16": [
        criterion("constructor-path", "列出构造器、字段初始化和直接调用路径的实际副作用。"),
        criterion("object-invariants", "验证构造期只建立对象状态和不变量，核对业务 I/O、事务或编排的迁移边界。"),
    ],
    "SS-01-04-17": [
        criterion("textual-contract", "确定数据对象身份及实际生效的 toString，包括生成的方法。"),
        criterion("inherited-state", "核对继承属性的可追溯文本表示和敏感字段的处理依据。"),
    ],
    "SS-01-04-24": [
        criterion("immutability", "标识有不可继承、不可覆写或只赋值一次约束的类、方法和变量。"),
        criterion("final-boundary", "核对上述约束适用的 final 声明及实际重新赋值或覆写点。",
                  "明确代理、扩展或生命周期需要，并有评审引用说明维持现状的理由。"),
    ],
    "SS-01-06-17": [
        criterion("volume", "引用输入规模与集合扩容或负载因子的实际估算。"),
        criterion("capacity", "核对已知规模时构造容量是否适合预期元素数及重分配成本。",
                  "输入很小或规模无法预估，已说明选择默认容量的依据。"),
    ],
    "SS-01-06-21": [
        criterion("duplicate-search", "记录逐次 List.contains 去重或判存在时的访问次数和规模。"),
        criterion("set-semantics", "评估集合替换后是否满足顺序、相等性、哈希契约及复杂度需求。",
                  "数据为小型固定列表，且有适用的性能与语义结论。"),
    ],
    "SS-01-08-07": [
        criterion("termination-branches", "识别可提前结束的异常、拒绝和返回分支，以及其所在嵌套层。"),
        criterion("control-contract", "核对卫语句变更保留异常传播、资源清理、finally 和赋值顺序。",
                  "改用卫语句会破坏既定控制语义，有具体反例和保留理由。"),
    ],
    "SS-01-08-08": [
        criterion("call-cost", "列出条件中的调用并说明参数计算、副作用、外部 I/O 和异常路径。"),
        criterion("readable-condition", "核对复杂判断已独立命名或提取，简单访问器可保留在条件中。"),
    ],
    "SS-01-08-11": [
        criterion("negated-condition", "说明否定条件的实际判定语义，识别双重否定及业务概念的反转。"),
        criterion("positive-name", "核对是否能用清晰的肯定条件表达相同行为。",
                  "标准 API 或正常判空的否定形式更清晰，团队评审已有保留说明。"),
    ],
    "SS-01-08-14": [
        criterion("trusted-callers", "为私有、高频或底层调用列出输入来源和可达调用点。"),
        criterion("validation-preconditions", "确认调用方已验证输入或输入在该路径可证明有效，标明跨边界入口校验。"),
    ],
    "SS-01-09-06": [
        criterion("language", "核对新增注释语言能明确表达专业术语和接口约定。"),
        criterion("implementation", "将注释与源码行为对应，定位具体歧义和建议表述。"),
    ],
    "SS-01-09-09": [
        criterion("commented-code", "识别注释中的连续代码，记录位置及保留目的。"),
        criterion("retention", "确认冗余实现已清除，保留的代码示例或迁移记录有可追溯依据。"),
    ],
    "SS-01-09-10": [
        criterion("business-context", "为复杂算法、领域约束或特殊取舍明确相关业务含义。"),
        criterion("reason", "核对说明能追溯到规则来源、取舍与实际例外。"),
    ],
    "SS-01-09-11": [
        criterion("redundancy", "将注释与代码命名及控制流对读，定位重复转述和过时内容。"),
        criterion("independent-value", "保留能解释兼容性、约束或取舍的独立说明。"),
    ],
    "SS-01-11-06": [
        criterion("template-scope", "分辨模板中的展示分支、遍历与业务判断、数据写入、复杂转换。"),
        criterion("scope-boundary", "核对复杂判断已收敛到服务或视图模型，输出模板能从模型数据渲染。"),
    ],
    "SS-01-11-08": [
        criterion("consumers", "从代码、配置、发布清单和运行记录识别仍有消费者的废弃候选。"),
        criterion("removal-basis", "对照支持版本和实际环境检查移除依据，并记录兼容或隐藏启用场景。"),
    ],
}
