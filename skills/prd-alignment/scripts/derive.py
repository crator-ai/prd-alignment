#!/usr/bin/env python3
"""PRD 单一源头对齐：校验 PRD，并从它派生全部下游产物。

用法：python3 derive.py <PRD文件夹> [--check | --release] [选项]

  不带开关   校验，并重新生成 派生/ 里的全部产物
  --check    只校验，不写文件
  --release  下发：校验通过后生成全部产物，并存一份本版本的快照，作为下一版对比的基线
  --init     从模板起一份新的 PRD 文件夹（连同配置、估时表、测试结果表）
  --impact 编号 [编号…]   改之前先看：动这些编号会碰到哪些功能、页面和用例。不写文件
  --status   现在到哪了、下一步该做什么。不写文件
  --json     和 --check 或 --status 一起用：结果以 JSON 输出，给 AI 助手和脚本读

  选项（也可以写进 <PRD文件夹>/配置.json，日常就只用敲 PRD 文件夹）：
  --estimate  估时表 csv            → 开发评估表
  --prototype 原型 html             → 产品与需求一体页里的原型区
  --results   测试结果 csv          → 回填到测试用例，算通过率
  --junit     JUnit 格式的测试报告  → 测试名里带验收编号的，自动记成对应用例的结果
  --code      代码和测试所在的目录  → 实现追踪：哪些规则、验收在代码里被引用到了

产物写到 <PRD文件夹>/派生/。脚本只读 PRD 文件夹第一层的 .md，不读 派生/ 里的内容。
"""
import argparse, csv, datetime, hashlib, html, json, re, shutil, sys
from pathlib import Path

F_ID = r"M\d{2}-F\d{2}"
REF = re.compile(rf"({F_ID}(?:-(?:R|AC)\d+)?)|\b([PECDQ]\d{{2}}|S\d|CR\d{{2,}})\b")
STATES = ("空", "加载", "失败", "无权限")
FLOW = "主链路"


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def refs(text):
    return [a or b for a, b in REF.findall(text)]


def fid_of(i):
    return i[:7] if re.match(F_ID, i) else None


def ver_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def split_ends(s):
    return [e for e in re.split(r"[、,，/]", s) if e.strip()]


# ---------- 读入与解析 ----------

def load(prd):
    """返回 [(文件名不带扩展名, 所在标题, 行)]。"""
    files = sorted(prd.glob("*.md")) if prd.is_dir() else [prd]
    if not files:
        sys.exit(f"{prd} 里没有 .md 文件")
    rows = []
    for f in files:
        heading = ""
        for no, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.match(r"#{1,6} ", line):
                heading = line.lstrip("#").strip()
            rows.append((f.stem, heading, line, no))
    return rows


def parse(rows):
    M = dict(funcs={}, listing={}, ch3=set(), mods={}, pubs={}, crs={}, flow=[], flow_at=None,
             chapters={}, version=None, raw=[], title="", where={})
    cur = cur_s = cur_mod = chap = None
    in_flow = in_perm = False
    section = 0
    sect = None
    for file, heading, line, no in rows:
        at = dict(file=file, heading=heading)
        m = re.match(rf"\| ({F_ID}-(?:R|AC)\d+|[PECDQ]\d{{2}}|CR\d{{2,}}) \|", line) or re.match(rf"#{{2,4}} ({F_ID}) ", line) \
            or re.match(r"\*\*(S\d) ", line)
        if m:
            M["where"].setdefault(m[1], (file, no))   # 第一次出现的地方，报错时指给人看
        if re.match(r"#{1,6} ", line):
            cur_s = None
            if not M["title"] and line.startswith("# "):
                M["title"] = heading
            m = re.match(rf"#{{2,4}} ({F_ID}) (.+)", line)
            if m:
                cur = M["funcs"][m[1]] = dict(name=m[2].strip(), prio="", ends="", status="", deps="无", dep_ids=[],
                                              impact_ids=[], qs=[], rules={}, acs=[], states=[], text=[], **at)
                section = 0
                continue
            cur = None
            m = re.match(r"#{1,3} (M\d{2}) (.+)", line)
            if m:
                cur_mod = M["mods"][m[1]] = dict(name=m[2].strip(), deps=[], **at)
            if line.startswith(("# ", "## ")):
                m = re.match(r"## (\d+) ", line)
                chap = int(m[1]) if m else None
                sect = dict(file=file, title=heading, lines=[])
                M["raw"].append(sect)
            elif sect is not None:
                sect["lines"].append(line)
            in_flow = "2.2 主链路" in line
            in_perm = "权限矩阵" in line
            if in_flow:
                M["flow_at"] = at
            continue
        if cur is None and sect is not None:
            sect["lines"].append(line)
        if in_flow:
            M["flow"].append(line)
        if in_perm:
            M["chapters"].setdefault("权限矩阵", []).append(line)
        if chap in (5, 6, 7):
            M["chapters"].setdefault(f"第 {chap} 章", []).append(line)
        m = re.match(r"\| 版本 \| (v\d+(?:\.\d+)*)", line)
        if m and not M["version"]:
            M["version"] = m[1]
        if line.startswith("- 依赖的其他模块：") and cur_mod and cur is None:
            cur_mod["deps"] = re.findall(r"M\d{2}", line)
        m = re.match(r"\*\*(S\d) ", line)
        if m and cur is None:
            cur_s = M["pubs"][m[1]] = dict(kind="S", text=[line], **at)
            continue
        if cur is not None:
            cur["text"].append(line)
            m = re.match(r"\*\*(\d+) ", line)
            if m:
                section = int(m[1])
                if section == 10:
                    cur["qs"] = re.findall(r"Q\d{2}", line)
            if line.startswith("- 依赖："):
                cur["deps"] = line[5:].strip()
                cur["dep_ids"] = re.findall(F_ID, line)
            if line.startswith("- 影响："):
                cur["impact_ids"] = re.findall(F_ID, line)
            if line.startswith("|"):
                c = cells(line)
                if re.fullmatch(rf"{F_ID}-R\d+", c[0]):
                    cur["rules"][c[0]] = c[1] if len(c) > 1 else ""
                elif re.fullmatch(rf"{F_ID}-AC\d+", c[0]):
                    cur["acs"].append(c)
                elif section == 6 and c[0] in STATES:
                    cur["states"].append(c)
            continue
        if not line.startswith("|"):
            continue
        if cur_s is not None:
            cur_s["text"].append(line)
            continue
        c = cells(line)
        if re.fullmatch(F_ID, c[0]) and len(c) == 5:           # 模块功能列表：编号|名称|优先级|状态|涉及端
            M["listing"][c[0]] = c
        elif re.match(r"M\d{2} ", c[0]) and len(c) > 1 and re.fullmatch(F_ID, c[1]):
            M["ch3"].add(c[1])                                  # 总览第 3 章
        elif re.fullmatch(r"[PECD]\d{2}", c[0]):
            M["pubs"][c[0]] = dict(kind=c[0][0], text=[line], **at)
        elif re.fullmatch(r"Q\d{2}", c[0]):
            M["pubs"][c[0]] = dict(kind="Q", text=[line], title=c[1] if len(c) > 1 else "",
                                   open="待确认" in c[-1] and "已确认" not in c[-1], **at)
        elif re.fullmatch(r"CR\d{2,}", c[0]):
            c += [""] * (6 - len(c))
            M["crs"][c[0]] = dict(ver=c[1], date=c[2], source=c[3], what=c[4], direct=c[5], **at)
    for fid, c in M["listing"].items():
        if fid in M["funcs"]:
            M["funcs"][fid].update(prio=c[2], status=c[3], ends=c[4])
    return M


def edges(M):
    """引用关系：(谁, 提到了谁)。反过来看就是反向链接。"""
    E = set()
    for fid, f in M["funcs"].items():
        E |= {(fid, r) for r in refs("\n".join(f["text"])) if r[:7] != fid}
    for pid, p in M["pubs"].items():
        E |= {(pid, r) for r in refs("\n".join(p["text"])) if r != pid}
    for cid, c in M["crs"].items():
        E |= {(cid, r) for r in refs(c["direct"])}
    E |= {(FLOW, r) for r in refs("\n".join(M["flow"]))}
    return E


# ---------- 快照与变更对比 ----------

def snapshot(M):
    h = lambda s: hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]
    items = {}
    for fid, f in M["funcs"].items():
        items[fid] = h("\n".join(f["text"]))
        items.update({r: h(t) for r, t in f["rules"].items()})
        items.update({a[0]: h("|".join(a)) for a in f["acs"]})
    items.update({i: h("\n".join(p["text"])) for i, p in M["pubs"].items() if p["kind"] != "Q"})
    items.update({k: h("\n".join(v)) for k, v in M["chapters"].items()})
    texts = {}
    for f in M["funcs"].values():
        texts.update(f["rules"])
        texts.update({a[0]: f"前置：{a[1]}；操作：{a[2]}；预期：{a[3]}" for a in f["acs"] if len(a) >= 4})
    texts.update({i: " ｜ ".join(c for c in cells(p["text"][0])[1:] if c) for i, p in M["pubs"].items() if p["kind"] in "PECD"})
    return dict(version=M["version"], items=items, texts=texts)


def before_after(prev, cur, only=None):
    """相对上一版快照，每个变了的编号的改前与改后。"""
    d, old, new, lines = diff(prev, cur), prev.get("texts", {}), cur["texts"], []
    keep = lambda i: only is None or only(i)
    lines += [f"- **{i}**（新增）：{new[i]}" for i in d["added"] if i in new and keep(i)]
    for i in d["changed"]:
        if i in new and keep(i):
            lines += [f"- **{i}**", f"  - 改前：{old[i]}", f"  - 改后：{new[i]}"] if i in old else [f"- **{i}**（修改；上一版快照没有存原文）：{new[i]}"]
    lines += [f"- **{i}**（删除）：{old[i]}" for i in d["removed"] if i in old and keep(i)]
    return lines


def diff(old, new):
    o, n = old["items"], new["items"]
    return dict(added=sorted(set(n) - set(o)), removed=sorted(set(o) - set(n)),
                changed=sorted(k for k in set(o) & set(n) if o[k] != n[k]))


def load_snapshots(snap_dir, version):
    """返回 (上一版快照, 本版本已下发的快照)。"""
    prev = same = None
    for p in sorted(snap_dir.glob("v*.json")) if snap_dir.is_dir() else []:
        s = json.loads(p.read_text(encoding="utf-8"))
        if s["version"] == version:
            same = s
        elif ver_key(s["version"]) < ver_key(version) and (prev is None or ver_key(s["version"]) > ver_key(prev["version"])):
            prev = s
    return prev, same


def declared(M):
    """本版本变更记录里登记的直接改动。"""
    ids = set()
    for c in M["crs"].values():
        if c["ver"] == M["version"]:
            ids |= set(refs(c["direct"]))
            ids |= {f"第 {n} 章" for n in re.findall(r"[567]", "".join(re.findall(r"第[ 567、，,和]+章", c["direct"])))}
            ids |= {"权限矩阵"} & set(re.findall("权限矩阵", c["direct"]))
    return ids


def undeclared(M, d, dec):
    """实际变了、但变更记录没登记的内容，按功能归并成一条条提示。"""
    def covered(i):
        f = fid_of(i)
        if not f:
            return i in dec
        if i == f:                                     # 功能卡片：登记了功能或它的任意规则、验收都算
            return any(x[:7] == f for x in dec)
        return i in dec or f in dec                    # 规则、验收：登记了它自己或所属功能
    msgs, by_f = [], {}
    for i in d["added"] + d["changed"] + d["removed"]:
        if covered(i):
            continue
        f = fid_of(i)
        if f:
            by_f.setdefault(f, []).append(i)
        elif i in d["removed"]:
            msgs.append(f"{i}：被删掉了。公共编号不删行，把内容改成「（已废弃：原因）」")
        else:
            msgs.append(f"{i}：内容变了，但 {M['version']} 的变更记录「直接改动」里没有登记")
    for f, ids in sorted(by_f.items()):
        if f in d["removed"]:
            msgs.append(f"{f}：功能卡片被删掉了。功能不删除，把状态改为「已废弃」留在清单里")
            continue
        leaves = [i for i in ids if i != f]
        what = "、".join(leaves) if leaves else f"{f} 的卡片内容"
        msgs.append(f"{what} 变了，但 {M['version']} 的变更记录「直接改动」里没有登记")
    return msgs


# ---------- 校验 ----------

def check(M, E, estimate, demo, prev, same):
    errs, warns = [], []
    funcs, pubs, crs = M["funcs"], M["pubs"], M["crs"]
    rules = {r for f in funcs.values() for r in f["rules"]}
    acs = {a[0] for f in funcs.values() for a in f["acs"]}
    for name, ids in (("总览第 3 章功能清单", M["ch3"]), ("模块功能列表", set(M["listing"]))):
        for fid in sorted(ids ^ set(funcs)):
            errs.append(f"{fid}：{name}与功能卡片不一致")
    for fid, f in funcs.items():
        if not f["acs"]:
            errs.append(f"{fid}：没有验收标准")
        if {s[0] for s in f["states"]} != set(STATES):
            errs.append(f"{fid}：「状态与异常」必须有 空/加载/失败/无权限 四行")
        cov = set()
        for ac in f["acs"]:
            if len(ac) != 5 or not all(ac[1:4]):
                errs.append(f"{ac[0]}：验收标准必须是 编号|前置条件|操作|预期结果|覆盖规则")
                continue
            cov |= {f"{fid}-{r}" for r in re.findall(r"R\d+", ac[4])}
        for r in sorted(cov - set(f["rules"])):
            errs.append(f"{fid}：验收标准引用了不存在的规则 {r}")
        for r in sorted(set(f["rules"]) - cov):
            errs.append(f"{r}：没有任何验收标准覆盖")
    known = set(funcs) | rules | acs | set(pubs) | set(crs)
    for _, dst in sorted(E):
        if dst not in known:
            errs.append(f"{dst}：被引用但没有定义")
    errs = sorted(set(errs), key=errs.index)
    # 主链路
    if not M["flow_at"]:
        errs.append("缺少「2.2 主链路」一节")
    else:
        in_flow = {fid_of(d) for s, d in E if s == FLOW}
        for fid in sorted(f for f, v in funcs.items() if v["prio"] == "P0" and f not in in_flow):
            errs.append(f"{fid}：是 P0 功能，但没有出现在「2.2 主链路」里")
    # 变更记录
    if not M["version"]:
        errs.append("总览头部没有版本号（需要一行「| 版本 | v1.0 … |」）")
    elif not crs:
        errs.append("缺少变更记录：第 10 章要有以 CR 编号开头的行（变更|版本|日期|来源|改了什么|直接改动）")
    else:
        mine = [c for c in crs.values() if c["ver"] == M["version"]]
        if not mine:
            errs.append(f"当前版本 {M['version']} 在变更记录里没有任何一条变更")
        for cid, c in crs.items():
            if not c["source"]:
                errs.append(f"{cid}：变更记录的「来源」不能为空")
            if c["direct"] not in ("无", "全部") and not (refs(c["direct"]) or re.search(r"第[ 567、，,和]+章|权限矩阵", c["direct"])):
                errs.append(f"{cid}：「直接改动」要写改了的编号（或「第 6 章」「权限矩阵」）；只调结构写「无」，首版写「全部」")
        dec = declared(M)
        cur = snapshot(M)
        if same and any(diff(same, cur).values()):
            d = diff(same, cur)
            ids = d["added"] + d["changed"] + d["removed"]
            shown = "、".join(ids[:8]) + (f" 等 {len(ids)} 处" if len(ids) > 8 else "")
            errs.append(f"{M['version']} 已经下发过，之后内容又变了（{shown}）。请升版本号，并在变更记录里登记这次变更")
        elif prev:
            d = diff(prev, cur)
            errs += undeclared(M, d, dec)
            touched = set(d["added"] + d["changed"] + d["removed"])
            for i in sorted(dec - touched):
                if not i.startswith("Q") and not any(t[:7] == i for t in touched):
                    warns.append(f"{i}：变更记录登记了它，但相对 {prev['version']} 没有变化")
    # 估时表、原型
    if estimate is not None:
        for fid in sorted(set(funcs) - set(estimate)):
            warns.append(f"{fid}：估时表里还没有这一行，评估表里会显示「未估时」")
        for fid in sorted(set(estimate) - set(funcs) - {"公共"}):
            warns.append(f"{fid}：估时表里有，PRD 里没有")
    # 页面与功能的对应关系：页面清单「承载的功能」是唯一依据，第一个是主功能
    page_funcs = {p: list(dict.fromkeys(f for f in map(fid_of, refs(v["text"][0])) if f in funcs))
                  for p, v in pubs.items() if v["kind"] == "P"}
    for p, fs in sorted(page_funcs.items()):
        if not fs:
            errs.append(f"{p}：页面清单里没有写它承载哪个功能")
    hosted = {f for fs in page_funcs.values() for f in fs}
    for fid in sorted(set(funcs) - hosted):
        warns.append(f"{fid}：没有任何页面承载它（没有界面的功能可以忽略）")
    if demo is not None:
        dr = set()
        for v in re.findall(r'data-req="([^"]+)"', demo):
            dr |= set(v.split())
        for ref in sorted(dr - known):
            errs.append(f"原型里标注的 {ref} 在 PRD 里不存在")
        for fid in sorted(set(funcs) - {r[:7] for r in dr}):
            errs.append(f"{fid}：原型里没有任何页面或元素标注它")
        proto_pages = {}
        for tag in re.findall(r'<[^>]*data-page="P\d{2}"[^>]*>', demo):
            pid = re.search(r'data-page="(P\d{2})"', tag)[1]
            req = re.search(r'data-req="([^"]*)"', tag)
            proto_pages[pid] = {fid_of(x) for x in (req[1].split() if req else [])} - {None}
        for p in sorted(set(page_funcs) - set(proto_pages)):
            errs.append(f"{p}：原型里没有这个页面")
        for p, fs in sorted(proto_pages.items()):
            for f in sorted(fs - set(page_funcs.get(p, []))):
                errs.append(f"{p}：原型说这一页承载 {f}，但页面清单里 {p} 没有列它。两边要一致，以页面清单为准")
        if "prdGo" not in demo:
            errs.append("原型没有提供 window.prdGo(页面编号)，一体页没法带着它跳到指定页面")
        if "attr(data-req)" in demo:
            warns.append("原型用样式把需求编号显示在了界面上。原型区只放产品界面，编号和说明由描述区显示")
    # 提醒（不拦截）
    used = {d for _, d in E}
    for i, p in sorted(pubs.items()):
        by_value = p["kind"] == "D" and cells(p["text"][0])[1] in ("优先级", "功能状态")   # 这两个字典按取值用，不靠编号引用
        if p["kind"] in "PECD" and i not in used and "已废弃" not in p["text"][0] and not by_value:
            warns.append(f"{i}：定义了但没有任何地方引用")
    blocked = {}
    for fid, f in funcs.items():
        for q in f["qs"]:
            if pubs.get(q, {}).get("open") and f["prio"] == "P0":
                blocked.setdefault(q, []).append(fid)
    if blocked:
        fs = sorted({f for v in blocked.values() for f in v})
        n_open = sum(1 for v in pubs.values() if v["kind"] == "Q" and v["open"])
        warns.append(f"{n_open} 条待定问题还没确认，其中 {len(blocked)} 条（{'、'.join(sorted(blocked))}）"
                     f"卡着 {len(fs)} 个 P0 功能：{'、'.join(fs)}")
    # 环节之间的交接条件（提醒，不拦截）
    for fid, f in funcs.items():
        open_q = [q for q in f["qs"] if pubs.get(q, {}).get("open")]
        if f["status"] in ("开发中", "已上线") and open_q:
            warns.append(f"{fid}：状态已经是「{f['status']}」，但 {'、'.join(open_q)} 还没确认")
    return errs, warns


# ---------- 影响范围 ----------

def impact(M, E, cid):
    """一条变更的影响。登记到规则就按规则算，登记到整个功能就按功能算，这样范围不会被放大。

    why  必须回归：引用了被改的那条规则或公共项；或者整个功能被改，而它依赖、引用了这个功能。
    weak 留意：只改了某功能的个别规则，而它依赖或提到这个功能（没有点名被改的那条规则）。
    """
    funcs = M["funcs"]
    direct = M["crs"][cid]["direct"]
    ids = set(funcs) if direct == "全部" else set(refs(direct))
    whole = {i for i in ids if i in funcs}
    df = sorted({fid_of(i) for i in ids if fid_of(i) in funcs})
    dp = sorted(i for i in ids if not fid_of(i))
    why, weak = {}, {}
    for g, f in funcs.items():
        if g in df:
            continue
        mine = {d for s, d in E if s == g}
        strong = [f"依赖 {d}" for d in sorted(whole) if d in f["dep_ids"]]
        exact = sorted(d for d in mine if d in ids and d not in f["dep_ids"]
                       or (fid_of(d) in whole and d not in whole))
        if exact:
            strong.append("引用了 " + "、".join(exact))
        strong += [f"{d} 标注会影响它" for d in sorted(whole) if g in funcs[d]["impact_ids"] and d not in f["dep_ids"]]
        if strong:
            why[g] = strong
            continue
        loose = [f"依赖 {d}" for d in df if d in f["dep_ids"]]
        loose += [f"提到 {d}" for d in df if d not in f["dep_ids"] and any(fid_of(x) == d for x in mine)]
        loose += [f"{d} 标注会影响它" for d in df if g in funcs[d]["impact_ids"] and d not in f["dep_ids"]]
        if loose:
            weak[g] = sorted(set(loose), key=loose.index)
    pubs = sorted(p for p, v in M["pubs"].items() if v["kind"] in "ECDS" and p not in dp
                  and any(d in ids or fid_of(d) in whole for s, d in E if s == p))
    pages = sorted(p for p, v in M["pubs"].items() if v["kind"] == "P"
                   and {fid_of(d) for s, d in E if s == p} & set(df))
    mods = sorted({f[:3] for f in df} | {g[:3] for g in why})
    return dict(ids=ids, whole=whole, df=df, dp=dp, why=why, weak=weak, pubs=pubs, pages=pages, mods=mods)


# ---------- 生成物 ----------

def link(M, i):
    """Obsidian 写法的链接：[[文件#标题|显示名]]。"""
    if i == FLOW:
        at = M["flow_at"]
    elif fid_of(i):
        at = M["funcs"].get(fid_of(i))
    else:
        at = M["pubs"].get(i) or M["crs"].get(i)
    return f"[[{at['file']}#{at['heading']}|{i}]]" if at else i


def backlink_index(M, E, src):
    L = lambda ids: "、".join(link(M, i) for i in ids) or "无"
    T = lambda ids: L(ids).replace("|", "\\|")          # 表格里的链接，竖线要转义
    back = {}
    for s, d in E:
        back.setdefault(d, set()).add(s)
    hist = {}
    for cid, c in sorted(M["crs"].items()):
        for r in refs(c["direct"]):
            hist.setdefault(fid_of(r) or r, []).append(f"{link(M, cid)}（{c['ver']}）")
    out = [f"# 关联索引\n\n> 由 `derive.py` 从《{src}》算出，不要手改。每个编号列出它引用了谁、谁引用了它、哪次变更动过它。",
           "> 链接是 Obsidian 写法：把 PRD 文件夹当作库打开就能点着跳转；在别处看时，方括号里竖线后面是编号。\n",
           "## 模块\n", "| 模块 | 依赖 | 被依赖 |", "|---|---|---|"]
    for mid, m in M["mods"].items():
        rev = [x for x, v in M["mods"].items() if mid in v["deps"]]
        out.append(f"| [[{m['file']}\\|{mid} {m['name']}]] | {'、'.join(m['deps']) or '无'} | {'、'.join(rev) or '无'} |")
    out.append("\n## 功能\n")
    for fid, f in M["funcs"].items():
        rev_dep = sorted(g for g, v in M["funcs"].items() if fid in v["dep_ids"])
        out_refs = sorted({d for s, d in E if s == fid} - set(f["dep_ids"]))
        in_refs = sorted({s for d, ss in back.items() if fid_of(d) == fid for s in ss} - set(rev_dep))
        out += [f"### {fid} {f['name']}",
                f"- 原文：{link(M, fid)} ｜ {f['prio']} ｜ {f['status']} ｜ {f['ends']}",
                f"- 它依赖：{L(f['dep_ids'])}", f"- 依赖它的：{L(rev_dep)}",
                f"- 它提到：{L(out_refs)}", f"- 提到它的：{L(in_refs)}"]
        for r in f["rules"]:
            if r in back:
                out.append(f"- 规则 {r[8:]} 被引用：{L(sorted(back[r]))}")
        qs = [f"{link(M, q)}（{'待确认' if M['pubs'].get(q, {}).get('open') else '已确认'}）" for q in f["qs"]]
        out += [f"- 待定问题：{'、'.join(qs) or '无'}", f"- 变更历史：{'、'.join(hist.get(fid, [])) or '无'}", ""]
    out += ["## 公共内容\n", "| 编号 | 被谁引用 | 变更历史 |", "|---|---|---|"]
    for i, p in sorted(M["pubs"].items()):
        if p["kind"] != "Q":
            out.append(f"| {T([i])} | {T(sorted(back.get(i, [])))} | {'、'.join(hist.get(i, [])).replace('|', chr(92) + '|') or '无'} |")
    out += ["\n## 待定问题\n", "| 编号 | 状态 | 问题 | 被谁引用 |", "|---|---|---|---|"]
    for i, p in sorted(M["pubs"].items()):
        if p["kind"] == "Q":
            out.append(f"| {T([i])} | {'待确认' if p['open'] else '已确认'} | {p['title']} | {T(sorted(back.get(i, [])))} |")
    out += ["\n## 变更\n", "| 变更 | 版本 | 来源 | 直接改动 | 必须回归 |", "|---|---|---|---|---|"]
    for cid, c in sorted(M["crs"].items()):
        im = impact(M, E, cid)
        out.append(f"| {T([cid])} | {c['ver']} | {c['source']} | {T(im['df'] + im['dp'])} | {T(sorted(im['why']))} |")
    return "\n".join(out) + "\n"


def release_note(M, E, prev, src):
    funcs, ver = M["funcs"], M["version"]
    name = lambda f: f"{f} {funcs[f]['name']}（{funcs[f]['file']}.md）"
    mine = {cid: c for cid, c in sorted(M["crs"].items()) if c["ver"] == ver}
    out = [f"# 下发说明 {ver}\n", f"> 由 `derive.py` 从《{src}》算出，不要手改。各角色只看自己那一节，就知道这一版要做什么、要重新看哪里。\n",
           "## 这一版改了什么\n", "| 变更 | 日期 | 来源 | 改了什么 |", "|---|---|---|---|"]
    out += [f"| {cid} | {c['date']} | {c['source']} | {c['what']} |" for cid, c in mine.items()]
    all_df, all_why, all_weak, pages, dec, whole = set(), {}, {}, set(), set(), set()
    out.append("\n## 影响范围\n")
    for cid, c in mine.items():
        im = impact(M, E, cid)
        all_df |= set(im["df"])
        pages |= set(im["pages"])
        dec |= im["ids"]
        whole |= im["whole"]
        for g, rs in im["why"].items():
            all_why.setdefault(g, []).extend(rs)
        for g, rs in im["weak"].items():
            all_weak.setdefault(g, []).extend(rs)
        parts = lambda f: "整个功能" if f in im["whole"] else "、".join(sorted(i[8:] for i in im["ids"] if i[:7] == f and i != f))
        out += [f"### {cid} {c['what']}",
                f"- 来源：{c['source']}",
                f"- 直接改动的功能：{'；'.join(f'{name(f)}：{parts(f)}' for f in im['df']) or '无'}",
                f"- 直接改动的公共项：{'、'.join(im['dp']) or '无'}",
                f"- 涉及模块：{'、'.join(m + ' ' + M['mods'][m]['name'] if m in M['mods'] else m for m in im['mods']) or '无'}",
                f"- 涉及页面：{'、'.join(im['pages']) or '无'}",
                f"- 引用了被改内容、要同步检查的公共项：{'、'.join(im['pubs']) or '无'}"]
        out.append("- 必须回归的功能（引用了被改的内容）：" + ("" if im["why"] else "无"))
        out += [f"  - {name(g)}：{'；'.join(rs)}" for g, rs in sorted(im["why"].items())]
        out.append("- 留意的功能（依赖或提到被改的功能，但没有点名被改的规则）：" + ("" if im["weak"] else "无"))
        out += [f"  - {name(g)}：{'；'.join(rs)}" for g, rs in sorted(im["weak"].items())]
        out.append("")
    all_why = {g: rs for g, rs in all_why.items() if g not in all_df}
    all_weak = {g: rs for g, rs in all_weak.items() if g not in all_df and g not in all_why}
    changed_rules = {i for i in dec if "-R" in i}
    if prev:
        d = diff(prev, snapshot(M))
        out += [f"## 相对 {prev['version']} 实际变了什么\n", "| 类型 | 编号 |", "|---|---|"]
        for label, key in (("新增", "added"), ("修改", "changed"), ("删除", "removed")):
            ids = [i for i in d[key] if not re.fullmatch(F_ID, i)]
            out.append(f"| {label} | {'、'.join(ids) or '无'} |")
        out.append("")
        ba = before_after(prev, snapshot(M))
        if ba:
            out += ["### 改前与改后\n"] + ba + [""]
        touched = set(d["added"] + d["changed"])
        changed_rules |= {i for i in touched if "-R" in i}
        retest = {i for i in touched if "-AC" in i}
        chapters = sorted(i for i in touched | set(d["removed"]) if i in M["chapters"])
        # 卡片变了但规则和验收都没变（比如只改了字段表）：整张卡片的用例都重测
        whole |= {f for f in touched if f in funcs and not any(i[:7] == f and i != f for i in touched)}
    else:
        out += ["## 相对上一版实际变了什么\n", "这是第一次下发，没有上一版快照可比。\n"]
        retest = set()
        chapters = []
        whole |= all_df
    for f in all_df:
        for ac in funcs[f]["acs"]:
            if f in whole or ac[0] in dec or {f"{f}-{r}" for r in re.findall(r"R\d+", ac[4])} & changed_rules:
                retest.add(ac[0])
    out.append("## 各角色看什么\n")
    label = {"第 5 章": "总览第 5 章 数据字段", "第 6 章": "总览第 6 章 非功能要求", "第 7 章": "总览第 7 章 明确不做什么",
             "权限矩阵": "公共内容的权限矩阵"}
    out += ["### 全员", f"- 这些部分有改动，所有角色都要重看：{'、'.join(label[c] for c in chapters) or '无'}", ""]
    ends = []
    for f in funcs.values():
        ends += [e for e in split_ends(f["ends"]) if e not in ends]
    for e in ends:
        pick = lambda fs: [f for f in sorted(fs) if e in split_ends(funcs[f]["ends"])]
        out += [f"### {e}", f"- 要改的：{'；'.join(name(f) for f in pick(all_df)) or '无'}",
                f"- 必须回归的：{'；'.join(name(g) for g in pick(all_why)) or '无'}",
                f"- 留意的：{'、'.join(pick(all_weak)) or '无'}", ""]
    n_reg = sum(len(funcs[g]["acs"]) for g in all_why)
    rest = "、".join(f"{f} 的 {n} 条" for f in sorted(all_df)
                    if (n := sum(1 for a in funcs[f]["acs"] if a[0] not in retest)))
    out += ["### 测试", f"- 必须重测的用例（验收标准变了，或它覆盖的规则变了）：{'、'.join('TC-' + a for a in sorted(retest)) or '无'}",
            f"- 建议回归的用例（直接改动的功能里其余的用例）：{rest or '无'}",
            f"- 必须回归的功能：{'、'.join(sorted(all_why)) or '无'}（共 {n_reg} 条验收用例）",
            f"- 留意的功能：{'、'.join(sorted(all_weak)) or '无'}", "",
            "### 设计与原型", f"- 需要更新的页面：{'、'.join(sorted(pages)) or '无'}", "",
            "### 产品与需求方", "这一版直接改动的功能上还没确认的待定问题："]
    open_q = sorted({q for f in all_df for q in funcs[f]["qs"] if M["pubs"].get(q, {}).get("open")})
    out += [f"- {q} {M['pubs'][q]['title']}" for q in open_q] or ["- 无"]
    return "\n".join(out) + "\n", sorted(retest)


# ---------- 产品与需求一体页 ----------

def md_inline(s, known):
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    return REF.sub(lambda m: f'<a class="ref" data-ref="{m[0]}">{m[0]}</a>' if m[0] in known else m[0], s)


def md_block(lines, known):
    """只认 PRD 里用到的几种写法：表格、有序和无序列表、小标题、引用、段落。"""
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            body = [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            trs = []
            for r in body:
                rid = r[0] if REF.fullmatch(r[0]) and r[0] in known else ""
                first = html.escape(r[0]) if rid else md_inline(r[0], known)
                tds = f"<td>{first}</td>" + "".join(f"<td>{md_inline(c, known)}</td>" for c in r[1:])
                trs.append(f'<tr data-id="{rid}">{tds}</tr>' if rid else f"<tr>{tds}</tr>")
            ths = "".join(f"<th>{md_inline(c, known)}</th>" for c in rows[0])
            out.append(f'<div class="tw"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>')
            continue
        for pat, tag in ((r"\d+\. ", "ol"), (r"\s*- ", "ul")):
            if re.match(pat, ln):
                items = []
                while i < len(lines) and re.match(pat, lines[i]):
                    items.append(f"<li>{md_inline(re.sub('^' + pat, '', lines[i]), known)}</li>")
                    i += 1
                out.append(f"<{tag}>{''.join(items)}</{tag}>")
                break
        else:
            m = re.match(r"#{3,6} (.+)", ln)
            if m:
                out.append(f"<h4>{md_inline(m[1], known)}</h4>")
            elif ln.startswith(">"):
                if "填写说明" not in ln:
                    out.append(f'<p class="note">{md_inline(ln.lstrip("> "), known)}</p>')
            elif ln.strip():
                out.append(f"<p>{md_inline(ln, known)}</p>")
            i += 1
    return "".join(out)


def card_sections(f, known):
    secs, cur = [], None
    for ln in f["text"]:
        m = re.match(r"\*\*(\d+) (.+?)\*\*(.*)", ln)
        if m:
            cur = dict(n=int(m[1]), title=m[2], lines=[m[3].lstrip("：: ")] if m[3].strip("：: ") else [])
            secs.append(cur)
        elif cur is not None:
            cur["lines"].append(ln)
    return [dict(n=s["n"], title=s["title"], html=md_block(s["lines"], known)) for s in secs]


def one_page(M, E, demo, template, track=None):
    funcs, pubs = M["funcs"], M["pubs"]
    known = set(funcs) | {r for f in funcs.values() for r in f["rules"]} | {a[0] for f in funcs.values() for a in f["acs"]} | set(pubs)
    row = lambda p: cells(p["text"][0])
    in_row = lambda p: list(dict.fromkeys(f for f in map(fid_of, refs(p["text"][0])) if f in funcs))  # 按页面清单里写的顺序，第一个是主功能
    pages = {i: dict(name=row(p)[1], end=row(p)[2] if len(row(p)) > 2 else "", funcs=in_row(p))
             for i, p in sorted(pubs.items()) if p["kind"] == "P"}
    cited = {}
    for s, d in E:
        if s in funcs and fid_of(d) in funcs and fid_of(d) != s:
            cited.setdefault(fid_of(d), set()).add(s)
    hist = {}
    for cid, c in sorted(M["crs"].items()):
        targets = funcs if c["direct"] == "全部" else {fid_of(r) for r in refs(c["direct"])}
        for f in targets:
            hist.setdefault(f, []).append(dict(id=cid, ver=c["ver"], what=c["what"], source=c["source"]))
    F = {}
    for fid, f in funcs.items():
        qs = [dict(id=q, open=pubs[q]["open"], title=pubs[q]["title"], assume=row(pubs[q])[2]) for q in f["qs"] if q in pubs]
        F[fid] = dict(name=f["name"], prio=f["prio"], status=f["status"], ends=f["ends"], mod=fid[:3],
                      pages=[p for p, v in pages.items() if fid in v["funcs"]],
                      deps=[d for d in f["dep_ids"] if d in funcs], rev=sorted(g for g, v in funcs.items() if fid in v["dep_ids"]),
                      cited=sorted(g for g in cited.get(fid, ()) if fid not in funcs[g]["dep_ids"] and g not in f["dep_ids"]),
                      qs=qs, hist=hist.get(fid, []), sections=card_sections(f, known), text="\n".join(f["text"]),
                      track=(track or {}).get(fid, {}).get("line", ""))
    P = {}
    for i, p in pubs.items():
        c = row(p) if p["kind"] != "S" else []
        label = p["text"][0].strip("* ")[3:] if p["kind"] == "S" else (c[1] if len(c) > 1 else "")
        body = md_block(p["text"][1:], known) if p["kind"] == "S" else "".join(f"<p>{md_inline(x, known)}</p>" for x in c[2:] if x)
        P[i] = dict(kind=p["kind"], label=label, html=body, text=" ".join(p["text"]))
    mods, views = [], []
    for s in M["raw"]:
        m = re.match(r"(M\d{2}) (.+)", s["title"])
        if m and m[1] in M["mods"]:
            mods.append(dict(id=m[1], name=m[2], html=md_block(s["lines"], known), funcs=[f for f in funcs if f[:3] == m[1]]))
        elif re.match(r"\d", s["title"]) and not re.match(r"(4|9) ", s["title"]):
            group = "公共内容" if s["title"].startswith("9.") else "总览"
            views.append(dict(id=f"v{len(views)}", group=group, title=s["title"], html=md_block(s["lines"], known)))
    data = dict(title=M["title"] or "PRD", version=M["version"], mods=mods, views=views, funcs=F, pubs=P, pages=pages, proto=demo)
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return template.replace("__TITLE__", html.escape(f"{data['title']} {M['version']}")).replace("/*__DATA__*/null", blob)


def case_rows(fid, f):
    """一个功能的全部用例：[(用例编号, 对应需求, 类型, 前置条件, 操作, 预期结果)]。"""
    rows = []
    for ac in f["acs"]:
        cover = "、".join(f"{fid}-{r}" for r in re.findall(r"R\d+", ac[4])) or "字段校验"
        rows.append((f"TC-{ac[0]}", f"{ac[0]}（{cover}）", "验收", ac[1], ac[2], ac[3]))
    for s in f["states"]:
        if s[1] != "无" and not s[1].startswith("无（"):
            rows.append((f"TC-{fid}-ST-{s[0]}", f"{fid} 状态与异常", "页面状态", f"进入「{f['name']}」对应页面",
                         f"让页面处于「{s[0]}」的情况", s[1]))
    return rows


def result_of(tc, results, retest, version):
    """执行结果一栏的写法。必须重测而上次结果不是这一版的，标出来。"""
    r = (results or {}).get(tc)
    if not r:
        return ""            # 还没跑过的留空；「需重测」只用在有旧结果的用例上
    text = f"{r['结果']}（{r.get('版本', '')}）"
    if tc in retest and r.get("版本") != version:
        return f"需重测，上次{text}"
    return text + (f" {r['备注']}" if r.get("备注") else "")


def test_cases(M, src, results=None, retest=()):
    retest = {"TC-" + a for a in retest}
    out = [f"# 测试用例（{M['version']}）\n\n> 由 `derive.py` 从《{src}》生成，不要手改；要改就改 PRD 后重新生成。",
           "> 「验收」类用例与验收标准一一对应；「页面状态」类用例来自各功能卡片第 6 项。",
           "> 执行结果不要填在这里：记到测试结果表（csv）里，重新生成时会回填到「执行结果」一栏。\n"]
    n = 0
    for fid, f in M["funcs"].items():
        out += [f"## {fid} {f['name']}\n", "| 用例编号 | 对应需求 | 类型 | 前置条件 | 操作 | 预期结果 | 执行结果 |", "|---|---|---|---|---|---|---|"]
        for row in case_rows(fid, f):
            out.append("| " + " | ".join(row) + f" | {result_of(row[0], results, retest, M['version'])} |")
            n += 1
        out.append("")
    out.insert(3, f"共 {n} 条用例。\n")
    return "\n".join(out)


# ---------- 研发与测试的闭环：任务包、实现追踪、进度 ----------

def task_pack(M, E, fid, src, prev=None):
    """一个功能的开发任务包：卡片原文，加上它引用到的所有内容的原文。只看这一份就能开工。"""
    funcs, pubs, f = M["funcs"], M["pubs"], M["funcs"][fid]
    one_line = lambda g: next((re.sub(r"^\*\*1 [^*]+\*\*[：:]?", "", x).strip() for x in funcs[g]["text"] if x.startswith("**1 ")), "")
    pages = [p for p, v in pubs.items() if v["kind"] == "P" and fid in map(fid_of, refs(v["text"][0]))]
    out = [f"# 开发任务包：{fid} {f['name']}（{M['version']}）\n",
           f"> 由 `derive.py` 从《{src}》生成，不要手改。负责这个功能的人或 AI 只看这一份就能开工。",
           "> 写代码和测试时，在注释、测试名或提交说明里写上对应的规则、验收编号（如 "
           f"`{next(iter(f['rules']), fid + '-R1')}`），这样实现追踪才能认出哪些已经做了。\n",
           "## 基本信息\n",
           f"- 模块：{fid[:3]} {M['mods'].get(fid[:3], {}).get('name', '')}",
           f"- 优先级：{f['prio']} ｜ 状态：{f['status']} ｜ 涉及端：{f['ends']}",
           f"- 页面：{'、'.join(p + ' ' + cells(pubs[p]['text'][0])[1] for p in pages) or '无'}\n",
           "## 开工前要知道：还没确认的假设\n"]
    open_q = [q for q in f["qs"] if pubs.get(q, {}).get("open")]
    out += [f"- {q} {pubs[q]['title']}。当前按这个假设写：{cells(pubs[q]['text'][0])[2]}" for q in open_q] or ["- 无"]
    if open_q:
        out.append("\n这些假设被推翻时，这个功能的规则会变。实现时把相关的数值做成容易改的。")
    out += ["\n## 功能说明（PRD 原文）\n"] + f["text"]
    mine = sorted({d for s, d in E if s == fid})
    other_rules = [d for d in mine if fid_of(d) and d != fid_of(d) and d[:7] in funcs]
    other_funcs = sorted({d for d in mine if d in funcs} | set(f["dep_ids"]))
    pub_ids = [d for d in mine if d in pubs and pubs[d]["kind"] != "Q"]
    out.append("\n## 上面引用到的内容（原文）\n")
    if pub_ids:
        out += ["### 公共内容\n"]
        for i in pub_ids:
            p = pubs[i]
            out += (p["text"] + [""]) if p["kind"] == "S" else [f"- **{i}** " + " ｜ ".join(c for c in cells(p["text"][0])[1:] if c)]
    if other_rules:
        out += ["\n### 其他功能的规则\n"] + [f"- **{r}** {funcs[r[:7]]['rules'].get(r, '（验收标准，见该功能）')}" for r in other_rules]
    for g in [d for d in f["dep_ids"] if d in funcs]:
        out += [f"\n### 本功能依赖的 {g} {funcs[g]['name']}：它的全部规则\n", one_line(g), ""]
        out += [f"- **{r}** {txt}" for r, txt in funcs[g]["rules"].items()]
    rest = [g for g in other_funcs if g not in f["dep_ids"]]
    if rest:
        out += ["\n### 其他提到的功能\n"] + [f"- **{g}** {funcs[g]['name']}：{one_line(g)}" for g in rest]
    rev = sorted(g for g, v in funcs.items() if fid in v["dep_ids"])
    out += ["\n## 改动时要回归的功能\n", "、".join(f"{g} {funcs[g]['name']}" for g in rev) or "无"]
    for ch, title in (("第 5 章", "数据字段"), ("第 6 章", "非功能要求")):
        if M["chapters"].get(ch):
            out += [f"\n## 全局约束：{title}（总览{ch}原文）\n"] + [x for x in M["chapters"][ch] if "填写说明" not in x]
    rows = case_rows(fid, f)
    out += ["\n## 做完的标准\n", f"下面 {len(rows)} 条用例都通过。自动化的测试名里带上验收编号，结果走测试报告；没法自动化的按用例编号记进测试结果表。\n",
            "- 验收用例：上面第 7 项的每条验收标准对应一条，用例编号是验收编号前面加 `TC-`："
            + "、".join(r[0] for r in rows if r[2] == "验收"),
            "- 页面状态用例：上面第 6 项里写了表现的每种状态对应一条："
            + ("、".join(r[0] for r in rows if r[2] != "验收") or "无")]
    ba = before_after(prev, snapshot(M), lambda i: i[:7] == fid) if prev else []
    if ba:
        out[3:3] = [f"## 这一版相对 {prev['version']} 改了什么\n", "本功能里变了的规则和验收标准如下，其余没有变。\n"] + ba + [""]
    return "\n".join(out) + "\n"


SKIP_DIRS = {".git", "node_modules", "dist", "build", "__pycache__", ".venv", "venv", "派生"}


def scan_code(dirs, prd):
    """在代码和测试里找规则、验收编号。返回 {编号: {文件}}。"""
    found, pat, prd = {}, re.compile(r"M\d{2}[-_]F\d{2}(?:[-_](?:R|AC)\d+)?"), prd.resolve()   # 测试名里写不了连字符，下划线也认
    for d in dirs:
        root = Path(d).resolve()
        for p in (sorted(root.rglob("*")) if root.is_dir() else [root]):
            if not p.is_file() or SKIP_DIRS & set(p.parts) or prd in p.parents or p.stat().st_size > 1_000_000:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i in {x.replace("_", "-") for x in pat.findall(text)}:
                found.setdefault(i, set()).add(str(p.relative_to(root)) if root.is_dir() else p.name)
    return found


def tracking(M, code, results, retest):
    """每个功能在研发、测试两端的进展。code、results 没提供时对应的项为 None。"""
    retest = {"TC-" + a for a in retest}
    T = {}
    for fid, f in M["funcs"].items():
        cases = [r[0] for r in case_rows(fid, f)]
        t = dict(rules=len(f["rules"]), acs=len(f["acs"]), cases=len(cases), rules_hit=None, acs_hit=None,
                 passed=None, failed=None, stale=None, missing=[])
        if code is not None:
            t["missing"] = [r for r in f["rules"] if r not in code]
            t["rules_hit"] = t["rules"] - len(t["missing"])
            t["acs_hit"] = sum(1 for a in f["acs"] if a[0] in code)
        if results is not None:
            got = {c: results[c] for c in cases if c in results}
            fresh = {c: r for c, r in got.items() if not (c in retest and r.get("版本") != M["version"])}
            t["passed"] = sum(1 for r in fresh.values() if r["结果"] == "通过")
            t["failed"] = sum(1 for r in fresh.values() if r["结果"] != "通过")
            t["stale"] = len(got) - len(fresh)
        parts = [f["status"]]
        if t["rules_hit"] is not None:
            parts.append(f"代码引用规则 {t['rules_hit']}/{t['rules']}")
        if t["passed"] is not None:
            parts.append(f"用例通过 {t['passed']}/{t['cases']}" + (f"，失败 {t['failed']}" if t["failed"] else ""))
        t["line"] = " · ".join(parts)
        T[fid] = t
    return T


def progress(M, T, estimate, code, results, src):
    funcs, pubs = M["funcs"], M["pubs"]
    show = lambda v, total: "—" if v is None else f"{v}/{total}"
    out = [f"# 全链路进度（{M['version']}）\n", f"> 由 `derive.py` 从《{src}》、估时表、代码目录和测试结果表算出，不要手改。",
           "> 「代码引用」只说明代码或测试里出现了这个编号，不说明实现得对不对；对不对看用例结果。\n",
           "| 功能 | 优先级 | 状态 | 未确认的待定问题 | 人日 | 代码引用规则 | 测试引用验收 | 用例通过 | 失败或阻塞 | 待重测 |", "|---|---|---|---|---|---|---|---|---|---|"]
    days = lambda fid: "—" if not estimate or fid not in estimate else f"{sum(float(v or 0) for k, v in estimate[fid].items() if k not in ('编号', '风险与说明')):g}"
    for fid, f in funcs.items():
        t = T[fid]
        qs = "、".join(q for q in f["qs"] if pubs.get(q, {}).get("open")) or "无"
        out.append(f"| {fid} {f['name']} | {f['prio']} | {f['status']} | {qs} | {days(fid)} | {show(t['rules_hit'], t['rules'])} | "
                   f"{show(t['acs_hit'], t['acs'])} | {show(t['passed'], t['cases'])} | {'—' if t['failed'] is None else t['failed']} | {'—' if t['stale'] is None else t['stale']} |")
    if code is not None:
        known = set(funcs) | {r for f in funcs.values() for r in f["rules"]} | {a[0] for f in funcs.values() for a in f["acs"]}
        out += ["\n## 代码里还没有引用到的规则\n"]
        out += [f"- {fid} {funcs[fid]['name']}：{'、'.join(r[8:] for r in t['missing'])}" for fid, t in T.items() if t["missing"]] or ["- 无"]
        out += ["\n## 代码里出现、但 PRD 里没有的编号\n", "多半是规则被改号或废弃后，代码没有跟着改。\n"]
        out += [f"- {i}：{'、'.join(sorted(fs)[:5])}" for i, fs in sorted(code.items()) if i not in known] or ["- 无"]
    if results is not None:
        bad = [(c, r) for c, r in sorted(results.items()) if r["结果"] != "通过"]
        out += ["\n## 没通过的用例\n"] + ([f"- {c}：{r['结果']}（{r.get('版本', '')}）{r.get('备注', '')}" for c, r in bad] or ["- 无"])
    return "\n".join(out) + "\n"


def estimate_table(M, estimate, src):
    cols = [c for c in next(iter(estimate.values())) if c not in ("编号", "风险与说明")]
    out = [f"# 开发评估表（{M['version']}）\n\n> 功能、优先级、涉及端、依赖由 `derive.py` 从《{src}》取出；人日取自估时表。",
           "> 人日在开发负责人逐行确认之前只是初估。要改就改估时表后重新生成。\n",
           "| 编号 | 功能 | 优先级 | 涉及端 | 依赖 | " + " | ".join(cols) + " | 小计 | 风险与说明 |",
           "|---|---|---|---|---|" + "---|" * (len(cols) + 2)]
    total = dict.fromkeys(cols, 0.0)
    rows = [(fid, f["name"], f["prio"], f["ends"], f["deps"]) for fid, f in M["funcs"].items()]
    if "公共" in estimate:
        rows.append(("公共", "工程搭建、公共组件、联调与上线", "P0", "全部", "无"))
    for fid, name, prio, ends, deps in rows:
        e = estimate.get(fid)
        if e is None:
            out.append(f"| {fid} | {name} | {prio} | {ends} | {deps} | " + " | ".join("—" for _ in cols) + " | — | 未估时 |")
            continue
        vals = [float(e[c] or 0) for c in cols]
        for c, v in zip(cols, vals):
            total[c] += v
        out.append(f"| {fid} | {name} | {prio} | {ends} | {deps} | " + " | ".join(f"{v:g}" for v in vals)
                   + f" | {sum(vals):g} | {e['风险与说明']} |")
    out.append("| **合计** | | | | | " + " | ".join(f"**{total[c]:g}**" for c in cols)
               + f" | **{sum(total.values()):g}** | 单位：人日 |")
    return "\n".join(out) + "\n"


def where(M, msg):
    """报错里第一个认得的编号在哪个文件第几行。"""
    for m in REF.finditer(msg):
        w = M["where"].get(m[0]) or M["where"].get(fid_of(m[0]) or "")
        if w:
            return w
    return None


def locate(M, msg):
    w = where(M, msg)
    return f"{msg}  ← {w[0]}.md 第 {w[1]} 行" if w else msg


def read_junit(paths, M, prd):
    """从 JUnit 格式的测试报告里读结果：测试名或类名里带验收编号的，记成对应用例的结果。"""
    import xml.etree.ElementTree as ET
    pat = re.compile(r"(M\d{2})[-_](F\d{2})[-_](AC\d+)")
    newest = max(p.stat().st_mtime for p in (sorted(prd.glob("*.md")) if prd.is_dir() else [prd]))
    files, res, stale = [], {}, []
    for x in paths:
        files += sorted(Path(x).rglob("*.xml")) if Path(x).is_dir() else [Path(x)]
    for f in files:
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            sys.exit(f"测试报告不是合法的 XML：{f}")
        old = f.stat().st_mtime < newest          # 报告比 PRD 最后一次修改还早，不能算这一版的结果
        if old:
            stale.append(f.name)
        day = datetime.date.fromtimestamp(f.stat().st_mtime).isoformat()
        for tc in root.iter("testcase"):
            kids = {c.tag for c in tc}
            r = "失败" if kids & {"failure", "error"} else "阻塞" if "skipped" in kids else "通过"
            for m in set(pat.findall(f"{tc.get('classname', '')} {tc.get('name', '')}")):
                key = "TC-" + "-".join(m)
                if key in res and res[key]["结果"] != "通过" and r == "通过":
                    continue                      # 几个测试对着同一条验收：有一个不过就不算过
                res[key] = {"用例编号": key, "结果": r, "版本": "旧报告" if old else M["version"], "执行人": "自动化",
                            "日期": day, "备注": f"{tc.get('name', '')}（{f.name}）"}
    return res, stale


def export_json(M, E, T):
    """整份需求的结构化数据，给 AI 助手和脚本读。"""
    funcs, pubs = M["funcs"], M["pubs"]
    row = lambda p: cells(p["text"][0])
    F = {}
    for fid, f in funcs.items():
        F[fid] = dict(
            name=f["name"], module=fid[:3], priority=f["prio"], status=f["status"], ends=split_ends(f["ends"]),
            pages=[p for p, v in pubs.items() if v["kind"] == "P" and fid in map(fid_of, refs(v["text"][0]))],
            depends_on=[d for d in f["dep_ids"] if d in funcs], depended_by=sorted(g for g, v in funcs.items() if fid in v["dep_ids"]),
            open_questions=[q for q in f["qs"] if pubs.get(q, {}).get("open")], rules=f["rules"],
            acceptance=[dict(id=a[0], case="TC-" + a[0], given=a[1], when=a[2], then=a[3],
                             covers=[f"{fid}-{r}" for r in re.findall(r"R\d+", a[4])]) for a in f["acs"] if len(a) == 5],
            cases=[r[0] for r in case_rows(fid, f)], task_pack=f"任务包/{fid}.md",
            progress={k: v for k, v in T[fid].items() if k not in ("line", "missing")}, rules_not_in_code=T[fid]["missing"])
    return dict(
        title=M["title"], version=M["version"],
        modules=[dict(id=m, name=v["name"], depends_on=v["deps"]) for m, v in M["mods"].items()], functions=F,
        questions=[dict(id=i, title=p["title"], open=p["open"], assumption=row(p)[2] if len(row(p)) > 2 else "") for i, p in sorted(pubs.items()) if p["kind"] == "Q"],
        shared={i: dict(kind=p["kind"], text=" ｜ ".join(c for c in row(p)[1:] if c) if p["kind"] != "S" else "\n".join(p["text"])) for i, p in sorted(pubs.items()) if p["kind"] != "Q"},
        changes=[dict(id=i, version=c["ver"], date=c["date"], source=c["source"], what=c["what"], direct=c["direct"]) for i, c in sorted(M["crs"].items())])


def agent_guide(M, prd, cmd, has_junit):
    """放进仓库 AGENTS.md / CLAUDE.md 的一段：告诉 AI 编码助手怎么跟这份 PRD 配合。"""
    report = (f"报告和代码的位置已经写在 `{prd}/配置.json` 里，确认它们还对" if has_junit else
              f"把报告和代码的位置写进 `{prd}/配置.json`，路径相对 `{prd}/`，可以写一个路径或一组路径，例如 "
              '`"junit": "../reports/junit.xml", "code": ["../src", "../tests"]`')
    return f"""# 给 AI 编码助手的说明（{M['title']} {M['version']}）

> 由 `derive.py` 生成。把这一段放进仓库的 AGENTS.md 或 CLAUDE.md，或者让助手开工前先读这个文件。
> 路径是按生成时运行命令的位置写的，仓库结构不同就改一下。

需求的唯一源头是 `{prd}/` 第一层的 Markdown。`{prd}/派生/` 里的都是算出来的，不要改。

## 开工前
- 要实现功能 `Mxx-Fxx`：读 `{prd}/派生/任务包/Mxx-Fxx.md`。只实现它写了的规则，不要自己加功能。
- 这一版改了什么：读 `{prd}/派生/下发说明-{M['version']}.md`，里面有每条规则的改前与改后。
- 要结构化的需求数据：读 `{prd}/派生/prd.json`。
- 不知道该做什么：运行 `{cmd} --status`（加 `--json` 得到 JSON）。

## 写代码时
- 实现某条规则的地方，在注释里写上它的编号，如 `M01-F01-R1`。
- 每条验收标准写一个测试，测试名里带上验收编号。测试名里写不了连字符时用下划线，如 `test_M01_F01_AC1`。
- 任务包「开工前要知道」里列的假设还没确认。和它们有关的数值做成配置或常量，不要散落在代码里。

## 做完后
- 跑测试，产出 JUnit 格式的报告。{report}。
- 没法自动化的用例不要硬写成测试，记进 `{prd}/测试结果.csv`，一条一行，表头是 `用例编号,结果,版本,执行人,日期,备注`：
  用例编号照 `{prd}/派生/测试用例.md` 里的原样（页面状态类的编号带中文，如 `TC-M01-F01-ST-加载`），结果写 `通过`、`失败` 或 `阻塞`，版本写 `{M['version']}`。
  纯界面表现而界面还没做的，写 `阻塞` 并在备注里说明。
- 一条验收标准只验证了一部分时（比如只测了服务端、界面那一半没测），自动化测试照写，同时在测试结果表里给它记一行 `阻塞` 并写明还差什么。这一版里人记的失败或阻塞优先于测试报告。
- 运行 `{cmd}`，看 `{prd}/派生/进度.md`：这个功能的规则是不是都被引用到了，用例是不是都通过了。

## 发现需求有问题时
- 不要自己定，也不要去改 PRD 里的规则。把编号和问题写出来交给产品，由产品登记变更后再改。
- 只有被明确要求「按变更改 PRD」时才动 PRD：先 `{cmd} --impact 编号` 看影响，先在总览第 10 章登记变更，再改正文，改完 `{cmd} --check` 必须通过。
"""


def status(M, name, errs, same, prev, estimate, demo, code, results, T, cmd):
    """现在到哪了，下一步该做什么。返回 (给人看的几行, 给机器读的数据)。"""
    funcs, pubs, ver = M["funcs"], M["pubs"], M["version"]
    open_q = sorted(i for i, p in pubs.items() if p["kind"] == "Q" and p["open"])
    blocking = sorted({q for f in funcs.values() if f["prio"] == "P0" for q in f["qs"] if q in open_q})
    blocked = sorted(fid for fid, f in funcs.items() if f["prio"] == "P0" and set(f["qs"]) & set(open_q))
    no_est = sorted(set(funcs) - set(estimate)) if estimate is not None else None
    cases = {r[0] for fid, f in funcs.items() for r in case_rows(fid, f)}
    data = dict(prd=name, version=ver, released=same is not None, previous=prev["version"] if prev else None, errors=len(errs),
                open_questions=open_q, blocking_questions=blocking, blocked_p0=blocked, has_prototype=demo is not None,
                not_estimated=no_est)
    steps = []
    lines = [f"{name} {ver}（" + ("已下发" if same else f"还没下发，上一版是 {prev['version']}" if prev else "还没下发过") + "）",
             f"需求  {'✓ 校验通过' if not errs else f'✗ {len(errs)} 个校验问题'}；待定问题 {len(open_q)} 条未确认"
             + (f"，其中 {len(blocking)} 条卡着 {len(blocked)} 个 P0 功能" if blocking else ""),
             f"设计  {'原型已接入一体页' if demo is not None else '还没有原型'}"]
    if errs:
        steps.append(f"改掉 {len(errs)} 个校验问题：`{cmd} --check` 会列出每条在哪个文件第几行")
    elif not same:
        steps.append(f"{ver} 还没下发。确认无误后 `{cmd} --release`，把 派生/下发说明-{ver}.md 发给团队")
    if blocking:
        steps.append(f"请需求方确认 {'、'.join(blocking[:6])}{' 等' if len(blocking) > 6 else ''}（共 {len(blocking)} 条，卡着 P0 功能）")
    if demo is None:
        steps.append("还没有原型：用「生成原型」提示词出一份，把路径写进 配置.json 的 prototype")
    if T is not None:
        n_rules = sum(t["rules"] for t in T.values())
        if code is None:
            lines.append(f"研发  估时{'表还没接' if no_est is None else f' {len(funcs) - len(no_est)}/{len(funcs)} 个功能'}；还没有接代码目录")
            steps.append("开发开始后，把代码目录写进 配置.json 的 code，进度里才看得到实现情况")
        else:
            hit = sum(t["rules_hit"] for t in T.values())
            idle = sorted(fid for fid, t in T.items() if not t["rules_hit"])
            lines.append(f"研发  估时{'表还没接' if no_est is None else f' {len(funcs) - len(no_est)}/{len(funcs)} 个功能'}；"
                         f"代码引用规则 {hit}/{n_rules}，{len(idle)} 个功能还没有代码引用")
            data.update(rules_in_code=hit, rules_total=n_rules, functions_not_started=idle)
            if idle:
                steps.append(f"还没有代码引用的功能：{'、'.join(idle[:8])}{' 等' if len(idle) > 8 else ''}（任务包在 派生/任务包/）")
        if results is None:
            lines.append(f"测试  共 {len(cases)} 条用例，还没有接测试结果")
            steps.append("测试开始后，把 JUnit 报告的路径写进 配置.json 的 junit，或把手工结果记进测试结果表")
        else:
            ok = sum(t["passed"] for t in T.values())
            bad = sorted(c for c, r in results.items() if c in cases and r["结果"] != "通过")
            stale = sum(t["stale"] for t in T.values())
            lines.append(f"测试  用例通过 {ok}/{len(cases)}，失败或阻塞 {len(bad)}，待重测 {stale}，还没跑 {len(cases) - ok - len(bad) - stale}")
            data.update(cases_total=len(cases), cases_passed=ok, cases_failed=bad, cases_to_retest=stale)
            if bad:
                steps.append(f"有 {len(bad)} 条用例没通过：{'、'.join(bad[:6])}{' 等' if len(bad) > 6 else ''}")
            if stale:
                steps.append(f"有 {stale} 条用例这一版必须重测（见 派生/测试用例.md 里标「需重测」的）")
    if no_est:
        steps.append(f"估时表缺 {len(no_est)} 个功能：{'、'.join(no_est[:8])}")
    data["next"] = steps
    lines += ["下一步："] + ([f"  {n}. {s}" for n, s in enumerate(steps, 1)] or ["  没有待办。"])
    return lines, data


def init(target):
    """从模板起一份新的 PRD 文件夹。"""
    target, here = Path(target), Path(__file__).resolve().parent
    if target.exists():
        sys.exit(f"{target} 已经存在。换个名字，或者先把它移走")
    tpl = next((x for x in (here.parent / "assets" / "PRD模板", here.parent / "PRD模板") if x.is_dir()), None)
    if not tpl:
        sys.exit("没找到 PRD模板 文件夹（应在本脚本上一级的 assets/ 里，或和脚本所在文件夹并列）")
    shutil.copytree(tpl, target)
    ov = target / "00-总览.md"
    ov.write_text(ov.read_text(encoding="utf-8").replace("【年-月-日】", datetime.date.today().isoformat()), encoding="utf-8")
    (target / "估时.csv").write_text("编号,前端,服务端,测试,风险与说明\n公共,0,0,0,不挂在单个功能上的工作量\n", encoding="utf-8")
    (target / "测试结果.csv").write_text("用例编号,结果,版本,执行人,日期,备注\n", encoding="utf-8")
    (target / "配置.json").write_text(json.dumps({"estimate": "估时.csv", "results": "测试结果.csv"}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    me = Path(sys.argv[0])
    print(f"✓ 已建好 {target}/")
    print("  00-总览.md      先写这个：背景、角色、功能清单、主链路、待定问题、变更记录")
    print("  M01-模块名.md   改名成「M01-你的模块名.md」；每多一个模块复制一份")
    print("  90-公共内容.md  页面清单、状态机、报错文案、权限矩阵、组件、字典")
    print("  估时.csv、测试结果.csv、配置.json  已接好。有了原型或代码目录，再往 配置.json 里加 prototype、code")
    print(f"  写的过程中随时运行：python3 {me} {target} --check")


def preview(M, E, ids):
    """改之前先看：动这些编号会碰到什么。"""
    funcs, pubs = M["funcs"], M["pubs"]
    rules = {r: txt for f in funcs.values() for r, txt in f["rules"].items()}
    acs = {a[0]: a for f in funcs.values() for a in f["acs"]}
    bad = [i for i in ids if i not in funcs and i not in rules and i not in acs and i not in pubs]
    if bad:
        sys.exit("PRD 里没有这些编号：" + "、".join(bad))
    M["crs"]["_预览"] = dict(ver=M["version"], date="", source="", what="", direct="、".join(ids), file="", heading="")
    im = impact(M, E, "_预览")
    del M["crs"]["_预览"]
    name = lambda f: f"{f} {funcs[f]['name']}"
    print(f"如果改 {'、'.join(ids)}（{M['version']}）：\n")
    for i in ids:
        w = M["where"].get(i)
        text = (rules.get(i) or (acs[i][3] if i in acs else "") or (funcs[i]["name"] if i in funcs else "")
                or (pubs[i]["text"][0].strip("* ")[3:] if pubs[i]["kind"] == "S" else " ｜ ".join(c for c in cells(pubs[i]["text"][0])[1:] if c)))
        print(f"  {i}  {text}" + (f"  ← {w[0]}.md 第 {w[1]} 行" if w else ""))
    retest = set()
    for f in im["df"]:
        for ac in funcs[f]["acs"]:
            if f in im["whole"] or ac[0] in ids or {f"{f}-{r}" for r in re.findall(r"R\d+", ac[4])} & set(ids):
                retest.add("TC-" + ac[0])
    for a in acs.values():            # 验收标准里点名了被改的编号（比如报错文案），也要重测
        if set(refs(" ".join(a[1:]))) & set(ids):
            retest.add("TC-" + a[0])
    section = lambda title, lines: print(f"\n{title}：" + ("无" if not lines else "".join(f"\n  {x}" for x in lines)))
    section("必须一起看的功能（点名引用了它）", [f"{name(g)}：{'；'.join(rs)}" for g, rs in sorted(im["why"].items())])
    section("留意的功能（依赖或提到所在功能，但没有点名它）", [f"{name(g)}：{'；'.join(rs)}" for g, rs in sorted(im["weak"].items())])
    section("引用了它、要同步检查的公共项", im["pubs"])
    section("涉及页面", [p + " " + cells(pubs[p]["text"][0])[1] for p in im["pages"]])
    section("改完必须重测的用例", sorted(retest))
    print("\n这只是按正文里写出来的编号算的。别处用文字转述了它、却没写编号的地方，这里看不到。")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prd")
    ap.add_argument("--estimate")
    ap.add_argument("--prototype", "--demo", dest="demo")
    ap.add_argument("--results")
    ap.add_argument("--code", nargs="+")
    ap.add_argument("--out")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--impact", nargs="+", metavar="编号")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--junit", nargs="+")
    a = ap.parse_args(argv)
    if a.init:
        return init(a.prd)
    prd = Path(a.prd)
    if not prd.exists():
        sys.exit(f"找不到 {prd}。要新建一份 PRD，运行：python3 {Path(sys.argv[0])} {prd} --init")
    base = prd if prd.is_dir() else prd.parent
    out = Path(a.out) if a.out else base / "派生"
    # 配置.json 里的路径相对 PRD 文件夹；命令行给了的以命令行为准
    cfg_file = base / "配置.json"
    cfg = json.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.exists() else {}
    rel = lambda v: str(base / v) if v else None
    a.estimate = a.estimate or rel(cfg.get("estimate"))
    a.demo = a.demo or rel(cfg.get("prototype"))
    a.results = a.results or rel(cfg.get("results"))
    many = lambda v: [rel(c) for c in ([v] if isinstance(v, str) else v or [])]
    a.junit = a.junit or many(cfg.get("junit"))
    a.code = a.code or [rel(c) for c in ([cfg["code"]] if isinstance(cfg.get("code"), str) else cfg.get("code") or [])]
    for label, v in (("估时表", a.estimate), ("原型", a.demo), ("测试结果表", a.results), *(("代码目录", c) for c in a.code),
                     *(("测试报告", j) for j in a.junit)):
        if v and not Path(v).exists():
            sys.exit(f"找不到{label}：{v}")

    M = parse(load(prd))
    E = edges(M)
    if a.impact:
        return preview(M, E, a.impact)
    read_csv = lambda path: list(csv.DictReader(open(path, encoding="utf-8-sig", newline="")))
    estimate = {r["编号"]: r for r in read_csv(a.estimate)} if a.estimate else None
    results = {r["用例编号"]: r for r in read_csv(a.results) if r.get("用例编号")} if a.results else None  # 同一用例多行时取最后一行
    demo = Path(a.demo).read_text(encoding="utf-8") if a.demo else None
    code = scan_code(a.code, prd) if a.code else None
    prev, same = load_snapshots(out / "快照", M["version"]) if M["version"] else (None, None)
    errs, warns = check(M, E, estimate, demo, prev, same)
    if a.junit:
        auto, stale = read_junit(a.junit, M, prd)
        manual = results or {}
        # 同一条用例两边都有时以测试报告为准；但人在结果表里给这一版记了失败或阻塞的，以人的判断为准
        keep = {k for k, r in manual.items() if k in auto and r.get("结果") != "通过" and r.get("版本") == M["version"]}
        results = {**manual, **{k: v for k, v in auto.items() if k not in keep}}
        if stale:
            warns.append(f"测试报告 {'、'.join(stale)} 比 PRD 最后一次修改还早，里面的结果记成「旧报告」，不算这一版的")
    all_cases = {r[0] for fid, f in M["funcs"].items() for r in case_rows(fid, f)}
    for tc in sorted(set(results or {}) - all_cases):
        warns.append(f"测试结果里的 {tc} 在当前 PRD 里没有这条用例")
    cmd = f"python3 {Path(sys.argv[0])} {prd}"
    src = prd.name
    n_r = sum(len(f["rules"]) for f in M["funcs"].values())
    n_ac = sum(len(f["acs"]) for f in M["funcs"].values())
    n_q = sum(1 for p in M["pubs"].values() if p["kind"] == "Q" and p["open"])
    note, retest, T = None, [], None
    if not errs:
        note, retest = release_note(M, E, prev, src)
        T = tracking(M, code, results, retest)
    part = lambda m: dict(message=m, **(dict(file=w[0] + ".md", line=w[1]) if (w := where(M, m)) else {}))
    summary = dict(version=M["version"], ok=not errs, functions=len(M["funcs"]), rules=n_r, acceptance=n_ac, open_questions=n_q,
                   errors=[part(e) for e in errs], warnings=[part(w) for w in warns])
    if a.status:
        lines, data = status(M, src, errs, same, prev, estimate, demo, code, results, T, cmd)
        print(json.dumps({**summary, **data}, ensure_ascii=False, indent=1) if a.json else "\n".join(lines))
        return
    if a.json and a.check:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        sys.exit(1 if errs else 0)
    for w in warns:
        print("！", locate(M, w))
    for e in errs:
        print("✗", locate(M, e))
    if errs:
        sys.exit(f"共 {len(errs)} 个问题，先改 PRD 再继续")
    base_txt = f"对比基线 {prev['version']}" if prev else "没有上一版快照"
    print(f"✓ 校验通过 {M['version']}：{len(M['funcs'])} 个功能，{n_r} 条规则，{n_ac} 条验收标准，"
          f"{n_q} 条待定问题未确认，{len(E)} 条关联（{base_txt}）")
    if a.check:
        return
    out.mkdir(parents=True, exist_ok=True)
    files = {"关联索引.md": backlink_index(M, E, src), f"下发说明-{M['version']}.md": note,
             "测试用例.md": test_cases(M, src, results, retest), "进度.md": progress(M, T, estimate, code, results, src),
             "prd.json": json.dumps(export_json(M, E, T), ensure_ascii=False, indent=1) + "\n",
             "给AI的说明.md": agent_guide(M, prd, cmd, bool(a.junit))}
    files.update({f"任务包/{fid}.md": task_pack(M, E, fid, src, prev) for fid in M["funcs"]})
    if estimate:
        files["开发评估表.md"] = estimate_table(M, estimate, src)
    here = Path(__file__).resolve().parent
    tpl = next((x for x in (here / "一体页模板.html", here.parent / "assets" / "一体页模板.html") if x.exists()), None)
    if tpl:
        files["产品与需求.html"] = one_page(M, E, demo, tpl.read_text(encoding="utf-8"), T)
    else:
        print("！ 没找到 一体页模板.html，跳过 产品与需求.html")
    (out / "任务包").mkdir(exist_ok=True)
    for name, body in files.items():
        (out / name).write_text(body, encoding="utf-8")
    print(f"→ {out}/：" + "、".join(n for n in files if "/" not in n) + f"、任务包/（{len(M['funcs'])} 份）")
    if a.release:
        (out / "快照").mkdir(exist_ok=True)
        p = out / "快照" / f"{M['version']}.json"
        p.write_text(json.dumps(snapshot(M), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"→ {p}（{M['version']} 已下发；之后再改内容必须升版本号）")
    print(f"下一步看：{cmd} --status")


if __name__ == "__main__":
    main()
