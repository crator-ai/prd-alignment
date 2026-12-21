#!/usr/bin/env python3
"""derive.py 的自检：在临时目录里从模板起一份 PRD，把日常会遇到的情况各走一遍。

用法：python3 selftest.py        全部通过时退出码为 0
改了 derive.py、模板或一体页模板之后跑一遍，确认没有把原来好的地方改坏。
"""
import contextlib, io, json, os, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import derive

results = []


def run(*args):
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            derive.main([*map(str, args)])
        except SystemExit as e:
            if isinstance(e.code, int):
                code = e.code
            elif e.code:
                code = 1
                print(e.code, file=buf)
    return code, buf.getvalue()


def expect(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("✓ " if ok else "✗ ") + name + ("" if ok else f"\n    {detail.strip()[:600]}"))


def edit(path, old, new, count=1):
    t = path.read_text(encoding="utf-8")
    assert t.count(old) == count, f"自检脚本和模板对不上了：{path.name} 里应有 {count} 处「{old[:30]}」，实际 {t.count(old)} 处"
    path.write_text(t.replace(old, new), encoding="utf-8")


SECOND = """
## M01-F02 第二个功能
**1 一句话描述**：用来自检的第二个功能

**2 入口与前置条件**：页面 P01

**3 主流程**
1. 做一步

**4 业务规则**
| 编号 | 规则 |
|---|---|
| M01-F02-R1 | 沿用 M01-F01-R1 的限制，超出时提示 E01 |

**5 页面与字段**（页面 P01）
| 字段 | 类型 | 必填 | 校验 | 默认值 |
|---|---|---|---|---|
| 无（纯展示页） | 无 | 无 | 无 | 无 |

**6 状态与异常**
| 状态 | 表现 |
|---|---|
| 空 | 无 |
| 加载 | 显示加载中 |
| 失败 | 提示 E01 |
| 无权限 | 无 |

**7 验收标准**
| 编号 | 前置条件 | 操作 | 预期结果 | 覆盖规则 |
|---|---|---|---|---|
| M01-F02-AC1 | 已有一条数据 | 再做一次 | 提示 E01 | R1 |

**8 埋点与数据**：无

**9 依赖与影响范围**
- 依赖：M01-F01
- 影响：无

**10 待定问题**：无
"""

PROTO = """<!doctype html><html><body>
<section data-page="P01" data-req="M01-F01 M01-F02"><button data-req="M01-F01-R1">提交</button></section>
<script>window.prdGo = p => {};</script></body></html>"""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        prd = tmp / "PRD-自检"
        ov, mod, pub = prd / "00-总览.md", prd / "M01-模块名.md", prd / "90-公共内容.md"

        # ---- 起一份新的 ----
        code, out = run(prd, "--init")
        expect("init：从模板建好文件夹、配置、估时表、结果表", code == 0 and all((prd / n).exists() for n in ("00-总览.md", "配置.json", "估时.csv", "测试结果.csv")), out)
        code, out = run(prd, "--init")
        expect("init：文件夹已存在时拒绝覆盖", code != 0 and "已经存在" in out, out)
        code, out = run(tmp / "没有", "--check")
        expect("找不到 PRD 文件夹时提示用 --init", code != 0 and "--init" in out, out)
        code, out = run(prd, "--check")
        expect("空模板本身通过校验", code == 0 and "校验通过 v0.1" in out, out)

        # ---- 加第二个功能，凑出依赖和引用 ----
        mod.write_text(mod.read_text(encoding="utf-8") + SECOND, encoding="utf-8")
        edit(mod, "| M01-F01 | 【功能名】 | 【优先级】 | 【状态】 | 【涉及端】 |", "| M01-F01 | 【功能名】 | P0 | 草稿 | 前端、服务端 |\n| M01-F02 | 第二个功能 | P1 | 草稿 | 前端 |")
        row = next(l for l in ov.read_text(encoding="utf-8").splitlines() if l.startswith("| M01 ") and "M01-F01" in l)
        edit(ov, row, "| M01 【模块名】 | M01-F01 | 【功能名】 | P0 | 草稿 | 前端、服务端 |\n| M01 【模块名】 | M01-F02 | 第二个功能 | P1 | 草稿 | 前端 |")
        edit(pub, "| P01 | 【页面名】 | 【端】 | M01-F01 |", "| P01 | 【页面名】 | 前端 | M01-F01、M01-F02 |")
        code, out = run(prd, "--check")
        expect("两个功能、互相引用：通过", code == 0 and "2 个功能" in out, out)
        expect("估时表缺行只提醒、不拦", "估时表里还没有这一行" in out and code == 0, out)

        # ---- 各种写错 ----
        def broken(name, path, old, new, want):
            keep = path.read_text(encoding="utf-8")
            edit(path, old, new)
            code, out = run(prd, "--check")
            expect(name, code != 0 and want in out, out)
            path.write_text(keep, encoding="utf-8")
            return out

        broken("拦住：规则没有验收标准覆盖", mod, "| M01-F02-AC1 | 已有一条数据 | 再做一次 | 提示 E01 | R1 |", "| M01-F02-AC1 | 已有一条数据 | 再做一次 | 提示 E01 | — |", "没有任何验收标准覆盖")
        out = broken("拦住：引用了没定义的编号", mod, "超出时提示 E01 |", "超出时提示 E77 |", "E77：被引用但没有定义")
        out = broken("拦住：状态与异常缺行", mod, "| 加载 | 显示加载中 |\n", "", "四行")
        expect("报错带上文件名和行号", "M01-模块名.md 第" in out, out)
        broken("拦住：功能清单和卡片对不上", ov, "| M01 【模块名】 | M01-F02 | 第二个功能 | P1 | 草稿 | 前端 |\n", "", "不一致")
        broken("拦住：页面没写承载的功能", pub, "| M01-F01、M01-F02 |", "| 无 |", "没有写它承载哪个功能")

        # ---- 生成 ----
        code, out = run(prd)
        d = prd / "派生"
        expect("生成：一体页、关联索引、下发说明、用例、进度、任务包、评估表", code == 0 and all((d / n).exists() for n in ("产品与需求.html", "关联索引.md", "下发说明-v0.1.md", "测试用例.md", "进度.md", "开发评估表.md", "任务包/M01-F01.md", "任务包/M01-F02.md")), out)
        pack = (d / "任务包/M01-F02.md").read_text(encoding="utf-8")
        expect("任务包带上所依赖功能的规则原文和引用的公共项", "M01-F01-R1" in pack and "**E01**" in pack, pack[-800:])
        expect("评估表里没估的功能标「未估时」", "未估时" in (d / "开发评估表.md").read_text(encoding="utf-8"))

        # ---- 改之前先看影响 ----
        code, out = run(prd, "--impact", "M01-F01-R1")
        expect("impact：点名引用它的功能列为必须一起看", code == 0 and "M01-F02 第二个功能：引用了 M01-F01-R1" in out and "TC-M01-F01-AC1" in out, out)
        code, out = run(prd, "--impact", "E01")
        expect("impact：改公共项，点名它的验收要重测", "TC-M01-F02-AC1" in out, out)
        code, out = run(prd, "--impact", "M09-F01")
        expect("impact：不存在的编号直接说", code != 0 and "没有这些编号" in out, out)

        # ---- 下发，然后迭代 ----
        code, out = run(prd, "--release")
        expect("release：存下本版本快照", code == 0 and (d / "快照/v0.1.json").exists(), out)
        rule_row = next(l for l in mod.read_text(encoding="utf-8").splitlines() if l.startswith("| M01-F01-R1 |"))
        edit(mod, rule_row, "| M01-F01-R1 | 改过的规则 |")
        code, out = run(prd, "--check")
        expect("拦住：已下发的版本内容又变了", code != 0 and "已经下发过" in out, out)
        edit(ov, "| 版本 | v0.1", "| 版本 | v0.2")
        code, out = run(prd, "--check")
        expect("拦住：新版本没有登记变更", code != 0 and "没有任何一条变更" in out, out)
        log = ov.read_text(encoding="utf-8").rstrip("\n")
        ov.write_text(log + "\n| CR02 | v0.2 | 2026-01-02 | 自检 | 改一条规则 | 待补 |\n", encoding="utf-8")
        code, out = run(prd, "--check")
        expect("拦住：直接改动留着「待补」", code != 0 and "「直接改动」要写改了的编号" in out, out)
        edit(ov, "| 改一条规则 | 待补 |", "| 改一条规则 | M01-F02-R1 |")
        code, out = run(prd, "--check")
        expect("拦住：改了的规则没登记；登记了没改的会提醒", code != 0 and "M01-F01-R1 变了" in out and "M01-模块名.md 第" in out and "没有变化" in out, out)
        edit(ov, "| 改一条规则 | M01-F02-R1 |", "| 改一条规则 | M01-F01-R1 |")
        code, out = run(prd)
        note = (d / "下发说明-v0.2.md").read_text(encoding="utf-8") if (d / "下发说明-v0.2.md").exists() else ""
        expect("登记正确后通过，下发说明点名回归功能和重测用例", code == 0 and "对比基线 v0.1" in out and "M01-F02 第二个功能" in note and "TC-M01-F01-AC1" in note, out + note[-600:])
        pack = (d / "任务包/M01-F01.md").read_text(encoding="utf-8")
        expect("下发说明和任务包给出这条规则的改前与改后", "改前：" in note and "改后：改过的规则" in note and "这一版相对 v0.1 改了什么" in pack and "改后：改过的规则" in pack, note[-500:])
        edit(pub, "| E01 | 【用户看到的原话】 |\n", "")
        code, out = run(prd, "--check")
        expect("拦住：公共编号被删掉", code != 0 and "E01" in out, out)
        pub.write_text(pub.read_text(encoding="utf-8").replace("| 编号 | 文案 |\n|---|---|\n", "| 编号 | 文案 |\n|---|---|\n| E01 | 【用户看到的原话】 |\n"), encoding="utf-8")

        # ---- 研发和测试接回来 ----
        (prd / "测试结果.csv").write_text("用例编号,结果,版本,执行人,日期,备注\nTC-M01-F01-AC1,通过,v0.1,,,\nTC-M01-F02-AC1,通过,v0.2,,,\nTC-M07-F01-AC1,通过,v0.2,,,\n", encoding="utf-8")
        src = tmp / "src"
        src.mkdir()
        (src / "a.py").write_text("# M01-F01-R1 实现\n# M08-F09-R1 已经不存在的规则\ndef test_x():  # M01-F01-AC1\n    pass\n", encoding="utf-8")
        code, out = run(prd, "--code", src)
        cases = (d / "测试用例.md").read_text(encoding="utf-8")
        prog = (d / "进度.md").read_text(encoding="utf-8")
        expect("结果回填：旧版本的结果在必须重测的用例上标「需重测」", code == 0 and "需重测，上次通过（v0.1）" in cases and "通过（v0.2）" in cases, cases[-700:])
        expect("结果表里不存在的用例会提醒", "TC-M07-F01-AC1" in out, out)
        expect("进度：代码里引用到的规则、PRD 里没有的编号都列出", "| 1/1 | 1/1 |" in prog and "M08-F09-R1" in prog and "M01-F02 第二个功能：R1" in prog, prog)

        # ---- 测试报告、状态、给 AI 的数据 ----
        rep = tmp / "report.xml"
        rep.write_text('<testsuite><testcase classname="T" name="test_M01_F01_AC1_x"/>'
                       '<testcase classname="T" name="test_M01_F02_AC1_a"/><testcase classname="T" name="test_M01_F02_AC1_b"><failure/></testcase></testsuite>', encoding="utf-8")
        code, out = run(prd, "--code", src, "--junit", rep)
        cases = (d / "测试用例.md").read_text(encoding="utf-8")
        expect("测试报告：下划线写法的验收编号认得出，结果自动回填", code == 0 and "TC-M01-F01-AC1 | M01-F01-AC1（M01-F01-R1） | 验收" in cases and "| 通过（v0.2） test_M01_F01_AC1_x" in cases, cases[-600:])
        expect("测试报告：几个测试对同一条验收，有一个失败就算失败", "| 失败（v0.2）" in cases and "通过（v0.2） test_M01_F02_AC1_a" not in cases, cases[-600:])
        (prd / "测试结果.csv").write_text("用例编号,结果,版本,执行人,日期,备注\nTC-M01-F01-AC1,阻塞,v0.2,人,,界面那一半还没测\n", encoding="utf-8")
        run(prd, "--junit", rep)
        cases = (d / "测试用例.md").read_text(encoding="utf-8")
        expect("人在结果表里给这一版记的阻塞，优先于测试报告里的通过", "阻塞（v0.2） 界面那一半还没测" in cases, cases[-500:])
        (prd / "测试结果.csv").write_text("用例编号,结果,版本,执行人,日期,备注\n", encoding="utf-8")
        past = time.time() - 86400
        os.utime(rep, (past, past))
        code, out = run(prd, "--junit", rep)
        cases = (d / "测试用例.md").read_text(encoding="utf-8")
        expect("测试报告比 PRD 的修改还早：提醒，并且不算这一版的结果", "比 PRD 最后一次修改还早" in out and "需重测，上次通过（旧报告）" in cases, out + cases[-400:])
        code, out = run(prd, "--status", "--code", src, "--junit", rep)
        expect("status：说出还没下发、测试和研发到哪了、下一步做什么", code == 0 and "还没下发，上一版是 v0.1" in out and "下一步：" in out and "--release" in out and "代码引用规则 1/2" in out, out)
        code, out = run(prd, "--status", "--json")
        try:
            data = json.loads(out)
        except ValueError:
            data = {}
        expect("status --json：可以直接被程序读", data.get("version") == "v0.2" and data.get("released") is False and isinstance(data.get("next"), list), out)
        edit(mod, "超出时提示 E01 |", "超出时提示 E77 |")
        code, out = run(prd, "--check", "--json")
        try:
            data = json.loads(out)
        except ValueError:
            data = {}
        expect("check --json：出错时给出文件和行号，退出码不为零", code != 0 and data.get("ok") is False and any(e.get("file") == "M01-模块名.md" and e.get("line") for e in data.get("errors", [])), out)
        code, out = run(prd, "--status")
        expect("status：有校验问题时第一步是改掉它", "个校验问题" in out and code == 0, out)
        edit(mod, "超出时提示 E77 |", "超出时提示 E01 |")
        run(prd)
        graph = json.loads((d / "prd.json").read_text(encoding="utf-8"))
        f2 = graph["functions"]["M01-F02"]
        expect("prd.json：功能、规则、验收、依赖都在", f2["depends_on"] == ["M01-F01"] and "M01-F02-R1" in f2["rules"] and f2["acceptance"][0]["covers"] == ["M01-F02-R1"] and graph["version"] == "v0.2", str(f2)[:400])
        guide = (d / "给AI的说明.md").read_text(encoding="utf-8")
        expect("给 AI 的说明：写明任务包、编号写法和遇到问题怎么办", "任务包/Mxx-Fxx.md" in guide and "--status" in guide and "不要自己定" in guide, guide[:300])

        # ---- 原型 ----
        proto = tmp / "原型.html"
        proto.write_text(PROTO, encoding="utf-8")
        code, out = run(prd, "--prototype", proto)
        page = (d / "产品与需求.html").read_text(encoding="utf-8")
        expect("原型合进一体页", code == 0 and "data-page=" in page and "prdGo" in page, out)
        proto.write_text(PROTO.replace("window.prdGo = p => {};", ""), encoding="utf-8")
        code, out = run(prd, "--prototype", proto, "--check")
        expect("拦住：原型没有提供跳转入口", code != 0 and "prdGo" in out, out)
        proto.write_text(PROTO.replace('data-req="M01-F01-R1"', 'data-req="M01-F01-R9"'), encoding="utf-8")
        code, out = run(prd, "--prototype", proto, "--check")
        expect("拦住：原型标了不存在的编号", code != 0 and "M01-F01-R9" in out, out)
        proto.write_text(PROTO.replace('data-req="M01-F01 M01-F02"', 'data-req="M01-F01"').replace("</section>", '</section><section data-page="P02" data-req="M01-F02"></section>'), encoding="utf-8")
        code, out = run(prd, "--prototype", proto, "--check")
        expect("拦住：原型的页面和页面清单对不上", code != 0, out)

    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} 项通过" + ("" if not bad else "；没通过的：" + "、".join(bad)))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
