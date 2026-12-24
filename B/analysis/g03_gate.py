"""G03 status/delete-constraint gate: scenario builder, stateful mock and evidence.

This is a deterministic SIMULATED verification of the G03 gate program and its
assertions. It uses a stateful mock of F003/F005/F006/F004 and an in-memory
readback model; it is NOT a real product/database acceptance run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "B") not in sys.path:
    sys.path.insert(0, str(ROOT / "B"))
try:
    from . import scenario_runner
except ImportError:
    from analysis import scenario_runner
ASSETS = ROOT / "B/assets/evcsp/business"
DEFAULT_SCENARIOS = ASSETS / "g03-scenarios.json"
DEFAULT_REQUIREMENTS = ASSETS / "g03-requirements.json"
RULES_FILE = ASSETS / "rules.json"
DEFAULT_CONTEXT = {
    "sampleFileName1": "synthetic-1.xml", "sampleContent1": "eA==", "sampleHash1": "0" * 64,
    "sampleFileName2": "synthetic-2.xml", "sampleContent2": "eA==", "sampleHash2": "0" * 64,
    "sampleFileName3": "synthetic-3.xml", "sampleContent3": "eA==", "sampleHash3": "0" * 64,
    "entryInfo": {"synthetic": True},
}


class MockEvcsp:
    """Stateful model of F003 upload / F005 status / F006 entry / F004 delete."""

    def __init__(self, *, faults: Mapping[str, bool] | None = None,
                 initial_override: Mapping[str, int] | None = None):
        self.faults = dict(faults or {})
        self.initial_override = dict(initial_override or {})
        self.vouchers: dict[str, dict[str, int]] = {}
        self.counter = 0
        self.readback = MockReadback(self)
        self.calls: list[dict[str, Any]] = []

    def _new_voucher(self) -> str:
        self.counter += 1
        vou_id = f"V{self.counter:04d}"
        state = {"isDeleted": 0, "entryStatus": 2, "useStatus": 2, "archivedStatus": 2,
                 "payStatus": 2, "verTruthStatus": 2}
        state.update(self.initial_override)
        self.vouchers[vou_id] = state
        return vou_id

    def _json(self, status: int, payload: Mapping[str, Any]):
        return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def send(self, method: str, origin: str, path: str, body: bytes | None, headers):
        data = json.loads(body.decode("utf-8")) if body else {}
        self.calls.append({"method": method, "path": path})
        if path.endswith("/batchUploadVoucher"):
            files = data.get("files", [])
            ids = [self._new_voucher() for _ in files]
            return self._json(200, {"code": "0000", "reason": "响应成功",
                                    "data": {"successCount": len(ids),
                                             "successList": [{"vouId": v} for v in ids]}})
        if path.endswith("/updateVoucherStatus"):
            biz = data.get("bizType")
            infos = data.get("vouInfo", [])
            if any(str(item.get("vouId")) not in self.vouchers for item in infos):
                return self._json(200, {"code": "6005", "reason": "凭证不存在"})
            field = {1: "entryStatus", 2: "useStatus", 3: "archivedStatus",
                     4: "verTruthStatus", 5: "payStatus"}.get(biz)
            if field is None:
                return self._json(200, {"code": "9906", "reason": "业务类型错误"})
            if not self.faults.get("update_noop"):
                for item in infos:
                    value = int(item.get("status"))
                    if biz == 4:
                        value = 1 if value == 1 else 3
                    self.vouchers[str(item["vouId"])][field] = value
            return self._json(200, {"code": "0000", "reason": "更新成功"})
        if path.endswith("/generateEvoucherEntry"):
            infos = data.get("entryInfos", [])
            for item in infos:
                vou_id = str(item.get("vouId"))
                if vou_id not in self.vouchers:
                    return self._json(200, {"code": "6005", "reason": "凭证不存在"})
                if not self.faults.get("update_noop"):
                    self.vouchers[vou_id]["entryStatus"] = 1
                    self.vouchers[vou_id]["entryCount"] = self.vouchers[vou_id].get("entryCount", 0) + 1
            return self._json(200, {"code": "0000", "reason": "生成入账信息成功"})
        if path.endswith("/deleteVoucher"):
            vou_ids = [str(v) for v in data.get("vouIds", [])]
            visible = [v for v in vou_ids if v in self.vouchers and self.vouchers[v]["isDeleted"] == 0]
            if not visible:
                return self._json(200, {"code": "6008", "reason": "删除失败：凭证不存在或已删除"})
            blocked = [v for v in visible if any(self.vouchers[v].get(k) == 1
                       for k in ("useStatus", "entryStatus", "archivedStatus"))]
            if blocked:
                if self.faults.get("report_fail_but_delete"):
                    for v in visible:
                        self.vouchers[v]["isDeleted"] = 1
                return self._json(200, {"code": "6010", "reason": "删除失败：凭证状态为已使用无法删除"})
            if self.faults.get("report_success_no_delete"):
                return self._json(200, {"code": "0000", "reason": "删除成功"})
            for v in visible:
                self.vouchers[v]["isDeleted"] = 1
            return self._json(200, {"code": "0000", "reason": "删除成功"})
        return self._json(404, {"code": "9907", "reason": "unknown mock endpoint"})


class MockReadback:
    def __init__(self, mock: MockEvcsp):
        self.mock = mock

    def query(self, name: str, params=()):
        if self.mock.faults.get("readback_unavailable"):
            raise RuntimeError("mock readback unavailable")
        if self.mock.faults.get("readback_empty"):
            return []
        if name == "voucherState":
            vou_id = str(params[0])
            state = self.mock.vouchers.get(vou_id)
            if state is None:
                return []
            row = {"vouId": vou_id}
            row.update({k: state.get(k, 0) for k in ("isDeleted", "entryStatus", "useStatus",
                                                       "archivedStatus", "payStatus", "verTruthStatus")})
            return [row]
        if name == "voucherStates":
            rows = []
            for vou_id in [str(p) for p in params]:
                state = self.mock.vouchers.get(vou_id)
                if state is None:
                    continue
                row = {"vouId": vou_id}
                row.update({k: state.get(k, 0) for k in ("isDeleted", "entryStatus", "useStatus",
                                                           "archivedStatus", "payStatus", "verTruthStatus")})
                rows.append(row)
            return sorted(rows, key=lambda r: r["vouId"])
        if name == "entryCount":
            vou_id = str(params[0])
            state = self.mock.vouchers.get(vou_id, {})
            return [{"entryCount": state.get("entryCount", 0)}]
        raise ValueError("UNKNOWN_QUERY:" + name)


def _expected(value: int, uploads: int):
    return [value] * uploads if uploads > 1 else value


def _path(field: str, uploads: int) -> str:
    return "$.." + field if uploads > 1 else "$[0]." + field


def _readback_step(step_id: str, query: str, params: list[str], assertions: list[dict],
                   uploads: int) -> dict:
    return {"id": step_id, "role": "readback",
            "readback": {"query": query, "params": params, "minRows": uploads, "assert": assertions}}


def _upload_steps(case: Mapping[str, Any]) -> list[dict]:
    steps = []
    for index in range(1, int(case["uploads"]) + 1):
        steps.append({
            "id": f"upload-{index}", "role": "prepare", "method": "POST",
            "path": "/api/external/batchUploadVoucher",
            "body": {"files": [{"fileName": "${sampleFileName%d}" % index,
                                 "content": "${sampleContent%d}" % index,
                                 "fileHash": "${sampleHash%d}" % index}]},
            "capture": {f"vouId{index}": "$.data.successList[0].vouId"},
            "assert": [
                {"id": "upload-status", "type": "httpStatus", "equals": 200},
                {"id": "upload-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                {"id": "upload-count", "type": "jsonEquals", "path": "$.data.successCount", "equals": 1},
            ],
        })
    return steps


def build_scenario(case: Mapping[str, Any]) -> dict:
    uploads = int(case.get("uploads", 1))
    params = [f"${{vouId{i}}}" for i in range(1, uploads + 1)]
    query = "voucherState" if uploads == 1 else "voucherStates"
    rparams = ["${vouId1}"] if uploads == 1 else params
    steps = _upload_steps(case)
    before_assert = [{"id": "before-isDeleted", "type": "jsonEquals", "path": _path("isDeleted", uploads),
                      "equals": _expected(0, uploads)}]
    for field, value in (case.get("initialExpect") or {}).items():
        before_assert.append({"id": "before-" + field, "type": "jsonEquals", "path": _path(field, uploads),
                              "equals": _expected(int(value), uploads)})
    steps.append(_readback_step("snapshot-before", query, rparams, before_assert, uploads))

    update = case.get("update")
    if update:
        if update["type"] == "F005":
            if uploads == 1:
                vou_info = [{"vouId": "${vouId1}", "status": update["status"], "remark": "G03 synthetic"}]
            else:
                vou_info = [{"vouId": "${vouId" + str(i) + "}", "status": update["status"],
                             "remark": "G03 synthetic"} for i in range(1, uploads + 1)]
            steps.append({
                "id": "update-status", "role": "business", "method": "POST",
                "path": "/api/external/updateVoucherStatus",
                "body": {"bizType": update["bizType"], "vouInfo": vou_info},
                "assert": [
                    {"id": "update-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "update-text", "type": "bodyContains", "value": "更新成功"},
                ],
            })
        elif update["type"] == "F006":
            steps.append({
                "id": "update-entry", "role": "business", "method": "POST",
                "path": "/api/external/generateEvoucherEntry",
                "body": {"entryInfos": [{"vouId": "${vouId1}", "entryInfo": "${entryInfo}"}]},
                "assert": [
                    {"id": "f006-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "f006-text", "type": "bodyContains", "value": "生成入账信息成功"},
                ],
            })
        else:
            raise ValueError("UNSUPPORTED_UPDATE_TYPE")
        after_assert = [{"id": "afterUpdate-isDeleted", "type": "jsonEquals",
                         "path": _path("isDeleted", uploads), "equals": _expected(0, uploads)}]
        for field, value in (update.get("expect") or {}).items():
            after_assert.append({"id": "afterUpdate-" + field, "type": "jsonEquals",
                                 "path": _path(field, uploads), "equals": _expected(int(value), uploads)})
        steps.append(_readback_step("snapshot-after-update", query, rparams, after_assert, uploads))
        if update["type"] == "F006" and "entryCount" in update:
            steps.append(_readback_step("snapshot-entry-count", "entryCount", ["${vouId1}"], [
                {"id": "entryCount-minRows", "type": "jsonNotEmpty", "path": "$[0].entryCount"},
                {"id": "entryCount-value", "type": "jsonEquals", "path": "$[0].entryCount",
                 "equals": int(update["entryCount"])},
            ], 1))

    delete = case["delete"]
    vou_ids = ["${vouId1}"] if uploads == 1 else params
    steps.append({
        "id": "delete", "role": "business", "method": "POST", "path": "/api/external/deleteVoucher",
        "body": {"vouIds": vou_ids},
        "assert": [
            {"id": "delete-code", "type": "jsonEquals", "path": "$.code", "equals": delete["code"]},
            {"id": "delete-text", "type": "bodyContains", "value": delete["message"]},
        ],
    })
    target = delete.get("changed") if delete.get("allowed") else delete.get("unchanged")
    if not target:
        raise ValueError("MISSING_DELETE_EXPECTATION")
    after_delete = [{"id": "afterDelete-" + field, "type": "jsonEquals",
                     "path": _path(field, uploads), "equals": _expected(int(value), uploads)}
                    for field, value in target.items()]
    steps.append(_readback_step("snapshot-after-delete", query, rparams, after_delete, uploads))
    return {"id": case["id"], "title": case.get("sourceScenario", case["id"]) + " " + case.get("caseId", ""),
            "requiredSteps": [s["id"] for s in steps], "steps": steps,
            "case": case}


def load_definition(scenarios_path: Path = DEFAULT_SCENARIOS,
                    requirements_path: Path = DEFAULT_REQUIREMENTS) -> tuple[dict, dict]:
    return (json.loads(Path(scenarios_path).read_text(encoding="utf-8")),
            json.loads(Path(requirements_path).read_text(encoding="utf-8")))


def run_g03(*, mock: MockEvcsp | None = None, scenarios_path: Path = DEFAULT_SCENARIOS,
            requirements_path: Path = DEFAULT_REQUIREMENTS,
            contexts: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    config, requirements = load_definition(scenarios_path, requirements_path)
    mock = mock or MockEvcsp()
    scenario_list = [build_scenario(case) for case in config["cases"]]
    merged_contexts = {case["id"]: dict(DEFAULT_CONTEXT, **(contexts or {}).get(case["id"], {}))
                       for case in config["cases"]}
    suite = scenario_runner.run_suite(scenario_list, requirements, "http://simulated.local",
                                      send=mock.send, readback=mock.readback, contexts=merged_contexts)
    rule_ids = sorted({rid for case in config["cases"] for rid in [case.get("caseId")] if rid})
    rules_raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    rules_by_id = {r["id"]: r for r in rules_raw["rules"]}
    rule_version = {rid: {"confirmation": rules_by_id.get(rid, {}).get("confirmation"),
                          "version": "draft-2026-12-24"}
                    for rid in sorted({r for case in config["cases"] for r in (case.get("ruleIds") or [])} |
                                      {"STATE-007", "AUTH-005-DELETE", "ENTRY-001", "ENTRY-002"})}
    evidence = {
        "runId": str(uuid.uuid4()),
        "gateId": "G03",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "evidenceKind": "SIMULATED_MOCK",
        "environment": "isolated-mock (MockEvcsp + in-memory readback; not a real product/db)",
        "productVersion": "mock-source-model-f443a262",
        "ruleVersions": rule_version,
        "scenarioIds": [s["id"] for s in scenario_list],
        "requirementsSha256": hashlib.sha256(Path(requirements_path).read_bytes()).hexdigest(),
        "status": suite["status"],
        "gaps": list(suite["gaps"]) + [
            "REAL_ENV_NOT_RUN: missing approved isolated environment/credentials/read-only DB/samples (SUP-04..07,SUP-13)",
            "G03-C09/G03-C10 not yet automated in this suite",
        ],
        "notRealBusinessAcceptance": True,
        "results": suite["results"],
        "mockCalls": list(mock.calls),
    }
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--requirements", type=Path, default=DEFAULT_REQUIREMENTS)
    args = parser.parse_args()
    evidence = run_g03(scenarios_path=args.scenarios, requirements_path=args.requirements)
    text = json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    status = evidence["status"]
    return {"PASS": 0, "BLOCK": 1, "INCOMPLETE": 2}.get(status, 2)


if __name__ == "__main__":
    raise SystemExit(main())
