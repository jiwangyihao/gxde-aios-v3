#!/usr/bin/env python3
"""Publish the current review snapshot separately from historical matrix results."""

import json
from collections import Counter
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parent
README = CONTRACTS.parents[1] / "README.md"
START = "<!-- progress:start -->"
END = "<!-- progress:end -->"

LABELS = {
    "official_dsh": "官方 DSH 直接承载",
    "dsh_with_desktop": "DSH + 桌面接入",
    "desktop_product": "GXDE 桌面产品",
}


def summarize(features):
    groups = {kind: Counter() for kind in LABELS}
    modules = {}
    cancelled = []
    for feature in features:
        kind = feature["architecture"]["disposition"]
        if kind == "cancelled":
            cancelled.append(feature["id"])
            continue
        progress = feature["progress"]
        device = progress["device"]
        isolated_only = progress["isolated"] and not device
        closed = device or isolated_only
        if closed and not progress["merged"]:
            raise ValueError(f"{feature['id']}: 未合入的功能不能计入验收")
        module = modules.setdefault(feature["responsible_repo"], Counter())
        for row in (groups[kind], module):
            row.update(total=1, merged=progress["merged"], device=device,
                       isolated_only=isolated_only, remaining=not closed, closed=closed)

    total = Counter()
    for row in groups.values():
        total.update(row)
    coverage = dict(by_module=modules, denominator=total["total"], device=total["device"],
                    isolated_only=total["isolated_only"], remaining=total["remaining"],
                    fraction=f"{total['device']}/{total['total']}")
    return coverage, groups, total, cancelled


def summarize_review(matrix):
    review = matrix["current_review"]
    scope = matrix["architecture"]["active_scope_items"]
    active = {f["id"] for f in matrix["features"] if f["architecture"]["disposition"] != "cancelled"}
    if len(active) != scope:
        raise ValueError("有效功能 ID 数量与架构清单不一致")
    seen = set()
    for group in ("added", "isolated_only", "not_passed"):
        for item in review[group]:
            key = item["id"]
            if key not in active or key in seen:
                raise ValueError(f"本轮复核 ID 无效或重复：{key}")
            seen.add(key)
    isolated = len(review["isolated_only"])
    remaining = len(review["not_passed"])
    return dict(review, denominator=scope, device=scope - isolated - remaining,
                isolated_count=isolated, remaining=remaining)


def render(coverage, groups, total, cancelled, review):
    lines = [
        f"**{review['date']} 本轮实机复核通过 {review['device']}/{review['denominator']} 项，"
        f"仅隔离通过 {review['isolated_count']} 项，尚未通过本轮验收 {review['remaining']} 项。**",
        "",
        "本轮新增通过：",
        "",
        *(f"- {item['id']}：{item['scope']}" for item in review["added"]),
        "",
        "上次更新通过：",
        "",
        "- F021：点击过期通知不会结算新的审批。",
        "- F030：在嵌套单屏 GXDE Wayland 会话中，总线策略拒绝时不绕过策略投递，允许时收件端只收到一次。",
        "- F144：使用虚拟音源完成五场验证，未使用真实麦克风。",
        "- F145：验证了授权工作区内的恢复和对过期预览的拒绝。工作区外的效果不回滚。",
        "",
        "本轮此前已通过：",
        "",
        "- F121：在真实 VS Code 中验证了两个工作区的审批流程。",
        "- F122：在 Qt 和原生 Windows 上使用 DSH Go 2.1.0 配套修复版 runner，验证了独立会话的置顶、取消置顶和归档拒绝。",
        "- F133：通过正式桌面 `--portal` 和托管 Host 的真实起拖入口，在嵌套 KWin Wayland 会话中用虚拟触摸与数据源同时取消 A，独立收件端仅收到 B 的 20 字节。未使用物理触屏。",
        "- F135：在正式桌面的私有 KWin-X11 会话中验证了文本预览，独立收件端收到 50 字节。",
        "- F136：在 Qt 中验证了键盘和 AT-SPI 焦点，以及账号和待办的冷启动打开。未验收真实读屏器。",
        "- F138：仅在 `r128-chat-c6029449` 正式 Host 上验证了排队和在途任务的暂停、删除和到期。",
        "",
        "尚未通过本轮验收：",
        "",
        *(f"- {item['id']}：仅隔离通过。{item['scope']}" for item in review["isolated_only"]),
        *(f"- {item['id']}：{item['scope']}" for item in review["not_passed"]),
        "",
        "### 历史验收（不计入本轮）",
        "",
        f"**历史矩阵：实机通过 {coverage['fraction']} 项，仅隔离通过 {total['isolated_only']} 项，未过 {total['remaining']} 项。**",
        "",
        "| 最终归属 | 功能数 | 实机通过 | 仅隔离通过 | 未过 | 代码已合入 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    rows = [(label, groups[kind]) for kind, label in LABELS.items()]
    for label, row in [*rows, ("**合计**", total)]:
        lines.append(f"| {label} | {row['total']} | {row['device']} | {row['isolated_only']} | "
                     f"{row['remaining']} | {row['merged']} |")
    if cancelled:
        lines.extend(["", f"已取消的 {'、'.join(cancelled)} 不计入统计。"])
    return "\n".join(lines)


def main():
    path = CONTRACTS / "COVERAGE_MATRIX.json"
    matrix = json.loads(path.read_text(encoding="utf-8"))
    original = README.read_text(encoding="utf-8")
    before, start, rest = original.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        raise SystemExit("README.md 缺少进度表起止标记")
    coverage, groups, total, cancelled = summarize(matrix["features"])
    if total["total"] != matrix["architecture"]["active_scope_items"] or cancelled != matrix["architecture"]["cancelled_ids"]:
        raise ValueError("功能范围与架构清单不一致")
    table = render(coverage, groups, total, cancelled, summarize_review(matrix))
    progress = matrix["progress"]
    if matrix["coverage"] != coverage or progress["by_disposition"] != groups or progress["totals"] != total:
        matrix["coverage"] = coverage
        progress.update(by_disposition=groups, totals=total)
        path.write_text(json.dumps(matrix, ensure_ascii=False, sort_keys=True, indent=0) + "\n", encoding="utf-8")
    updated = f"{before}{start}\n\n{table}\n\n{end}{after}"
    if updated != original:
        README.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
