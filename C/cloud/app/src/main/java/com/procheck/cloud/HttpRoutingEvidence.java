package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Verdict;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import static com.procheck.cloud.EvidenceChecks.flag;
import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 比较同一发布范围中应用内转发、URL 组件和实际代理后的响应。 */
final class HttpRoutingEvidence {
    private static final Set<String> KINDS = Set.of("INTERNAL", "EXTERNAL");

    private HttpRoutingEvidence() {}

    static boolean validScope(String target) {
        return target != null && target.matches("(?:application|deployment|application-policy|deployment-policy|target-policy):[A-Za-z0-9_.-]{1,128}");
    }

    static Verdict assess(Map<String, Object> material) {
        String scope = text(material, "routingScope");
        if (!validScope(scope)) {
            throw Problem.bad("路由范围需要已登记的应用、部署或目标策略标识");
        }
        String mode = scope.substring(0, scope.indexOf(':'));
        boolean deployed = mode.startsWith("deployment");
        boolean targetRequired = mode.endsWith("-policy");
        text(material, "routeContractRef");
        text(material, "routingReviewRef");
        var policy = RedirectTargetPolicyEvidence.assess(targetRequired ? material.get("targetPolicy") : null);
        if ("target-policy".equals(mode)) {
            return new Verdict(policy.status(), policy.reason(), false, map("newViolation", policy.introduced(),
                    "baselineComplete", policy.baselineCovered(), "targetPolicyStatus", policy.status(), "targetPolicyReason", policy.reason()));
        }
        var applicable = selection(material, "requiredKinds", KINDS);
        String broker = applicable.contains("EXTERNAL") ? text(material, "registeredBroker") : null;
        var origins = applicable.contains("EXTERNAL") ? registeredOrigins(material) : Set.<Origin>of();
        var before = side(object(material.get("baseline")), applicable, origins, broker, deployed);
        var after = side(object(material.get("current")), applicable, origins, broker, deployed);
        var violations = new LinkedHashSet<String>();
        boolean introduced = false;
        boolean baselineCovered = true;
        for (var observationMode : List.of("direct", "proxy")) {
            var current = after.get(observationMode);
            if (current == null) {
                continue;
            }
            var previous = before.getOrDefault(observationMode, Map.of());
            for (var outcome : current.entrySet()) {
                if ("HIT".equals(outcome.getValue().status())) {
                    violations.add(outcome.getValue().reason());
                    var earlier = previous.get(outcome.getKey());
                    introduced |= earlier != null && "PASS".equals(earlier.status());
                    baselineCovered &= earlier != null && Set.of("PASS", "HIT").contains(earlier.status());
                }
            }
        }
        String direct = status(after.get("direct"), applicable);
        String deployment = status(after.get("proxy"), applicable);
        if ("HIT".equals(policy.status())) {
            violations.add(policy.reason());
            introduced |= policy.introduced();
            baselineCovered &= policy.baselineCovered();
        }
        var facts = map("newViolation", introduced, "baselineComplete", baselineCovered,
                "deploymentStatus", deployment, "directStatus", direct,
                "deploymentReason", deploymentReason(deployment), "routeObservations", render(after),
                "targetPolicyStatus", policy.status(), "targetPolicyReason", policy.reason());
        if (!violations.isEmpty()) {
            return new Verdict("HIT", String.join("；", violations), false, facts);
        }
        return "PASS".equals(direct) && (!deployed || "PASS".equals(deployment))
                && (!targetRequired || "PASS".equals(policy.status()))
                ? new Verdict("PASS", "已登记的内部转发和外部跳转符合对应场景的路由契约", false, facts)
                : new Verdict("NOT_COVERED", targetRequired && "NOT_COVERED".equals(policy.status())
                        ? policy.reason() : "缺少已登记路由的实际响应或分派调用记录", false, facts);
    }

    private record Outcome(String status, String reason) {}
    private record Origin(String host, int port) {}

    private static Map<String, Map<String, Outcome>> side(Map<String, Object> data, Set<String> applicable,
                                                         Set<Origin> origins, String broker, boolean deployed) {
        text(data, "jobRef");
        var sides = new LinkedHashMap<String, Map<String, Outcome>>();
        sides.put("direct", outcomes(data.get("direct"), applicable, origins, broker));
        if (deployed && data.get("deployment") != null) {
            var deployment = object(data.get("deployment"));
            text(deployment, "proxyTraceRef");
            text(deployment, "deploymentRef");
            var expected = origin(text(deployment, "expectedPublicOrigin"), true);
            var observed = origin(text(deployment, "observedPublicOrigin"), true);
            var application = origin(text(deployment, "observedApplicationOrigin"), true);
            if (expected == null || !expected.equals(observed) || !expected.equals(application)
                    || !flag(deployment, "receivedViaProxy")) {
                // 同一代理和公开入口无法确认时，保留部署覆盖缺口。
                sides.put("proxy", Map.of());
            } else {
                sides.put("proxy", outcomes(deployment.get("cases"), applicable, origins, broker));
            }
        }
        return sides;
    }

    private static Map<String, Outcome> outcomes(Object raw, Set<String> applicable, Set<Origin> origins, String broker) {
        var result = new LinkedHashMap<String, Outcome>();
        if (raw == null) {
            return result;
        }
        for (var record : objects(raw)) {
            String kind = text(record, "kind");
            if (!applicable.contains(kind) || result.containsKey(kind)) {
                throw Problem.bad("未登记或重复的路由场景 " + kind);
            }
            String trace = text(record, "traceRef");
            if (!flag(record, "responseObserved") || !flag(record, "dispatchTraceComplete")) {
                result.put(kind, new Outcome("NOT_COVERED", "实际响应和分派轨迹不完整 " + trace));
                continue;
            }
            long code = Values.number(record, "httpStatus");
            if (code < 100 || code > 599) {
                throw Problem.bad("实际 HTTP 状态码无效");
            }
            boolean redirect = code == 301 || code == 302 || code == 303 || code == 307 || code == 308;
            var outcome = "INTERNAL".equals(kind) ? internal(record, redirect, trace) : external(record, redirect, origins, broker, trace);
            result.put(kind, outcome);
        }
        return result;
    }

    private static Outcome internal(Map<String, Object> record, boolean redirect, String trace) {
        String target = text(record, "registeredTargetPath");
        if (!target.startsWith("/") || target.startsWith("//")) {
            throw Problem.bad("站内转发要求登记应用内相对路径");
        }
        if (redirect) {
            return new Outcome("HIT", "站内目标走了客户端重定向 " + trace);
        }
        if (!flag(record, "forwardObserved") || !target.equals(record.get("forwardTargetPath"))) {
            return new Outcome("HIT", "站内请求未分派至登记的服务端目标 " + trace);
        }
        return new Outcome("PASS", "站内由服务端转发至登记目标");
    }

    private static Outcome external(Map<String, Object> record, boolean redirect, Set<Origin> origins, String broker, String trace) {
        if (!redirect || !(record.get("location") instanceof String location)) {
            return new Outcome("NOT_COVERED", "未观察到外部跳转响应 " + trace);
        }
        var destination = origin(location, false);
        if (destination == null || !origins.contains(destination)) {
            return new Outcome("HIT", "外部跳转未使用登记的 HTTPS 目标 " + trace);
        }
        if (!broker.equals(record.get("observedBroker")) || !location.equals(record.get("brokerLocation"))) {
            return new Outcome("HIT", "外部跳转未使用登记 URL 组件的实际返回值 " + trace);
        }
        text(record, "brokerTraceRef");
        return new Outcome("PASS", "HTTPS 目标与登记 URL 组件生成值一致");
    }

    private static Set<Origin> registeredOrigins(Map<String, Object> input) {
        if (!(input.get("registeredExternalOrigins") instanceof List<?> values) || values.isEmpty()) {
            throw Problem.bad("需要登记允许的外部 HTTPS origin");
        }
        var results = new LinkedHashSet<Origin>();
        for (var value : values) {
            var normalized = value instanceof String url ? origin(url, true) : null;
            if (normalized == null || !results.add(normalized)) {
                throw Problem.bad("登记的外部 origin 无效或重复");
            }
        }
        return results;
    }

    private static Origin origin(String value, boolean requireOriginOnly) {
        try {
            var uri = new URI(value);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null || uri.getUserInfo() != null
                    || uri.getPort() == 0 || uri.getPort() > 65535 || (requireOriginOnly
                    && (!Set.of("", "/").contains(uri.getPath()) || uri.getRawQuery() != null || uri.getRawFragment() != null))) {
                return null;
            }
            return new Origin(uri.getHost().toLowerCase(Locale.ROOT), uri.getPort() < 0 ? 443 : uri.getPort());
        } catch (URISyntaxException e) {
            return null;
        }
    }

    private static Set<String> selection(Map<String, Object> material, String key, Set<String> allowed) {
        if (!(material.get(key) instanceof List<?> list) || list.isEmpty()) {
            throw Problem.bad("缺少适用路由场景");
        }
        var result = new LinkedHashSet<String>();
        for (var value : list) {
            if (!(value instanceof String item) || !allowed.contains(item) || !result.add(item)) {
                throw Problem.bad("适用路由场景无效或重复");
            }
        }
        return result;
    }

    private static String status(Map<String, Outcome> outcomes, Set<String> required) {
        if (outcomes == null) {
            return "NOT_COVERED";
        }
        if (outcomes.values().stream().anyMatch(entry -> "HIT".equals(entry.status()))) {
            return "HIT";
        }
        return outcomes.keySet().containsAll(required) && outcomes.values().stream().allMatch(entry -> "PASS".equals(entry.status()))
                ? "PASS" : "NOT_COVERED";
    }

    private static String deploymentReason(String status) {
        return switch (status) {
            case "PASS" -> "已在实际代理和公开 HTTPS 入口核对所有登记场景";
            case "HIT" -> "实际代理后的路由存在违规，由内部转发与外部跳转规约统一派发";
            default -> "缺少与当前提交和公开 HTTPS 入口一致的代理实测";
        };
    }

    private static List<Map<String, Object>> render(Map<String, Map<String, Outcome>> observations) {
        return observations.entrySet().stream().flatMap(mode -> mode.getValue().entrySet().stream()
                .map(item -> map("mode", mode.getKey(), "kind", item.getKey(), "status", item.getValue().status(),
                        "reason", item.getValue().reason()))).toList();
    }
}
