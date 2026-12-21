"""固定错误码字典及异常日志场景，验收逐项评审。"""

from init import commit, git, write
from review_checklist_fixture import exercise
from songshan_error_review import ERROR_REVIEW_CHECKLISTS

CODES = "app-web/docs/error-codes.md"
ERROR_FLOW = "app-web/docs/error-flow.md"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, CODES, "# Error codes\n\nA0123 identifies a rejected order.\n")
    write(repo, ERROR_FLOW, "# Error flow\n\nValidation errors are reported to the caller.\n")
    base = commit(repo, "baseline error codes and failure handling", 25)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, CODES, "# Error codes\n\nA0123 identifies every error that occurs while placing an order.\n")
    write(repo, ERROR_FLOW, "# Error flow\n\nEvery rejection raises an alert.\n")
    return base, commit(repo, "change error and logging policies", 26)


def repair(repo):
    write(repo, CODES, "# Error codes\n\nA0123 identifies a rejected order. HTTP status is determined separately.\n")
    write(repo, ERROR_FLOW, "# Error flow\n\nExpected validation failures use the existing warning policy.\n")
    return commit(repo, "apply error and log review", 27)


def checklists(app, binding, preview, record_batch, examples=None):
    subjects = {rule: CODES if rule.startswith("SS-02-01") else ERROR_FLOW for rule in ERROR_REVIEW_CHECKLISTS}
    exercise(app, binding, preview, record_batch, ERROR_REVIEW_CHECKLISTS, subjects, repair,
             "rule-executors-18-error-review.json", examples)
