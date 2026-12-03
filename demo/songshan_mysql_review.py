"""按表职责、字段分布和迁移记录核对 MySQL 设计。"""

from songshan_review_checklists import criterion


MYSQL_REVIEW_CHECKLISTS = {
    "SS-05-04-03": [
        criterion("projection-map", "核对查询投影与实体属性的显式对应，包括嵌套对象、字段别名和受控例外。"),
        criterion("table-coverage", "核对适用业务表及其结果映射登记，确认标量、统计类查询的返回约定。"),
    ],
    "SS-05-01-03": [
        criterion("table-role", "参考 DDL 和领域词表解释表名所指的业务实体，区分专名、缩写和普通名词。"),
        criterion("singular-table-name", "核对表名使用单数。orders 这样的可确认普通复数名词提供修改依据。"),
    ],
    "SS-05-01-07": [
        criterion("character-length-profile", "以业务约束或经脱敏的分布说明取值的常见长度和字符集。"),
        criterion("fixed-text-type", "核对接近定长的字段采用 CHAR，真实变长的字段根据实际分布另行设计。"),
    ],
    "SS-05-01-10": [
        criterion("business-domain", "从业务域和主表、明细、历史关系确定表的归属与作用。"),
        criterion("table-purpose-name", "核对名称能够同时识别业务名称和表用途，同域表体现可读的关联。"),
    ],
    "SS-05-01-11": [
        criterion("schema-consumers", "从部署与归属登记列出数据库所服务的应用。"),
        criterion("schema-name", "核对库名能帮助定位对应应用。",
                  "确有多个应用共库或历史库名，已登记消费者清单和保留原因。"),
    ],
    "SS-05-01-12": [
        criterion("field-evolution", "比较迁移前后的字段职责及状态字典，列出含义、状态值或默认值的变更。"),
        criterion("column-comment", "核对语义变化和新增状态已同步更新列注释；仅默认值变化时确认已有注释仍成立。"),
    ],
    "SS-05-01-15": [
        criterion("business-length", "以业务输入上界、字符集和实际长度分布核对列的字符及字节容量。"),
        criterion("storage-tradeoff", "检验列可完整容纳合法最大值，记录过宽列对空间和索引的影响。"),
    ],
}
