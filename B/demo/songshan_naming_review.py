"""编程规约中的命名和常量人工评审判项。"""

from songshan_review_checklists import criterion


NAMING_REVIEW_CHECKLISTS = {
    "SS-01-01-03": [
        criterion("word-context", "定位新增标识符或注释及引用语境，检查用语指代的群体或含义。"),
        criterion("team-terminology", "依据团队术语准则确认无贬损含义，或记录需改用的准确术语。"),
    ],
    "SS-01-01-11": [
        criterion("binding", "列出同名字段、形参或局部变量的声明和作用域，并核对使用处实际绑定。"),
        criterion("shadowing", "核对同名声明是否影响可读性及所访问对象。",
                  "构造器中使用 this.field = field 表示明确绑定，或同名声明的实际作用域互不重叠。"),
    ],
    "SS-01-01-12": [
        criterion("abbreviation-sites", "定位新引入的缩写、声明和主要调用点，确认读者能识别其指代。"),
        criterion("meaning", "用团队词表或领域文档解释缩写，核对与已存在缩写之间的歧义。"),
    ],
    "SS-01-01-13": [
        criterion("domain-meaning", "核对新公共名称表达业务对象、动作及适用单位的含义。"),
        criterion("distinct-concepts", "以领域词表和调用例区分容易混淆的业务对象或处理结果。"),
    ],
    "SS-01-01-14": [
        criterion("type-word", "确认 Queue、List 等词在变量或常量中用来描述数据类型。"),
        criterion("word-order", "核对用作类型说明的词位于业务实体名称之后。方法名中的操作词按方法职责解释。"),
    ],
    "SS-01-01-15": [
        criterion("participants", "从实现和调用关系辨认实际采用的设计模式与参与者。"),
        criterion("role-name", "核对模式参与者的名称可帮助读者追溯职责及协作关系。"),
    ],
    "SS-01-01-17.2": [
        criterion("interface-role", "从行为契约区分能力接口与对外业务服务接口。"),
        criterion("capability-name", "能力接口的名称以能解释其行为的形容词表达。"),
    ],
    "SS-01-01-19": [
        criterion("operation-prefix", "对照 Service 或 DAO 实现，核对单查 get，复数列表 list，计数 count，新增 save 或 insert，删除 remove 或 delete，修改 update。"),
        criterion("model-layer", "说明数据对象在哪里构造、使用及传递，按真实分层职责核对模型名称。"),
    ],
    "SS-01-02-01": [
        criterion("literal-purpose", "定位改动中的业务值、阈值或重复字面量，解释用途、单位和边界。"),
        criterion("named-representation", "核对需要表达业务含义的值已有具名常量、枚举或配置。",
                  "有定位依据的索引、计数等惯用写法直接表达语义。"),
    ],
    "SS-01-02-03": [
        criterion("related-uses", "对照引用方、变更原因与领域目的，确认同一容器的常量具有共同用途。"),
        criterion("unrelated-uses", "核对支付、协议、日志等独立职责之间的常量归集与引用边界。"),
    ],
    "SS-01-02-04": [
        criterion("consumers", "根据调用方列出常量共享范围，并区分跨应用、应用、子工程、包和类。"),
        criterion("visibility", "核对放置与可见性匹配共享范围，跨应用使用时可追溯库版本和消费者。"),
    ],
    "SS-01-02-05": [
        criterion("value-domain", "从领域和数据映射辨认封闭状态或类型的所有允许值。"),
        criterion("domain-model", "核对内部封闭状态和类型是否使用枚举表达。",
                  "词典或协议值由外部扩展，已有开放性证据及未知值处理约定。"),
    ],
}

WORDING_REVIEW_CHECKLISTS = {
    "SS-01-01-02": [
        criterion("mixed-language", "从变更声明和引用语境核对拼音与英文是否混用，说明词语的业务含义。"),
        criterion("approved-terms", "对照团队术语或官方专名记录依据，无法确认的音译留待复核。"),
    ],
}
