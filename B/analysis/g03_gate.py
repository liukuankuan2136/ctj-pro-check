"""G03 delete-channel & status-constraint gate: scenario builder, stateful mock and evidence.

This is a deterministic SIMULATED verification of the G03 gate program and its
assertions. It uses a stateful mock of the product delete logic (baseline
f443a262: externalAuth -> non-collect deleteEvoucherByVouIds) and an in-memory
readback model; it is NOT a real product/database acceptance run.

Collect-branch behavior (deleteEvoucherCollect: LOGICAL_DELETE for mail,
UNLINK_PERSONAL_FOLDER for direct source, REJECT_DELETE otherwise) is documented
in the decision table with externalReachable=false; it is not fabricated as an
external HTTP scenario because current /api/external entry does not set the
collect platform type.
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
    from . import scenario_runner, release_manifest
except ImportError:
    from analysis import scenario_runner, release_manifest
ASSETS = ROOT / "B/assets/evcsp/business"
DEFAULT_SCENARIOS = ASSETS / "g03-scenarios.json"
DEFAULT_REQUIREMENTS = ASSETS / "g03-requirements.json"
RULES_FILE = ASSETS / "rules.json"
GATES_FILE = ASSETS / "gates.json"
DECISION_TABLE_FILE = ASSETS / "g03-decision-table.json"
KNOWLEDGE_BASELINE_FILE = ASSETS / "g03-knowledge-baseline.json"
EXECUTOR_VERSION = "g03-gate-v2.2"
DEFAULT_CONTEXT = {
    "sampleFileName1": "synthetic-1.xml", "sampleContent1": "eA==", "sampleHash1": "0" * 64,
    "sampleFileName2": "synthetic-2.xml", "sampleContent2": "eA==", "sampleHash2": "0" * 64,
    "sampleFileName3": "synthetic-3.xml", "sampleContent3": "eA==", "sampleHash3": "0" * 64,
    "entryInfo": {"synthetic": True},
}
CALLER_UPLOAD_TYPE = 22  # UploadTypeEnum.MANUAL_ORG set by WebFilter.externalAuth
CALLER_AGENCY = "USCI-EXT"
DELETE_BEHAVIORS = {"LOGICAL_DELETE", "UNLINK_PERSONAL_FOLDER", "REJECT_DELETE"}
READBACK_FIELDS = ("isDeleted", "entryStatus", "useStatus", "archivedStatus",
                   "payStatus", "verTruthStatus", "uploadType", "agencyCode", "orgId",
                   "userId", "userName")
MESSAGES = {
    "6008": "删除失败：凭证不存在或已删除",
    "6009": "删除失败：单位统一社会信用代码不匹配",
    "6010_USED": "删除失败：凭证状态为已使用无法删除",
    "6010_UPLOAD_TYPE": "删除失败：包含上传类型不匹配的凭证",
}


def _case_id_from(headers: Mapping[str, str] | None) -> str | None:
    if not headers:
        return None
    for key, value in headers.items():
        if str(key).lower() == "x-g03-case":
            return str(value)
    return None


class MockEvcsp:
    """Stateful model of F003 upload / F005 / F006 / F004 delete.

    Default caller context models current /api/external entry (non-collect,
    uploadType=MANUAL_ORG=22, orgId=ORG-EXT). Collect cases inject a simulated
    collect context (platformType=3, callerUploadType=23) via case setup; they
    are not current external-entry evidence.
    """

    def __init__(self, *, faults: Mapping[str, Any] | None = None,
                 initial_override: Mapping[str, Any] | None = None,
                 case_setups: Mapping[str, Mapping[str, Any]] | None = None):
        self.faults = dict(faults or {})
        self.initial_override = dict(initial_override or {})
        self.case_setups = {k: dict(v) for k, v in (case_setups or {}).items()}
        self.vouchers: dict[str, dict[str, Any]] = {}
        self.counter = 0
        self.case_uploads: dict[str, int] = {}
        self.readback = MockReadback(self)
        self.calls: list[dict[str, Any]] = []

    def _new_voucher(self, case_id: str | None) -> str:
        self.counter += 1
        vou_id = f"V{self.counter:04d}"
        setup = self.case_setups.get(case_id or "", {})
        state: dict[str, Any] = {
            "isDeleted": 0, "isDraft": 0, "entryStatus": 2, "useStatus": 2, "archivedStatus": 2,
            "payStatus": 2, "verTruthStatus": 2, "uploadType": CALLER_UPLOAD_TYPE,
            "agencyCode": CALLER_AGENCY, "orgId": "ORG-EXT",
            "userId": "user-1", "userName": "synthetic-user",
            "updateTime": "T0", "entryCount": 0, "detailDeleted": False,
        }
        state.update(self.initial_override)
        index = self.case_uploads.get(case_id or "", 0)
        self.case_uploads[case_id or ""] = index + 1
        upload_types = setup.get("uploadTypes")
        if isinstance(upload_types, list) and index < len(upload_types):
            state["uploadType"] = int(upload_types[index])
        elif "uploadType" in setup:
            state["uploadType"] = int(setup["uploadType"])
        for key in ("agencyCode", "orgId", "userId", "userName"):
            if key in setup:
                state[key] = setup[key]
        if isinstance(setup.get("initialState"), Mapping):
            state.update(setup["initialState"])
        self.vouchers[vou_id] = state
        return vou_id

    def _json(self, status: int, payload: Mapping[str, Any]):
        return status, json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def _logical_delete(self, vou_ids: list[str]) -> None:
        for vou_id in vou_ids:
            state = self.vouchers[vou_id]
            state["isDeleted"] = 1
            state["updateTime"] = "T-DELETED"
            state["detailDeleted"] = True

    def _reject(self, code: str, reason: str, visible: list[str]):
        if self.faults.get("report_fail_but_delete") or self.faults.get("reject_deletes_target"):
            self._logical_delete(visible)
        if self.faults.get("reject_clears_unlink"):
            for vou_id in visible:
                self.vouchers[vou_id]["userId"] = None
                self.vouchers[vou_id]["userName"] = None
        return self._json(200, {"code": code, "reason": reason})

    def _delete_collect(self, visible: list[str], caller_upload: int, caller_agency: str, caller_org: str):
        direct_list: list[str] = []
        mail_list: list[str] = []
        for vou_id in visible:
            state = self.vouchers[vou_id]
            if any(state.get(k) == 1 for k in ("useStatus", "entryStatus", "archivedStatus")):
                return self._reject("6010", MESSAGES["6010_USED"], visible)
            voucher_upload = state.get("uploadType")
            if voucher_upload == caller_upload:
                mail_list.append(vou_id)
            elif voucher_upload == 3:
                mail_list.append(vou_id)
                if str(state.get("agencyCode", "")).lower() != caller_agency.lower():
                    return self._reject("6009", MESSAGES["6009"], visible)
            elif voucher_upload == 1:
                direct_list.append(vou_id)
                if str(state.get("agencyCode", "")).lower() != caller_agency.lower():
                    return self._reject("6009", MESSAGES["6009"], visible)
            else:
                return self._reject("6010", MESSAGES["6010_UPLOAD_TYPE"], visible)
        if self.faults.get("report_success_no_delete"):
            return self._json(200, {"code": "0000", "reason": "删除成功"})
        if self.faults.get("http500_on_delete"):
            return self._json(500, {"code": "0000", "reason": "删除成功"})
        if self.faults.get("mixed_swap"):
            for vou_id in direct_list:
                self._logical_delete([vou_id])
            for vou_id in mail_list:
                self.vouchers[vou_id]["userId"] = None
                self.vouchers[vou_id]["userName"] = None
                self.vouchers[vou_id]["updateTime"] = "T-UNLINKED"
            return self._json(200, {"code": "0000", "reason": "删除成功"})
        if direct_list:
            for vou_id in direct_list:
                state = self.vouchers[vou_id]
                if not self.faults.get("unlink_keeps_user_id"):
                    state["userId"] = None
                if not self.faults.get("unlink_keeps_user_name"):
                    state["userName"] = None
                if self.faults.get("unlink_sets_deleted"):
                    state["isDeleted"] = 1
                state["updateTime"] = "T-UNLINKED"
        if mail_list:
            if self.faults.get("logical_delete_unlinks_only"):
                for vou_id in mail_list:
                    state = self.vouchers[vou_id]
                    state["userId"] = None
                    state["userName"] = None
                    state["updateTime"] = "T-UNLINKED"
            else:
                self._logical_delete(mail_list)
        return self._json(200, {"code": "0000", "reason": "删除成功"})

    def send(self, method: str, origin: str, path: str, body: bytes | None, headers):
        data = json.loads(body.decode("utf-8")) if body else {}
        case_id = _case_id_from(headers)
        setup = self.case_setups.get(case_id or "", {})
        self.calls.append({"method": method, "path": path})
        if path.endswith("/batchUploadVoucher"):
            files = data.get("files", [])
            ids = [self._new_voucher(case_id) for _ in files]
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
            platform_type = int(setup.get("platformType", 0))
            caller_agency = str(setup.get("callerAgency", CALLER_AGENCY))
            caller_upload = int(setup.get("callerUploadType", CALLER_UPLOAD_TYPE))
            caller_org = str(setup.get("callerOrgId", "ORG-EXT"))
            visible = [v for v in vou_ids if v in self.vouchers
                       and self.vouchers[v].get("isDeleted") == 0
                       and self.vouchers[v].get("isDraft", 0) == 0
                       and str(self.vouchers[v].get("orgId", "")) == caller_org]
            if not visible:
                return self._json(200, {"code": "6008", "reason": MESSAGES["6008"]})
            if platform_type == 3:
                return self._delete_collect(visible, caller_upload, caller_agency, caller_org)
            for vou_id in visible:
                state = self.vouchers[vou_id]
                if any(state.get(k) == 1 for k in ("useStatus", "entryStatus", "archivedStatus")):
                    return self._reject("6010", MESSAGES["6010_USED"], visible)
                if state.get("uploadType") != caller_upload:
                    return self._reject("6010", MESSAGES["6010_UPLOAD_TYPE"], visible)
                if str(state.get("agencyCode", "")).lower() != caller_agency.lower():
                    return self._reject("6009", MESSAGES["6009"], visible)
            if self.faults.get("report_success_no_delete"):
                return self._json(200, {"code": "0000", "reason": "删除成功"})
            if self.faults.get("http500_on_delete"):
                return self._json(500, {"code": "0000", "reason": "删除成功"})
            self._logical_delete(visible)
            return self._json(200, {"code": "0000", "reason": "删除成功"})
        return self._json(404, {"code": "9907", "reason": "unknown mock endpoint"})


class MockReadback:
    def __init__(self, mock: MockEvcsp):
        self.mock = mock

    def _row(self, vou_id: str) -> dict[str, Any]:
        state = self.mock.vouchers.get(vou_id, {})
        row: dict[str, Any] = {"vouId": vou_id}
        for field in READBACK_FIELDS:
            row[field] = state.get(field, 0)
        return row

    def query(self, name: str, params=()):
        if self.mock.faults.get("readback_unavailable"):
            raise RuntimeError("mock readback unavailable")
        if self.mock.faults.get("readback_empty"):
            return []
        if name == "voucherState":
            vou_id = str(params[0])
            rows = [self._row(vou_id)] if vou_id in self.mock.vouchers else []
        elif name == "voucherStates":
            rows = [self._row(str(vou_id)) for vou_id in params if str(vou_id) in self.mock.vouchers]
            rows.sort(key=lambda r: r["vouId"])
        elif name == "entryCount":
            vou_id = str(params[0])
            state = self.mock.vouchers.get(vou_id)
            rows = [] if state is None else [{"vouId": vou_id, "entryCount": state.get("entryCount", 0)}]
        else:
            raise ValueError("UNKNOWN_QUERY:" + name)
        faults = self.mock.faults
        if faults.get("readback_missing_field") and rows:
            for row in rows:
                row.pop("vouId", None)
        if faults.get("readback_wrong_id") and rows:
            for row in rows:
                row["vouId"] = "OTHER"
        if faults.get("readback_duplicate") and rows:
            rows = rows + [dict(rows[0])]
        if faults.get("readback_extra") and rows:
            extra = dict(rows[0])
            extra["vouId"] = "EXTRA"
            rows = rows + [extra]
        if faults.get("readback_drop") and rows:
            rows = rows[1:]
        if faults.get("readback_reorder") and len(rows) > 1:
            rows = list(reversed(rows))
        return rows


def _value_for(value: Any, index: int) -> Any:
    """Values may be uniform or a per-upload list (1-based index)."""
    if isinstance(value, list):
        return value[index - 1] if index <= len(value) else value[-1]
    return value


def _by_id_assertions(specs: list[tuple[str, Any]], uploads: int) -> list[dict[str, Any]]:
    items = []
    for index in range(1, uploads + 1):
        assertions = [{"id": assertion_id, "type": "jsonEquals",
                       "path": "$." + field, "equals": _value_for(value, index)}
                      for assertion_id, field, value in specs]
        items.append({"key": "${vouId%d}" % index, "assert": assertions})
    return items


def _readback_step(step_id: str, query: str, params: list[str], specs: list[tuple[str, Any]],
                   uploads: int) -> dict[str, Any]:
    expected = ["${vouId%d}" % index for index in range(1, uploads + 1)]
    return {
        "id": step_id, "role": "readback",
        "readback": {
            "query": query, "params": params, "minRows": uploads,
            "identity": {"mode": "id_set", "field": "vouId", "expected": expected},
            "byId": _by_id_assertions(specs, uploads),
        },
    }


def _headers(case: Mapping[str, Any]) -> dict[str, str]:
    return {"X-G03-Case": case["id"]} if case.get("mockSetup") else {}


def _base_path(case: Mapping[str, Any]) -> str:
    if case.get("channel", "EXTERNAL_NON_COLLECT") == "COLLECT":
        return "/__g03_sim__/collect"
    return "/api/external"


def _upload_steps(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    steps = []
    for index in range(1, int(case["uploads"]) + 1):
        steps.append({
            "id": f"upload-{index}", "role": "prepare", "method": "POST",
            "path": _base_path(case) + "/batchUploadVoucher", "headers": _headers(case),
            "expectedHttpStatus": 200,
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


def build_scenario(case: Mapping[str, Any]) -> dict[str, Any]:
    uploads = int(case.get("uploads", 1))
    behavior = case.get("deleteBehavior", "LOGICAL_DELETE")
    if behavior not in DELETE_BEHAVIORS:
        raise ValueError("UNSUPPORTED_DELETE_BEHAVIOR")
    channel = case.get("channel", "EXTERNAL_NON_COLLECT")
    if channel not in {"EXTERNAL_NON_COLLECT", "COLLECT"}:
        raise ValueError("UNSUPPORTED_CHANNEL")
    if channel == "COLLECT" and case.get("externalReachable", True):
        raise ValueError("COLLECT_CASE_MUST_NOT_CLAIM_EXTERNAL_REACHABLE")
    params = [f"${{vouId{i}}}" for i in range(1, uploads + 1)]
    query = "voucherState" if uploads == 1 else "voucherStates"
    rparams = ["${vouId1}"] if uploads == 1 else params
    steps = _upload_steps(case)

    before_specs: list[tuple[str, Any]] = [("before-isDeleted", "isDeleted", 0)]
    for field, value in (case.get("initialExpect") or {}).items():
        before_specs.append(("before-" + field, field, value))
    steps.append(_readback_step("snapshot-before", query, rparams, before_specs, uploads))

    update = case.get("update")
    if update:
        if update["type"] == "F005":
            targets = update.get("targets") or list(range(1, uploads + 1))
            vou_info = [{"vouId": "${vouId" + str(i) + "}", "status": update["status"],
                         "remark": "G03 synthetic"} for i in targets]
            steps.append({
                "id": "update-status", "role": "business", "method": "POST",
                "path": _base_path(case) + "/updateVoucherStatus", "headers": _headers(case),
                "expectedHttpStatus": 200,
                "body": {"bizType": update["bizType"], "vouInfo": vou_info},
                "assert": [
                    {"id": "update-status-http", "type": "httpStatus", "equals": 200},
                    {"id": "update-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "update-text", "type": "bodyContains", "value": "更新成功"},
                ],
            })
        elif update["type"] == "F006":
            steps.append({
                "id": "update-entry", "role": "business", "method": "POST",
                "path": _base_path(case) + "/generateEvoucherEntry", "headers": _headers(case),
                "expectedHttpStatus": 200,
                "body": {"entryInfos": [{"vouId": "${vouId1}", "entryInfo": "${entryInfo}"}]},
                "assert": [
                    {"id": "f006-http", "type": "httpStatus", "equals": 200},
                    {"id": "f006-code", "type": "jsonEquals", "path": "$.code", "equals": "0000"},
                    {"id": "f006-text", "type": "bodyContains", "value": "生成入账信息成功"},
                ],
            })
        else:
            raise ValueError("UNSUPPORTED_UPDATE_TYPE")
        after_specs: list[tuple[str, Any]] = [("afterUpdate-isDeleted", "isDeleted", 0)]
        for field, value in (update.get("expect") or {}).items():
            after_specs.append(("afterUpdate-" + field, field, value))
        steps.append(_readback_step("snapshot-after-update", query, rparams, after_specs, uploads))
        if update["type"] == "F006" and "entryCount" in update:
            steps.append(_readback_step("snapshot-entry-count", "entryCount", ["${vouId1}"], [
                ("entryCount-minRows", "entryCount", int(update["entryCount"])),
                ("entryCount-value", "entryCount", int(update["entryCount"])),
            ], 1))

    delete = case["delete"]
    vou_ids = ["${vouId1}"] if uploads == 1 else params
    steps.append({
        "id": "delete", "role": "business", "method": "POST", "path": _base_path(case) + "/deleteVoucher",
        "headers": _headers(case), "expectedHttpStatus": 200,
        "body": {"vouIds": vou_ids},
        "assert": [
            {"id": "delete-status", "type": "httpStatus", "equals": 200},
            {"id": "delete-code", "type": "jsonEquals", "path": "$.code", "equals": delete["code"]},
            {"id": "delete-text", "type": "bodyContains", "value": delete["message"]},
        ],
    })
    target = delete.get("changed") if delete.get("allowed") else delete.get("unchanged")
    if not target:
        raise ValueError("MISSING_DELETE_EXPECTATION")
    post_specs: list[tuple[str, Any]] = []
    for field, value in target.items():
        post_specs.append(("afterDelete-" + field, field, value))
    for field, value in (delete.get("postExpect") or {}).items():
        post_specs.append(("afterDelete-" + field, field, value))
    steps.append(_readback_step("snapshot-after-delete", query, rparams, post_specs, uploads))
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
    for case in config["cases"]:
        if case.get("mockSetup"):
            mock.case_setups.setdefault(case["id"], dict(case["mockSetup"]))
    scenario_list = [build_scenario(case) for case in config["cases"]]
    merged_contexts = {case["id"]: dict(DEFAULT_CONTEXT, **(contexts or {}).get(case["id"], {}))
                       for case in config["cases"]}
    suite = scenario_runner.run_suite(scenario_list, requirements, "http://simulated.local",
                                      send=mock.send, readback=mock.readback, contexts=merged_contexts)
    rules_raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    rules_by_id = {r["id"]: r for r in rules_raw["rules"]}
    gates_raw = json.loads(GATES_FILE.read_text(encoding="utf-8"))
    gate = next(g for g in gates_raw["gates"] if g.get("id") == "G03")
    gate_rules = list(gate.get("rules", []))
    scenario_rules: dict[str, list[str]] = {}
    for case in config["cases"]:
        resolved = sorted(set(gate_rules) | set(case.get("ruleIds") or []))
        scenario_rules[case["id"]] = resolved
    all_rules = sorted({rid for ids in scenario_rules.values() for rid in ids})
    rule_version = {}
    for rid in all_rules:
        record = rules_by_id.get(rid)
        if record is None:
            rule_version[rid] = {"confirmation": None, "ruleDigest": None, "present": False}
        else:
            rule_version[rid] = {
                "confirmation": record.get("confirmation"),
                "source": record.get("source"),
                "ruleDigest": release_manifest.semantic_digest(record),
                "present": True,
            }
    for result in suite["results"]:
        result["resolvedRules"] = scenario_rules.get(result.get("scenarioId"), [])

    def _file_sha(path: Path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    release = release_manifest.build(ROOT)
    executor_files = {
        "B/analysis/g03_gate.py": _file_sha(Path(__file__)),
        "B/analysis/scenario_runner.py": _file_sha(Path(scenario_runner.__file__)),
        "B/analysis/release_manifest.py": _file_sha(Path(release_manifest.__file__)),
    }
    executor_digest = hashlib.sha256(release_manifest.canonical(executor_files).encode("utf-8")).hexdigest()
    inputs = {
        "rules.json": _file_sha(RULES_FILE),
        "gates.json": _file_sha(GATES_FILE),
        "g03-decision-table.json": _file_sha(DECISION_TABLE_FILE),
        "g03-scenarios.json": _file_sha(Path(scenarios_path)),
        "g03-requirements.json": _file_sha(Path(requirements_path)),
        "g03-knowledge-baseline.json": _file_sha(KNOWLEDGE_BASELINE_FILE),
    }
    inputs_digest = hashlib.sha256(release_manifest.canonical(inputs).encode("utf-8")).hexdigest()
    run_id = str(uuid.uuid4())
    sample_version = hashlib.sha256(release_manifest.canonical(DEFAULT_CONTEXT).encode("utf-8")).hexdigest()
    source_baseline = config.get("sourceBaseline", "f443a262d7031029e3a84a19ddb7aae6b94c197e")
    execution = {
        "protocol": "procheck-execution-evidence-v1",
        "runId": run_id,
        "gateId": "G03",
        "releaseVersion": release["candidateDigest"],
        "executor": {"name": "g03_gate", "version": EXECUTOR_VERSION,
                     "files": executor_files, "executorDigest": executor_digest},
        "inputs": inputs,
        "inputsDigest": inputs_digest,
        "policy": {"kind": "G03_MOCK_POLICY", "enforced": False},
        "productCommit": source_baseline,
        "artifact": {"applicable": False, "reason": "SIMULATED_MOCK_NO_PRODUCT_ARTIFACT"},
        "environment": {"kind": "isolated-mock", "real": False,
                        "productEntryReachable": False, "mockOnly": True},
        "sampleVersion": sample_version,
        "evidenceKind": "SIMULATED_MOCK",
    }
    gaps = list(suite["gaps"]) + [
        "REAL_ENV_NOT_RUN: missing approved isolated environment/credentials/read-only DB/samples (SUP-04..07,SUP-13)",
        "COLLECT_BRANCH_EXTERNAL_ENTRY_NOT_REACHABLE: CH04-CH08 and collect mixed run through __g03_sim__/collect context injection only; current /api/external entry does not reach deleteEvoucherCollect and this is not real external-path evidence",
        "DELETE_DETAIL_HANDLER_NOT_SIMULATED: detail deletion handlers/pilot factory behavior kept as source analysis, not asserted in mock",
        "NONEXISTENT_DRAFT_DELETE not yet automated in mock suite (decision table coverage gap)",
        "ENTRY-002 target behavior (G03-C10) not yet automated in this suite",
    ]
    passed = sum(1 for r in suite["results"] if r.get("status") == "PASS")
    evidence = {
        "runId": run_id,
        "gateId": "G03",
        "gateName": "票据渠道删除与状态约束门禁",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "evidenceKind": "SIMULATED_MOCK",
        "execution": execution,
        "releaseVersion": release["candidateDigest"],
        "environment": "isolated-mock (MockEvcsp + in-memory readback; not a real product/db)",
        "productVersion": "mock-source-model-f443a262",
        "ruleVersions": rule_version,
        "scenarioRuleDependencies": scenario_rules,
        "scenarioIds": [s["id"] for s in scenario_list],
        "requirementsSha256": inputs["g03-requirements.json"],
        "status": suite["status"],
        "report": {
            "toolSimulation": {"status": suite["status"], "scenarios": len(suite["results"]),
                               "passed": passed, "evidenceKind": "SIMULATED_MOCK"},
            "businessCoverage": {
                "gate": "G03",
                "implementedScenarios": [s["id"] for s in scenario_list],
                "externalReachableCases": [c["id"] for c in config["cases"]
                                           if c.get("channel", "EXTERNAL_NON_COLLECT") == "EXTERNAL_NON_COLLECT"],
                "simulatedOnlyCases": [c["id"] for c in config["cases"] if c.get("channel") == "COLLECT"],
                "gaps": list(gaps),
            },
            "productAcceptance": {"status": "NOT_VERIFIED", "realEnvironmentVerified": False,
                                  "reason": "REAL_ENV_NOT_RUN",
                                  "note": "tool simulation is not real product/database acceptance"},
        },
        "channelSimulation": {
            "externalNonCollectCases": [c["id"] for c in config["cases"]
                                        if c.get("channel", "EXTERNAL_NON_COLLECT") == "EXTERNAL_NON_COLLECT"],
            "collectContextInjectionCases": [c["id"] for c in config["cases"] if c.get("channel") == "COLLECT"],
            "collectSimulationBasePath": "/__g03_sim__/collect",
            "collectExternalEntryReachable": False,
            "simulationPathsAreProductEntries": False,
        },
        "gaps": gaps,
        "notRealBusinessAcceptance": True,
        "results": suite["results"],
        "mockCalls": list(mock.calls),
    }
    return evidence


def build_manifest(evidence: Mapping[str, Any], evidence_sha256: str,
                   evidence_filename: str = "g03-evidence.json") -> dict[str, Any]:
    execution = evidence["execution"]
    inputs = execution["inputs"]
    return {
        "manifestVersion": 1,
        "protocol": "procheck-execution-manifest-v1",
        "runId": evidence["runId"],
        "gateId": evidence["gateId"],
        "gateName": evidence["gateName"],
        "releaseVersion": evidence["releaseVersion"],
        "policy": execution["policy"],
        "rules": evidence["ruleVersions"],
        "scenarioRuleDependencies": evidence["scenarioRuleDependencies"],
        "decisionTable": {"sha256": inputs["g03-decision-table.json"]},
        "scenarios": {"sha256": inputs["g03-scenarios.json"]},
        "requirements": {"sha256": inputs["g03-requirements.json"]},
        "rulesAsset": {"sha256": inputs["rules.json"]},
        "gatesAsset": {"sha256": inputs["gates.json"]},
        "knowledgeBaseline": {"sha256": inputs["g03-knowledge-baseline.json"]},
        "executor": execution["executor"],
        "sampleVersion": execution["sampleVersion"],
        "productCommit": execution["productCommit"],
        "artifact": execution["artifact"],
        "environment": execution["environment"],
        "inputsDigest": execution["inputsDigest"],
        "evidenceKind": evidence["evidenceKind"],
        "evidence": {"file": evidence_filename, "sha256": evidence_sha256},
        "status": evidence["status"],
        "notRealBusinessAcceptance": evidence.get("notRealBusinessAcceptance", True),
        "gaps": evidence.get("gaps", []),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--manifest-output", type=Path)
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--requirements", type=Path, default=DEFAULT_REQUIREMENTS)
    args = parser.parse_args()
    evidence = run_g03(scenarios_path=args.scenarios, requirements_path=args.requirements)
    text = json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        if args.manifest_output:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            manifest = build_manifest(evidence, digest, args.output.name)
            args.manifest_output.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        print(text)
    status = evidence["status"]
    return {"PASS": 0, "BLOCK": 1, "INCOMPLETE": 2}.get(status, 2)


if __name__ == "__main__":
    raise SystemExit(main())
