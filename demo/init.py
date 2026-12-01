"""Create and repair an isolated Git fixture without running its build."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import zipfile

REMOTE = "https://gitlab.example.test/pro-check/demo-fixture.git"
CONTROLLER = "app-web/src/main/java/demo/web/VoucherController.java"
JAVA = "app-web/src/main/java/demo/web/VoucherService.java"
MAPPER = "ledger-mybatis/src/main/resources/VoucherMapper.xml"
API = "ledger-mybatis/src/main/java/demo/ledger/VoucherMapper.java"
JDBC = "ledger-jdbc/src/main/resources/VoucherMapper.xml"
POM = "app-web/pom.xml"
JAR = "app-web/libs/legacy.jar"
WRAPPER = ".mvn/wrapper/maven-wrapper.jar"
REPLACE_JAR = "app-web/libs/preexisting.jar"

BASE_CONTROLLER = """package demo.web;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;

@RequestMapping("/api/vouchers")
class VoucherController {
    @GetMapping("/previous.do")
    String previous() { return ""; }
}
"""
BAD_CONTROLLER = BASE_CONTROLLER.replace(
    '    @GetMapping("/previous.do")',
    '\n    @GetMapping("/previous.do")',
).replace(
    '\n}\n',
    '\n\n    @GetMapping("/list.do")\n    String list() { return ""; }\n}\n',
)
BASE_JAVA = """package demo.web;
import com.example.shared.DateUtils;

class VoucherService {
    void parse() {
        try { DateUtils.parse("2026-12-01"); }
        catch (IllegalArgumentException error) { System.err.println(error.getMessage()); }
    }
}
"""
BAD_JAVA = BASE_JAVA.replace("shared.DateUtils", "shared.internal.DateParser").replace(
    'DateUtils.parse(', 'DateParser.parse('
).replace("System.err.println(error.getMessage());", "/* 保留原流程 */ ;")
BASE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "https://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="demo.ledger.VoucherMapper">
    <select id="findOne" databaseId="example">SELECT 1</select>
</mapper>
"""
BASE_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>demo.fixture</groupId>
    <artifactId>app-web</artifactId>
    <version>1</version>
    <properties><managed.version>1.0</managed.version></properties>
    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>demo.policy</groupId><artifactId>managed-lib</artifactId>
                <version>${managed.version}</version>
            </dependency>
        </dependencies>
    </dependencyManagement>
    <dependencies>
        <dependency>
            <groupId>demo.policy</groupId><artifactId>managed-lib</artifactId>
        </dependency>
    </dependencies>
</project>
"""


def git(repo, *args, stage=0, author="demo-dev"):
    date = f"2026-12-01T01:{stage:02d}:00+00:00"
    env = {**os.environ, "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author}@example.test",
           "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author}@example.test",
           "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          env=env, encoding="utf-8").stdout.strip()


def write(repo, relative, text):
    target = repo / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)


def jar(marker):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        entry = zipfile.ZipInfo("META-INF/MANIFEST.MF", (2026, 12, 1, 0, 0, 0))
        archive.writestr(entry, f"Manifest-Version: 1.0\r\nFixture: {marker}\r\n\r\n")
    return output.getvalue()


def commit(repo, message, stage, author="demo-dev"):
    git(repo, "add", "-A")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-qm", message, stage=stage, author=author)
    return git(repo, "rev-parse", "HEAD")


def dependency(artifact, version):
    return f"""        <dependency>
            <groupId>demo.policy</groupId><artifactId>{artifact}</artifactId>
            <version>{version}</version>
        </dependency>
"""


def review_pom():
    additions = "".join(dependency(name, version) for name, version in [
        ("blocked-lib", "1"), ("approved-lib", "1.2"), ("unrecorded-lib", "2"),
        ("external-version", "${outside.version}"),
    ])
    return BASE_POM.replace("<managed.version>1.0", "<managed.version>2.0").replace(
        "    </dependencies>\n</project>", additions + "    </dependencies>\n</project>"
    )


def initialize(repo):
    if repo.exists() and any(repo.iterdir()):
        raise ValueError(f"样例目录已有文件，请选择新目录：{repo}")
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "remote", "add", "origin", REMOTE)
    write(repo, CONTROLLER, BASE_CONTROLLER)
    write(repo, JAVA, BASE_JAVA)
    write(repo, MAPPER, BASE_XML)
    write(repo, JDBC, BASE_XML)
    write(repo, API, "package demo.ledger;\npublic interface VoucherMapper { int findOne(); }\n")
    write(repo, POM, BASE_POM)
    write(repo, REPLACE_JAR, jar("preexisting"))
    write(repo, "shared-util/src/main/java/com/example/shared/DateUtils.java",
          'package com.example.shared;\npublic class DateUtils { public static String parse(String value) { return value.strip(); } }\n')
    write(repo, "shared-util/src/main/java/com/example/shared/internal/DateParser.java",
          'package com.example.shared.internal;\npublic class DateParser { public static String parse(String value) { return value.strip(); } }\n')
    base = commit(repo, "Fixture baseline", 0)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, CONTROLLER, BAD_CONTROLLER)
    write(repo, JAVA, BAD_JAVA)
    write(repo, MAPPER, BASE_XML.replace('id="findOne"', 'id="findOneTypo"'))
    write(repo, JDBC, BASE_XML.replace('id="findOne"', 'id="jdbcOnly"'))
    write(repo, POM, review_pom())
    write(repo, JAR, jar("legacy"))
    write(repo, WRAPPER, jar("wrapper"))
    commit(repo, "Introduce review findings", 1)
    write(repo, "README.md", "# Synthetic repository for Pro Check\n")
    return base, commit(repo, "Unrelated documentation from another author", 2, "demo-other")


def fix(repo):
    if git(repo, "branch", "--show-current") != "demo/review" or git(repo, "status", "--porcelain"):
        raise ValueError("复验脚本要求 demo/review 分支及干净工作区")
    before = {CONTROLLER: BAD_CONTROLLER, JAVA: BAD_JAVA,
              MAPPER: BASE_XML.replace('id="findOne"', 'id="findOneTypo"'), POM: review_pom(),
              JAR: jar("legacy")}
    for path, expected in before.items():
        wanted = expected.encode("utf-8") if isinstance(expected, str) else expected
        target = repo / path
        if not target.is_file() or target.read_bytes() != wanted:
            raise ValueError(f"样例内容已修改，请手工复验：{path}")
    write(repo, CONTROLLER, BAD_CONTROLLER.replace("/list.do", "/list"))
    write(repo, JAVA, BASE_JAVA)
    write(repo, MAPPER, BASE_XML)
    write(repo, POM, review_pom().replace(dependency("blocked-lib", "1"), ""))
    (repo / JAR).unlink()
    return commit(repo, "Repair six review findings", 3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args()
    repo = args.repo.resolve()
    try:
        base, head = (git(repo, "rev-parse", "main"), fix(repo)) if args.fix else initialize(repo)
    except (ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"repo={repo}\nbaseSha={base}\nheadSha={head}")
