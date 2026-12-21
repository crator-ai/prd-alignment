# prd-alignment（PRD 单一源头对齐）

用一份结构固定、条条有编号的 Markdown PRD 作为**唯一源头**，贯穿**需求、设计、研发、测试**全链路：

- **需求阶段**：一条命令初始化多文件 PRD 模板；需求原话未覆盖处自动归入待定问题表；规则与验收覆盖率、编号引用完整性自动校验并定位到行号。
- **设计阶段**：派生三区职责分离的「产品与需求一体页」（单文件 HTML，导航区、纯净原型区、需求描述区三向联动）。
- **研发阶段**：按功能自动生成包含完整引用原文的「开发任务包」、`prd.json` 结构化数据与 `给AI的说明.md`（可直接放入 `AGENTS.md` / `CLAUDE.md`）；自动扫描代码中的规则编号追踪实现进度。
- **测试与迭代阶段**：自动读取 JUnit 测试报告或手工结果表回填通过率；每次变更先预览波及范围（`--impact`），下发时生成带「改前与改后」原文对比的按角色下发说明。

## 一键安装

### 1. 通过 Skills CLI（skills.sh 生态）
```bash
npx skills add <你的GitHub用户名>/prd-alignment -g -y
```

### 2. 通过 Skillshare（跨 Claude Code / Codex / Cursor 等多端同步）
```bash
skillshare install https://github.com/<你的GitHub用户名>/prd-alignment
skillshare sync
```

### 3. 通过 `.skill` 安装包或本地目录
- **Claude Web / Desktop**：在设置 → Skills 中直接上传 `prd-alignment.skill`。
- **Claude Code 本地目录**：解压 `prd-alignment.skill`（或复制 `skills/prd-alignment` 文件夹）到 `~/.claude/skills/prd-alignment`。

## 快速体验

安装后直接在对话中对 AI 说：
- 「用 prd-alignment 帮我把这段需求写成 PRD：……」
- 「需求变了，把某某规则改成……，先看影响范围再改 PRD」
- 「给这份 PRD 生成可点击原型并合成一体页」

也可以直接运行内置工具（仅依赖 Python 3.9+ 标准库，零第三方依赖）：
```bash
python3 skills/prd-alignment/scripts/derive.py PRD-新项目 --init     # 初始化新项目
python3 skills/prd-alignment/scripts/derive.py PRD-新项目 --check    # 校验编号与覆盖率
python3 skills/prd-alignment/scripts/derive.py PRD-新项目            # 生成一体页、任务包、用例、进度表
python3 skills/prd-alignment/scripts/derive.py PRD-新项目 --status   # 查看全链路当前进度与下一步
python3 -B skills/prd-alignment/scripts/selftest.py                  # 运行 43 项内置自检
```

## 目录结构

```text
.
├── README.md
├── LICENSE
└── skills/
    └── prd-alignment/
        ├── SKILL.md                  # 技能主入口与触发描述
        ├── scripts/
        │   ├── derive.py             # 校验、影响分析、派生与状态回填引擎
        │   └── selftest.py           # 43 项回归自检
        ├── assets/
        │   ├── PRD模板/              # 总览、模块、公共内容空模板
        │   ├── 一体页模板.html       # 三区联动页面外壳
        │   └── *.csv / *.json        # 估时表、测试结果表、配置样例
        └── references/               # 按需加载的填写规则、全链路规范、提示词与质量标准
```

## 许可证

MIT License
