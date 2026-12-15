#!/usr/bin/env python3
"""Update the README progress table from the per-feature coverage matrix."""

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


def render(features):
    groups = {label: Counter() for label in LABELS.values()}
    cancelled = []
    for feature in features:
        kind = feature["architecture"]["disposition"]
        if kind == "cancelled":
            cancelled.append(feature["id"])
            continue
        progress = feature["progress"]
        counts = groups[LABELS[kind]]
        counts["total"] += 1
        for key in ("merged", "isolated", "device"):
            counts[key] += progress[key]
        passed = progress["device"] or progress["isolated"]
        counts["open"] += not (progress["merged"] and passed)

    total = sum(groups.values(), Counter())
    groups["**合计**"] = total
    lines = [
        f"**功能实机通过 {total['device']}/{total['total']} 项，"
        f"尚余 {total['total'] - total['device']} 项待实机验收；"
        f"隔离功能通过 {total['isolated']}/{total['total']} 项。**",
        "",
        "| 最终归属 | 功能数 | 代码已合入 | 隔离通过 | 实机通过 | 待实机验收 | 未收口 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, row in groups.items():
        lines.append(
            f"| {label} | {row['total']} | {row['merged']} | {row['isolated']} | "
            f"{row['device']} | {row['total'] - row['device']} | {row['open']} |"
        )
    if cancelled:
        lines.extend(["", f"已取消的 {'、'.join(cancelled)} 不计入统计。"])
    return "\n".join(lines)


def main():
    matrix = json.loads((CONTRACTS / "COVERAGE_MATRIX.json").read_text(encoding="utf-8"))
    original = README.read_text(encoding="utf-8")
    before, start, rest = original.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        raise SystemExit("README.md 缺少进度表起止标记")
    table = render(matrix["features"])
    updated = f"{before}{start}\n\n{table}\n\n{end}{after}"
    if updated != original:
        README.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
