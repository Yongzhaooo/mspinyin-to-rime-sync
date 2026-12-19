# mspinyin-to-rime-sync

把 **Windows 微软拼音** 的自学习词库和选词习惯无损清洗迁移到 **Rime**，并用私有 Git 仓库实现 **Windows（小狼毫）/ macOS（鼠须管）/ Linux（`fcitx5-rime`）** 多端词库与输入习惯零冲突同步的工具集。

> Lossless migration from Windows Microsoft Pinyin (`ChsPinyinUDL.dat` & `ChsPinyinIH.dat`) to cross-platform Rime (Weasel / Squirrel / `fcitx5-rime`), with `librime` sandbox top-6 regression filtering and conflict-free Git-backed multi-device userdb sync.

默认开箱适配 **万象拼音（`wanxiang`）+ 语法模型**，核心迁移、沙盒检测与多端同步流程均支持通过 `--schema` 等参数适配其他 Rime 拼音方案（如 **雾凇拼音 `rime-ice`**、白霜、朙月拼音等）。

## 让 AI Agent 帮你一键完成（推荐）

这套流程涉及环境安装、几百到几千条词库的语义清洗、沙盒候选回归审查和 Git 同步绑定，**最适合直接交给 Coding Agent（Claude Code / Codex / OpenCode / omp 等）端到端执行**。克隆本仓库或直接把仓库地址贴给 Agent，复制下面对应的提示词即可：

**场景 A：Windows 首次从微软拼音迁移 + 搭建多端同步**

```text
请阅读 https://github.com/Yongzhaooo/mspinyin-to-rime-sync 的 README 和脚本，帮我在这台电脑上完成以下工作：
1. 安装小狼毫 + 万象拼音与语法模型（如需 UAC 管理员权限请提示我）；
2. 用 mspy/extract_udl.py 提取本机微软拼音自学习词库，由你按「保留真实词、专有名词和完整常用短语，丢弃错别字、乱码和半截话」的标准逐条清洗，并用 build_dict.py 编译挂载；
3. 解码本机 ChsPinyinIH.dat，用 build_habits.py 生成候选后，跑 mspy/eval_sandbox.py diff 在沙盒中对比全部全拼前六项候选，由你审查 fuzzy_hijacks.txt 和 same_swaps.txt，筛掉模糊音/纠错抢首位和明显劣质替换，再用 eval_sandbox.py apply 合入正式 userdb 并抽测验证；
4. 帮我初始化一个私有 Git 同步仓（不要把个人词库提交到公开仓），用 sync/rime_sync.py init 绑定本机并跑通第一次双向同步。
```

**场景 B：其他电脑（Windows / macOS / Linux）一键接入同步**

```text
请阅读 https://github.com/Yongzhaooo/mspinyin-to-rime-sync 的 README，用 install/ 脚本在这台电脑安装万象拼音并加载我的私有同步仓 <你的私有 rime-sync 仓库地址>，再用 sync/rime_sync.py init（machine-id 用 <本机名称>）绑定后跑通一次 sync --deploy-configs，并验证输入法已切换到万象方案。
```

## 核心能力

1. **微软拼音无损迁移 + `librime` 沙盒防污染**：
   - `mspy/extract_udl.py` + `mspy/build_dict.py`：解析 `ChsPinyinUDL.dat`，剔除目标词库已有词和虚词残句，支持切分给人工或 LLM 清洗，并做防幻觉与目标音节表校验后编译为 `.dict.yaml`。
   - `mspy/build_habits.py` + `mspy/eval_sandbox.py`：从 `ChsPinyinIH.dat` 匹配目标方案词表编码，并在 **隔离的 `librime` 沙盒**中并行对比全部全拼导入前后的前六项候选，自动揪出模糊音/纠错抢首位（如 `yijing → 一斤`、`ziji → 之际`）和错词替换，筛选后再安全合入正式 `userdb`。
2. **多端零冲突词库同步（Windows / macOS / Linux）**：
   - 静态配置（`*.custom.yaml`）与扩展词典（`*.dict.yaml`）由私有 Git 仓库统一分发；
   - 动态用户词库（`*.userdb`）**绝不直接同步二进制目录**，而是通过 `sync/rime_sync.py` 给每台设备配置独立的 `installation_id` 与共享 `sync_dir`，调用各端原生 Rime 同步导出 `sync/<machine-id>/*.userdb.txt` 并自动合入他机词频，天然零冲突。
3. **跨平台一键部署万象拼音（默认方案）**：
   - `install/install.ps1`（Windows 小狼毫）与 `install/install.sh`（macOS 鼠须管 / Linux `fcitx5-rime`），一键安装或升级万象 Base、380 MB 语法模型 `wanxiang-lts-zh-hans.gram`、个人配置与编译校验。

## 目录结构

```text
mspinyin-to-rime-sync/
├── install/
│   ├── install.ps1          # Windows：小狼毫 + 万象 + 语法模型 + 配置部署与校验
│   └── install.sh           # macOS（鼠须管）/ Linux（fcitx5-rime）安装与升级
├── examples/                # 通用配置模板（不含任何个人词库）
├── mspy/
│   ├── extract_udl.py       # 解 ChsPinyinUDL.dat、去重去残句并切分清洗
│   ├── build_dict.py        # 清洗结果校验与编译为 Rime .dict.yaml
│   ├── build_habits.py      # 将 IH CSV 转为 Rime 增量文本（支持 --schema）
│   └── eval_sandbox.py      # 并行 librime 沙盒前六项回归对比、筛选与安全合入（支持 --schema）
├── sync/
│   └── rime_sync.py         # 基于私有 Git 仓的跨平台 Rime 双向同步 CLI
└── tests/
    └── test_kit.py          # 单元测试
```

## 1. 安装或升级（默认万象拼音）

**Windows（PowerShell）**：

```powershell
pwsh -NoProfile -File install/install.ps1
# 如果已有个人私有配置/同步仓（含 config/ 与 dicts/）：
pwsh -NoProfile -File install/install.ps1 -ConfigDir C:\path\to\rime-sync
```

**macOS / Linux**：

```bash
bash install/install.sh
# 使用个人私有配置/同步仓：
bash install/install.sh --config-dir ~/work/rime-sync
```

## 2. 从微软拼音迁移（Windows）

### 2.1 自学习词库（`ChsPinyinUDL.dat`）

```powershell
python -X utf8 mspy/extract_udl.py work/udl --parts 4
# 逐份审查 work/udl/part-N/input.txt，将保留的词原样写入同目录 keep.txt
python -m pip install --user pypinyin
python -X utf8 mspy/build_dict.py work/udl mspy_import.dict.yaml
```

将生成的 `mspy_import.dict.yaml` 放入 `%APPDATA%\Rime\`（或私有同步仓的 `dicts/`），在方案配置中挂载后重新部署。

### 2.2 选词习惯（`ChsPinyinIH.dat`）+ 沙盒防污染

使用 [mspinyin-emoji-toolkit 的 IH 解码器](https://github.com/muinocriz/mspinyin-emoji-toolkit/blob/e1cdcec8d6c38c4406a5619b2db1126b04bbbe7c/tools/MSPinyinIH_to_CSV.py) 解码为 `ih.csv`，再依次执行：

```powershell
# 1) 生成待导入候选（全新安装可传仅含 3 行表头的空 <schema>.userdb.txt 快照）
python -X utf8 mspy/build_habits.py work/ih.csv work/wanxiang.userdb.txt work/import_raw.txt

# 2) 在隔离 librime 沙盒中对比全部全拼导入前后的前六项候选
python -X utf8 mspy/eval_sandbox.py diff work/import_raw.txt --out-dir work/diff

# 3) 查看 work/diff/fuzzy_hijacks.txt 与 same_swaps.txt，把不想要的词写入 work/exclude.txt
python -X utf8 mspy/eval_sandbox.py filter work/import_raw.txt --exclude work/exclude.txt --output work/import_clean.txt

# 4) 停止小狼毫服务、合入正式 userdb 并自动重启服务
python -X utf8 mspy/eval_sandbox.py apply work/import_clean.txt
```

## 3. 多端 Git 同步（Windows / macOS / Linux）

新建一个**私有** Git 仓库（例如 `rime-sync`）：

```text
rime-sync/ (private)
├── .gitignore   # 忽略 sync/*/*，仅放行 !sync/*/*.userdb.txt
├── config/      # 个人 default.custom.yaml / wanxiang.custom.yaml / weasel|squirrel.custom.yaml
├── dicts/       # 个人扩展词典（如 mspy_import.dict.yaml）
└── sync/        # 由 Rime 自动维护：每台机器只写 sync/<machine-id>/*.userdb.txt
```

在每台电脑上执行一次初始化绑定（写入唯一的 `installation_id` 和 `sync_dir`）：

```bash
python sync/rime_sync.py init --repo /path/to/rime-sync --machine-id win-work
```

日常运行一条命令完成「拉取他机词频 → 原生 Rime 合并进本机库 → 提交推送本机快照」：

```bash
python sync/rime_sync.py sync --repo /path/to/rime-sync --deploy-configs
```

Linux 上的 fcitx5 运行时会独占主词库，同步命令会先退出它，完成后自动恢复，期间输入法短暂不可用。Plasma Wayland 下由 KWin 重新拉起，其他环境执行 `fcitx5 -d`。

## 适配其他 Rime 拼音方案

本工具默认使用万象拼音（`wanxiang`），但架构与具体方案解耦，**可按需适配雾凇拼音（`rime-ice`）、白霜、朙月拼音等任意 Rime 拼音方案**：

- **多端同步（`sync/rime_sync.py`）**：完全方案无关，直接支持任意 Rime 方案。
- **选词习惯迁移与沙盒检测（`build_habits.py` / `eval_sandbox.py`）**：通过 `--schema <方案名>`（及可选 `--user-dict <用户库名>`）即可切换目标方案，例如 `--schema rime_ice`。
- **自学习词库编译（`extract_udl.py` / `build_dict.py`）**：
  - `extract_udl.py` 通过 `--dicts` 指定目标方案的词典目录即可去重；
  - `build_dict.py` 默认使用 `pypinyin` 生成带调拼音并对照 `--jichu` 校验音节（适配万象的带调词表）；若目标方案使用无调全拼（如雾凇拼音），只需将 `Style.TONE` 改为 `Style.NORMAL` 并指向该方案的基础词表。
- **安装脚本（`install/`）**：目前内置万象拼音下载地址，换用其他方案时可替换为对应仓库的发布包或使用东风破（`plum`）安装方案本体，再继续复用本仓库的迁移与同步工具。

## 运行测试

```bash
python -m pytest tests/
```

## License

MIT
