"""Cross-check the runtime catalog with the indexed Songshan 1.7.0 source.

The standard verification path uses only the Python standard library.
Regeneration also reads the tracked PDF and requires pypdf.
"""
import argparse
from songshan_code_review import CODE_REVIEW_CHECKLISTS
from songshan_design_review import DESIGN_REVIEW_CHECKLISTS
from songshan_error_review import CATCH_HANDLING_CHECKLIST, ERROR_REVIEW_CHECKLISTS
from songshan_mysql_review import MYSQL_REVIEW_CHECKLISTS
from songshan_mysql_ddl import MYSQL_DDL_AUTOMATION, MYSQL_DDL_REVIEW
from songshan_review_checklists import REVIEW_CHECKLISTS
from songshan_naming_review import NAMING_REVIEW_CHECKLISTS, WORDING_REVIEW_CHECKLISTS
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT.parent / "docs/04-参考资料" / "嵩山版规则索引.md"
PDF = ROOT.parent / "docs/04-参考资料" / "规范来源" / "p3c-1.7.0" / "Java开发手册（嵩山版）.pdf"
CATALOG = ROOT / "assets/rules/songshan-1.7.0.json"
PDF_DIGEST = "094d541cc2fe09137a4f44a2ca31fd9c4d732f25b62a61f3c2a499b29a41d587"
VERSION = "1.7.0"
CHAPTERS = ("编程规约", "异常日志", "单元测试", "安全规约", "MySQL 数据库", "工程结构", "设计规约")
LEVEL = {"强制": "MANDATORY", "推荐": "RECOMMENDED", "参考": "REFERENCE", "分项": None}
EVIDENCE = {"源码": "SOURCE", "评审": "REVIEW", "测试": "TEST", "环境": "ENVIRONMENT"}

MATERIAL = {
    "1.01": "标识符声明、命名上下文和团队术语",
    "1.02": "常量声明、值的使用位置和业务含义",
    "1.03": "Java 源码与格式配置",
    "1.04": "Java 类型、调用点和对象契约",
    "1.05": "日期时间 API、格式、时区与边界日期",
    "1.06": "集合类型、访问方式、输入样例与顺序契约",
    "1.07": "并发代码、线程池配置和负载场景",
    "1.08": "控制流源码和目标分支场景",
    "1.09": "公开声明、注释、变更前后的行为说明",
    "1.10": "前后端接口定义、请求响应样本和客户端约定",
    "1.11": "相关调用代码、配置及外部输入",
    "2.01": "错误码定义、错误来源和调用方处理约定",
    "2.02": "try/catch/finally 控制流、异常契约和失败场景",
    "2.03": "日志调用、日志配置和脱敏后的样例",
    "3.01": "被测单元、测试源码、断言与可复现结果",
    "4.01": "接口、访问控制或输入处理代码与相关授权场景",
    "5.01": "MySQL 版本、表 DDL 和迁移记录",
    "5.02": "MySQL 索引 DDL、查询和 EXPLAIN 计划",
    "5.03": "MySQL 查询、目标环境、样本数据与执行结果",
    "5.04": "ORM 配置、映射定义、模型与数据库行为",
    "6.01": "模块职责、依赖方向和入口调用链",
    "6.02": "依赖声明、仲裁结果与发布产物",
    "6.03": "目标服务实例、部署配置和运行数据",
    "7.01": "设计说明、接口契约、状态迁移和取舍记录",
}
METHOD = {
    "SOURCE": "定位相关源码、语法树或静态配置，与原书条件及例外逐项比对。",
    "REVIEW": "结合调用方、模块职责和设计约束人工判定，保留评审依据。",
    "TEST": "构造满足前提的正反场景，记录目标版本、观察点、断言和结果。",
    "ENVIRONMENT": "取得目标环境的实际配置、版本或运行观测，记录采集范围和时间。",
}
LOGGING_SOURCE_PARAMETERS = {
    "productionSourcePaths": {"type": "PATHS", "required": False},
    "sourceExceptions": {"type": "PATHS", "required": False},
}

AUTOMATION = {
    "SS-02-01-04": {
        "detectorId": "error-code.shape",
        "triggerCondition": "修改或复验绑定中明确选定的错误码注册文件",
        "coverageBoundary": "核对 Java 专用枚举的首个构造参数、XML error-codes 清单及 XSD 简单类型的枚举限制。动态取值、未知类型和外部 schema 基础类型保留未覆盖。",
        "examples": ["数字 101、A0000、B０００１ 或未登记 D0011 命中", "A0001、C9999、00000 及登记来源的非零编号通过"],
        "verification": "对照登记的错误来源及契约调整字符串编码，在同一绑定下复扫。",
        "parameters": {
            "registryPaths": {"type": "PATHS", "required": True, "minItems": 1, "suffixes": [".java", ".xml", ".xsd"]},
            "additionalSourcePrefixes": {"type": "TEXTS", "required": False, "itemPattern": "[A-Z]"},
            "javaEnumNames": {"type": "TEXTS", "required": False},
            "schemaTypeNames": {"type": "TEXTS", "required": False},
        },
    },
    **MYSQL_DDL_AUTOMATION,
    "SS-01-04-23": {
        "detectorId": "java.loop-string-accumulation",
        "triggerCondition": "循环内新增或修改局部 String 的跨迭代累积",
        "coverageBoundary": "按变量作用域识别重复执行位置的 += 或赋值给自身加法。每轮声明或在同一语句块确定重置的值通过，可能重置的路径保留未覆盖。",
        "examples": ["循环内 result += part 或 result = result + part 命中", "复用循环外 StringBuilder 通过"],
        "verification": "以循环外的 StringBuilder 保持原拼接顺序，再统一转为字符串。",
    },
    "SS-01-06-18": {
        "detectorId": "java.map-entry-iteration",
        "triggerCondition": "遍历标准 JDK Map 的 keySet 时新增或修改同键读取",
        "coverageBoundary": "核对增强 for 中同一接收者和当前键符号的 get，跳过只用键和 entrySet。接收者、键或容器在循环体内发生变化时保留未覆盖。",
        "examples": ["遍历 key 后用同一 key 再 get 命中", "遍历 entrySet 或只消费 key 通过"],
        "verification": "在需要键值时遍历 entrySet，核对原 Map 行为。",
    },
    "SS-01-03-10": {
        "detectorId": "repo.blob-text-format",
        "triggerCondition": "Java 源文件的固定 Git 对象或目标编辑器的生效设置发生变化",
        "coverageBoundary": "独立核对 Java 原始 Git 字节的 UTF-8 与 LF，以及目标编辑器配置和实际保存样本。仅有仓库或声明配置时，编辑器分项仍未覆盖。",
        "examples": ["Git 对象中 CRLF、混合换行或非法 UTF-8 命中", "有效 UTF-8/LF 与生效配置及保存样本一致时通过"],
        "verification": "分别核对 Git 原始对象、EditorConfig 或 IDE 的实际设置及文件保存样本。",
    },
    "SS-01-08-01": {
        "detectorId": "java.switch-branch-control",
        "triggerCondition": "新增或修改 Java switch 的分支或退出路径",
        "coverageBoundary": "核对语句型 switch 的 default 及普通 case 落空。箭头分支天然独立，已穷尽的枚举表达式可省略 default。复杂退出或无法确认的枚举符号未覆盖。",
        "examples": ["普通分支没有终止动作或落空说明时命中", "default 位于最后、已解释落空或枚举表达式穷尽时通过"],
        "verification": "明确分支终止动作、落空说明和默认路径。",
        "parameters": {"fallThroughMarkers": {"type": "TEXTS", "required": False}},
    },
    "SS-05-04-01": {
        "detectorId": "mysql.select-wildcard",
        "triggerCondition": "新增或修改静态 SQL 或 Mapper 查询节点",
        "coverageBoundary": "识别查询块中独立的 * 或限定通配投影，排除聚合、乘法和注释。支持静态 Mapper 查询及 MyBatis 绑定值，动态片段保留未覆盖。",
        "examples": ["SELECT t.* 命中", "显式查询列、COUNT(*) 和算术表达式通过"],
        "verification": "列出调用方实际需要的列并验证结果映射。",
    },
    "SS-05-04-03": {
        "detectorId": "mapper.explicit-return-map",
        "triggerCondition": "Mapper 查询返回已登记实体，或提交显式字段和表覆盖的评审",
        "coverageBoundary": "核对 MyBatis resultType、iBATIS resultClass 及本文件的显式 resultMap。已知标量不要求实体结果映射。外部、继承或动态映射需要额外材料。",
        "examples": ["以 resultType 返回已登记订单实体命中", "本文件显式结果映射或标量 COUNT 通过源码分项"],
        "verification": "登记实体返回约定，检查显式结果映射并提交字段和表范围的评审。",
        "parameters": {"entityResultTypes": {"type": "TEXTS", "required": False}},
    },
    "SS-01-04-05": {
        "detectorId": "java.deprecated-api-use",
        "triggerCondition": "新增或修改 Java 类型、方法或构造器的使用",
        "coverageBoundary": "使用固定快照和扫描 JDK 的已解析符号核对弃用声明。可登记目标 Java 版本，版本不匹配或依赖材料缺失时保留覆盖缺口。",
        "examples": ["使用 java.util.Date.getYear() 命中", "同名但未弃用的方法通过"],
        "verification": "根据目标版本弃用文档选择替代 API 并核对兼容性。",
        "parameters": {"targetJavaFeature": {"type": "TEXT", "required": False}},
    },
    "SS-01-06-16": {
        "detectorId": "java.collection-diamond",
        "triggerCondition": "已声明具体类型的 Java 变量新增集合构造表达式",
        "coverageBoundary": "确认 JDK Collection 或 Map 构造的实际类型参数已由精确赋值目标全部约束。原始类型、通配、var、匿名类和需要构造器独立推断的用法保留。",
        "examples": ["List<String> rows = new ArrayList<String>() 命中", "List<String> rows = new ArrayList<>() 通过"],
        "verification": "改用 <> 并保持变量声明及构造参数。",
        "parameters": {"targetJavaFeature": {"type": "TEXT", "required": False}},
    },
    "SS-01-04-07": {
        "detectorId": "java.boxed-integral-reference-comparison",
        "triggerCondition": "新增或修改整型包装表达式的相等判断",
        "coverageBoundary": "按实际类型识别同类 JDK 整型包装对象使用 == 或 !=。排除 null、与基本类型混用以及同名类。明确意图比较引用的场景可以使用既有规约例外。",
        "examples": ["Integer a == Integer b 命中", "Objects.equals(a, b) 和 a != null 通过"],
        "verification": "确认是值语义后使用 null 安全的等值比较。",
    },
    "SS-01-06-05": {
        "detectorId": "java.array-list-sublist-cast",
        "triggerCondition": "新增或修改 java.util.ArrayList 子列表到同一类型的强转路径",
        "coverageBoundary": "核对解析后的 ArrayList.subList 和强转类型，支持直接表达式及方法内 final 局部变量的链路。",
        "examples": ["ArrayList.subList 的结果强转为 ArrayList 命中", "new ArrayList<>(result) 通过"],
        "verification": "保留 List 视图，或复制为独立的 ArrayList。核对原视图共享语义。",
    },
    "SS-01-11-01": {
        "detectorId": "java.repeated-regex-compilation",
        "triggerCondition": "循环反复求值的位置新增或修改已知正则编译调用",
        "coverageBoundary": "按 JDK 类型识别 Pattern.compile、Pattern.matches、String.matches、replaceAll 和 replaceFirst 中的固定正则。排除循环初始化与循环外一次性调用，运行时正则未覆盖。",
        "examples": ["循环内 Pattern.compile(固定值) 命中", "循环复用 Pattern 或仅在 for 初始化处编译通过"],
        "verification": "把固定正则预编译，复用 Pattern 并核对匹配或替换语义。",
    },
    "SS-01-01-08": {
        "detectorId": "java.array-bracket-placement",
        "triggerCondition": "新增或修改字段、参数或局部变量中的数组声明",
        "coverageBoundary": "根据声明 token 确认方括号紧接元素类型并位于变量名之前。变长参数语法独立处理。类型注解遮蔽维度边界时未覆盖。",
        "examples": ["String names[] 和 String [] names 命中", "String[] names 与 String... names 通过"],
        "verification": "把数组括号移到元素类型之后并去除分隔空白。",
    },
    "SS-01-09-01": {
        "detectorId": "java.declaration-javadoc",
        "triggerCondition": "类、字段或方法的相邻声明说明发生变化",
        "coverageBoundary": "使用 DocTrees 和源码 token 核对已有声明说明及语法。方法实现注释不纳入本项。",
        "examples": ["方法声明前的普通 // 说明命中", "标准 Javadoc 和方法体内的实现说明通过"],
        "verification": "将已存在的说明转为有效 Javadoc，保留原有契约含义。",
    },
    "SS-01-09-04": {
        "detectorId": "java.method-comment-position",
        "triggerCondition": "方法体内新增或移动说明注释",
        "coverageBoundary": "检查说明注释独立成行且与后续代码对齐。允许规则绑定登记确切的工具指令前缀。",
        "examples": ["尾随普通代码的解释注释命中", "相同缩进的上方说明和登记的抑制指令通过"],
        "verification": "把说明写在相应语句上一行，并对齐后续语句。",
        "parameters": {"commentDirectivePrefixes": {"type": "TEXTS", "required": False}},
    },
    "SS-03-01-02": {
        "detectorId": "java.unit-test-automation",
        "coverageBoundary": "检查 Java 测试目录中的 JUnit/TestNG 测试、直接输入与可追踪别名、普通分支和自动断言。无法解析的控制流或框架行为留给对应 CI 证据。",
        "parameters": {"approvedTestSourcePaths": {"type": "PATHS", "required": False}},
        "examples": ["只打印计算结果，需人工核对", "使用 assertThrows 并记录实际非交互执行"],
        "verification": "移除人工输入和核对，增加自动断言并上传对应提交的 CI 记录。",
    },
    "SS-03-01-07": {
        "detectorId": "java.unit-test-directory",
        "triggerCondition": "Java 测试类或测试方法被加入、改动或移动",
        "coverageBoundary": "检查显式 JUnit 4、JUnit Jupiter 测试方法及显式 TestNG 测试类或方法。使用符号或唯一单类型导入核对身份，支持登记测试源码根。仅按命名猜测测试或依赖未解析时不会派发。",
        "examples": ["src/main/java 下的 JUnit Jupiter 参数化测试命中", "src/test/java 或登记测试源码根中的测试通过"],
        "verification": "按证据迁移测试声明到测试源码根，保留测试框架和工作流。",
        "parameters": {"approvedTestSourcePaths": {"type": "PATHS", "required": False}},
    },
    "SS-02-03-01": {
        "detectorId": "java.logging-backend-api",
        "triggerCondition": "生产 Java 源码增加或变更日志 API 调用",
        "coverageBoundary": "按方法、构造器及方法引用的声明符号核对 Log4j 和 Logback 实现包。支持日志门面，并按确切路径排除适配层。固定源码中缺失日志实现类型时显示覆盖缺口。",
        "examples": ["业务直接调用 Logback Logger 命中", "通过 SLF4J Logger 调用或处于指定适配层时通过范围核对"],
        "verification": "将调用移至日志门面，复扫确认原调用已移除。",
        "parameters": LOGGING_SOURCE_PARAMETERS,
    },
    "SS-02-03-05": {
        "detectorId": "java.log-parameterized-message",
        "triggerCondition": "生产 Java 源码新增或变更可解析日志门面的消息参数",
        "coverageBoundary": "检查 SLF4J、JCL 的受支持消息参数中直接字符串拼接，常量折叠和独立变参通过。依赖不可解析的候选调用标为未覆盖。",
        "examples": ["logger.warn(\"order=\" + orderId) 命中", "logger.warn(\"order={}\", orderId) 通过"],
        "verification": "使用门面支持的参数化模板，并确认原有异常因果处理保留。",
        "parameters": LOGGING_SOURCE_PARAMETERS,
    },
    "SS-02-03-09": {
        "detectorId": "java.log-catch-throwable",
        "triggerCondition": "生产 Java 的 catch 修改可解析的门面调用，或收到相同范围的日志上下文评审",
        "coverageBoundary": "定位仅提取当前捕获异常的消息、而未将原异常对象放在末尾的调用。上下文充分性、包装异常和实际向上抛出路径由评审核对。",
        "examples": ["只记录 failure.getMessage() 命中", "记录脱敏上下文并附原 Throwable 通过源码分项"],
        "verification": "检查实际处理或上抛路径，记录脱敏诊断上下文和 Throwable 的关联。",
        "parameters": LOGGING_SOURCE_PARAMETERS,
    },
    "SS-02-03-08": {
        "detectorId": "java.direct-console-log",
        "triggerCondition": "生产 Java 源码增加或变更标准流输出及直接打印堆栈的调用",
        "coverageBoundary": "解析直接访问 JDK 标准流的写入和绑定到 Throwable.printStackTrace 的调用及方法引用。默认 src/main/java，可登记生产根和确切源码例外。不分析标准流经变量传递后的流向。",
        "examples": ["生产 System.err.println 或异常 printStackTrace 命中", "日志门面和登记的 CLI 入口允许各自的输出方式"],
        "verification": "使用日志门面，并核对生产源码范围或 CLI 协议的例外。",
        "parameters": LOGGING_SOURCE_PARAMETERS,
    },
    "SS-01-01-01": {
        "detectorId": "java.identifier-ends",
        "triggerCondition": "本模块新增或修改 Java 的包段、类型、方法或变量声明",
        "coverageBoundary": "检查 Java 声明名的首尾字符。中间的下划线或美元符可保留。字符串、注释和生成符号不作为声明。",
        "examples": ["_field、order$ 和 $Service 命中", "order$entry 通过本条首尾检查"],
        "verification": "定位声明名并调整首尾字符，同时更新相关引用。",
    },
    "SS-01-01-02": {
        "detectorId": "java.identifier-han",
        "triggerCondition": "本模块新增或修改 Java 声明，或收到同一范围的命名用词评审",
        "coverageBoundary": "源码检查识别汉字声明名。拼音、英文混用和已登记的专名由授权评审核对。",
        "examples": ["变量 数量 命中源码检查", "可解释的英文命名通过，团队专名按词表评审"],
        "verification": "核对定位到的声明。源码通过后，仍需提交团队命名评审以验证用词。",
    },
    "SS-01-01-05": {
        "detectorId": "java.lower-camel-names",
        "triggerCondition": "本模块新增或修改 Java 方法、参数、字段或局部变量",
        "coverageBoundary": "检查手写声明的小写英文字母起首、内部字母和数字形式。公开或受保护的实际覆写保留继承契约，无法确认契约时未覆盖。常量、枚举项、首尾符号和汉字由各自规约处理。",
        "examples": ["read_value、user_id 和 LocalValue 命中", "readValue、userId、inputV2 及实际覆写的已有名称通过"],
        "verification": "调正声明名称及调用引用，使用相同发布绑定和原代码范围复扫。",
    },
    "SS-01-04-20": {
        "detectorId": "java.overload-grouping",
        "triggerCondition": "本模块新增或修改同一类型的构造器或方法声明",
        "coverageBoundary": "按 Java AST 的成员顺序检查同名方法及构造器，以其他方法声明作为分隔。注释与注解可以保留在同一组中。",
        "examples": ["两个 write 声明之间插入 load 时命中", "同名方法之间有文档注释仍可相邻"],
        "verification": "根据起始和分隔位置调整同名声明，然后复扫。",
    },
    "SS-01-04-21": {
        "detectorId": "java.method-reading-order",
        "triggerCondition": "本模块新增或修改类型内具有可识别职责的方法",
        "coverageBoundary": "核对公开或受保护方法、私有方法和对应已声明字段的属性读写方法的顺序。保持同名组的优先级，普通包可见方法按原有作用域保留。",
        "examples": ["将私有辅助方法放在 getValue 后面时命中", "公开方法、私有辅助方法和属性读写方法顺次摆放时通过"],
        "verification": "核对两处声明，调整阅读顺序且保持同名方法相邻。",
    },
    "SS-06-02-02": {
        "detectorId": "maven.library-release-version",
        "triggerCondition": "登记的二方库发布 POM 改动，或收到同一版本范围的兼容性测试报告",
        "coverageBoundary": "核对可解析的三段版本与经登记的首发项目。升级段位以已发布制品、发布说明、API 差异、影响范围和旧消费者测试为依据。",
        "examples": ["登记首发的 1.0.0 通过", "四段版本命中，破坏公开 API 却只升修订号也命中"],
        "verification": "按发布历史和实际改动范围调整版本，重新获取与修复提交对应的兼容报告。",
    },
    "SS-06-02-05": {
        "detectorId": "java.api-enum-return",
        "triggerCondition": "登记的公开 API 所在模块 Java 源码变动，或收到同一 API 的旧消费者兼容报告",
        "coverageBoundary": "按擦除后签名定位公开方法。遍历返回的数组、泛型、同模块 DTO 实例字段、公开取值方法与父类型。未知符号、裸泛型和动态值保留未覆盖。请求参数允许使用枚举。",
        "examples": ["公开 API 返回 List<Status[]> 或包含枚举的 DTO 时命中", "API 只接受枚举参数并返回稳定字符串时通过"],
        "verification": "调整返回类型，并用已发布消费者读回基准和当前响应。",
    },
    "SS-06-02-06": {
        "detectorId": "maven.family-version-source",
        "triggerCondition": "模块 POM 改动，且同一声明场景使用了至少两个登记库群成员",
        "coverageBoundary": "分别检查顶层以及各命名 profile 叠加顶层声明。比较本 POM 可解析的值和共享属性，批准的本地版本管理可单独登记。父 POM 或外部 BOM 无法确认时显示未覆盖。",
        "examples": ["登记库群的三个依赖引用同一版本属性时通过", "三个成员分别硬编码同一个版本也会命中"],
        "verification": "核对证据中的库群成员和版本来源，将版本统一到同一属性或已批准的管理来源。",
        "parameters": {
            "libraryGroups": {"type": "LIBRARY_GROUPS", "required": True},
            "approvedManagementPoms": {"type": "PATHS", "required": False},
        },
    },
    "SS-06-02-07": {
        "detectorId": "maven.reactor-direct-versions",
        "triggerCondition": "登记的 reactor、成员或本地父 POM 在固定提交中变化，或提交了当前组合的有效模型报告",
        "coverageBoundary": "从固定提交读取 reactor、已选 profile、本地父 POM、直接依赖及可解析管理项。外部父 POM、BOM、自动激活、构建覆盖及未解析值由指定环境的有效模型补查。",
        "examples": ["同一组合中两个子模块使用同一 GA 的不同版本时命中", "两个互斥组合各自统一时通过"],
        "verification": "统一同一组合各子模块的有效版本。静态无法确认时，用相同构建组合的基准和待审有效模型复验。",
    },
    "SS-06-02-09": {
        "detectorId": "maven.dependency-placement",
        "triggerCondition": "本模块 POM 的直接依赖或登记的显式引入项可能变化",
        "coverageBoundary": "覆盖顶层或命名 profile 的直接版本、子项目专设 scope、放错位置的 BOM 和本 POM 中登记的无条件依赖。插件依赖和单纯提供版本的管理项保持各自用途。无法确认的外部声明留未覆盖。",
        "examples": ["管理项加直接声明且不重复写版本时通过", "登记需要引入的坐标只写在本 POM 的版本管理中时命中"],
        "verification": "检查 dependencies 和 dependencyManagement 的声明位置。仅管理项应保留在管理区，明确需要引入的依赖还需直接声明。",
        "parameters": {"expectedDirectDependencies": {"type": "DIRECT_DEPENDENCIES_BY_POM", "required": False}},
    },
    "SS-01-01-10": {
        "detectorId": "java.package-case",
        "triggerCondition": "本模块 Java 包声明发生变更，或有对应版本的用词评审证据",
        "coverageBoundary": "独立检查包名段的小写形式。评审证据核对指定包名的词义、英语分段、单数和批准术语。",
        "examples": ["package com.example.Order 命中大写段", "package com.example.order 通过自动部分"],
        "verification": "修复大写段后复扫。用词子项须附当前提交的团队术语或评审记录。",
    },
    "SS-01-01-18": {
        "detectorId": "java.enum-names",
        "triggerCondition": "本模块新增或修改 Java 源码，含枚举类型或枚举常量声明",
        "coverageBoundary": "检查枚举类型的 Enum 后缀和枚举常量的大写下划线分词。枚举的普通字段和方法按对应声明规则检查。",
        "examples": ["enum Status { notStarted } 的类型和成员分别命中",
                     "enum StatusEnum { NOT_STARTED } 通过"],
        "verification": "核对枚举类型或常量声明，调整名称后复扫，并核对外部序列化契约。",
    },
    "SS-01-02-02": {
        "detectorId": "java.long-literal-suffix",
        "triggerCondition": "本模块新增或修改含长整数字面量的 Java 源码",
        "coverageBoundary": "检查 Java AST 中长整数字面量的原始后缀，支持不同进制、下划线分隔和 Unicode 转义。合法的整数拓宽不要求后缀。",
        "examples": ["42l、0x1l 和 0b10_00l 命中", "42L 和 long n = 42 通过"],
        "verification": "将字面量后缀替换为大写 L 后复扫，确认数值没有变化。",
    },
    "SS-01-03-01": {
        "detectorId": "java.brace-line-layout",
        "triggerCondition": "本模块新增或修改含有 Java 代码块或类型体的源码",
        "coverageBoundary": "依据语法树跟踪语句块、类型、初始化器、switch 和表达式体，核对空块、块头、非空块边界及 else、catch、finally、do-while 的连写。数组初始化、字面量和 Unicode 转义依各自的 token 边界处理。",
        "examples": ["if 块中在左花括号后同行写语句、空块写成 { } 或在 else 前换行时命中", "使用 {} 和 } else { 通过"],
        "verification": "调整证明行上的花括号位置，复扫同一代码块。",
    },
    "SS-01-03-02": {
        "detectorId": "java.parenthesis-block-spacing",
        "triggerCondition": "本模块新增或修改 Java 的非空圆括号及语句块",
        "coverageBoundary": "检查非空圆括号内侧的同行空白和语句块左花括号前的同行间距，支持 switch 语句及表达式。换行按折行口径独立核对。",
        "examples": ["call( value ) 和 if (ok){ 命中", "call(value) 与 if (ok) { 通过"],
        "verification": "调整圆括号内侧或语句块左花括号前的同行间距后复扫。",
    },
    "SS-01-03-03": {
        "detectorId": "java.control-keyword-spacing",
        "triggerCondition": "本模块新增或修改包含 Java 控制结构的源码",
        "coverageBoundary": "用 AST 定位 if、for、while、switch、catch、synchronized、try 资源及 do 关键字。do 后的语句体和尾部 while 独立核对。无法静态确认原始 token 边界的 Unicode 转义文件未覆盖。",
        "examples": ["if(ok) 和 do{...} while(ok) 命中", "if (ok) 和 do {...} while (ok) 通过"],
        "verification": "在对应关键字与后续括号或语句体之间加入空格并复扫。",
    },
    "SS-01-03-05": {
        "detectorId": "java.four-space-indentation",
        "triggerCondition": "本模块新增或修改 Java 源文件",
        "coverageBoundary": "用语法树检查模块、类、方法、代码块、分支和控制体的四空格层级。在非空物理行定位实际 Tab，包括续行。文本块内部和结束分隔符按字面量保留，续行相对列差由折行规则核对。Unicode 转义使原始 token 无法确认时未覆盖。",
        "examples": ["方法内直接语句两个或六个空格缩进时命中，行首实际 Tab 命中", "方法内直接语句八空格且文本块包含实际 Tab 时通过"],
        "verification": "按语法层级将行首缩进改成普通空格后复扫。",
    },
    "SS-01-03-08": {
        "detectorId": "java.line-wrapping",
        "triggerCondition": "本模块新增或修改 Java 源文件",
        "coverageBoundary": "逐物理行按 Unicode 字符计数，分别记录估算显示列宽和 UTF-8 字节数。语法树识别运算符、方法链、实参与形参的续行，对这些续行校验四列缩进。Unicode 转义导致 token 无法核对时报告未覆盖。",
        "examples": ["121 字符物理行、运算符在上一行末尾、逗号移到下行时命中", "120 字符物理行，续行算符与操作数同行且缩进四列时通过"],
        "verification": "调整所列物理行及续行，按固定提交复扫。",
    },
    "SS-01-03-06": {
        "detectorId": "java.line-comment-spacing",
        "triggerCondition": "本模块新增或修改 Java 行注释",
        "coverageBoundary": "对有内容的行注释检查双斜线后恰好一个普通空格。支持登记的工具指令前缀；字符串、文本块、块注释及空行注释不触发。",
        "examples": ["//说明 和 //  说明 命中", "// 说明 通过，字符串中的双斜线保留其字面含义"],
        "verification": "检查对应源码行，调整注释内容前的空格并复扫。",
        "parameters": {"commentDirectivePrefixes": {"type": "TEXTS", "required": False}},
    },
    "SS-01-03-04": {
        "detectorId": "java.operator-spacing",
        "triggerCondition": "本模块新增或修改 Java 二目、三目或赋值表达式",
        "coverageBoundary": "使用 AST 区分一元、二元、三元及赋值语义。在原始 token 的同行相邻操作数之间检查运算符两侧各一个空格，折行边界独立核对。",
        "examples": ["a+b 和 condition ?x:y 命中", "a + b、a + -b 和 condition ? x : y 通过"],
        "verification": "在运算符同行的对应侧保留一个普通空格并复扫。",
    },
    "SS-01-03-07": {
        "detectorId": "java.cast-spacing",
        "triggerCondition": "本模块新增或修改 Java 源码中的强转表达式",
        "coverageBoundary": "检查 Java 强转闭括号和操作数之间的源码间隔，括号表达式与方法调用独立处理。标点间使用 Unicode 转义且无法确认原始间隔时显示未覆盖。",
        "examples": ["(String) value 命中", "(String)value 和 call(value) 通过"],
        "verification": "调整闭括号与强转操作数使其紧接，然后复扫。",
    },
    "SS-01-03-09": {
        "detectorId": "java.parameter-spacing",
        "triggerCondition": "本模块新增或修改多参数 Java 方法或构造器声明及调用",
        "coverageBoundary": "检查 Java 方法和构造器相邻参数的逗号后空格。逗号后的合法换行由折行规则核对，字符串、注释和类型参数中的逗号不充当分隔符。",
        "examples": ["call(left,right) 命中", "call(left, right) 与逗号后换行通过"],
        "verification": "在逗号后保留一个空格，或在逗号后换行，然后复扫。",
    },
    "SS-01-03-11": {
        "detectorId": "java.method-length",
        "triggerCondition": "本模块新增或修改含源码方法体的 Java 声明",
        "coverageBoundary": "读取方法签名至闭合花括号的物理行。排除纯注释行，代码同行注释、签名、括号、空行和多行字面量计入。",
        "examples": ["有效 81 行命中", "有效 80 行通过，独立注释行不计"],
        "verification": "查看证据中的声明范围和有效行数，按职责提取方法后复扫。",
    },
    "SS-01-08-09": {
        "detectorId": "java.nested-assignment",
        "triggerCondition": "本模块新增或修改 Java 赋值表达式",
        "coverageBoundary": "检查作为条件、实参或其他子表达式的普通赋值和复合赋值。独立语句、独立的 for 更新项和注解键值对不触发。经批准的协议惯用写法可登记发布例外。",
        "examples": ["if ((count = read()) > 0) 命中", "先写独立的 count = read(); 再判断时通过"],
        "verification": "保留所有求值先后和短路逻辑，提取赋值成为独立语句后复扫。",
    },
    "SS-01-04-01": {
        "detectorId": "java.static-member-owner",
        "triggerCondition": "本模块新增或修改 Java 中由接收者限定的成员引用",
        "coverageBoundary": "解析显式限定的静态方法和静态字段。通过类型、静态导入和本类非限定名称访问通过。依赖或接收者无法解析时保留未覆盖。",
        "examples": ["owner.staticCall() 和 owner.CONSTANT 命中", "Owner.staticCall() 通过"],
        "verification": "用可访问的类型名限定成员，保留原接收者表达式的求值副作用，再复扫。",
    },
    "SS-01-04-02": {
        "detectorId": "java.override-annotation",
        "triggerCondition": "本模块新增或修改 Java 中可覆写的实例方法",
        "coverageBoundary": "按同提交模块源码及扫描器 JDK 符号检查实际覆写。覆盖接口实现、传递继承和泛型替换。静态隐藏、私有方法和重载不触发。无法解析的父类型或签名保留未覆盖。",
        "examples": ["实现接口方法却漏标注解时命中", "附 java.lang.Override 的覆写和独立重载通过"],
        "verification": "核对证据里的覆写声明，添加 java.lang.Override 并复扫。",
    },
    "SS-01-05-01": {
        "detectorId": "java.date-year-pattern",
        "triggerCondition": "本模块变更的 Java 源码调用已知日期格式 API 并提供格式串",
        "coverageBoundary": "按符号识别 SimpleDateFormat、DateTimeFormatter 和 DateTimeFormatterBuilder 的已知格式入口。支持字面量、字符串拼接和可解析的编译期常量。动态配置和本地化格式符未覆盖。",
        "examples": ["DateTimeFormatter.ofPattern(\"YYYY-MM-dd\") 命中", "yyyy-MM-dd 和单引号内的 Y 通过"],
        "verification": "确认格式串中未转义的年份字段；日历年用小写 y，验证跨年日期并复扫。",
    },
    "SS-01-06-02": {
        "detectorId": "java.collection-is-empty",
        "triggerCondition": "本模块变更的 Java 源码用 size() 与零比较以判断集合是否为空",
        "coverageBoundary": "解析 Collection 和 Map 类型，覆盖双侧操作数位置、判空及判非空的比较。String 和自定义非集合的 size 方法不触发，接收者或方法不可解析时保留未覆盖。",
        "examples": ["list.size() == 0 和 0 < map.size() 命中", "list.isEmpty() 及 custom.size() == 0 通过"],
        "verification": "由 isEmpty() 或其取反表达原条件，检查接收者保持一致并复扫。",
    },
    "SS-01-05-03": {
        "detectorId": "java.date-current-millis",
        "triggerCondition": "本模块新增或修改包含 Date 构造和取毫秒调用的 Java 源码",
        "coverageBoundary": "按类型检查无参 java.util.Date 构造后直接 getTime() 的表达式。已有对象或指定历史时间的构造独立处理，候选类型缺失时未覆盖。",
        "examples": ["new java.util.Date().getTime() 命中", "System.currentTimeMillis() 和历史 Date.getTime() 通过"],
        "verification": "核对 Date 实际类型。仅取当前毫秒时改用 System.currentTimeMillis() 并复扫。",
    },
    "SS-01-05-04": {
        "detectorId": "java.jdbc-legacy-date",
        "triggerCondition": "本模块新增或修改 Java 源码，且涉及日期类型引用或静态调用",
        "coverageBoundary": "识别已解析的 java.sql.Date、Time、Timestamp 类型引用、构造和静态调用，包括可确认的静态导入。未使用的 import 没有调用证据。",
        "examples": ["java.sql.Timestamp.valueOf 和静态导入后的调用命中", "java.time.Instant 与自定义 Timestamp 通过"],
        "verification": "按业务含义选择 java.time 类型并复扫，同时核对数据库和序列化映射。",
    },
    "SS-01-08-03": {
        "detectorId": "java.control-braces",
        "triggerCondition": "本模块新增或修改包含控制语句的 Java 文件",
        "coverageBoundary": "检查 if、else、for、增强 for、while、do 的 AST 语句体。else-if 作为链条继续逐个检查分支。",
        "examples": ["if (ready) run(); 命中", "if (ready) { run(); } 通过",
                     "else if 后的分支照常检查，注释中的关键字不参与判定"],
        "verification": "核对定位到的控制语句，给相应语句体添加花括号后提交并复扫。",
    },
    "SS-01-04-12": {
        "detectorId": "java.big-decimal-constructor",
        "triggerCondition": "本模块新增或修改含 BigDecimal 构造调用的 Java 文件",
        "coverageBoundary": "覆盖首参数为 double 的 JDK 构造器，包括能确定的拆箱或拓宽。符号仅来自本次固定模块源码和扫描器 JDK。",
        "examples": ["new BigDecimal(0.1d) 命中", "Integer 或 int 构造、字符串构造和 valueOf 通过",
                     "用户自定义同名类型通过，无法识别的类型或重载为未覆盖"],
        "verification": "核对解析的构造器；按精度要求换成字符串构造或 valueOf 后复扫。",
    },
    "SS-01-07-04": {
        "detectorId": "java.executors-factory",
        "triggerCondition": "本模块新增或修改含线程池工厂调用的 Java 文件",
        "coverageBoundary": "覆盖能够解析到 JDK Executors 的已知线程池工厂调用，包括静态导入。队列容量和饱和策略的运行效果须用独立负载证据。",
        "examples": ["Executors.newSingleThreadExecutor() 命中", "显式有界 ThreadPoolExecutor 通过",
                     "同名本地类型通过，工厂归属无法解析时未覆盖"],
        "verification": "核对工厂方法归属，换成参数明确的线程池后复扫，再验证饱和场景。",
    },
    "SS-02-02-07": {
        "detectorId": "java.finally-return",
        "triggerCondition": "本模块新增或修改含 try/finally 的 Java 文件",
        "coverageBoundary": "检查 finally 所属方法或 lambda 中直接控制该作用域返回的 return。局部类和 lambda 的独立控制流分别判断。",
        "examples": ["finally { return result; } 命中", "try 返回且 finally 只执行清理通过",
                     "外层 finally 中定义的 lambda 普通 return 属于独立作用域"],
        "verification": "将返回移出相应 finally 并复扫，核对原传播结果和清理动作。",
    },
}
EVIDENCE_PROFILES = {
    "SS-01-10-10": {
        "evidenceProfile": "http-routing-contract@1",
        "parameters": {"evidenceTarget": {"type": "ROUTING_SCOPE", "required": True}},
        "coverageBoundary": "核对登记场景的服务端转发、外部 HTTPS origin、URL 组件调用和返回值。部署范围还读取实际代理、公开入口及同一场景的响应。",
        "verification": "提交同一环境、固定基准和待审提交的路由观察与审批，核对转发目标和实际 Location。",
    },
    "SS-06-03-05": {
        "evidenceComponents": [{"dimension": "DEPLOYMENT", "ruleId": "SS-01-10-10", "ruleVersion": VERSION,
                                "statusFact": "deploymentStatus", "reasonFact": "deploymentReason"}],
        "parameters": {"evidenceTarget": {"type": "ROUTING_SCOPE", "required": True}},
        "coverageBoundary": "读取同一范围的部署分项，核对实际代理、HTTPS 公开入口和内外跳转。待办归 SS-01-10-10。",
        "verification": "同时发布 SS-01-10-10 并绑定同一部署范围，从实际代理后采集已登记场景。",
    },
    "SS-04-01-07": {
        "evidenceComponents": [{"dimension": "REDIRECT_TARGET_POLICY", "ruleId": "SS-01-10-10", "ruleVersion": VERSION,
                                "statusFact": "targetPolicyStatus", "reasonFact": "targetPolicyReason"}],
        "parameters": {"evidenceTarget": {"type": "ROUTING_SCOPE", "required": True}},
        "coverageBoundary": "核对客户端已经观察到的允许目标、拒绝响应、安全默认位置和完整跳转链。协议、主机、端口和路径前缀均参与判定。待办由同范围的 SS-01-10-10 统一派发。",
        "verification": "一并发布 SS-01-10-10，使用 target-policy、application-policy 或 deployment-policy 范围，提交基准与待审的受控客户端报告。",
    },
    "SS-04-01-04": {
        "evidenceProfile": "request-input-validation@1",
        "coverageBoundary": "按请求 schema 和登记校验维度比较合法样例及无效边界的实际响应和副作用。缺少隔离观测或未知业务结果时保留未覆盖。",
        "verification": "提交同一固定提交对、请求边界与业务场景的 CI 响应及状态观察。",
    },
    "SS-04-01-08": {
        "evidenceProfile": "request-replay-boundary@1",
        "coverageBoundary": "按已登记的操作范围、同一幂等键及窗口核对真实副作用。配置限额时同时核验超限窗口。",
        "verification": "在隔离环境运行同业务请求重放及登记的限额测试，收集响应和业务状态。",
    },
    "SS-02-01-03": {
        "evidenceProfile": "success-response-code@1",
        "summary": "按业务响应契约观察成功路径的字符串 00000、允许省略的字段和错误路径的实际值。",
    },
    "SS-02-01-07": {
        "evidenceProfile": "user-error-presentation@1",
        "summary": "按错误场景和客户端语言核对实际响应、展示的操作提示及约定诊断位置。",
    },
    "SS-02-01-09": {
        "evidenceProfile": "dependency-error-mapping@1",
        "summary": "用受控依赖至少测两个登记错误及未知错误，核对实际映射、诊断原始码和约定的异常因果链。",
    },
    "SS-02-02-05": {
        "evidenceProfile": "caught-transaction-result@1",
        "summary": "在实际事务入口核对成功对照、捕获前的写入、回滚动作与独立连接的终态，按契约允许明确的部分持久化。",
    },
    "SS-01-04-15": {
        "evidenceProfile": "serialization-compatibility@1",
        "summary": "验证发布版本的历史流摘要、目标 UID、实际读取与字段，或通过审批记录和实测迁移证明不兼容升级。",
    },
    "SS-01-04-25": {
        "evidenceProfile": "object-copy-contract@1",
        "summary": "记录 clone、拷贝构造或工厂的实际复制，验证值、可变子对象别名和变更隔离，以及共享字段的不可变依据。",
    },
    "SS-01-05-05": {
        "evidenceProfile": "calendar-year-length@1",
        "summary": "用同一固定时钟测试平年、闰年及两个世纪边界，核对公历年长或非闰日周年实测结果。",
    },
    "SS-01-05-06": {
        "evidenceProfile": "calendar-leap-day@1",
        "summary": "输入闰日跨入目标平年的实际结果，引用业务约定的月底、次日或明确指定日期。",
    },
    "SS-01-06-19": {
        "evidenceProfile": "map-null-contract@1",
        "summary": "在目标 JDK 记录 Map 实现、TreeMap 比较器、空键和空值的实际 put，以及调用方约定和真实处置结果。",
    },
    "SS-01-06-04": {
        "evidenceProfile": "collector-null-values@1",
        "summary": "在目标 JDK 对非空和空 value mapper 结果执行 toMap，核对调用方过滤、替代或显式拒绝契约。重复键单独核对。",
    },
    "SS-01-06-08": {
        "evidenceProfile": "sublist-parent-changes@1",
        "summary": "执行父列表插入、删除后的子列表遍历和修改，比较隔离副本或重新获取视图的行为。",
    },
    "SS-01-06-20": {
        "evidenceProfile": "collection-order-contract@1",
        "summary": "同组元素以不同输入顺序多次实际遍历，按调用方的插入顺序、比较规则、稳定排序或重复遍历约定验证。",
    },
    "SS-01-03-10": {
        "evidenceProfile": "effective-editor-format@1",
        "summary": "引用同一提交的有效编辑器设置、配置来源和未经过 Git 转换的代表性文件保存样本。",
    },
    "SS-02-03-03": {
        "evidenceProfile": "sensitive-log-retention@1",
        "summary": "按合规登记的日志范围、目标环境实测留存及组织策略核对至少六个月、异机备份、恢复抽检与访问控制。",
    },
    "SS-02-03-11": {
        "evidenceProfile": "production-log-volume@1",
        "summary": "核对生产生效级别和实际 DEBUG、INFO 数据、同周期字节预算、临时 WARN 的配额和到期撤销。",
    },
    "SS-05-03-02": {
        "evidenceProfile": "mysql-distinct-nulls@1",
        "summary": "核对目标 MySQL 的单列及多列 COUNT(DISTINCT) 实测和调用方计数，按同一组规范化元组与业务 NULL 组契约比较。",
    },
    "SS-05-03-03": {
        "evidenceProfile": "mysql-nullable-sum@1",
        "summary": "比较无行、全 NULL 和实际有值时 SQL SUM 与 Java 映射返回，定位空值拆箱及不符合合同的空聚合结果。",
    },
    "SS-05-03-05": {
        "evidenceProfile": "mysql-zero-pagination@1",
        "summary": "使用隔离 MySQL 分页测试的关联 SQL 轨迹和实际返回核对总数为零的提前返回与非零首页对照。",
    },
    "SS-05-04-07": {
        "evidenceProfile": "orm-update-time@1",
        "summary": "根据当前提交的 ORM 写入和隔离读回，核对实际更新后的时间落入应用、自动填充或数据库的时钟契约窗口。",
    },
    "SS-05-04-08": {
        "evidenceProfile": "orm-partial-update@1",
        "summary": "比较部分更新、显式清空与交错写入的实际 SET 列及提交后的行值，核对非请求业务字段保持其最新值。",
    },
    "SS-05-02-05": {
        "evidenceProfile": "mysql-sort-order@1",
        "summary": "核对代表查询的 ORDER BY、等值过滤与实际索引方向，按计划是否额外排序和已批准的小数据例外判定。",
    },
    "SS-05-02-06": {
        "evidenceProfile": "mysql-covering-index@1",
        "summary": "引用代表热路径的投影、过滤和索引成本，再用实际计划的覆盖标记及回表观测核对。",
    },
    "SS-05-02-09": {
        "evidenceProfile": "mysql-composite-order@1",
        "summary": "比较复合索引列在共同样本上的区分值，结合谓词分布、实际访问计划和已批准的索引列序取舍。",
    },
    "SS-03-01-06": {
        "evidenceProfile": "ci-core-increment@1",
        "summary": "根据已登记的核心范围、基准到待审变更映射和同一待审提交的实际执行清单核对测试结果。记录核心用例断言失败，材料不完整时保留未覆盖。",
    },
    "SS-05-01-14": {
        "evidenceProfile": "mysql-table-scale@1",
        "coverageBoundary": "核对目标物理表的实测行数、字节数及统计口径。超过 500 万行或 2 GB 时提出拆分评估。",
    },
    "SS-05-02-03": {
        "evidenceProfile": "mysql-index-prefix@1",
        "coverageBoundary": "使用目标 MySQL 的索引元数据及脱敏聚合计数。缺前缀与缺区分度研究分别记录。",
    },
    "SS-05-02-08": {
        "evidenceProfile": "mysql-access-level@1",
        "coverageBoundary": "按代表参数与实际执行计划比较常见 range/ref/const 和全扫描。专门访问类型需要目标版本和现场解释。",
    },
    "SS-02-03-02": {
        "evidenceProfile": "effective-log-retention@1",
        "coverageBoundary": "核对实际活动日志、归档名与留存天数。验证不少于 15 天及 yyyy-MM-dd 命名。目录例外使用管理员审批依据。",
    },
    "SS-02-03-04": {
        "evidenceProfile": "effective-log-file-names@1",
        "coverageBoundary": "按实际产出文件核对应用、登记的日志类型和用途。材料只有配置声明或文件覆盖不完整时保留未覆盖。",
    },
    "SS-02-03-07": {
        "evidenceProfile": "effective-log-duplicates@1",
        "coverageBoundary": "以受控的单次事件、实际输出位置和 logger 生效图检查同一目标重复。独立目标应保留设计依据。",
    },
    "SS-06-02-02": {
        "evidenceProfile": "maven-library-release@1",
        "evidenceSubjectKind": "MAVEN_RELEASE_POM",
        "parameters": {
            "evidenceSubject": {"type": "POM_PATH", "required": True},
            "evidenceTarget": {"type": "LIBRARY_RELEASE_TARGET", "required": True},
        },
    },
    "SS-06-02-05": {
        "evidenceProfile": "api-enum-compatibility@1",
        "parameters": {"evidenceSubject": {"type": "JAVA_PATH", "required": True},
                       "evidenceTarget": {"type": "JAVA_API_SIGNATURE", "required": True}},
    },
    "SS-06-02-12": {
        "evidenceProfile": "library-dependency-compatibility@1",
        "evidenceSubjectKind": "MAVEN_LIBRARY_POM",
        "parameters": {"evidenceSubject": {"type": "POM_PATH", "required": True},
                       "evidenceTarget": {"type": "MAVEN_COORDINATE", "required": True}},
        "coverageBoundary": "评审核对发布物对外 API、有效传递依赖、日志边界、维护与发布来源，并按相同制品哈希验证消费者选择的两组运行时依赖。",
        "verification": "提交已登记发布库的 API 清单、评审材料、有效依赖图及隔离消费者的实际加载结果。",
    },
    "SS-06-02-08": {
        "evidenceProfile": "platform-dependency-selection@1",
        "evidenceRequiresValidUntil": True,
        "parameters": {"evidenceSubject": {"type": "POM_PATH", "required": True},
                       "evidenceTarget": {"type": "MAVEN_REACTOR_TARGET", "required": True}},
        "coverageBoundary": "面向登记的基础技术平台、核心数据平台和近硬件端模块。比较同一构建组合的有效依赖图，核对新第三方运行时实现的选型、性能、维护、兼容、许可证、替代路径和退出方案。",
        "verification": "提交有期限的两侧有效依赖图及按当前有效版本的授权选型评审。要求压测时附同条件指标与批准预算。",
    },
    "SS-06-02-03": {
        "evidenceProfile": "maven-release-lock@1",
        "coverageBoundary": "校验生产构建锁定和制品发布摘要。验证未批准的快照、正式版本摘要覆盖或缺失，安全包例外需要管理员凭证和审批引用。",
    },
    "SS-06-02-04": {
        "evidenceProfile": "maven-resolution@1",
        "coverageBoundary": "比较与同一运行固定 base/head 对应的有效依赖树，按批准功能范围检查仲裁版本及 scope。完整评估和通过的回归测试可支持范围外依赖变化。",
    },
    "SS-06-02-07": {
        "evidenceProfile": "maven-reactor-versions@1",
        "parameters": {
            "evidenceSubject": {"type": "POM_PATH", "required": True},
            "evidenceTarget": {"type": "MAVEN_REACTOR_TARGET", "required": True},
        },
    },
    "SS-01-01-10": {"evidenceProfile": "package-vocabulary@1"},
    "SS-03-01-01": {
        "evidenceComponents": [{"dimension": dimension, "ruleId": rule, "ruleVersion": VERSION}
                               for dimension, rule in (("AUTOMATIC", "SS-03-01-02"),
                                                       ("INDEPENDENT", "SS-03-01-03"),
                                                       ("REPEATABLE", "SS-03-01-04"))],
        "coverageBoundary": "汇总同一发布和运行中已验证且具有相同模块、用例、提交及环境的三个分项，保留缺证据和已确认违规。",
        "verification": "给当前用例补齐三个分项的测试记录。待办及其复验归分项。",
    },
    "SS-03-01-02": {
        "evidenceProfile": "ci-test-automation@1",
        "summary": "核对目标用例实际执行的交互、人工核对、自动断言和框架异常断言记录。",
    },
    "SS-03-01-03": {
        "evidenceProfile": "ci-isolation@1",
        "coverageBoundary": "验证同一用例在隔离运行、随机顺序和整批执行中的报告，整批失败时保留未覆盖。",
    },
    "SS-03-01-04": {
        "evidenceProfile": "ci-repeatability@1",
        "coverageBoundary": "校验等价隔离条件下的独立执行。核对受控输入和断言摘要，不同结论或断言摘要可说明复现差异。",
    },
    "SS-03-01-08": {
        "evidenceProfile": "ci-coverage@1",
        "coverageBoundary": "使用适用模块的语句和分支原始计数。普通范围要求语句 70%，核心范围要求语句和分支均为 100%。只有行覆盖时需经核验的语句映射。",
        "parameters": {"evidenceTarget": {"type": "TEXT", "required": True, "allowedValues": ["GENERAL", "CORE"]}},
    },
    "SS-03-01-10": {
        "evidenceProfile": "ci-db-preparation@1",
        "coverageBoundary": "校验测试在隔离空库中程序化准备数据的结果。用相同输入的空库与预存数据样本定位对历史记录的依赖。",
    },
    "SS-03-01-11": {
        "evidenceProfile": "ci-db-cleanup@1",
        "coverageBoundary": "按测试正常与异常退出前后的指定范围数据清单校验，保留数据行摘要、标识及清理计划的报告引用。",
    },
    "SS-03-01-14": {
        "evidenceProfile": "unit-test-handoff@1",
        "coverageBoundary": "比较当前候选提交的提测门禁时间与单测记录。只有晚到记录且缺少完整任务历史时保留未覆盖。",
    },
    "SS-06-01-01": {
        "evidenceProfile": "architecture-layers@1",
        "coverageBoundary": "授权评审提交分层命名空间、允许方向、直接入口及实际调用链。缺归属、架构清单或链路覆盖时报告未覆盖。",
        "verification": "沿调用链核对每条直接依赖边、入口和批准的精确例外。",
    },
    "SS-06-03-03": {
        "evidenceProfile": "effective-heap-dump@1",
        "coverageBoundary": "核对实际 JVM 的堆转储开关及转储目录写入、容量和访问权限。启动模板仅用于追查配置。",
    },
    "SS-06-03-04": {
        "evidenceProfile": "effective-heap@1",
        "coverageBoundary": "比较目标环境实际 JVM 的生效初始堆和最大堆字节数，启动模板只能提供线索。",
    },
    "SS-07-01-01": {
        "evidenceProfile": "storage-decision@1",
        "coverageBoundary": "核验当前设计的评审记录、参与人、风险、遗留项和结论，未决评审保留未覆盖。",
    },
}
CHECKLISTS = (REVIEW_CHECKLISTS | NAMING_REVIEW_CHECKLISTS | WORDING_REVIEW_CHECKLISTS | CODE_REVIEW_CHECKLISTS
              | DESIGN_REVIEW_CHECKLISTS | ERROR_REVIEW_CHECKLISTS | MYSQL_REVIEW_CHECKLISTS | MYSQL_DDL_REVIEW
              | {"SS-02-02-04": CATCH_HANDLING_CHECKLIST})
EVIDENCE_PROFILES.update({
    rule: {"evidenceProfile": "review-checklist@1", "reviewChecklist": criteria,
           "coverageBoundary": AUTOMATION.get(rule, {}).get(
               "coverageBoundary", "授权评审逐项提交观察、材料引用和结论。缺少判项或无法支持结论时留待复核。")}
    for rule, criteria in CHECKLISTS.items()
})
EVIDENCE_PROFILES["SS-02-02-04"].update(
    evidenceSubjectKind="JAVA_CATCH_BODY",
    coverageBoundary="空 catch 由 CR-08 单次派发。非空 catch 按源码位置关联授权评审，核对传播、恢复、事务终态和调用边界。",
    verification="绑定已定位的非空 catch，并为同一提交提交失败样例及调用边界的评审。")
MAPPINGS = {
    "SS-02-02-04": [{
        "ruleId": "CR-08.java-empty-catch", "relation": "PARTIAL",
        "gap": "仅能识别空 catch。非空 catch 的传播、恢复及用户提示仍需评审。问题由 CR-08 单次派发。",
    }],
    "SS-05-04-03": [{
        "ruleId": "CR-07.mybatis-mapper-statement", "relation": "RELATED_EVIDENCE",
        "gap": "语句 ID 与接口一致性的证据可辅助定位 Mapper，显式字段映射仍需独立检查。",
    }],
    "SS-06-01-01": [{
        "ruleId": "CR-09.util-internal-import", "relation": "RELATED_EVIDENCE",
        "gap": "普通单类型 import 可辅助检查包边界；完整分层和调用方向仍需评审。",
    }],
    "SS-06-02-07": [{
        "ruleId": "CR-10.maven-direct-dependency", "relation": "RELATED_EVIDENCE",
        "gap": "CR-10 显示声明级变化和准入策略。同一 reactor 子项目的有效直接版本由本条核验，依赖图仲裁另行检查。",
    }],
}
ROW = re.compile(r"^\| (SS-(\d+)-(\d+)-(\d+)(?:\.(\d+))?) \| (\S+) \| (.*?) \| (.*?) \| "
                 r"\[(\d+)\].*#page=(\d+)\) \|$")
SECTION = re.compile(r"^## (\d+[.]\d+) (.+)$")


def index_rows():
    rows = []
    section = None
    title = None
    for line in INDEX.read_text(encoding="utf-8").splitlines():
        if match := SECTION.fullmatch(line):
            section, title = match.groups()
        if match := ROW.fullmatch(line):
            rule, chapter, group, number, sub, level, topic, evidence, page, physical = match.groups()
            chapter = int(chapter)
            assert section == f"{chapter}.{group}" and int(physical) == int(page) + 3, rule
            rows.append({
                "ruleId": rule, "title": topic, "levelName": level, "kinds": [EVIDENCE[k] for k in evidence.split("／")],
                "number": int(number), "sub": sub,
                "handbook": {"version": VERSION, "chapterNumber": chapter, "chapter": CHAPTERS[chapter - 1],
                             "sectionCode": section, "section": title, "level": LEVEL[level],
                             "page": int(page), "physicalPage": int(physical),
                             "parentRuleId": rule.split(".")[0] if sub else None},
            })
    return rows


def verify_catalog(records):
    rows = index_rows()
    assert len(rows) == len(records) == 315
    assert len({row["ruleId"] for row in rows if row["sub"] is None}) == 310
    assert len({row["handbook"]["sectionCode"] for row in rows}) == 24
    assert len({row["handbook"]["chapter"] for row in rows}) == 7
    assert Counter(r["handbook"]["level"] for r in records) == {
        "MANDATORY": 184, "RECOMMENDED": 93, "REFERENCE": 36, None: 2,
    }
    for row, record in zip(rows, records, strict=True):
        rule = row["ruleId"]
        assert all(record[k] == row[k] for k in ("ruleId", "title", "handbook")), rule
        assert record["ruleVersion"] == VERSION and record["evidenceKinds"] == row["kinds"], rule
        assert all(record[k].strip() for k in ("decision", "applicability", "evidenceRequirement", "coverageBoundary", "verification")), rule
        assert bool(record.get("detectorId")) == (rule in AUTOMATION), rule
        assert record["capability"] == capability(row), rule
        assert record.get("relatedRules", []) == MAPPINGS.get(rule, []), rule
        assert record.get("evidenceProfile") == EVIDENCE_PROFILES.get(rule, {}).get("evidenceProfile"), rule
        assert record.get("evidenceComponents") == EVIDENCE_PROFILES.get(rule, {}).get("evidenceComponents"), rule
        assert record.get("evidenceSubjectKind") == EVIDENCE_PROFILES.get(rule, {}).get("evidenceSubjectKind"), rule
        for component in record.get("evidenceComponents", []):
            assert component["ruleVersion"] == VERSION and EVIDENCE_PROFILES[component["ruleId"]].get("evidenceProfile"), rule
        assert record.get("reviewChecklist") == CHECKLISTS.get(rule), rule
        if record.get("detectorId"):
            assert record["detectorVersion"] and len(record["examples"]) >= 2, rule


def capability(row):
    if row["levelName"] == "分项":
        return "NAVIGATION"
    if row["ruleId"] in AUTOMATION:
        return "AUTOMATED"
    if any(mapping["relation"] == "PARTIAL" for mapping in MAPPINGS.get(row["ruleId"], [])):
        return "PARTIAL_MAPPING"
    return {"SOURCE": "PENDING_IMPLEMENTATION", "REVIEW": "MANUAL_REVIEW",
            "TEST": "TEST_REQUIRED", "ENVIRONMENT": "ENVIRONMENT_REQUIRED"}[row["kinds"][0]]


def statement(row, pages):
    level = row["levelName"]
    number = row["number"]
    if row["sub"]:
        lead = rf"^\s*{row['sub']}[）)]\s*【\s*{level}\s*】\s*"
    elif level == "分项":
        lead = rf"^\s*{number}\.\s*(?!\s*【)"
    else:
        lead = rf"^\s*{number}\.\s*【\s*{level}\s*】\s*"
    page = row["handbook"]["physicalPage"]
    start, = [i for i, line in enumerate(pages[page]) if re.match(lead, line)]
    first = re.sub(lead, "", pages[page][start]).strip()
    pieces = [first]
    boundary = re.compile(r"^(说明|反例|正例|注意|示例|例如)\s*[：:]|^\d+\.\s+|^\d+[）)]\s*【"
                          r"|^[（(][一二三四五六七八九十]+[）)]|^[一二三四五六七八九十]+、|^版本号\s|^[ABCDabcd][)）]")
    tail = pages[page][start + 1:] + pages.get(page + 1, [])
    for line in map(str.strip, tail):
        if not line or line == "Java 开发手册" or re.fullmatch(r"\d+/\d+", line):
            continue
        if boundary.search(line) or len("".join(pieces)) >= 220:
            break
        pieces.append(line)
    value = pieces[0]
    for line in pieces[1:]:
        separator = " " if re.search(r"[A-Za-z0-9]$", value) and re.match(r"[A-Za-z0-9]", line) else ""
        value += separator + line
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > 230:
        cut = max(value.rfind(p, 0, 230) for p in ("。", "；"))
        value = value[:cut + 1] if cut > 65 else value[:227] + "…"
    return value


def generate():
    from pypdf import PdfReader

    assert hashlib.sha256(PDF.read_bytes()).hexdigest() == PDF_DIGEST
    pages = {i: page.extract_text().splitlines() for i, page in enumerate(PdfReader(PDF).pages, 1)}
    records = []
    rows = index_rows()
    for row in rows:
        rule = row["ruleId"]
        book = row["handbook"]
        section = book["sectionCode"]
        materials = MATERIAL[section]
        decision = statement(row, pages)
        modes = row["kinds"]
        how = " ".join(METHOD[kind] for kind in modes)
        state = capability(row)
        stack = "MYSQL" if section in {"5.01", "5.02", "5.03"} else None
        applicability = f"变更涉及{materials}中的「{row['title']}」场景。"
        if stack:
            applicability = "模块登记为 MySQL，且" + applicability
        if section == "5.04":
            applicability = "模块采用 ORM 或相关对象映射，且" + applicability
        boundaries = {
            "NAVIGATION": "父条用于定位分项。判定、原级别及证据按各子条记录。",
            "PENDING_IMPLEMENTATION": "源码或配置可作为证据，当前缺少此条款的自动检测器。",
            "MANUAL_REVIEW": "需要人工核对上下文和例外，本轮未采集评审结论。",
            "TEST_REQUIRED": "需要可复现的行为测试及结果，本轮未采集这类材料。",
            "ENVIRONMENT_REQUIRED": "需要目标构建、部署或运行环境的证据，本轮未采集这类材料。",
            "PARTIAL_MAPPING": "关联项目规约覆盖部分范围，剩余要求需要独立证据。",
        }
        record = {
            "ruleId": rule, "ruleVersion": VERSION, "title": row["title"], "category": "HANDBOOK",
            "handbook": book, "capability": state, "evidenceKinds": modes,
            "applicability": applicability, "decision": decision,
            "evidenceRequirement": f"主要材料为{materials}。{how}",
            "coverageBoundary": boundaries.get(state, ""), "verification": how,
            "triggerCondition": applicability, "passCondition": "材料支持该条要求，且已按原书核对相关例外。",
            "severity": "MAJOR" if book["level"] == "MANDATORY" else "MINOR", "examples": [], "parameters": {},
        }
        if stack:
            record["stack"] = stack
        if section == "5.04":
            record["stackAlternatives"] = ["MYBATIS_INTERFACE", "MYBATIS", "ORM", "JPA", "HIBERNATE"]
        if rule in MAPPINGS:
            record["relatedRules"] = MAPPINGS[rule]
        if rule in AUTOMATION:
            record.update(AUTOMATION[rule], detectorVersion="1")
        if rule in EVIDENCE_PROFILES:
            evidence = EVIDENCE_PROFILES[rule]
            record.update(evidence, parameters={
                **record.get("parameters", {}),
                "evidenceEnvironment": {"type": "TEXT", "required": True},
                "evidenceSubject": {"type": "TEXT", "required": True},
                "evidenceTarget": {"type": "TEXT", "required": True},
                **evidence.get("parameters", {}),
            })
            if rule in CHECKLISTS:
                record["evidenceRequirement"] += " 明确核对 " + " ".join(item["fact"] for item in CHECKLISTS[rule])
        if state == "NAVIGATION":
            record["childRuleIds"] = [child["ruleId"] for child in rows if child["handbook"]["parentRuleId"] == rule]
        records.append(record)
    verify_catalog(records)
    serialized = ",\n".join("    " + json.dumps(record, ensure_ascii=False) for record in records)
    CATALOG.write_text('{"rules":[\n' + serialized + '\n]}\n', encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--generate", action="store_true")
    if cli.parse_args().generate:
        generate()
    verify_catalog(json.loads(CATALOG.read_text(encoding="utf-8"))["rules"])
    print("Songshan catalog verified: 315 records, 313 rated, 24 groups, 7 chapters")
