"""Create the independent Songshan Git fixture and its repair commit."""
import argparse
from pathlib import Path

from init import REMOTE, commit, git, write

JAVA = "app-web/src/main/java/example/"
BRACES = JAVA + "Braces.java"
AMOUNT = JAVA + "Amount.java"
POOL = JAVA + "Pool.java"
FINALLY = JAVA + "FinallyCase.java"
EXTERNAL = JAVA + "ExternalAmount.java"
EXTERNAL_POOL = JAVA + "ExternalPool.java"
LOCAL_AMOUNT = JAVA + "LocalAmount.java"
LOCAL_POOL = JAVA + "LocalPool.java"
USER_TYPES = JAVA + "UserTypes.java"
MYSQL = "ledger-jdbc/src/main/resources/schema.sql"

BASE = {
    BRACES: """package example;
class Braces {
    void old(boolean condition) {
        if (condition) work();
    }
    void work() { }
}
""",
    AMOUNT: """package example;
import java.math.BigDecimal;
class Amount {
    BigDecimal old() {
        return new BigDecimal(0.5d);
    }
}
""",
    POOL: """package example;
import java.util.concurrent.Executors;
class Pool {
    Object old() {
        return Executors.newSingleThreadExecutor();
    }
}
""",
    FINALLY: """package example;
class FinallyCase {
    int old() {
        try {
            return 1;
        } finally {
            return 2;
        }
    }
}
""",
    MYSQL: "CREATE TABLE audit_item (id INTEGER PRIMARY KEY);\n",
}

DEVELOPER = {
    BRACES: BASE[BRACES].replace(
        "    void work() { }",
        """    void review(boolean first, boolean second) {
        // if (this is a comment) work();
        if (first) {
            if (second) {
                work();
            }
        } else if (second) work();
        else {
            work();
        }
    }

    void work() { }""").replace("    void old", "\n    void old"),
    AMOUNT: BASE[AMOUNT].replace("    BigDecimal old", "\n    BigDecimal old").removesuffix("}\n") + """
    BigDecimal review(Double supplied) {
        var stringValue = new BigDecimal("0.1");
        var valueOf = BigDecimal.valueOf(0.1);
        var whole = new BigDecimal(123);
        var cast = new BigDecimal((int) 0.1d);
        return new BigDecimal(supplied);
    }
}
""",
    EXTERNAL: """package example;
import java.math.BigDecimal;
import absent.Supply;
class ExternalAmount {
    BigDecimal check(Supply supply) {
        return new BigDecimal(supply.amount());
    }
}
""",
    LOCAL_AMOUNT: """package example;
class LocalAmount {
    Object check() {
        return new UserTypes.BigDecimal(0.1d);
    }
}
""",
    USER_TYPES: """package example;
class UserTypes {
    static class BigDecimal {
        BigDecimal(double value) { }
    }
    static class Executors {
        static Object newSingleThreadExecutor() {
            return new Object();
        }
    }
}
""",
}

SECOND = {
    POOL: BASE[POOL].replace("import java.util.concurrent.Executors;",
                            "import java.util.concurrent.Executors;\n"
                            "import static java.util.concurrent.Executors.newSingleThreadExecutor;")
    .replace("    Object old", "\n    Object old").removesuffix("}\n") + """
    Object review() {
        return newSingleThreadExecutor();
    }
}
""",
    FINALLY: BASE[FINALLY].replace("    int old", "\n    int old").removesuffix("}\n") + """
    int review() {
        try {
            return 1;
        } finally {
            java.util.function.IntSupplier other = () -> { return 3; };
            class Local {
                int result() { return 4; }
            }
            return other.getAsInt() + new Local().result();
        }
    }

    int allowed() {
        try {
            return 3;
        } finally {
            System.out.println("finished");
        }
    }
}
""",
    EXTERNAL_POOL: """package example;
import absent.Executors;
class ExternalPool {
    Object check() {
        return Executors.newSingleThreadExecutor();
    }
}
""",
    LOCAL_POOL: """package example;
class LocalPool {
    Object check() {
        return UserTypes.Executors.newSingleThreadExecutor();
    }
}
""",
    MYSQL: BASE[MYSQL] + "CREATE INDEX idx_audit ON audit_item (id);\n",
    "notes.txt": "Sample Java rule review\n",
}

REPAIRED = {
    BRACES: DEVELOPER[BRACES].replace("} else if (second) work();\n        else {", "} else if (second) {\n"
                                                       "            work();\n        } else {"),
    AMOUNT: DEVELOPER[AMOUNT].replace("return new BigDecimal(supplied);", "return BigDecimal.valueOf(supplied);"),
    POOL: SECOND[POOL].replace("return newSingleThreadExecutor();",
        "return new java.util.concurrent.ThreadPoolExecutor(1, 1, 0L, java.util.concurrent.TimeUnit.MILLISECONDS,\n"
        "                new java.util.concurrent.ArrayBlockingQueue<>(8), new java.util.concurrent.ThreadPoolExecutor.AbortPolicy());"),
    FINALLY: SECOND[FINALLY].replace("            return other.getAsInt() + new Local().result();",
                                     "            System.out.println(other.getAsInt() + new Local().result());"),
}


def initialize(repo):
    if repo.exists() and any(repo.iterdir()):
        raise ValueError(f"样例目录已有文件：{repo}")
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "remote", "add", "origin", REMOTE)
    for path, contents in BASE.items():
        write(repo, path, contents)
    base = commit(repo, "Songshan baseline with four existing occurrences", 10)
    git(repo, "switch", "-qc", "demo/review")
    for path, contents in DEVELOPER.items():
        write(repo, path, contents)
    commit(repo, "Introduce brace and decimal findings", 11)
    for path, contents in SECOND.items():
        write(repo, path, contents)
    return base, commit(repo, "Introduce pool and finally findings", 12, "demo-dev-second")


def repair(repo):
    assert git(repo, "branch", "--show-current") == "demo/review" and not git(repo, "status", "--porcelain")
    for path, contents in REPAIRED.items():
        assert (repo / path).read_text(encoding="utf-8") == (DEVELOPER | SECOND)[path], path
        write(repo, path, contents)
    return commit(repo, "Repair four Songshan findings", 13)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args()
    repo = args.repo.resolve()
    base, head = (git(repo, "rev-parse", "main"), repair(repo)) if args.fix else initialize(repo)
    print(f"repo={repo}\nbaseSha={base}\nheadSha={head}")
