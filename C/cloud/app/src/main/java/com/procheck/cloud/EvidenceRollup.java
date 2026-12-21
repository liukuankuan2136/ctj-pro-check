package com.procheck.cloud;

import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import static com.procheck.cloud.Values.map;
import static com.procheck.cloud.Values.objects;
import static com.procheck.cloud.Values.str;

/** 汇总本次运行已经验证的证据。违规归属各分项。 */
final class EvidenceRollup {
    private EvidenceRollup() {}

    static boolean supports(Map<String, Object> definition) {
        return definition.get("evidenceComponents") instanceof List<?> components && !components.isEmpty();
    }

    static Result evaluate(Rules.Plan plan, Input input, List<Map<String, Object>> reviews) {
        String subject = str(input.parameters(), "evidenceSubject");
        String target = str(input.parameters(), "evidenceTarget");
        String environment = str(input.parameters(), "evidenceEnvironment");
        String module = plan.module().moduleKey();
        var scope = reviews.stream().filter(row -> subject.equals(row.get("path"))
                && target.equals(row.get("target")) && environment.equals(row.get("environment"))
                && module.equals(row.get("moduleKey"))).toList();
        var output = new Output();
        if (input.paths().isEmpty() && scope.isEmpty()) {
            output.mark(subject, "NOT_TRIGGERED", "关联范围没有改动或证据", "evidence");
            return output.result();
        }
        var components = new ArrayList<Map<String, Object>>();
        var baselineIds = new LinkedHashSet<>();
        var headIds = new LinkedHashSet<>();
        int covered = 0;
        int violations = 0;
        for (var component : objects(plan.definition().get("evidenceComponents"))) {
            var matches = scope.stream().filter(row -> Objects.equals(row.get("ruleId"), component.get("ruleId"))
                    && Objects.equals(row.get("ruleVersion"), component.get("ruleVersion"))).toList();
            var row = matches.size() == 1 ? matches.get(0) : Map.<String, Object>of();
            String evidenceStatus = Objects.toString(row.get("status"), "NOT_COVERED");
            String reason = Objects.toString(row.get("reason"), "缺少对应规则版本、用例和环境的分项结果");
            if (component.get("statusFact") instanceof String statusKey) {
                var facts = Values.object(row.getOrDefault("assessmentFacts", Map.of()));
                evidenceStatus = Objects.toString(facts.get(statusKey), "NOT_COVERED");
                reason = Objects.toString(facts.get(component.getOrDefault("reasonFact", "")), reason);
            }
            boolean sourceHit = "HIT".equals(row.get("sourceStatus"));
            String status = sourceHit && "PASS".equals(evidenceStatus) ? "HIT" : evidenceStatus;
            if (sourceHit) {
                reason += "。同一用例仍有源码命中";
            }
            var baseline = (List<?>) row.getOrDefault("baselineEvidenceIds", List.of());
            var head = (List<?>) row.getOrDefault("headEvidenceIds", List.of());
            components.add(map("dimension", component.get("dimension"), "ruleId", component.get("ruleId"),
                    "ruleVersion", component.get("ruleVersion"), "status", status, "evidenceStatus", evidenceStatus,
                    "sourceStatus", row.get("sourceStatus"), "reason", reason,
                    "baselineEvidenceIds", baseline, "headEvidenceIds", head));
            baselineIds.addAll(baseline);
            headIds.addAll(head);
            if (Set.of("PASS", "HIT").contains(status)) {
                covered++;
            }
            if (sourceHit || "HIT".equals(status)) {
                violations++;
            }
        }
        boolean complete = covered == components.size();
        String status = !complete ? "NOT_COVERED" : violations == 0 ? "PASS" : "HIT";
        String reason = "分项覆盖 " + covered + "/" + components.size() + "，已确认违规分项 " + violations;
        output.mark(subject, status, reason, "evidence");
        output.summaries.put("evidenceReviews", List.of(map("ruleId", plan.definition().get("ruleId"),
                "ruleVersion", plan.definition().get("ruleVersion"), "moduleKey", module, "path", subject,
                "environment", environment, "target", target, "status", status, "reason", reason,
                "baselineEvidenceIds", List.copyOf(baselineIds), "headEvidenceIds", List.copyOf(headIds),
                "components", components, "coveredComponents", covered, "violatingComponents", violations)));
        return output.result();
    }
}
