"""运行演示自建的 Java CI 样本，保留被测 Git 提交的固定源码。"""

import os
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile
import zipfile

from init import git, write
from verify import JAR, java_executable, require


@contextmanager
def demo_h2():
    with tempfile.TemporaryDirectory(prefix="procheck-h2-test-driver-") as directory:
        with zipfile.ZipFile(JAR) as artifact:
            names = [name for name in artifact.namelist()
                     if name.startswith("BOOT-INF/lib/h2-") and name.endswith(".jar")]
            require(len(names) == 1, names)
            jar = Path(directory) / Path(names[0]).name
            jar.write_bytes(artifact.read(names[0]))
        yield jar


class JavaEvidenceProbe:
    def __init__(self):
        self.java = java_executable()
        self.javac = self.java.with_name("javac" + self.java.suffix)
        version = subprocess.run([str(self.java), "-version"], check=True, capture_output=True, text=True, encoding="utf-8")
        self.version = (version.stderr or version.stdout).splitlines()[0]

    def observe(self, repo, revision, sources, main_class, *arguments, libraries=(), resources=()):
        with tempfile.TemporaryDirectory(prefix="procheck-java-ci-") as directory:
            root = Path(directory)
            targets = []
            for source in sources:
                filename = Path(source).name
                write(root, filename, git(repo, "show", f"{revision}:{source}"))
                targets.append(str(root / filename))
            for resource in resources:
                write(root, Path(resource).name, git(repo, "show", f"{revision}:{resource}"))
            classpath = os.pathsep.join(map(str, (root, *libraries)))
            subprocess.run([str(self.javac), "--release", "17", "-encoding", "UTF-8", "-proc:none",
                            "-cp", classpath, "-d", str(root), *targets], check=True, capture_output=True)
            result = subprocess.run([str(self.java), "-cp", classpath, main_class, *arguments], check=True,
                                    capture_output=True)
        return result.stdout.decode("utf-8").splitlines()
