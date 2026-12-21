"""在声明了 MySQL 的演示模块内验收表结构人工评审。"""

from init import commit, git, write
from review_checklist_fixture import exercise
from songshan_mysql_review import MYSQL_REVIEW_CHECKLISTS
from verify import require

MODULE = "ledger-mybatis"
SUBJECT = MODULE + "/src/main/resources/order-schema.sql"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SUBJECT, "CREATE TABLE order_record (status CHAR(1) COMMENT 'N=New');\n")
    base = commit(repo, "baseline MySQL order schema", 28)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SUBJECT, "CREATE TABLE orders (status VARCHAR(4096) COMMENT 'N=New');\n")
    return base, commit(repo, "change table naming and field contract", 29)


def repair(repo):
    write(repo, SUBJECT, "CREATE TABLE order_record (status CHAR(1) COMMENT 'N=New, C=Closed');\n")
    return commit(repo, "apply schema review decisions", 30)


def checklists(app, binding, preview, record_batch, examples=None):
    rule = next(iter(MYSQL_REVIEW_CHECKLISTS))
    h2 = dict(binding(rule, module="ledger-jdbc"),
              parameters={"evidenceSubject": "ledger-jdbc/src/main/resources/schema.sql",
                          "evidenceEnvironment": "review-design", "evidenceTarget": "reviewed-change"})
    unavailable = preview(app, app.snapshot(), [h2])
    require(unavailable["triggerableRuleCount"] == 0 and any(
        module["activationStatus"] == "NOT_APPLICABLE" for row in unavailable["rules"]
        for module in row["moduleReadiness"] if module["moduleKey"] == "ledger-jdbc"), unavailable)
    exercise(app, binding, preview, record_batch, MYSQL_REVIEW_CHECKLISTS,
             dict.fromkeys(MYSQL_REVIEW_CHECKLISTS, SUBJECT), repair,
             "rule-executors-19-mysql-review.json", examples, module_key=MODULE)
