"""人工评审条款按原书和逐条开发规格登记可核对的事实。"""


def criterion(criterion_id, fact, exception_condition=None):
    item = {"criterionId": criterion_id, "fact": fact}
    if exception_condition:
        item["exceptionCondition"] = exception_condition
    return item


REVIEW_CHECKLISTS = {
    "SS-03-01-05": [
        criterion("unit-target", "说明被测方法或类和用例入口，单测粒度至多覆盖一个类。"),
        criterion("failure-location", "断言与失败结果能够定位到该被测目标的行为。"),
        criterion("integration-boundary", "跨类或跨系统协作单独作为集成测试登记。"),
    ],
    "SS-03-01-09": [
        criterion("boundary", "覆盖受影响输入和状态的实际边界，并提供边界处断言。"),
        criterion("correct", "为合法输入或状态迁移核对预期正确结果。"),
        criterion("design", "按设计文档将受影响的约束和行为对应到用例及断言。"),
        criterion("error", "提供非法数据、异常流程或业务禁止场景的预期行为断言。"),
    ],
    "SS-03-01-12": [
        criterion("untestable-contract", "定位当前无法由单测检查的业务契约、控制路径及现有验证途径。"),
        criterion("seam", "说明已抽取或可替换的依赖边界，并用独立场景核对可测行为。"),
        criterion("test-intent", "确认改造保持业务行为，测试能够观测实际行为而非绕过该代码。"),
    ],
    "SS-03-01-13": [
        criterion("shared-review", "提供设计评审记录，能确认研发和测试共同约定测试范围。"),
        criterion("scenario-coverage", "每个关键需求场景对应测试用例或确切的省略理由。",
                  "设计评审记录已共同批准省略的场景、影响范围和替代验证。"),
    ],
    "SS-03-01-15": [
        criterion("construction", "核对构造职责，构造受测单元时依赖能够替换。"),
        criterion("shared-state", "核对全局或静态状态的隔离，说明测试复位或注入的途径。"),
        criterion("replaceable-dependencies", "定位外部影响和复杂条件，验证这些依赖可在用例中替换。"),
    ],
    "SS-03-01-16": [
        criterion("ownership", "确认研发维护测试，能从变更和测试记录追溯维护。"),
        criterion("behavior-changes", "行为变更有同步的测试调整和断言，保留相应验收记录。"),
        criterion("incident-regression", "涉及故障修复时，测试能复现原条件并确认修复。",
                  "变更未涉及故障修复，有评审记录说明该子项的适用范围。"),
    ],
    "SS-06-02-10": [
        criterion("consumer-config", "对照发布变更列出新增的部署和消费者配置键，说明是否强制。"),
        criterion("configuration-boundary", "验证通过合理默认值或调用方显式参数保持原有消费方式。",
                  "已有配置边界限制方案不可替代，登记评审认可的最小兼容方案和升级成本。"),
    ],
    "SS-06-02-11": [
        criterion("library-origin", "明确工具库来源及同名工具的归属，判断实际调用的关键程度。"),
        criterion("maintenance", "记录活跃维护方、支持周期、版本发布及缺陷处理依据。"),
        criterion("lifecycle", "核对当前依赖是否已弃用或无人维护，并说明可追溯的适用依据。"),
    ],
}
