"""以实际独立 Java 消费者消费合成发布物，验证二方库依赖隔离评审。"""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree
from zipfile import ZipFile

from init import commit, git, write
from maven_reactor_fixture import MavenProbe
from verify import DEV, REPO, require

RULE = "SS-06-02-12"
POM = "pom.xml"
LIB = "src/main/java/fixture/Library.java"
SERVICE = "src/main/resources/META-INF/services/fixture.Log"
BUNDLED = "src/main/java/fixture/Bundled.java"
COORDINATE = "fixture.reactor:library"
ENVIRONMENT = "controlled-library-consumer"
API = 'package fixture; public class Library { public static String greeting() { return "hello"; } }\n'
CONS = """
import fixture.Internal;
import fixture.Library;
import fixture.Log;
import java.util.ServiceLoader;

class Consumer {
    public static void main(String[] arguments) throws Exception {
        var backends = ServiceLoader.load(Log.class).stream().map(provider -> provider.type().getName()).sorted().toList();
        System.out.println(String.join(",", backends));
        System.out.println(Internal.version());
        System.out.println(Library.greeting());
        System.out.println(Library.class.getProtectionDomain().getCodeSource().getLocation().toURI());
    }
}
"""


def initialize(repo):
    repo.mkdir(parents=True)
    git(repo, "init", "-qb", "main")
    write(repo, POM, """<project><modelVersion>4.0.0</modelVersion>
    <groupId>fixture.reactor</groupId><artifactId>library</artifactId><version>1.0.0</version>
    <dependencies>
      <dependency><groupId>fixture</groupId><artifactId>log-api</artifactId><version>1</version></dependency>
      <dependency><groupId>fixture</groupId><artifactId>internal</artifactId><version>1</version><scope>provided</scope></dependency>
    </dependencies>
</project>
""")
    write(repo, LIB, API)
    base = commit(repo, "publish library without a logging provider", 30)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, BUNDLED, "package fixture; public class Bundled implements Log {}\n")
    write(repo, SERVICE, "fixture.Bundled\n")
    return base, commit(repo, "package a logging provider in public library", 31)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class ConsumerMatrix:
    def __init__(self, app):
        self.app = app
        self.maven = MavenProbe(app.directory)
        self.root = app.directory / "isolation-matrix"
        self.root.mkdir()
        self.log_api = self.jar("log-api", {"Log.java": "package fixture; public interface Log {}\n"})

    def jar(self, name, files, libraries=(), service=None):
        directory = self.root / name
        directory.mkdir()
        for relative, content in files.items():
            write(directory, relative, content)
        self.compile(directory, libraries)
        archive = directory / (name + ".jar")
        with ZipFile(archive, "w") as output:
            for compiled in sorted(directory.rglob("*.class")):
                output.write(compiled, compiled.relative_to(directory).as_posix())
            if service:
                output.writestr("META-INF/services/fixture.Log", service)
        return archive

    def compile(self, directory, libraries):
        cp = os.pathsep.join(str(item) for item in (*libraries, directory))
        result = subprocess.run([str(self.maven.probe.javac), "--release", "17", "-proc:none", "-cp", cp,
                                 "-d", str(directory), *(str(file) for file in sorted(directory.glob("*.java")))],
                                text=True, capture_output=True)
        require(result.returncode == 0, result.stderr)

    def collect(self, revision):
        from urllib.parse import unquote, urlparse
        from urllib.request import url2pathname

        repo = self.app.repo
        paths = git(repo, "ls-tree", "-r", "--name-only", revision).splitlines()
        service = git(repo, "show", f"{revision}:{SERVICE}") if SERVICE in paths else None
        sources = {Path(path).name: git(repo, "show", f"{revision}:{path}") for path in (LIB, BUNDLED) if path in paths}
        artifact = self.jar(revision, sources, (self.log_api,), service)
        release_digest = digest(artifact)
        reference = "ci://library-dependency/" + revision
        samples = []
        for label, version in (("First", "1"), ("Second", "2")):
            provider_name = "fixture." + label
            provider = self.jar(f"{revision}-backend-{label}", {label + ".java":
                                f"package fixture; public class {label} implements Log {{}}\n"}, (self.log_api,), provider_name)
            internal = self.jar(f"{revision}-internal-{version}", {"Internal.java":
                                 f'package fixture; public class Internal {{ public static String version() {{ return "{version}"; }} }}\n'})
            consumer = self.root / f"{revision}-consumer-{label}"
            consumer.mkdir()
            write(consumer, "Consumer.java", CONS)
            libraries = (artifact, self.log_api, provider, internal)
            self.compile(consumer, libraries)
            cp = os.pathsep.join(str(path) for path in (consumer, *libraries))
            executed = subprocess.run([str(self.maven.probe.java), "-cp", cp, "Consumer"], text=True, capture_output=True)
            require(executed.returncode == 0, executed.stderr)
            backends, loaded_version, behavior, artifact_uri = executed.stdout.splitlines()
            loaded = Path(url2pathname(unquote(urlparse(artifact_uri).path)))
            samples.append({"consumerCase": label, "isolated": True, "loadedLibrarySha256": digest(loaded),
                            "requestedBackend": provider_name, "loadedBackends": backends.split(","),
                            "requestedInternalVersion": version, "loadedInternalVersion": loaded_version,
                            "runtimeTraceComplete": True, "publicBehaviorPreserved": behavior == "hello",
                            "executionRef": reference + "/run/" + label})

        result = self.maven.model(repo, revision, "profiles:")
        published_pom = ElementTree.fromstring(git(repo, "show", f"{revision}:{POM}"))
        dependency_scope = {f"{entry.findtext('groupId')}:{entry.findtext('artifactId')}": entry.findtext("scope", "compile")
                            for entry in published_pom.findall("dependencies/dependency")}
        dependencies = [{"coordinate": entry["coordinate"], "scope": dependency_scope[entry["coordinate"]],
                         "kind": "LOG_API" if entry["coordinate"] == "fixture:log-api" else "INTERNAL",
                         "availableToConsumerByDefault": entry["coordinate"] == "fixture:log-api",
                         "evidenceRef": entry["declarationRef"]} for entry in result["modules"][0]["directDependencies"]]
        if service:
            dependencies.append({"coordinate": "fixture:bundled-backend", "scope": "packaged", "kind": "LOG_BACKEND",
                                 "availableToConsumerByDefault": True, "evidenceRef": reference + "/jar/" + SERVICE})
        inspected = subprocess.run([str(self.maven.probe.javac.with_name("javap" + self.maven.probe.javac.suffix)),
                                    "-public", "-classpath", str(artifact), "fixture.Library"], check=True,
                                   text=True, capture_output=True).stdout
        symbols = [line.strip().rstrip(";") for line in inspected.splitlines() if line.strip().endswith("();")]
        keep = ["public fixture.Library()", "public static java.lang.String greeting()"]
        verified = {"status": "VERIFIED", "verificationRef": reference + "/release-catalog"}
        return {"library": COORDINATE, "releaseArtifactRef": reference + "/library.jar", "releaseArtifactSha256": release_digest,
                "reviewRef": reference + "/review", "apiSurfaceRef": reference + "/javap", "effectiveGraphRef": result["effectiveModelRef"],
                "consumerReportRef": reference + "/run", "apiReviewComplete": True, "approvedApiSymbols": keep,
                "actualApiSymbols": symbols, "effectiveGraphComplete": result["dependenciesComplete"], "dependencies": dependencies,
                "maintainer": dict(verified, valueRef="fixture-maintainer"), "sourceRepository": dict(verified, valueRef="git:" + revision),
                "releaseChanges": dict(verified, valueRef="git:" + revision + "/release-diff"), "consumerCases": samples}


def verify_library_dependency(app, binding, preview, record_batch, examples=None):
    configured = [dict(binding(RULE, module="root"), parameters={"evidenceSubject": POM,
                       "evidenceTarget": COORDINATE, "evidenceEnvironment": ENVIRONMENT})]
    previous = app.snapshot()
    trial = preview(app, previous, configured)
    require(not trial["conflicts"] and trial["triggerableRuleCount"] == 1, trial)
    release = app.publish(previous, configured)
    matrix = ConsumerMatrix(app)

    def report(revision, material, expected=201, token=None, **override):
        evidence = {"ruleId": RULE, "ruleVersion": "1.7.0", "headSha": revision, "moduleKey": "root", "subjectPath": POM,
                    "environment": ENVIRONMENT, "sourceRef": material["reviewRef"],
                    "collectedAt": datetime.now(timezone.utc).isoformat(), "material": material, **override}
        options = {} if token is None else {"token": token}
        return app.call(REPO + "/evidence", method="POST", expected=expected, data=evidence, **options)

    def scan():
        return app.runtime(app.scan())

    def review(run):
        return run["evidenceReviews"][0]

    baseline = matrix.collect(app.base)
    observed = matrix.collect(app.head)
    require(all("fixture.Bundled" in sample["loadedBackends"] for sample in observed["consumerCases"]), observed)
    internal = next(row for row in baseline["dependencies"] if row["kind"] == "INTERNAL")
    other = [row for row in baseline["dependencies"] if row is not internal]
    inherited = dict(internal, scope="runtime", availableToConsumerByDefault=True)
    cases = (
        (dict(baseline, actualApiSymbols=[*baseline["actualApiSymbols"], "fixture.Library#internal()"]), "HIT"),
        (dict(baseline, dependencies=[*other, dict(inherited, scopeReview="UNJUSTIFIED")]), "HIT"),
        (dict(baseline, dependencies=[*other, dict(inherited, scopeReview="JUSTIFIED", scopeDecisionRef="review://runtime")]), "PASS"),
        (dict(baseline, maintainer=dict(baseline["maintainer"], status="UNVERIFIED")), "NOT_COVERED"),
        (dict(baseline, maintainer=dict(baseline["maintainer"], status="NOT_FOUND")), "HIT"),
        (dict(baseline, releaseArtifactSha256="0" * 64), "NOT_COVERED"),
    )
    for scenario, expected in cases:
        assessed = report(app.base, scenario, environment="isolated-assessment-cases")
        require(assessed["status"] == expected, assessed)
    report(app.head, observed, token=DEV, expected=403)
    report(app.head, observed, expected=400, ruleVersion="1.6.0")
    missing = scan()
    require(review(missing)["status"] == "NOT_COVERED" and not missing["newHits"], missing)
    old = report(app.base, baseline)
    evidence = report(app.head, observed)
    first = scan()
    require(first["snapshotId"] == release["snapshotId"] and first["createdFindingCount"] == 1
            and old["status"] == "PASS" and evidence["status"] == "HIT" and review(first)["status"] == "HIT", first)
    finding = first["newHits"][0]["findingId"]
    repeat = app.runtime(app.call(REPO + "/merge-requests/1/rescan", method="POST", expected=202))
    require(repeat["createdFindingCount"] == 0 and repeat["newHits"][0]["findingId"] == finding, repeat)

    git(app.repo, "rm", "--", SERVICE, BUNDLED)
    fixed = commit(app.repo, "remove bundled logging implementation", 32)
    actual = matrix.collect(fixed)
    wrong_environment = report(fixed, actual, environment="other-ci")
    incomplete = report(fixed, dict(actual, consumerCases=actual["consumerCases"][:1]))
    uncovered = scan()
    require(review(uncovered)["status"] == "NOT_COVERED" and app.call("/findings/" + finding)["status"] != "RESOLVED", uncovered)
    fixed_report = report(fixed, actual)
    repaired = scan()
    closed = app.call("/findings/" + finding)
    require(repaired["snapshotId"] == release["snapshotId"] and not repaired["newHits"] and fixed_report["status"] == "PASS"
            and review(repaired)["status"] == "PASS" and closed["status"] == "RESOLVED"
            and closed["resolvedRunId"] == repaired["runId"], (repaired, closed))
    record_batch(examples, "rule-executors-57-library-dependency.json", trial, first, repeat, repaired, [closed],
                 reports=[old, evidence, wrong_environment, incomplete, fixed_report], missingRecheckRun=uncovered["runId"])
    print(json.dumps({"libraryDependencyRunId": first["runId"], "snapshotId": first["snapshotId"], "baseSha": first["baseSha"],
                      "headSha": first["headSha"], "rescanRunId": repeat["runId"], "fixedRunId": repaired["runId"],
                      "fixedHeadSha": fixed, "resolvedCount": 1}))
