# rime-wanxiang-kit

从微软拼音无损迁移到跨平台 **Rime + 万象拼音**（Windows 小狼毫 / macOS 鼠须管 / Linux `fcitx5-rime`），并用私有 Git 仓库实现多端词库与输入习惯零冲突同步的工具套件。

## 解决什么问题

1. **一键跨平台部署万象拼音**：统一装好万象 Base、380 MB 语法模型 `wanxiang-lts-zh-hans.gram`、全拼/模糊音配置与编译校验（Windows / macOS / Linux）。
2. **微软拼音无损迁移 + 沙盒防污染**：
   - 从 `ChsPinyinUDL.dat`（自学习词库）过滤已有词库与残句，清洗后按万象音节编译为静态扩展词典；
   - 从 `ChsPinyinIH.dat`（选词习惯）匹配万象带调编码，并在 **隔离的 `librime` 沙盒**中对比全部全拼导入前后的前六项候选，自动揪出模糊音/纠错抢首位（如 `yijing → 一斤`、`ziji → 之际`）和错词替换，筛选后再安全合入 `wanxiang.userdb`。
3. **多端零冲突同步**：静态配置与扩展词典由私有 Git 仓分发；动态用户词库绝不直接同步二进制 `.userdb`，而是通过各端独立的 `installation_id` + 共享 `sync_dir` 走 Rime 原生 `sync`，自动导出本机快照并合入他机词频。

## 目录结构

```text
rime-wanxiang-kit/
├── install/
│   ├── install.ps1          # Windows：小狼毫 + 万象 + 语法模型 + 配置部署与校验
│   └── install.sh           # macOS（鼠须管）/ Linux（fcitx5-rime）安装与升级
├── examples/                # 通用配置模板（不含任何个人词库）
├── mspy/
│   ├── extract_udl.py       # 解 ChsPinyinUDL.dat、去重去残句并切分清洗
│   ├── build_dict.py        # 清洗结果校验与编译为万象 .dict.yaml
│   ├── build_habits.py      # 将 IH CSV 转为 Rime 增量文本
│   └── eval_sandbox.py      # 并行 librime 沙盒前六项回归对比、筛选与安全合入
├── sync/
│   └── rime_sync.py         # 基于私有 Git 仓的跨平台 Rime 双向同步 CLI
└── tests/
    └── test_kit.py          # 单元测试
```

## 1. 安装或升级万象拼音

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

将生成的 `mspy_import.dict.yaml` 放入 `%APPDATA%\Rime\`（或私有同步仓的 `dicts/`），在 `wanxiang.custom.yaml` 中取消 `translator/packs/+: [mspy_import]` 注释后重新部署。

### 2.2 选词习惯（`ChsPinyinIH.dat`）+ 沙盒防污染

使用 [mspinyin-emoji-toolkit 的 IH 解码器](https://github.com/muinocriz/mspinyin-emoji-toolkit/blob/e1cdcec8d6c38c4406a5619b2db1126b04bbbe7c/tools/MSPinyinIH_to_CSV.py) 解码为 `ih.csv`，再依次执行：

```powershell
# 1) 生成待导入候选（全新安装可传仅含 3 行表头的空 wanxiang.userdb.txt 快照）
python -X utf8 mspy/build_habits.py work/ih.csv work/wanxiang.userdb.txt work/import_raw.txt

# 2) 在隔离 librime 沙盒中对比全部全拼导入前后的前六项候选
python -X utf8 mspy/eval_sandbox.py diff work/import_raw.txt --out-dir work/diff

# 3) 查看 work/diff/fuzzy_hijacks.txt 与 same_swaps.txt，把不想要的词写入 work/exclude.txt
python -X utf8 mspy/eval_sandbox.py filter work/import_raw.txt --exclude work/exclude.txt --output work/import_clean.txt

# 4) 停止小狼毫服务、合入正式 wanxiang.userdb 并自动重启服务
python -X utf8 mspy/eval_sandbox.py apply work/import_clean.txt
```

## 3. 多端 Git 同步

新建一个**私有** Git 仓库（例如 `rime-sync`）：

```text
rime-sync/ (private)
├── config/      # 个人 default.custom.yaml / wanxiang.custom.yaml / weasel|squirrel.custom.yaml
├── dicts/       # 个人扩展词典（如 mspy_import.dict.yaml）
└── sync/        # 由 Rime 自动维护：每台机器只写 sync/<machine-id>/wanxiang.userdb.txt
```

在每台电脑上执行一次初始化绑定（写入唯一的 `installation_id` 和 `sync_dir`）：

```bash
python sync/rime_sync.py init --repo /path/to/rime-sync --machine-id win-work
```

日常任意时间运行一条命令即可完成「拉取他机词频 → Rime 原生合并进本机库 → 提交推送本机最新快照」：

```bash
python sync/rime_sync.py sync --repo /path/to/rime-sync --deploy-configs
```

## 运行测试

```bash
python -m pytest tests/
```

## License

MIT
