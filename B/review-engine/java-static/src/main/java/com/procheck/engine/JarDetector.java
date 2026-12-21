package com.procheck.engine;

import com.procheck.engine.Review.*;
import java.util.*;

final class JarDetector implements Detector {
    @Override public String id() { return "git.jar"; }

    @Override public Result scan(Input input) {
        Output out = new Output();
        List<?> allowed = (List<?>) input.parameters().getOrDefault("allowedPaths", List.of());
        for (String path : input.paths()) {
            if (!path.toLowerCase(Locale.ROOT).endsWith(".jar")) continue;
            if (allowed.contains(path)) {
                out.mark(path, "NOT_TRIGGERED", "命中仓库相对路径例外");
                continue;
            }
            var change = input.changes().stream().filter(c -> path.equals(c.path())).findFirst();
            boolean present = input.git().paths(input.git().head()).contains(path);
            boolean introduced = change.isPresent() && Set.of("ADDED", "REPLACED", "RENAMED", "MODIFIED").contains(change.get().kind());
            if (!present || (!introduced && !input.followUpPaths().contains(path))) {
                out.compare(path, List.of(), List.of());
                continue;
            }
            String kind = change.map(Change::kind).orElse("PRESENT");
            if (kind.equals("MODIFIED")) kind = "REPLACED";
            if (kind.equals("RENAMED")) kind = "ADDED";
            String commit = introduced ? input.git().commitForFile(path) : null;
            if (commit == null) commit = input.git().head();
            Evidence evidence = new Evidence(input.git().head(), path, null, null, path, null, null, null);
            Hit hit = new Hit("jar", "随仓库提交 JAR", path + " " + kind,
                    "从仓库移除该 JAR 并复扫。", List.of(evidence), List.of(), introduced ? input.git().commitForFile(path) : null,
                    null, Map.of("path", path, "changeType", kind, "commitSha", commit));
            out.compare(path, introduced ? List.of() : List.of(hit), List.of(hit));
        }
        return out.result();
    }
}
