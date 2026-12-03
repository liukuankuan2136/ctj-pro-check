"""MySQL 静态 DDL 检测器及独立的结构评审判项。"""

from songshan_review_checklists import criterion


MYSQL_DDL_AUTOMATION = {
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

MYSQL_VARCHAR_REVIEW = {
    "SS-05-01-08": [
        criterion("data-and-access-shape", "引用真实或受控的长度分布、行结构与访问模式，说明字符串的业务上界。"),
        criterion("storage-layout", "按主键访问和索引影响核对 VARCHAR、TEXT 或关联表拆分的方案。",
                  "已批准保留现有结构，提供对应的读写限制、索引影响和审批依据。"),
    ],
}
