"""Exercise the interface alert using real Git revisions and the packaged service."""
from pathlib import Path
from tempfile import TemporaryDirectory

from init import commit, git, write
from verify import Cloud, HOOK, REPO, require

ROOT = "evasp/evasp-external/evasp-evoucher/src/main/java/com/ctjsoft/evasp/evoucher/service/"
SERVICE = ROOT + "EVoucherService.java"
MODEL = ("evasp/evasp-voucher/src/main/java/com/ctjsoft/evasp/voucher/"
         "service/core/vo/VoucherInfoExternalVO.java")
RULE = "API-01.voucher-download-change"
MODEL_TEXT = """package fixture;
class VoucherInfoExternalVO {
    @ApiModelProperty("入账状态")
    private Integer entryStatus;
}
"""
SERVICE_TEXT = """package fixture;
class EVoucherService {
    void queryFileByVouId() { processVoucher(); }
    void getVoucherInfo() {}
    void processVoucher() { send(1); }
    void unrelated() { send(1); }
    void send(int value) {}
}
"""


def initialize(repo):
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, MODEL, MODEL_TEXT)
    write(repo, SERVICE, SERVICE_TEXT)
    base = commit(repo, "Interface baseline", 0)
    git(repo, "switch", "-qc", "demo/review")
    write(repo, MODEL, MODEL_TEXT.replace("Integer", "String"))
    write(repo, SERVICE, SERVICE_TEXT.replace("processVoucher() { send(1)", "processVoucher() { send(2)"))
    return base, commit(repo, "Change response field and download implementation", 1)


def alert_cases(app):
    draft = app.call(REPO + "/rule-draft?targetBranch=main")
    require(any(row["ruleId"] == RULE for row in draft["catalog"]), "published catalog entry")
    release = app.publish(app.snapshot(), [{
        "ruleId": RULE, "ruleVersion": "4", "enabled": True, "recipientRole": "DEVELOPER"
    }])
    hook = app.call("/integrations/gitlab/webhook", None, "POST", {
        "object_kind": "merge_request", "project": {"id": 1}, "object_attributes": {"iid": 1},
    }, expected=202, headers={"X-Gitlab-Token": HOOK, "X-Gitlab-Event": "Merge Request Hook"})
    first = app.runtime(hook)
    require(app.scan()["runId"] == first["runId"], "replayed event reuses run")
    require(first["snapshotId"] == release["snapshotId"], "published rule snapshot")
    alerts = {row["symbol"]: row for row in first["interfaceAlerts"]}
    require(len(first["interfaceAlerts"]) == 2 and set(alerts) ==
            {"VoucherInfoExternalVO", "EVoucherService#processVoucher"}, alerts)
    require(all(a["contractVersion"] == "4" for a in alerts.values()), "v4 snapshot")
    model = alerts["VoucherInfoExternalVO"]
    require(model["fields"] == [{"name": "entryStatus", "before": "Integer", "after": "String"}], model)
    require(model["before"]["revision"] == app.base and model["after"]["revision"] == app.head, model)
    require(model["responseLocation"] == "data.jsonData 解密后的 JSON 对象"
            and model["attributes"] == {"票种核验": "待核验"}, model)
    require(model["productName"] == "电子凭证应用子平台"
            and model["responseLocationLabel"] == "解密 data.jsonData 后的业务对象", model)
    require(not app.mine()["items"], "interface alerts stay in the run report")
    write(app.repo, MODEL, MODEL_TEXT.replace("    private", " // Comment only\n    private"))
    write(app.repo, SERVICE, SERVICE_TEXT.replace("unrelated() { send(1)", "unrelated() { send(3)"))
    commit(app.repo, "Only comments and an unrelated method change", 2)
    require(not app.runtime(app.scan()).get("interfaceAlerts"), "comment and unrelated method")
    write(app.repo, SERVICE, SERVICE_TEXT + " // Broken input\n class{")
    commit(app.repo, "Unparseable source still requires review", 3)
    invalid = app.runtime(app.scan())
    require(invalid["status"] == "PARTIAL" and invalid["interfaceAlerts"], invalid)
    require(all(alert["status"] == "待核验" for alert in invalid["interfaceAlerts"]), invalid)
    require(app.call("/runs/" + first["runId"])["interfaceAlerts"] == first["interfaceAlerts"],
            "earlier alert evidence is preserved")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="procheck-interface-") as directory:
        cloud = Cloud(Path(directory), initializer=initialize)
        try:
            cloud.start()
            alert_cases(cloud)
        finally:
            cloud.stop()
    print("PASS interface alert: GitLab trigger, two code changes, field transition, replay, comment-only and unrelated method, partial parse, history.")
