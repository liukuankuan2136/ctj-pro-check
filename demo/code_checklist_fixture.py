"""验收代码行为、阅读边界和模板的人工评审。"""

from init import commit, git, write
from review_checklist_fixture import exercise
from songshan_code_review import CODE_REVIEW_CHECKLISTS

SOURCE = "app-web/src/main/java/example/ReviewCode.java"
TEMPLATE = "app-web/src/main/resources/templates/review.ftl"

BASE = """package example;
class ReviewCode {
    boolean available() {
        return true;
    }
}
"""
CANDIDATE = BASE.replace("boolean available()", "boolean available(boolean enabled)")
FIXED = CANDIDATE.replace("return true;", "return enabled;")


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, SOURCE, BASE)
    write(repo, TEMPLATE, "<p>Order</p>\n")
    base = commit(repo, "baseline source and template for manual review", 13)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, SOURCE, CANDIDATE)
    write(repo, TEMPLATE, "<p><#if branch>Order</#if></p>\n")
    return base, commit(repo, "change source and template for manual review", 14)


def repair(repo):
    write(repo, SOURCE, FIXED)
    write(repo, TEMPLATE, "<p>Order details</p>\n")
    return commit(repo, "apply source and template review", 15)


def checklists(app, binding, preview, record_batch, examples=None):
    subjects = {rule: TEMPLATE if rule == "SS-01-11-06" else SOURCE for rule in CODE_REVIEW_CHECKLISTS}
    exercise(app, binding, preview, record_batch, CODE_REVIEW_CHECKLISTS, subjects, repair,
             "rule-executors-14-code-review.json", examples)
