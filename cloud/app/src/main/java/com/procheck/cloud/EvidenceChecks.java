package com.procheck.cloud;

import java.util.List;
import java.util.Map;
import static com.procheck.cloud.Values.str;

/** 按已登记的规则口径解释结构化材料。 */
final class EvidenceChecks {
    record Verdict(String status, String reason, boolean needsAdmin, Map<String, Object> facts) {
        Verdict(String status, String reason) { this(status, reason, false); }
        Verdict(String status, String reason, boolean needsAdmin) { this(status, reason, needsAdmin, Map.of()); }
    }

    @FunctionalInterface
    interface Check {
        Verdict assess(Map<String, Object> material);
    }

    enum ProofPolicy { INDEPENDENT, COMPLETE_MODEL }

    record Profile(String kind, String submitRole, String targetField, boolean paired, String sharedHitPrefix,
                   ProofPolicy proofPolicy, Check check) {
        Profile(String kind, String submitRole, String targetField, Check check) {
            this(kind, submitRole, targetField, false, check);
        }

        Profile(String kind, String submitRole, String targetField, boolean paired, Check check) {
            this(kind, submitRole, targetField, paired, null, check);
        }

        Profile(String kind, String submitRole, String targetField, boolean paired, String sharedHitPrefix, Check check) {
            this(kind, submitRole, targetField, paired, sharedHitPrefix, ProofPolicy.INDEPENDENT, check);
        }

        String scopedHitKey(Object target) {
            return sharedHitPrefix == null ? null : sharedHitPrefix + target;
        }
    }

    private static final Map<String, Profile> PROFILES = Map.ofEntries(
            Map.entry("effective-editor-format@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT",
                    "editorProfile", EditorFormatEvidence::assess)),
            Map.entry("ci-isolation@1", new Profile("TEST", "EVIDENCE_CI", "testCase", EvidenceChecks::testIsolation)),
            Map.entry("ci-test-automation@1", new Profile("TEST", "EVIDENCE_CI", "testCase", false,
                    "unit-test-automation:", CiEvidence::nonInteractive)),
            Map.entry("ci-repeatability@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CiEvidence::repeatability)),
            Map.entry("ci-core-increment@1", new Profile("TEST", "EVIDENCE_CI", "testCase", true, CiEvidence::coreIncrement)),
            Map.entry("ci-db-preparation@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CiEvidence::databasePreparation)),
            Map.entry("ci-db-cleanup@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CiEvidence::databaseCleanup)),
            Map.entry("calendar-year-length@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CalendarEvidence::yearLength)),
            Map.entry("calendar-leap-day@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CalendarEvidence::leapDay)),
            Map.entry("map-null-contract@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CollectionEvidence::mapNulls)),
            Map.entry("collection-order-contract@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CollectionEvidence::order)),
            Map.entry("collector-null-values@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CollectionEvidence::collectorNullValues)),
            Map.entry("sublist-parent-changes@1", new Profile("TEST", "EVIDENCE_CI", "testCase", CollectionEvidence::sublistChanges)),
            Map.entry("serialization-compatibility@1", new Profile("TEST", "EVIDENCE_CI", "testCase", ObjectContractEvidence::serialization)),
            Map.entry("object-copy-contract@1", new Profile("TEST", "EVIDENCE_CI", "testCase", ObjectContractEvidence::copy)),
            Map.entry("success-response-code@1", new Profile("TEST", "EVIDENCE_CI", "testCase", SuccessCodeEvidence::verify)),
            Map.entry("user-error-presentation@1", new Profile("TEST", "EVIDENCE_CI", "testCase", ErrorDeliveryEvidence::userTip)),
            Map.entry("dependency-error-mapping@1", new Profile("TEST", "EVIDENCE_CI", "testCase", ErrorDeliveryEvidence::dependency)),
            Map.entry("caught-transaction-result@1", new Profile("TEST", "EVIDENCE_CI", "testCase", TransactionResultEvidence::verify)),
            Map.entry("effective-log-retention@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "logScope", LoggingEvidence::retention)),
            Map.entry("sensitive-log-retention@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "logScope", LoggingEvidence::sensitiveOperationRetention)),
            Map.entry("effective-log-file-names@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "logScope", LoggingEvidence::extensionFileNames)),
            Map.entry("effective-log-duplicates@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "logScope", LoggingEvidence::repeatedEvent)),
            Map.entry("production-log-volume@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "logScope", LoggingEvidence::productionVolume)),
            Map.entry("mysql-table-scale@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::tableScale)),
            Map.entry("mysql-index-prefix@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::varcharPrefix)),
            Map.entry("mysql-sort-order@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::sortOrder)),
            Map.entry("mysql-covering-index@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::coveringIndex)),
            Map.entry("mysql-composite-order@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::compositeOrder)),
            Map.entry("mysql-access-level@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "databaseScope", MysqlPlanEvidence::accessLevel)),
            Map.entry("mysql-distinct-nulls@1", new Profile("TEST", "EVIDENCE_CI", "testCase", MysqlQueryEvidence::distinctNulls)),
            Map.entry("mysql-nullable-sum@1", new Profile("TEST", "EVIDENCE_CI", "testCase", MysqlQueryEvidence::nullableSum)),
            Map.entry("mysql-zero-pagination@1", new Profile("TEST", "EVIDENCE_CI", "testCase", MysqlQueryEvidence::zeroPagination)),
            Map.entry("orm-update-time@1", new Profile("TEST", "EVIDENCE_CI", "testCase", OrmUpdateEvidence::updateTime)),
            Map.entry("orm-partial-update@1", new Profile("TEST", "EVIDENCE_CI", "testCase", OrmUpdateEvidence::partialUpdate)),
            Map.entry("ci-coverage@1", new Profile("TEST", "EVIDENCE_CI", "coverageScope", OperationalEvidence::coverage)),
            Map.entry("unit-test-handoff@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "releaseGate", OperationalEvidence::unitTestHandoff)),
            Map.entry("effective-heap-dump@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "instance", OperationalEvidence::heapDump)),
            Map.entry("maven-release-lock@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "buildTarget", MavenEvidence::releaseLock)),
            Map.entry("maven-resolution@1", new Profile("TEST", "EVIDENCE_CI", "buildTarget", true, MavenEvidence::resolution)),
            Map.entry("maven-library-release@1", new Profile("TEST", "EVIDENCE_CI", "releaseTarget", true, MavenLibraryReleaseEvidence::assess)),
            Map.entry("library-dependency-compatibility@1", new Profile("REVIEW", "REVIEWER", "library", LibraryDependencyCompatibilityEvidence::assess)),
            Map.entry("platform-dependency-selection@1", new Profile("REVIEW", "REVIEWER", "buildTarget", true, PlatformDependencyEvidence::assess)),
            Map.entry("http-routing-contract@1", new Profile("REVIEW", "REVIEWER", "routingScope", true, HttpRoutingEvidence::assess)),
            Map.entry("request-input-validation@1", new Profile("TEST", "EVIDENCE_CI", "testCase", true, RequestContractEvidence::inputValidation)),
            Map.entry("request-replay-boundary@1", new Profile("TEST", "EVIDENCE_CI", "testCase", true, RequestContractEvidence::duplicateRequests)),
            Map.entry("api-enum-compatibility@1", new Profile("TEST", "EVIDENCE_CI", "apiMethod", true,
                    com.procheck.engine.JavaApiEnumReturn.HIT_PREFIX, ApiEnumCompatibilityEvidence::assess)),
            Map.entry("maven-reactor-versions@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "buildTarget", true,
                    com.procheck.engine.MavenReactorScope.HIT_PREFIX, ProofPolicy.COMPLETE_MODEL, MavenReactorEvidence::assess)),
            Map.entry("effective-heap@1", new Profile("ENVIRONMENT", "EVIDENCE_ENVIRONMENT", "instance", EvidenceChecks::effectiveHeap)),
            Map.entry("storage-decision@1", new Profile("REVIEW", "REVIEWER", "designScope", EvidenceChecks::storageReview)),
            Map.entry("architecture-layers@1", new Profile("REVIEW", "REVIEWER", "architectureScope", LayerDirectionEvidence::evaluate)),
            Map.entry("package-vocabulary@1", new Profile("REVIEW", "REVIEWER", "packageScope", EvidenceChecks::packageVocabulary)));

    private EvidenceChecks() {}

    static Profile find(Map<String, Object> definition) {
        String id = str(definition, "evidenceProfile");
        if ("review-checklist@1".equals(id)) {
            return ReviewChecklistEvidence.profile(definition);
        }
        return id == null ? null : PROFILES.get(id);
    }

    private static Verdict testIsolation(Map<String, Object> m) {
        for (String key : List.of("testCase", "jobId", "artifact", "frameworkVersion", "scenario", "inputBoundary", "assertion")) {
            text(m, key);
        }
        boolean isolated = flag(m, "isolatedPassed");
        boolean randomized = flag(m, "randomizedPassed");
        boolean suite = flag(m, "suitePassed");
        if (!suite) {
            return new Verdict("NOT_COVERED", "基准批次未通过，材料无法区分用例耦合与其他失败");
        }
        return isolated && randomized ? new Verdict("PASS", "该用例独立、随机顺序及整批执行均通过")
                : new Verdict("HIT", "整批通过，但同一用例独立或随机顺序执行失败");
    }

    private static Verdict effectiveHeap(Map<String, Object> m) {
        for (String key : List.of("instance", "jvmVersion", "observationMethod", "sampleScope")) {
            text(m, key);
        }
        if (!"LIVE_JVM".equals(m.get("observationMethod"))) {
            return new Verdict("NOT_COVERED", "需要目标环境实际 JVM 的生效堆参数");
        }
        long start = positiveInteger(m, "effectiveInitialBytes");
        long max = positiveInteger(m, "effectiveMaxBytes");
        return start == max ? new Verdict("PASS", "实际 JVM 初始堆和最大堆相等")
                : new Verdict("HIT", "实际 JVM 初始堆和最大堆不同：" + start + " / " + max + " 字节");
    }

    private static Verdict storageReview(Map<String, Object> m) {
        for (String key : List.of("designRef", "decisionRef", "reason")) {
            text(m, key);
        }
        strings(m, "participants", false);
        strings(m, "risks", true);
        strings(m, "openItems", true);
        String decision = text(m, "decision");
        return switch (decision) {
            case "APPROVED" -> new Verdict("PASS", "当前存储设计有明确评审通过记录");
            case "CHANGES_REQUIRED" -> new Verdict("HIT", "当前存储设计的评审要求修改：" + m.get("reason"));
            case "PENDING" -> new Verdict("NOT_COVERED", "存储设计的评审结论待确认");
            default -> throw Problem.bad("无效的存储设计评审结论");
        };
    }

    private static Verdict packageVocabulary(Map<String, Object> m) {
        for (String key : List.of("reviewedPackage", "policyRef", "decisionRef", "reason")) {
            text(m, key);
        }
        strings(m, "approvedTerms", true);
        return switch (text(m, "decision")) {
            case "APPROVED" -> new Verdict("PASS", "包名的英语单词、单数形式和批准术语已评审");
            case "CHANGES_REQUIRED" -> new Verdict("HIT", "包名词义或分段需要调整：" + m.get("reason"));
            case "PENDING" -> new Verdict("NOT_COVERED", "包名词义或团队术语仍待评审");
            default -> throw Problem.bad("无效的包名用词评审结论");
        };
    }

    static String text(Map<String, ?> data, String key) {
        if (data.get(key) instanceof String value && !value.isBlank() && value.length() <= 2048) {
            return value.strip();
        }
        throw Problem.bad("缺少或无效的证据字段 " + key);
    }

    private static void strings(Map<String, Object> data, String key, boolean mayBeEmpty) {
        if (data.get(key) instanceof List<?> values && (mayBeEmpty || !values.isEmpty())
                && values.size() <= 100 && values.stream().allMatch(item ->
                    item instanceof String value && !value.isBlank() && value.length() <= 2048)) {
            return;
        }
        throw Problem.bad("缺少或无效的证据列表 " + key);
    }

    static boolean flag(Map<String, Object> data, String key) {
        if (data.get(key) instanceof Boolean value) {
            return value;
        }
        throw Problem.bad("证据字段必须是布尔值 " + key);
    }

    private static long positiveInteger(Map<String, Object> data, String key) {
        Object value = data.get(key);
        if ((value instanceof Integer || value instanceof Long) && ((Number) value).longValue() > 0) {
            return ((Number) value).longValue();
        }
        throw Problem.bad("证据字段必须是正整数 " + key);
    }
}
