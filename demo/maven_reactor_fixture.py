"""以固定 Git POM 和实际离线 Maven 模型验收跨子项目依赖版本。"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from init import commit, git, write
from java_evidence_probe import JavaEvidenceProbe
from verify import Cloud, DEV, REPO, require

RULE = "SS-06-02-07"
ROOT = "pom.xml"
LEFT, RIGHT, FEATURE = ("ledger-mybatis/a/pom.xml", "ledger-jdbc/b/pom.xml", "shared-util/feature/pom.xml")
VERSIONED = "fixture.libs:shared-api"
ENVIRONMENT = "controlled-maven-model"
DEFAULT = "profiles:"


def dependency(version=None, artifact="shared-api", group="fixture.libs", extra=""):
    numbered = f"<version>{version}</version>" if version else ""
    return f"<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId>{numbered}{extra}</dependency>"


def profile(name, contents):
    return f"<profile><id>{name}</id>{contents}</profile>"


def project(artifact, body, group="fixture.reactor", version="1"):
    coordinates = f"<groupId>{group}</groupId>" if group else ""
    coordinates += f"<artifactId>{artifact}</artifactId>"
    coordinates += f"<version>{version}</version>" if version else ""
    return ('<project xmlns="http://maven.apache.org/POM/4.0.0">\n<modelVersion>4.0.0</modelVersion>\n'
            + coordinates + "\n" + body + "\n</project>\n")


def child(artifact, version=None, external=None):
    parent_group, parent_artifact = ("fixture.external", "shared-parent") if external else ("fixture.reactor", "review-root")
    relative = "<relativePath/>" if external else "<relativePath>../../pom.xml</relativePath>"
    parent = (f"<parent><groupId>{parent_group}</groupId><artifactId>{parent_artifact}</artifactId>"
              f"<version>{external or '1'}</version>{relative}</parent>")
    blue = profile("blue", f"<dependencies>{dependency('2.0')}</dependencies>")
    green = profile("green", f"<dependencies>{dependency('3.0')}</dependencies>")
    return project(artifact, f"{parent}\n<dependencies>{dependency(version)}</dependencies>\n<profiles>{blue}{green}</profiles>",
                   group=None, version=None)


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    blue = profile("blue", "<modules><module>shared-util/feature</module></modules>")
    management = f"<dependencyManagement><dependencies>{dependency('${shared.version}')}</dependencies></dependencyManagement>"
    root_body = ("<packaging>pom</packaging>\n<modules><module>ledger-mybatis/a</module><module>ledger-jdbc/b</module></modules>\n"
                 f"<properties><shared.version>1.0</shared.version></properties>\n{management}\n<profiles>{blue}</profiles>")
    write(repo, ROOT, project("review-root", root_body))
    write(repo, LEFT, child("a"))
    write(repo, RIGHT, child("b"))
    write(repo, FEATURE, project("feature", f"<dependencies>{dependency('2.0')}</dependencies>"))
    for version in ("1.0", "1.1"):
        managed = f"<dependencyManagement><dependencies>{dependency(version)}</dependencies></dependencyManagement>"
        write(repo, f"fixture-models/shared-bom-{version}.xml",
              project("shared-bom", "<packaging>pom</packaging>" + managed, "fixture.external", version))
        imported = dependency(version, "shared-bom", "fixture.external", "<type>pom</type><scope>import</scope>")
        parent_body = f"<packaging>pom</packaging><dependencyManagement><dependencies>{imported}</dependencies></dependencyManagement>"
        write(repo, f"fixture-models/shared-parent-{version}.xml", project("shared-parent", parent_body, "fixture.external", version))
    base = commit(repo, "baseline reactor with consistent profiles", 16)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, RIGHT, child("b", version="1.1"))
    return base, commit(repo, "local child introduces one inconsistent effective version", 17)


def initialize_existing(repo):
    _, base = initialize(repo)
    git(repo, "update-ref", "refs/heads/main", base)
    write(repo, RIGHT, child("b", version="1.1") + "<!-- retained conflict -->\n")
    return base, commit(repo, "retain a conflict already in target branch", 20)


class MavenProbe:
    def __init__(self, directory):
        command = shutil.which("mvn.cmd" if os.name == "nt" else "mvn")
        require(command, "Maven 3 is required to collect the synthetic effective-model evidence")
        version = subprocess.run([command, "-v"], check=True, capture_output=True, text=True, errors="replace").stdout
        version = re.sub(r"\x1b\[[0-9;]*m", "", version)
        self.version = re.search(r"^Apache Maven (3\.[^ ]+) ", version, re.M).group(1)
        home = Path(re.search(r"^Maven home: (.*)$", version, re.M).group(1).strip()).resolve()
        self.probe = JavaEvidenceProbe()
        self.classes = directory / "effective-model-classes"
        self.classes.mkdir()
        self.classpath = os.pathsep.join((str(self.classes), str(home / "lib" / "*")))
        source = Path(__file__).parent / "fixtures/MavenEffectiveModelProbe.java"
        subprocess.run([str(self.probe.javac), "--release", "17", "-encoding", "UTF-8", "-proc:none",
                        "-cp", self.classpath, "-d", str(self.classes), str(source)], check=True, capture_output=True)

    def model(self, repo, revision, target):
        with TemporaryDirectory(prefix="procheck-maven-model-") as directory:
            root = Path(directory).resolve()
            for file in git(repo, "ls-tree", "-r", "--name-only", revision).splitlines():
                if file == ROOT or file.endswith("/pom.xml") or file.startswith("fixture-models/"):
                    write(root, file, git(repo, "show", f"{revision}:{file}"))
            result = subprocess.run([str(self.probe.java), "-cp", self.classpath, "example.MavenEffectiveModelProbe", str(root),
                                     target.removeprefix(DEFAULT)], capture_output=True, text=True, encoding="utf-8")
            require(result.returncode == 0, result.stderr)
        modules = {}
        activated = set()
        reference = f"ci://reactor-model/{revision}/{target}"
        for current in result.stdout.splitlines():
            kind, path, *fields = current.split("|")
            if kind == "MODULE":
                ids = fields[0].split(",") if fields[0] else []
                activated.update(ids)
                modules[path] = {"pomPath": path, "directDependencies": [], "activeProfileIds": ids}
            else:
                coordinate, version, dep_type, classifier = fields
                require(kind == "DEPENDENCY", current)
                modules[path]["directDependencies"].append({"coordinate": coordinate, "version": version, "type": dep_type,
                                                             "classifier": classifier, "declarationRef": reference + "/" + path})
        require(sorted(activated) == ([target.removeprefix(DEFAULT)] if target != DEFAULT else []), (target, activated))
        return {"reactorComplete": True, "dependenciesComplete": True, "effectiveModelRef": reference,
                "activationRef": reference + "/activeProfiles", "activeProfileIds": sorted(activated), "modules": list(modules.values())}


def verify_reactor(app, binding, preview, record_batch, examples=None):
    probe = MavenProbe(app.directory)

    def bind(target=DEFAULT, subject=ROOT):
        return dict(binding(RULE, module="root"), parameters={"evidenceSubject": subject,
                    "evidenceTarget": target, "evidenceEnvironment": ENVIRONMENT})

    def scan():
        return app.runtime(app.scan())

    def row(run):
        return next(review for review in run["evidenceReviews"] if review["ruleId"] == RULE)

    base_models = {target: probe.model(app.repo, app.base, target) for target in (DEFAULT, "profiles:blue", "profiles:green")}

    def material(revision, target=DEFAULT):
        return {"jobId": "fixed-reactor-" + revision[:12], "mavenVersion": probe.version, "reactorPom": ROOT,
                "buildTarget": target, "baseline": base_models[target], "current": probe.model(app.repo, revision, target)}

    def submit(revision, report, expected=201, token=None, **changes):
        now = datetime.now(timezone.utc)
        request = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "comparisonBaseSha": app.base,
                   "moduleKey": "root", "subjectPath": ROOT, "environment": ENVIRONMENT,
                   "sourceRef": report["current"]["effectiveModelRef"], "collectedAt": now.isoformat(),
                   "validUntil": (now + timedelta(hours=2)).isoformat(), "material": report, **changes}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", data=request, expected=expected, **options)

    for invalid in (bind("profiles:green,blue"), bind(subject="build.xml")):
        trial = preview(app, app.snapshot(), [invalid])
        require(trial["conflicts"], trial)
    checked = []
    for target in ("profiles:blue", "profiles:green"):
        current = app.snapshot()
        app.publish(current, [bind(target)])
        report = material(app.head, target)
        checked.append(submit(app.head, report))
        require(checked[-1]["status"] == "PASS", checked[-1])
        satisfied = scan()
        require(row(satisfied)["status"] == "PASS" and not satisfied["rawHits"], satisfied)
        require((FEATURE in [m["pomPath"] for m in report["current"]["modules"]]) == target.endswith("blue"), report)

    current = app.snapshot()
    trial = preview(app, current, [bind()])
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(current, [bind()])
    first = scan()
    require(first["createdFindingCount"] == 1 and first["snapshotId"] == release["snapshotId"] and first["status"] == "COMPLETE", first)
    require(row(first)["scopeProof"] == "SOURCE_MODEL" and row(first)["status"] == "NOT_COVERED", first)
    initial = first["newHits"][0]
    finding = initial["findingId"]
    require({ROOT, LEFT, RIGHT} <= {e["path"] for e in initial["evidence"]}, initial)
    actual = material(app.head)
    attached = submit(app.head, actual)
    require(attached["status"] == "HIT" and attached["assessmentFacts"]["effectiveCoordinates"] == [VERSIONED], attached)
    require({"1.0", "1.1"} == {use["version"] for use in attached["assessmentFacts"]["effectiveDependencies"]}, attached)
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and len(repeat["rawHits"]) == 1
            and repeat["newHits"][0]["findingId"] == finding and row(repeat)["status"] == "HIT", repeat)

    write(app.repo, RIGHT, child("b", external="1.1"))
    external = commit(app.repo, "retain existing conflict through external parent and BOM", 18)
    incomplete = scan()
    require(incomplete["status"] == "PARTIAL" and row(incomplete)["status"] == "NOT_COVERED" and not incomplete["rawHits"], incomplete)
    actual = material(external)
    submit(external, actual, expected=400, ruleVersion="1.6.0")
    submit(external, actual, expected=403, token=DEV)
    submit(external, dict(actual, current=dict(actual["current"], activeProfileIds=["blue"])), expected=400)
    wrong_commit = submit(external, actual, comparisonBaseSha="0" * 40)
    wrong_environment = submit(external, actual, environment="other-environment")
    wrong_scope = submit(external, dict(actual, current=dict(actual["current"], modules=actual["current"]["modules"][:1])))
    no_scope = scan()
    require(row(no_scope)["status"] == "NOT_COVERED" and not no_scope["newHits"], no_scope)
    require(wrong_commit["evidenceId"] not in row(no_scope)["headEvidenceIds"]
            and wrong_environment["evidenceId"] not in row(no_scope)["headEvidenceIds"], no_scope)
    partial = submit(external, dict(actual, baseline=dict(actual["baseline"], dependenciesComplete=False)))
    partial_run = scan()
    require(row(partial_run)["status"] == "HIT" and not partial_run["newHits"] and partial_run["status"] == "PARTIAL", partial_run)
    effective = submit(external, actual)
    covered = scan()
    require(covered["createdFindingCount"] == 0 and len(covered["rawHits"]) == 1
            and covered["newHits"][0]["findingId"] == finding and row(covered)["scopeProof"] == "EFFECTIVE_MODEL", covered)

    write(app.repo, RIGHT, child("b", external="1.0"))
    fixed = commit(app.repo, "unify effective versions in external BOM and local management", 19)
    without = scan()
    require(row(without)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", without)
    repaired_model = material(fixed)
    expired_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    expired = submit(fixed, repaired_model, collectedAt=(expired_at - timedelta(minutes=5)).isoformat(), validUntil=expired_at.isoformat())
    unverified = scan()
    require(row(unverified)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", unverified)
    report = submit(fixed, repaired_model)
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == release["snapshotId"] and row(repaired)["scopeProof"] == "EFFECTIVE_MODEL"
            and row(repaired)["status"] == "PASS" and not repaired["newHits"] and closed["status"] == "RESOLVED"
            and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))

    # 用独立的审查实例固定另一基准，其中已经存在同一跨模块冲突。
    with TemporaryDirectory(prefix="procheck-maven-stored-") as directory:
        stored_app = Cloud(Path(directory), initializer=initialize_existing)
        try:
            stored_app.start()
            stored_app.publish(stored_app.snapshot(), [bind()])
            old_report = {"jobId": "existing-reactor-conflict", "mavenVersion": probe.version, "reactorPom": ROOT,
                          "buildTarget": DEFAULT, "baseline": probe.model(stored_app.repo, stored_app.base, DEFAULT),
                          "current": probe.model(stored_app.repo, stored_app.head, DEFAULT)}
            now = datetime.now(timezone.utc)
            old = stored_app.call(REPO + "/evidence", method="POST", expected=201, data={
                "ruleId": RULE, "ruleVersion": "1.7.0", "moduleKey": "root", "subjectPath": ROOT,
                "headSha": stored_app.head, "comparisonBaseSha": stored_app.base, "environment": ENVIRONMENT,
                "sourceRef": old_report["current"]["effectiveModelRef"], "collectedAt": now.isoformat(),
                "validUntil": (now + timedelta(hours=2)).isoformat(), "material": old_report})
            stored = stored_app.runtime(stored_app.scan())
            require(stored["baseSha"] == stored_app.base and stored["createdFindingCount"] == 0 and not stored["newHits"]
                    and len(stored["rawHits"]) == 1 and not old["assessmentFacts"]["newViolation"], stored)
        finally:
            stored_app.stop()
    record_batch(examples, "rule-executors-54-maven-reactor.json", trial, first, repeat, repaired, [closed],
                 reports=[*checked, attached, wrong_commit, wrong_environment, wrong_scope, partial, effective, expired, report, old],
                 externalRun=covered["runId"], missingEvidenceRun=without["runId"], expiredEvidenceRun=unverified["runId"],
                 storedConflictRun={key: stored[key] for key in ("runId", "baseSha", "headSha", "newHits", "rawHits")})
    print(json.dumps({"mavenReactorRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
