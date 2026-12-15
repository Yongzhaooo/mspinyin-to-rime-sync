"""基于私有 Git 仓库的跨平台（Windows / macOS / Linux）Rime 多端同步工具。

原理：
  - 静态配置（config/*.yaml）和扩展词典（dicts/*.dict.yaml）由私有 Git 仓统一分发；
  - 动态用户词库（*.userdb）绝不直接同步二进制目录，而是配置各端 installation.yaml 的
    唯一 installation_id 与共享 sync_dir（指向私有仓的 sync/ 目录），通过 Rime 原生
    sync 导出本机 sync/<id>/wanxiang.userdb.txt 并自动合入其他设备的快照，天然零冲突。

用法：
  python sync/rime_sync.py init --repo <私有同步仓路径> --machine-id <本机标识> [--rime PATH]
  python sync/rime_sync.py sync --repo <私有同步仓路径> [--rime PATH] [--deploy-configs] [--no-push]
"""
import argparse
import ctypes
import filecmp
import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path

import yaml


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


def patch_installation_yaml(install_yaml: Path, machine_id: str, sync_dir: Path) -> dict:
    """安全更新 installation.yaml 的 installation_id 与 sync_dir，保留其余字段。"""
    data = {}
    if install_yaml.exists():
        data = yaml.safe_load(install_yaml.read_text(encoding="utf-8")) or {}
    data["installation_id"] = machine_id
    # 使用正斜杠路径，Windows / macOS / Linux 下 YAML 解析均安全
    data["sync_dir"] = sync_dir.resolve().as_posix()
    install_yaml.parent.mkdir(parents=True, exist_ok=True)
    install_yaml.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=True),
        encoding="utf-8",
        newline="\n",
    )
    return data


def sync_static_assets(repo: Path, rime_dir: Path) -> list[str]:
    """将私有仓的 config/*.yaml 和 dicts/*.dict.yaml 同步到本机 Rime 目录，返回有变更的文件名列表。"""
    system = platform.system()
    changed = []
    cfg_dir = repo / "config"
    if cfg_dir.is_dir():
        for src in sorted(cfg_dir.glob("*.yaml")):
            if system != "Windows" and src.name == "weasel.custom.yaml":
                continue
            if system != "Darwin" and src.name == "squirrel.custom.yaml":
                continue
            dst = rime_dir / src.name
            if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
                shutil.copy2(src, dst)
                changed.append(src.name)
    for sub in ("dicts", "data"):
        d = repo / sub
        if d.is_dir():
            for src in sorted(d.glob("*.dict.yaml")):
                dst = rime_dir / src.name
                if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
                    shutil.copy2(src, dst)
                    changed.append(src.name)
    return changed


def trigger_deploy(rime_dir: Path):
    system = platform.system()
    if system == "Windows":
        root = find_weasel_root()
        if not root:
            raise SystemExit("未找到小狼毫安装目录")
        subprocess.run([str(root / "WeaselDeployer.exe"), "/deploy"], check=True)
    elif system == "Darwin":
        subprocess.run(["/Library/Input Methods/Squirrel.app/Contents/MacOS/Squirrel", "--reload"], check=True)
    else:
        if shutil.which("fcitx5-remote"):
            subprocess.run(["fcitx5-remote", "-r"], check=False)


def trigger_native_sync(rime_dir: Path):
    """触发本机 Rime 原生同步（导出本机 userdb.txt 并合入其他设备快照）。"""
    system = platform.system()
    if system == "Windows":
        root = find_weasel_root()
        if not root:
            raise SystemExit("未找到小狼毫安装目录")
        server = root / "WeaselServer.exe"
        subprocess.run([str(server), "/q"], check=False)
        time.sleep(2)
        try:
            os.add_dll_directory(str(root))
            rime = ctypes.CDLL(str(root / "rime.dll"))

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

            rime.RimeSetup.argtypes = [ctypes.POINTER(RimeTraits)]
            rime.RimeInitialize.argtypes = [ctypes.POINTER(RimeTraits)]
            rime.RimeDeployerInitialize.argtypes = [ctypes.POINTER(RimeTraits)]
            rime.RimeSyncUserData.restype = ctypes.c_int

            log_dir = rime_dir / "_sync_logs"
            log_dir.mkdir(exist_ok=True)
            traits = RimeTraits()
            traits.data_size = ctypes.sizeof(RimeTraits) - ctypes.sizeof(ctypes.c_int)
            traits.shared_data_dir = str(root / "data").encode("utf-8")
            traits.user_data_dir = str(rime_dir).encode("utf-8")
            traits.distribution_name = b"Weasel"
            traits.distribution_code_name = b"Weasel"
            traits.distribution_version = b"0.17.4"
            traits.app_name = b"rime.sync"
            traits.min_log_level = 3
            traits.log_dir = str(log_dir).encode("utf-8")

            rime.RimeSetup(ctypes.byref(traits))
            rime.RimeInitialize(ctypes.byref(traits))
            rime.RimeDeployerInitialize(ctypes.byref(traits))
            ok = rime.RimeSyncUserData()
            rime.RimeFinalize()
            shutil.rmtree(log_dir, ignore_errors=True)
            if not ok:
                raise RuntimeError("RimeSyncUserData 执行失败")
        finally:
            subprocess.Popen([str(server)])
    elif system == "Darwin":
        subprocess.run(["/Library/Input Methods/Squirrel.app/Contents/MacOS/Squirrel", "--sync"], check=True)
    else:
        if shutil.which("rime_dict_manager"):
            subprocess.run(["rime_dict_manager", "-s"], cwd=str(rime_dir), check=True)
            if shutil.which("fcitx5-remote"):
                subprocess.run(["fcitx5-remote", "-r"], check=False)
        else:
            raise SystemExit("Linux 下需要 rime_dict_manager（通常随 librime-bin 提供）")


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), "--no-optional-locks", *args],
        text=True,
        capture_output=True,
        check=check,
    )


def has_remote(repo: Path) -> bool:
    return bool(git(repo, "remote", check=False).stdout.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="配置本机 installation.yaml 绑定到私有同步仓")
    p_init.add_argument("--repo", type=Path, required=True)
    p_init.add_argument("--machine-id", default=f"{platform.system().lower()}-{socket.gethostname().lower()}")
    p_init.add_argument("--rime", type=Path, default=default_rime_dir())

    p_sync = sub.add_parser("sync", help="拉取远端 -> 原生同步 userdb -> 提交并推送本机快照")
    p_sync.add_argument("--repo", type=Path, required=True)
    p_sync.add_argument("--rime", type=Path, default=default_rime_dir())
    p_sync.add_argument("--deploy-configs", action="store_true", help="同时把仓内 config/ 与 dicts/ 更新到本机并按需部署")
    p_sync.add_argument("--no-push", action="store_true", help="仅本地同步与提交，不推送远端")

    args = parser.parse_args()

    if args.cmd == "init":
        sync_root = args.repo.resolve() / "sync"
        sync_root.mkdir(parents=True, exist_ok=True)
        install_yaml = args.rime / "installation.yaml"
        if install_yaml.exists():
            shutil.copy2(install_yaml, args.rime / "installation.yaml.bak")
        data = patch_installation_yaml(install_yaml, args.machine_id, sync_root)
        print(f"已更新 {install_yaml}: installation_id={data['installation_id']}, sync_dir={data['sync_dir']}")
        return

    if args.cmd == "sync":
        repo = args.repo.resolve()
        install_yaml = args.rime / "installation.yaml"
        if not install_yaml.exists():
            raise SystemExit(f"未找到 {install_yaml}，请先运行 init 子命令")
        meta = yaml.safe_load(install_yaml.read_text(encoding="utf-8")) or {}
        machine_id = meta.get("installation_id")
        if not machine_id:
            raise SystemExit("installation.yaml 缺少 installation_id，请先运行 init")

        if has_remote(repo):
            r = git(repo, "pull", "--rebase", "--autostash", check=False)
            if r.returncode != 0:
                print(f"警告：git pull 跳过或失败：{r.stderr.strip()}")

        if args.deploy_configs:
            changed = sync_static_assets(repo, args.rime)
            if changed:
                print(f"检测到静态配置/词库更新：{changed}，触发重新部署...")
                trigger_deploy(args.rime)

        trigger_native_sync(args.rime)
        print(f"本机 Rime 同步完成（machine_id={machine_id}）")

        rel_sync = f"sync/{machine_id}"
        status = git(repo, "status", "--porcelain", "--", rel_sync).stdout.strip()
        if status:
            git(repo, "add", "--", rel_sync)
            git(repo, "commit", "-m", f"sync({machine_id}): update userdb snapshot")
            print(f"已提交 {rel_sync}")
            if not args.no_push and has_remote(repo):
                git(repo, "push")
                print("已推送到远端")
        else:
            print(f"{rel_sync} 无新增变化，跳过提交")


if __name__ == "__main__":
    main()
