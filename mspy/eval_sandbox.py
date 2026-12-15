"""使用本机 librime 在隔离沙盒中对比选词习惯导入前后的前六项候选，筛出模糊音/纠错抢首位和劣质替换，并支持安全合入正式 userdb。

子命令：
  diff   <import.txt> --out-dir <dir> [--workers 8] [--rime PATH] [--dll PATH]
  filter <import.txt> --exclude <file> --output <clean.txt>
  apply  <clean.txt>  [--rime PATH] [--dll PATH]
"""
import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path


def to_keys(toned_code: str) -> str:
    """将万象带调编码转为 26 键全拼输入串（ü -> v）。"""
    out = []
    for syl in toned_code.split():
        nfd = unicodedata.normalize("NFD", syl)
        chars = []
        i = 0
        while i < len(nfd):
            if nfd[i] == "u" and i + 1 < len(nfd) and nfd[i + 1] == "\u0308":
                chars.append("v")
                i += 2
                continue
            if unicodedata.category(nfd[i]) != "Mn":
                chars.append(nfd[i])
            i += 1
        out.append("".join(chars))
    return "".join(out)


def default_rime_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA", ".")) / "Rime"
    if system == "Darwin":
        return Path.home() / "Library" / "Rime"
    return Path.home() / ".local" / "share" / "fcitx5" / "rime"


def find_weasel_root() -> Path | None:
    if platform.system() != "Windows":
        return None
    import winreg

    for subkey in (r"SOFTWARE\WOW6432Node\Rime\Weasel", r"SOFTWARE\Rime\Weasel"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "WeaselRoot")
                return Path(val)
        except OSError:
            continue
    return None


def resolve_librime(dll_override: str | None = None) -> tuple[Path, Path]:
    """返回 (librime 路径, shared_data_dir)。"""
    if dll_override:
        p = Path(dll_override)
        return p, p.parent / "data"
    system = platform.system()
    if system == "Windows":
        root = find_weasel_root()
        if not root or not (root / "rime.dll").exists():
            raise SystemExit("未找到小狼毫 rime.dll，请通过 --dll 指定路径")
        return root / "rime.dll", root / "data"
    if system == "Darwin":
        p = Path("/Library/Input Methods/Squirrel.app/Contents/Frameworks/librime.1.dylib")
        return p, Path("/Library/Input Methods/Squirrel.app/Contents/SharedSupport")
    for cand in (Path("/usr/lib/librime.so.1"), Path("/usr/lib/x86_64-linux-gnu/librime.so.1")):
        if cand.exists():
            return cand, Path("/usr/share/rime-data")
    raise SystemExit("未找到 librime 动态库，请通过 --dll 指定路径")


def load_rime(dll_path: Path):
    if platform.system() == "Windows":
        os.add_dll_directory(str(dll_path.parent))
    rime = ctypes.CDLL(str(dll_path))

    class RimeTraits(ctypes.Structure):
        _fields_ = [
            ("data_size", ctypes.c_int),
            ("shared_data_dir", ctypes.c_char_p),
            ("user_data_dir", ctypes.c_char_p),
            ("distribution_name", ctypes.c_char_p),
            ("distribution_code_name", ctypes.c_char_p),
            ("distribution_version", ctypes.c_char_p),
            ("app_name", ctypes.c_char_p),
            ("modules", ctypes.POINTER(ctypes.c_char_p)),
            ("min_log_level", ctypes.c_int),
            ("log_dir", ctypes.c_char_p),
            ("prebuilt_data_dir", ctypes.c_char_p),
            ("staging_dir", ctypes.c_char_p),
        ]

    class RimeCandidate(ctypes.Structure):
        _fields_ = [("text", ctypes.c_char_p), ("comment", ctypes.c_char_p), ("reserved", ctypes.c_void_p)]

    class RimeCandidateListIterator(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p), ("index", ctypes.c_int), ("candidate", RimeCandidate)]

    rime.RimeSetup.argtypes = [ctypes.POINTER(RimeTraits)]
    rime.RimeInitialize.argtypes = [ctypes.POINTER(RimeTraits)]
    rime.RimeDeployerInitialize.argtypes = [ctypes.POINTER(RimeTraits)]
    rime.RimeCreateSession.restype = ctypes.c_size_t
    rime.RimeSelectSchema.argtypes = [ctypes.c_size_t, ctypes.c_char_p]
    rime.RimeSimulateKeySequence.argtypes = [ctypes.c_size_t, ctypes.c_char_p]
    rime.RimeCandidateListBegin.argtypes = [ctypes.c_size_t, ctypes.POINTER(RimeCandidateListIterator)]
    rime.RimeCandidateListBegin.restype = ctypes.c_int
    rime.RimeCandidateListNext.argtypes = [ctypes.POINTER(RimeCandidateListIterator)]
    rime.RimeCandidateListNext.restype = ctypes.c_int
    rime.RimeCandidateListEnd.argtypes = [ctypes.POINTER(RimeCandidateListIterator)]
    rime.RimeDestroySession.argtypes = [ctypes.c_size_t]
    rime.RimeProcessKey.argtypes = [ctypes.c_size_t, ctypes.c_int, ctypes.c_int]
    rime.RimeSyncUserData.restype = ctypes.c_int
    return rime, RimeTraits, RimeCandidateListIterator


def make_traits(RimeTraits, shared_dir: Path, user_dir: Path, log_dir: Path):
    traits = RimeTraits()
    traits.data_size = ctypes.sizeof(RimeTraits) - ctypes.sizeof(ctypes.c_int)
    traits.shared_data_dir = str(shared_dir).encode("utf-8")
    traits.user_data_dir = str(user_dir).encode("utf-8")
    traits.distribution_name = b"Rime"
    traits.distribution_code_name = b"Weasel" if platform.system() == "Windows" else b"Rime"
    traits.distribution_version = b"1.0"
    traits.app_name = b"rime.wanxiang.kit"
    traits.min_log_level = 3
    traits.log_dir = str(log_dir).encode("utf-8")
    return traits


def link_sandbox(src: Path, dst: Path, copy_userdb: bool):
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for item in src.iterdir():
        if item.name in ("logs", "sync"):
            continue
        if item.name.endswith(".userdb"):
            if copy_userdb:
                shutil.copytree(item, dst / item.name, ignore=shutil.ignore_patterns("LOCK"))
            continue
        if item.is_dir():
            if item.name in ("build", "dicts", "lua", "opencc", "custom"):
                shutil.copytree(item, dst / item.name, copy_function=os.link)
            else:
                shutil.copytree(item, dst / item.name)
        else:
            os.link(item, dst / item.name)
    (dst / "logs").mkdir(exist_ok=True)


def parse_import_rows(path: Path) -> list[tuple[str, str, int, str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        w, code, lvl = line.split("\t")
        rows.append((w, code, int(lvl), to_keys(code)))
    return rows


def analyze_diff(
    rows: list[tuple[str, str, int, str]],
    base_res: dict[str, list[str]],
    after_res: dict[str, list[str]],
) -> dict:
    word_info = {w: (code, lvl, k) for w, code, lvl, k in rows}
    base_hits = sum(1 for w, _, _, k in rows if base_res.get(k) and base_res[k][0] == w)
    after_hits = sum(1 for w, _, _, k in rows if after_res.get(k) and after_res[k][0] == w)
    fuzzy_hijacks = []
    same_swaps = []
    for k in sorted(base_res.keys()):
        b0 = base_res[k][0] if base_res.get(k) else ""
        a0 = after_res[k][0] if after_res.get(k) else ""
        if a0 != b0:
            if a0 in word_info and word_info[a0][2] != k:
                fuzzy_hijacks.append((k, b0, a0, word_info[a0][2], word_info[a0][1]))
            else:
                lvl = word_info[a0][1] if a0 in word_info else 0
                same_swaps.append((k, b0, a0, lvl))
    return {
        "total_rows": len(rows),
        "unique_keys": len(base_res),
        "base_hits": base_hits,
        "after_hits": after_hits,
        "fuzzy_hijacks": fuzzy_hijacks,
        "same_swaps": same_swaps,
    }


def sync_import_into(import_file: Path, target_dir: Path, dll_path: Path, shared_dir: Path, schema: str = "wanxiang") -> int:
    sync_dir = target_dir / "sync" / "mspy-import"
    sync_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Rime user dictionary",
        f"#@/db_name\t{schema}",
        "#@/db_type\tuserdb",
        "#@/rime_version\t1.13.1",
        "#@/tick\t1",
        "#@/user_id\tmspy-import",
    ]
    count = 0
    for line in import_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        w, code, lvl = line.split("\t")
        lines.append(f"{code} \t{w}\tc={lvl} d={lvl} t=1")
        count += 1
    (sync_dir / f"{schema}.userdb.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    log_dir = target_dir / "logs"
    created_logs = not log_dir.exists()
    log_dir.mkdir(exist_ok=True)
    rime, RimeTraits, _ = load_rime(dll_path)
    traits = make_traits(RimeTraits, shared_dir, target_dir, log_dir)
    rime.RimeSetup(ctypes.byref(traits))
    rime.RimeInitialize(ctypes.byref(traits))
    # 确保目标 *.userdb 已在磁盘上初始化，RimeSyncUserData 才会扫描并合入
    sid = rime.RimeCreateSession()
    rime.RimeSelectSchema(sid, schema.encode("utf-8"))
    rime.RimeDestroySession(sid)
    rime.RimeDeployerInitialize(ctypes.byref(traits))
    ok = rime.RimeSyncUserData()
    rime.RimeFinalize()
    shutil.rmtree(sync_dir, ignore_errors=True)
    if created_logs:
        shutil.rmtree(log_dir, ignore_errors=True)
    if not ok:
        raise RuntimeError(f"RimeSyncUserData 返回失败（{ok}）")
    return count


def _run_shard(shard_dir: Path, keys_file: Path, out_file: Path, dll_path: Path, shared_dir: Path, schema: str):
    keys = json.loads(keys_file.read_text(encoding="utf-8"))
    rime, RimeTraits, RimeCandidateListIterator = load_rime(dll_path)
    traits = make_traits(RimeTraits, shared_dir, shard_dir, shard_dir / "logs")
    rime.RimeSetup(ctypes.byref(traits))
    rime.RimeInitialize(ctypes.byref(traits))
    sid = rime.RimeCreateSession()
    rime.RimeSelectSchema(sid, schema.encode("utf-8"))
    res = {}
    for k in keys:
        rime.RimeProcessKey(sid, 0xFF1B, 0)
        rime.RimeSimulateKeySequence(sid, k.encode("ascii"))
        it = RimeCandidateListIterator()
        cands = []
        if rime.RimeCandidateListBegin(sid, ctypes.byref(it)):
            while rime.RimeCandidateListNext(ctypes.byref(it)) and len(cands) < 6:
                cands.append(it.candidate.text.decode("utf-8"))
            rime.RimeCandidateListEnd(ctypes.byref(it))
        res[k] = cands
    rime.RimeDestroySession(sid)
    rime.RimeFinalize()
    out_file.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")


def parallel_query(sb: Path, keys: list[str], workers: int, dll_path: Path, shared_dir: Path, schema: str) -> dict[str, list[str]]:
    shards_root = sb.parent / "_shards"
    if shards_root.exists():
        shutil.rmtree(shards_root)
    shards_root.mkdir(parents=True)
    procs, out_files = [], []
    for i in range(workers):
        chunk = keys[i::workers]
        if not chunk:
            continue
        sdir = shards_root / f"s{i}"
        link_sandbox(sb, sdir, copy_userdb=True)
        kfile = shards_root / f"k{i}.json"
        ofile = shards_root / f"o{i}.json"
        kfile.write_text(json.dumps(chunk), encoding="utf-8")
        out_files.append(ofile)
        procs.append(
            subprocess.Popen([
                sys.executable, "-X", "utf8", __file__, "_shard",
                str(sdir), str(kfile), str(ofile), str(dll_path), str(shared_dir), schema,
            ])
        )
    for p in procs:
        if p.wait() != 0:
            raise SystemExit(f"沙盒查询子进程失败：{p.returncode}")
    merged = {}
    for ofile in out_files:
        merged.update(json.loads(ofile.read_text(encoding="utf-8")))
    shutil.rmtree(shards_root, ignore_errors=True)
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_diff = sub.add_parser("diff", help="在沙盒中对比导入前后前六项候选，输出模糊音抢首位和同音替换报告")
    p_diff.add_argument("import_file", type=Path)
    p_diff.add_argument("--out-dir", type=Path, required=True)
    p_diff.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 4))
    p_diff.add_argument("--rime", type=Path, default=default_rime_dir())
    p_diff.add_argument("--dll", default=None)
    p_diff.add_argument("--schema", default="wanxiang")

    p_flt = sub.add_parser("filter", help="按排除词列表过滤导入文本")
    p_flt.add_argument("import_file", type=Path)
    p_flt.add_argument("--exclude", type=Path, required=True, help="每行一个排除词，# 开头为注释")
    p_flt.add_argument("--output", type=Path, required=True)

    p_app = sub.add_parser("apply", help="将筛选后的增量文本安全合入正式 Rime userdb")
    p_app.add_argument("import_file", type=Path)
    p_app.add_argument("--rime", type=Path, default=default_rime_dir())
    p_app.add_argument("--dll", default=None)
    p_app.add_argument("--schema", default="wanxiang")

    p_sh = sub.add_parser("_shard")
    p_sh.add_argument("shard_dir", type=Path)
    p_sh.add_argument("keys_file", type=Path)
    p_sh.add_argument("out_file", type=Path)
    p_sh.add_argument("dll_path", type=Path)
    p_sh.add_argument("shared_dir", type=Path)
    p_sh.add_argument("schema")

    args = parser.parse_args()

    if args.cmd == "_shard":
        _run_shard(args.shard_dir, args.keys_file, args.out_file, args.dll_path, args.shared_dir, args.schema)
        return

    if args.cmd == "filter":
        exclude = {
            line.strip()
            for line in args.exclude.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        raw = [l for l in args.import_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        kept = [l for l in raw if l.split("\t")[0] not in exclude]
        args.output.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
        print(f"筛选完成：{len(raw)} -> {len(kept)}（排除 {len(raw) - len(kept)} 条）")
        return

    dll_path, shared_dir = resolve_librime(args.dll)

    if args.cmd == "diff":
        t0 = time.time()
        args.out_dir.mkdir(parents=True, exist_ok=True)
        rows = parse_import_rows(args.import_file)
        all_keys = sorted({k for _, _, _, k in rows})
        sb = args.out_dir / "_sandbox"
        link_sandbox(args.rime, sb, copy_userdb=True)
        base_res = parallel_query(sb, all_keys, args.workers, dll_path, shared_dir, args.schema)
        # 在独立子进程中执行 RimeSyncUserData，避免同进程重复 RimeSetup
        subprocess.run(
            [sys.executable, "-X", "utf8", __file__, "apply", str(args.import_file), "--rime", str(sb), "--dll", str(dll_path), "--schema", args.schema],
            check=True,
        )
        after_res = parallel_query(sb, all_keys, args.workers, dll_path, shared_dir, args.schema)
        shutil.rmtree(sb, ignore_errors=True)

        report = analyze_diff(rows, base_res, after_res)
        (args.out_dir / "fuzzy_hijacks.txt").write_text(
            "\n".join(f"{k}\t{b0}\t->\t{a0}\t(exact={ek}, lvl={lvl})" for k, b0, a0, ek, lvl in report["fuzzy_hijacks"]) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        (args.out_dir / "same_swaps.txt").write_text(
            "\n".join(f"{k}\t{b0}\t->\t{a0}\tlvl={lvl}" for k, b0, a0, lvl in report["same_swaps"]) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(
            f"完成（{time.time() - t0:.1f}s）：{report['total_rows']} 条 / {report['unique_keys']} 组全拼，"
            f"首选命中 {report['base_hits']} -> {report['after_hits']}，"
            f"模糊音/纠错抢首位 {len(report['fuzzy_hijacks'])} 条，同音替换 {len(report['same_swaps'])} 条。"
        )
        print(f"报告已写入 {args.out_dir}")
        return

    if args.cmd == "apply":
        weasel_server = None
        if platform.system() == "Windows" and args.rime.resolve() == default_rime_dir().resolve():
            root = find_weasel_root()
            if root and (root / "WeaselServer.exe").exists():
                weasel_server = root / "WeaselServer.exe"
                subprocess.run([str(weasel_server), "/q"], check=False)
                time.sleep(2)
        try:
            count = sync_import_into(args.import_file, args.rime, dll_path, shared_dir, args.schema)
            print(f"已合入 {count} 条选词习惯到 {args.rime}")
        finally:
            if weasel_server:
                subprocess.Popen([str(weasel_server)])


if __name__ == "__main__":
    main()
