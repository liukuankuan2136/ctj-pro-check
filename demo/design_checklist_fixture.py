"""为设计与分层评审提供固定提交和可追踪的报告样例。"""

from init import commit, git, write
from review_checklist_fixture import exercise
from songshan_design_review import DESIGN_REVIEW_CHECKLISTS

DESIGN = "app-web/docs/order-design.md"
LAYERS = "app-web/docs/order-layers.md"


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, DESIGN, "# Order design\n\nActors and case list reviewed.\n")
    write(repo, LAYERS, "# Order layers\n\nModel and boundary notes.\n")
    base = commit(repo, "baseline design and layer contracts", 22)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, DESIGN, "# Order design\n\nActions include create, list, cancel, restore, approve and reject.\n")
    write(repo, LAYERS, "# Order layers\n\nCandidate maps the order object into the API response.\n")
    return base, commit(repo, "change design and layer contracts", 23)


def repair(repo):
    write(repo, DESIGN, "# Order design\n\nApproved scope, actors, transitions and alternative cases.\n")
    write(repo, LAYERS, "# Order layers\n\nResponse DTO omits persistence-only fields.\n")
    return commit(repo, "apply design review decisions", 24)


def checklists(app, binding, preview, record_batch, examples=None):
    subjects = {rule: DESIGN if rule.startswith("SS-07") else LAYERS for rule in DESIGN_REVIEW_CHECKLISTS}
    exercise(app, binding, preview, record_batch, DESIGN_REVIEW_CHECKLISTS, subjects, repair,
             "rule-executors-17-design-review.json", examples)
