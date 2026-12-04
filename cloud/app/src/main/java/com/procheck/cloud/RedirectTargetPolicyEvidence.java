package com.procheck.cloud;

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
import static com.procheck.cloud.Values.number;
import static com.procheck.cloud.Values.object;
import static com.procheck.cloud.Values.objects;

/** 只读核对客户端已记录的响应链，不访问报告中的地址。 */
final class RedirectTargetPolicyEvidence {
    private static final Set<String> SCHEMES = Set.of("https", "http");
    private static final Set<Long> DENIALS = Set.of(400L, 403L, 404L, 422L);
    private static final Set<Long> REDIRECTS = Set.of(301L, 302L, 303L, 307L, 308L);

    private RedirectTargetPolicyEvidence() {}

    record Result(String status, String reason, boolean introduced, boolean baselineCovered) {}
    private record Endpoint(String scheme, String host, int port, String path) {}
    private record Observation(boolean allowed, String status, String reason) {}

    static Result assess(Object input) {
        if (input == null) {
            return new Result("NOT_COVERED", "缺少已登记的外部目标策略及实际客户端观察", false, false);
        }
        var material = object(input);
        text(material, "policyRef");
        var permitted = new LinkedHashSet<Endpoint>();
        for (var declaration : objects(material.get("allowedTargets"))) {
            var entry = endpoint(text(declaration, "pathPrefixUrl"));
            if (entry == null || !SCHEMES.contains(entry.scheme()) || !permitted.add(entry)) {
                throw Problem.bad("外部目标策略的绝对路径前缀无效或重复");
            }
        }
        if (permitted.isEmpty()) {
            throw Problem.bad("需要登记允许目标的协议、主机及路径");
        }
        Endpoint clientOrigin = material.get("clientOrigin") == null ? null : endpoint(text(material, "clientOrigin"));
        if (material.get("clientOrigin") != null && (clientOrigin == null || !"https".equals(clientOrigin.scheme())
                || !"/".equals(clientOrigin.path()))) {
            throw Problem.bad("客户端入口需登记为绝对 HTTPS origin");
        }
        Endpoint fallback = material.get("safeFallback") == null ? null : endpoint(text(material, "safeFallback"), clientOrigin);
        if (material.get("safeFallback") != null) {
            text(material, "safeFallbackRef");
            if (fallback == null || !"https".equals(fallback.scheme())) {
                throw Problem.bad("安全默认位置需要有效的绝对 HTTPS 地址");
            }
        }
        var before = observations(object(material.get("baseline")), permitted, fallback, clientOrigin);
        var after = observations(object(material.get("current")), permitted, fallback, clientOrigin);
        var problems = new LinkedHashSet<String>();
        boolean introduced = false;
        boolean baselineCovered = true;
        boolean allowObserved = false;
        boolean denyObserved = false;
        boolean complete = true;
        for (var entry : after.entrySet()) {
            var observation = entry.getValue();
            if ("HIT".equals(observation.status())) {
                problems.add(observation.reason());
                var old = before.get(entry.getKey());
                baselineCovered &= old != null && !"NOT_COVERED".equals(old.status());
                introduced |= old != null && "PASS".equals(old.status());
            } else if ("PASS".equals(observation.status())) {
                allowObserved |= observation.allowed();
                denyObserved |= !observation.allowed();
            } else {
                complete = false;
            }
        }
        if (!problems.isEmpty()) {
            return new Result("HIT", String.join("；", problems.stream().limit(12).toList()), introduced, baselineCovered);
        }
        return complete && allowObserved && denyObserved
                ? new Result("PASS", "登记目标通过，未登记目标已被拒绝或到达安全默认位置", false, true)
                : new Result("NOT_COVERED", "缺少可比较的允许与拒绝样例，或无法确认实际完整跳转链", false, baselineCovered);
    }

    private record CaseKey(String name, Endpoint requested) {}

    private static Map<CaseKey, Observation> observations(Map<String, Object> side, Set<Endpoint> permitted,
                                                          Endpoint fallback, Endpoint clientOrigin) {
        text(side, "clientRunRef");
        var result = new LinkedHashMap<CaseKey, Observation>();
        for (var row : objects(side.get("cases"))) {
            var requested = endpoint(text(row, "requestedTarget"));
            var key = new CaseKey(text(row, "case"), requested);
            String trace = text(row, "traceRef");
            if (result.putIfAbsent(key, observe(row, trace, requested, permitted, fallback, clientOrigin)) != null) {
                throw Problem.bad("目标策略观察场景重复 " + key.name());
            }
        }
        return result;
    }

    private static Observation observe(Map<String, Object> row, String trace, Endpoint requested,
                                       Set<Endpoint> permitted, Endpoint fallback, Endpoint clientOrigin) {
        if (!flag(row, "chainComplete") || requested == null) {
            return new Observation(false, "NOT_COVERED", "客户端观察不完整 " + trace);
        }
        boolean allowed = matches(permitted, requested);
        long first = number(row, "initialStatus");
        if (first < 100 || first > 599) {
            throw Problem.bad("客户端 HTTP 状态无效");
        }
        if (!(row.get("locations") instanceof List<?> locations) || locations.size() > 20) {
            throw Problem.bad("需要完整的已观察 Location 列表");
        }
        if (!allowed && DENIALS.contains(first) && locations.isEmpty() && row.get("finalTarget") == null) {
            return new Observation(false, "PASS", "未登记目标得到明确拒绝");
        }
        if (!REDIRECTS.contains(first) || locations.isEmpty() || row.get("finalTarget") == null) {
            return new Observation(allowed, "NOT_COVERED", "缺少精确的跳转或拒绝响应 " + trace);
        }
        var base = clientOrigin;
        for (var raw : locations) {
            var hop = raw instanceof String address ? endpoint(address, base) : null;
            if (hop == null) {
                return new Observation(allowed, "NOT_COVERED", "跳转链含不受当前路径口径支持的地址 " + trace);
            }
            if (allowed ? !matches(permitted, hop) : !hop.equals(fallback)) {
                return new Observation(allowed, "HIT", "客户端实际跳转与登记的目标或默认位置不符 " + trace);
            }
            base = hop;
        }
        var finalTarget = endpoint(text(row, "finalTarget"));
        if (finalTarget == null) {
            return new Observation(allowed, "NOT_COVERED", "无法确定客户端实际最终目标 " + trace);
        }
        if (!(allowed ? finalTarget.equals(requested) : finalTarget.equals(fallback))) {
            return new Observation(allowed, "HIT", "客户端最终目标不符合登记路径策略 " + trace);
        }
        return new Observation(allowed, "PASS", "最终位置符合登记策略");
    }

    private static boolean matches(Set<Endpoint> permitted, Endpoint address) {
        return permitted.stream().anyMatch(entry -> entry.scheme().equals(address.scheme()) && entry.host().equals(address.host())
                && entry.port() == address.port() && (address.path().equals(entry.path())
                || address.path().startsWith(entry.path().endsWith("/") ? entry.path() : entry.path() + "/")));
    }

    private static Endpoint endpoint(String address) {
        return endpoint(address, null);
    }

    private static Endpoint endpoint(String address, Endpoint base) {
        try {
            var uri = new URI(address);
            if (!uri.isAbsolute() && base != null && address.startsWith("/") && !address.startsWith("//")) {
                if (uri.getRawPath().equals(uri.normalize().getRawPath())) {
                    var origin = new URI(base.scheme(), null, base.host(), base.port(), "/", null, null);
                    uri = origin.resolve(uri);
                }
            }
            String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
            if (scheme.isEmpty() || uri.getHost() == null || uri.getUserInfo() != null
                    || uri.getPort() == 0 || uri.getPort() > 65535) {
                return null;
            }
            String path = uri.getRawPath().isEmpty() ? "/" : uri.getRawPath();
            // 路径必须已由客户端解析归一，避免把未确认的编码策略当成允许。
            if (!path.matches("/[A-Za-z0-9_./~-]*") || path.contains("//") || !uri.normalize().getRawPath().equals(uri.getRawPath())) {
                return null;
            }
            int port = uri.getPort() >= 0 ? uri.getPort() : switch (scheme) {
                case "https" -> 443;
                case "http" -> 80;
                default -> -1;
            };
            return new Endpoint(scheme, uri.getHost().toLowerCase(Locale.ROOT), port, path);
        } catch (URISyntaxException e) {
            return null;
        }
    }
}
