"""按已核对的报价比较整包采购组合。只依赖 Python 3.10+ 标准库。"""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, f"重复字段 {key}")
        out[key] = value
    return out


def fields(obj, required, optional=""):
    require(isinstance(obj, dict), "需要 JSON 对象")
    required = set(required.split())
    require(required <= obj.keys(), f"缺少字段 {sorted(required - obj.keys())}")
    extra = obj.keys() - required - set(optional.split())
    require(not extra, f"未知字段 {sorted(extra)}")


def label(s):
    require(isinstance(s, str) and s.strip() and s.isprintable(), "需要单行非空文本")
    return s


def number(n, minimum=1):
    require(type(n) is int and minimum <= n <= 10**9, f"数量应为 {minimum} 到十亿的整数")
    return n


def cents(s):
    if s is None:
        return None
    require(re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", label(s)), f"金额格式不对 {s}")
    whole, _, fraction = s.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def money(n):
    return None if n is None else f"{n // 100}.{n % 100:02d}"


def day(s):
    require(re.fullmatch(r"\d{4}-\d{2}-\d{2}", label(s)), f"日期格式不对 {s}")
    return date.fromisoformat(s)


def validate(doc):
    fields(doc, "mode as_of valid_days currency basis budget parts stock plans offers")
    require(doc["mode"] in ("demo", "research"), "mode 应为 demo 或 research")
    require(re.fullmatch("[A-Z]{3}", label(doc["currency"])), "使用三位大写币种代码")
    label(doc["basis"])
    cents(doc["budget"])
    ref, days = day(doc["as_of"]), number(doc["valid_days"], 0)
    parts = doc["parts"]
    require(isinstance(parts, dict) and parts, "物料不能为空")
    for key, spec in parts.items():
        label(key)
        label(spec)

    def quantities(items, minimum=1):
        require(isinstance(items, dict) and (items or not minimum), "物料数量表无效")
        for key, n in items.items():
            require(key in parts, f"未定义的物料 {key}")
            number(n, minimum)

    quantities(doc["stock"], 0)
    require(isinstance(doc["plans"], list) and doc["plans"], "缺少方案")
    require(isinstance(doc["offers"], list), "报价应为数组")
    seen = set()
    for p in doc["plans"]:
        fields(p, "id design needs")
        require(label(p["id"]) not in seen, "方案编号重复")
        seen.add(p["id"])
        label(p["design"])
        quantities(p["needs"])

    usable, excluded = [], {}
    seen.clear()
    for o in doc["offers"]:
        fields(o, "id variant contains price fit source observed evidence", "minimum step limit")
        key = label(o["id"])
        require(key not in seen, f"重复报价编号 {key}")
        seen.add(key)
        for field in ("variant", "source", "evidence"):
            label(o[field])
        quantities(o["contains"])
        for field in ("minimum", "step"):
            number(o.get(field, 1))
        if "limit" in o:
            number(o["limit"], 0)
        price = cents(o["price"])
        require(price != 0, "报价应大于零，复用件填入 stock")
        age = (ref - day(o["observed"])).days
        require(o["fit"] in ("match", "unknown", "mismatch"), "fit 取值无效")
        reasons = []
        if o["fit"] != "match":
            reasons.append("适配未知" if o["fit"] == "unknown" else "规格冲突")
        if price is None:
            reasons.append("缺报价")
        if not 0 <= age <= days:
            reasons.append("日期超范围")
        if o.get("limit", 1_000_000_000) < o.get("minimum", 1):
            reasons.append("可购数不足起购量")
        if reasons:
            excluded[key] = "、".join(reasons)
        else:
            usable.append(dict(o, cents=price))
    return sorted(usable, key=lambda o: o["id"]), excluded


def ceildiv(a, b):
    return (a + b - 1) // b


def pack_cap(o, demand):
    """买到一包也不再需要追加时即可截断。保留补足起购或步长的最后一档。"""
    need = max(ceildiv(demand.get(k, 0), n) for k, n in o["contains"].items())
    if need == 0:
        return 0
    first, step = o.get("minimum", 1), o.get("step", 1)
    cap = first + max(0, ceildiv(need - first, step)) * step
    if "limit" in o:
        cap = min(cap, first + (o["limit"] - first) // step * step)
    return max(0, cap)


def solve(demand, offers):
    """动态规划。固定已处理的报价后，相同未满足数量只保留最便宜的前缀。"""
    keys = sorted(demand)
    # 把覆盖同一物料的报价放在一起，便于尽早排除已经不可能买齐的分支。
    series = [(o, pack_cap(o, demand)) for o in offers if pack_cap(o, demand)]
    series.sort(key=lambda pair: min(k for k in pair[0]["contains"] if k in demand))
    remaining = {k: sum(o["contains"].get(k, 0) * cap for o, cap in series) for k in keys}
    states = {tuple(demand[k] for k in keys): (0, 0, ())}
    attempts = 0
    for o, cap in series:
        first, step = o.get("minimum", 1), o.get("step", 1)
        units = tuple(o["contains"].get(k, 0) for k in keys)
        for k, u in zip(keys, units):
            remaining[k] -= u * cap
        nxt = {}
        for left, (cost, count, basket) in states.items():
            # 剩下的报价即使全部买满也补不齐时，本行必须承担差额。
            low = max(ceildiv(v - remaining[k], u) for k, v, u in zip(keys, left, units) if u)
            high = min(cap, pack_cap(o, dict(zip(keys, left))))
            start = first + max(0, ceildiv(low - first, step)) * step
            choices = range(start, high + 1, step)
            attempts += len(choices) + 1
            require(attempts <= 1_000_000, "组合过多，请缩小相关候选后重新计算")
            if low <= 0:
                nxt[left] = min(nxt.get(left, (cost, count, basket)), (cost, count, basket))
            for n in choices:
                after = tuple(max(0, v - u * n) for v, u in zip(left, units))
                record = (cost + o["cents"] * n, count + n, basket + ((o["id"], n),))
                if after not in nxt or record < nxt[after]:
                    nxt[after] = record
            require(len(nxt) <= 50_000, "中间组合过多，请缩小相关候选")
        states = nxt
    cost, _, basket = states[(0,) * len(keys)]
    return cost, dict(basket)


def compare(doc):
    offers, excluded = validate(doc)
    budget = cents(doc["budget"])
    result = {k: doc[k] for k in ("mode", "as_of", "valid_days", "currency", "basis", "budget")}
    result.update(excluded=excluded, plans=[])
    for plan in doc["plans"]:
        need, stock = plan["needs"], doc["stock"]
        demand = {k: n - stock.get(k, 0) for k, n in need.items() if n > stock.get(k, 0)}
        capacity = {k: 0 for k in demand}
        for o in offers:
            cap = pack_cap(o, demand)
            for k, n in o["contains"].items():
                if k in demand:
                    capacity[k] += n * cap
        gaps = {k: n - capacity[k] for k, n in demand.items() if n > capacity[k]}
        cost, basket = solve({k: n for k, n in demand.items() if k not in gaps}, offers)
        lines, available = [], dict(stock)
        for o in offers:
            n = basket.get(o["id"], 0)
            if n:
                lines.append({"offer": o["id"], "packs": n, "subtotal": money(n * o["cents"])})
                for k, qty in o["contains"].items():
                    available[k] = available.get(k, 0) + qty * n
        result["plans"].append({
            "id": plan["id"], "design": plan["design"], "lines": lines,
            "surplus": {k: n - need.get(k, 0) for k, n in available.items() if n > need.get(k, 0)},
            "minimum_shortfall": gaps,
            "uncovered": {k: n - available.get(k, 0) for k, n in need.items() if n > available.get(k, 0)},
            "subtotal": money(cost), "total": None if gaps else money(cost),
            "within_budget": None if gaps or budget is None else cost <= budget,
        })
    return result


def summary(result):
    if result["mode"] == "demo":
        print("【演示】以下全部为虚构数据。")
    print(result["as_of"], result["currency"], result["basis"], "预算", result["budget"] or "未给")
    for p in result["plans"]:
        print(f"\n{p['id']} · {p['design']}")
        for line in p["lines"]:
            print(f"  {line['offer']} × {line['packs']} 包  {line['subtotal']}")
        if p["total"] is None:
            print("已知小计", p["subtotal"], "总价未知，当前小计未覆盖", p["uncovered"])
            print("即使买足所有有效报价的限额，至少还缺", p["minimum_shortfall"])
        else:
            state = {True: "预算内", False: "超预算", None: "无预算基准"}[p["within_budget"]]
            print("合计", p["total"], state)
        if p["surplus"]:
            print("余量", p["surplus"])
    for key, reason in result["excluded"].items():
        print("未计入", key, reason)
    print("\n仅核算输入范围。适配、报价真实性与实物验收另行核对。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        doc = json.loads(args.file.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        result = compare(doc)
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        summary(result)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
