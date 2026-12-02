package com.procheck.cloud;

import com.procheck.cloud.EvidenceChecks.Profile;
import com.procheck.cloud.EvidenceChecks.Verdict;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;

import static com.procheck.cloud.EvidenceChecks.text;
import static com.procheck.cloud.Values.objects;

/** 对照规则目录要求校验人工评审所观察的事实和结论。 */
final class ReviewChecklistEvidence {
    private ReviewChecklistEvidence() {}

    static Profile profile(Map<String, Object> definition) {
        List<Criterion> criteria = criteria(definition);
        if (criteria.isEmpty()) {
            return null;
        }
        return new Profile("REVIEW", "REVIEWER", "reviewScope", material -> assess(criteria, material));
    }

    private static List<Criterion> criteria(Map<String, Object> definition) {
        if (!(definition.get("reviewChecklist") instanceof List<?>)) {
            return List.of();
        }
        var criteria = new ArrayList<Criterion>();
        var keys = new HashSet<String>();
        for (var entry : objects(definition.get("reviewChecklist"))) {
            String id = text(entry, "criterionId");
            if (!keys.add(id)) {
                return List.of();
            }
            criteria.add(new Criterion(id, text(entry, "fact"), Values.str(entry, "exceptionCondition")));
        }
        return List.copyOf(criteria);
    }

    private static Verdict assess(List<Criterion> criteria, Map<String, Object> material) {
        text(material, "reviewRef");
        var observations = new HashMap<String, Map<String, Object>>();
        for (var item : objects(material.get("observations"))) {
            String id = text(item, "criterionId");
            if (criteria.stream().noneMatch(criterion -> criterion.id.equals(id))) {
                throw Problem.bad("当前规则版本没有登记该评审判项 " + id);
            }
            if (observations.putIfAbsent(id, item) != null) {
                throw Problem.bad("该评审判项重复提交 " + id);
            }
        }
        var pending = new ArrayList<String>();
        var violations = new ArrayList<String>();
        for (var criterion : criteria) {
            var item = observations.get(criterion.id);
            if (item == null) {
                pending.add(criterion.id);
                continue;
            }
            String basis = text(item, "observedFact");
            switch (text(item, "decision")) {
                case "INSUFFICIENT" -> pending.add(criterion.id);
                case "SATISFIED" -> text(item, "reference");
                case "VIOLATED" -> {
                    text(item, "reference");
                    violations.add(criterion.id + " " + criterion.fact + "：" + basis);
                }
                case "APPROVED_EXCEPTION" -> {
                    if (criterion.exceptionCondition == null) {
                        throw Problem.bad("该评审判项没有登记例外条件 " + criterion.id);
                    }
                    text(item, "reference");
                    text(item, "approvalRef");
                }
                default -> throw Problem.bad("无法识别评审判项结论 " + criterion.id);
            }
        }
        if (!violations.isEmpty()) {
            String reason = "评审确认需要修改：" + String.join("；", violations);
            return new Verdict("HIT", pending.isEmpty() ? reason : reason + "。尚缺材料：" + String.join("、", pending));
        }
        if (!pending.isEmpty()) {
            return new Verdict("NOT_COVERED", "尚缺评审材料：" + String.join("、", pending));
        }
        return new Verdict("PASS", "所有登记的评审判项都有通过或已批准例外的依据");
    }

    private record Criterion(String id, String fact, String exceptionCondition) {}
}
