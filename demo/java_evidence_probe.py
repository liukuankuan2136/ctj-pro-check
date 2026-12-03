"""运行演示自建的 Java CI 样本，保留被测 Git 提交的固定源码。"""

import os
from pathlib import Path
import subprocess
import tempfile

from init import git, write
from verify import java_executable


class JavaEvidenceProbe:
    def __init__(self):
        self.java = java_executable()
        self.javac = self.java.with_name("javac" + self.java.suffix)
        version = subprocess.run([str(self.java), "-version"], check=True, capture_output=True, text=True, encoding="utf-8")
        self.version = (version.stderr or version.stdout).splitlines()[0]

    def observe(self, repo, revision, sources, main_class, *arguments, libraries=()):
        with tempfile.TemporaryDirectory(prefix="procheck-java-ci-") as directory:
            root = Path(directory)
            targets = []
            for source in sources:
                filename = Path(source).name
                write(root, filename, git(repo, "show", f"{revision}:{source}"))
                targets.append(str(root / filename))
            subprocess.run([str(self.javac), "--release", "17", "-encoding", "UTF-8", "-proc:none",
                            "-d", str(root), *targets], check=True, capture_output=True)
            classpath = os.pathsep.join(map(str, (root, *libraries)))
            result = subprocess.run([str(self.java), "-cp", classpath, main_class, *arguments], check=True,
                                    capture_output=True)
        return result.stdout.decode("utf-8").splitlines()
