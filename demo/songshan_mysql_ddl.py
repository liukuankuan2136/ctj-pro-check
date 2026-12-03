"""MySQL 静态 DDL 检测器及独立的结构评审判项。"""

from songshan_review_checklists import criterion


MYSQL_DDL_AUTOMATION = {
    "SS-05-01-04": {
        "detectorId": "mysql.ddl-reserved-names",
        "triggerCondition": "MySQL 模块新增或重命名静态 DDL 中的标识符",
        "coverageBoundary": "按发布快照登记的 MySQL 版本、清单来源和保留字检查定义中的库、表、列及可见索引。反引号不改变标识符，缺少版本清单时未覆盖。",
        "examples": ["目标版本清单把 RANGE 标为保留字，列名 `range` 命中", "range_start 通过"],
        "verification": "采用其他物理标识符，核对影响到的 SQL 和 mapper。结论随发布快照保留关键字来源。",
        "parameters": {
            "mysqlKeywordVersion": {"type": "TEXT", "required": False},
            "mysqlKeywordSource": {"type": "TEXT", "required": False},
            "mysqlReservedWords": {"type": "TEXTS", "required": False},
        },
    },
    "SS-05-03-06": {
        "detectorId": "mysql.ddl-foreign-key",
        "triggerCondition": "MySQL 模块修改表外键迁移，或收到关联完整性方案评审",
        "coverageBoundary": "识别 CREATE TABLE 和 ALTER TABLE ADD 中有可解析引用目标的 FOREIGN KEY，以及级联动作和列。外部模式按确切表名登记例外。动态、内联或无法完整识别的外键保留覆盖缺口。",
        "examples": ["内部表新增 FOREIGN KEY 及 ON DELETE CASCADE 命中", "应用层关联和登记的外部物理表通过源码分项"],
        "verification": "核对外键声明和受影响列，调整为已评审的应用层完整性方案，或核实外部模式依据。",
        "parameters": {"externalSchemaTables": {"type": "TEXTS", "required": False}},
    },
    "SS-05-01-02": {
        "detectorId": "mysql.ddl-identifier-shape",
        "triggerCondition": "MySQL 模块修改静态 SQL 中的库、表或字段声明",
        "coverageBoundary": "按真实标识符检查小写字母、数字和下划线。覆盖常见 CREATE、ADD、CHANGE 和 RENAME，模板或无法展开的完整表定义保留未覆盖。",
        "examples": ["引号中的 2item、order_12_item 仍会命中", "order_item 与 item2 通过"],
        "verification": "核对物理标识符，再复核迁移和应用引用。",
    },
    "SS-05-01-05": {
        "detectorId": "mysql.ddl-index-naming",
        "triggerCondition": "MySQL 模块修改静态 SQL 中的主键、唯一或普通索引",
        "coverageBoundary": "检查可见索引名称与字段顺序。原生 PRIMARY 按其元数据名称处理；复合索引须登记字段顺序口径。匿名、表达式及无法确认用途的重命名保留未覆盖。",
        "examples": ["唯一索引用 idx_ 前缀时命中", "uk_email 和 idx_account_id 各用对应字段时通过"],
        "verification": "核对索引类型、真实字段及顺序，修改命名后复扫。",
        "parameters": {
            "compositeIndexNaming": {"type": "TEXT", "required": False, "allowedValues": ["FIELDS_IN_ORDER"]},
        },
    },
    "SS-05-01-08": {
        "detectorId": "mysql.ddl-varchar-length",
        "triggerCondition": "MySQL 模块修改含 VARCHAR 列的静态 SQL 或收到关联结构评审",
        "coverageBoundary": "检查 VARCHAR 字面声明长度。记录与长度分布、访问模式、TEXT 或关联表方案有关的评审依据。",
        "examples": ["VARCHAR(5001) 命中源码检查", "VARCHAR(5000) 通过长度检查"],
        "verification": "核对数据范围及读写方式，评估 TEXT 或按主键关联拆分，并复扫。",
    },
}

MYSQL_DDL_REVIEW = {
    "SS-05-01-08": [
        criterion("data-and-access-shape", "引用真实或受控的长度分布、行结构与访问模式，说明字符串的业务上界。"),
        criterion("storage-layout", "按主键访问和索引影响核对 VARCHAR、TEXT 或关联表拆分的方案。",
                  "已批准保留现有结构，提供对应的读写限制、索引影响和审批依据。"),
    ],
    "SS-05-03-06": [
        criterion("relation-ownership", "记录各关联列的所有方、维护路径以及更新或删除时的完整性策略。"),
        criterion("constraint-exceptions", "复核应用层策略和迁移，确认保留的外部约束以及级联行为均有依据。",
                  "对必须兼容的外部模式登记确切表名、依赖方、删除约束和批准记录。"),
    ],
}
