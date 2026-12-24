"""Compare the full voucher MR with its last push, using only local Git objects."""
import argparse
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "B"))
from analysis.source_gate import evaluate


def replay(policy, repo, base, previous, head):
    return {label: evaluate(policy, repo, left, right) for label, left, right in (
        ("base", base, base), ("previous", base, previous),
        ("increment", previous, head), ("full", base, head))}


def render(data):
    full = data["full"]
    latest = data["increment"]
    labels = {"BLOCK": "阻断", "REVIEW": "业务复核", "INCOMPLETE": "证据不足", "PASS": "通过"}
    notes = {
        "endpoint": "旧调用方应能沿用原地址。请核对网关是否兼容旧路径。",
        "payload.details": "三参数转换方法的明细键有变化。旧客户端可能读不到明细。需确认适用票种，3000 跳过转换。",
        "batch.mime": "批量下载的 ZIP 应声明为 application/zip。按响应类型处理文件的客户端可能误判为文本。",
        "query.org": "需独立验证上游授权及跨单位数据隔离。",
        "query.excludeDraft": "详情查询的草稿过滤条件发生变化。需核验草稿是否可见以及是否有等效过滤。",
        "query.conditionalOrg": "单位条件的启用方式发生变化，需确认空单位请求的授权范围。",
        "query.idSeparator": "复合 ID 的截取位置变化。多段前缀可能定位到错误记录。",
        "filter.range": "校验必须允许三种模式。缺少 3 时，不能同时下载文件和数据。",
        "filter.jsonData": "仅数据和全部模式（2、3）都应组装结构化数据。",
        "data.jsonData": "客户端按 jsonData 读取结构化数据，原声明缺失可能导致读不到内容。",
        "data.vouType": "凭证类型编码应保持字符串格式，避免旧客户端解析失败。",
        "files.fileBase64": "文件条目应写入正文，否则可能只有文件名。",
        "files.exclude": "核对 JSON 和 ENTRY 文件的筛选方向，防止普通附件被过滤。",
        "files.digestSource": "文件摘要应用于核验文件内容，文件编号不能替代摘要。",
        "payload.entryStatus": "入账状态增加序列化别名，需确认最终输出是否保留旧键。",
        "payload.useStatus": "报销状态编码类型变化，需核验已使用、未使用两种状态是否可区分。",
    }
    payload = dict(full=full, latest=latest, labels=labels, notes=notes,
                   stamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"))
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    return template.replace("/*DATA*/", json.dumps(payload).replace("<", r"\u003c"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    for arg in ("policy", "repo", "output"):
        cli.add_argument(arg, type=Path)
    for arg in ("base", "previous", "head"):
        cli.add_argument(arg)
    args = cli.parse_args()
    reports = replay(args.policy, args.repo, args.base, args.previous, args.head)
    args.output.mkdir(exist_ok=True, parents=True)
    (args.output / "three.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf8")
    (args.output / "three.html").write_text(render(reports), encoding="utf8")
    print(reports["full"]["status"])
