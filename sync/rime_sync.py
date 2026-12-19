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
import filecmp
import os
import platform
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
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
    """将私有仓的 config/*.yaml、dicts/*.dict.yaml 和 lua/*.lua 同步到本机 Rime 目录，返回有变更的文件名列表。"""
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
    lua_dir = repo / "lua"
    if lua_dir.is_dir():
        for src in sorted(lua_dir.glob("*.lua")):
            dst = rime_dir / "lua" / src.name
            if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                changed.append(f"lua/{src.name}")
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


def fcitx5_pid() -> str:
    """当前用户的 fcitx5 主进程 PID，未运行时为空串。"""
    out = subprocess.run(["pgrep", "-o", "-x", "-u", str(os.getuid()), "fcitx5"], text=True, capture_output=True)
    return out.stdout.strip()


def wait_until(condition, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def start_fcitx5(by_kwin: bool):
    if not by_kwin:
        subprocess.run(["fcitx5", "-d"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    # Plasma Wayland 下 fcitx5 须由 KWin 拉起才有输入法连接。KWin 不会重启正常退出的
    # 输入法，只在 InputMethod 变化时启动，所以清空后立即写回原值。
    key = ["--file", "kwinrc", "--group", "Wayland", "--key", "InputMethod"]
    command = subprocess.run(["kreadconfig6", *key], text=True, capture_output=True, check=True).stdout.strip()
    if not command:
        raise SystemExit("kwinrc 没有设置 InputMethod，请在系统设置的“虚拟键盘”里重新选择 Fcitx 5")
    try:
        subprocess.run(["kwriteconfig6", "--notify", *key, ""], check=True)
    finally:
        subprocess.run(["kwriteconfig6", "--notify", *key, command], check=True)


@contextmanager
def fcitx5_stopped():
    """暂停 fcitx5：它运行时独占打开主词库，此时同步会漏掉该词库。结束或出错都会恢复。"""
    pid = fcitx5_pid()
    if not pid:
        yield
        return
    parent = subprocess.run(["ps", "-o", "ppid=", "-p", pid], text=True, capture_output=True).stdout.strip()
    parent_name = subprocess.run(["ps", "-o", "comm=", "-p", parent], text=True, capture_output=True).stdout.strip()
    subprocess.run(["fcitx5-remote", "-e"], check=True)
    if not wait_until(lambda: not fcitx5_pid()):
        raise SystemExit("fcitx5 没有在 10 秒内退出，已放弃同步")
    try:
        yield
    finally:
        start_fcitx5(by_kwin=parent_name.startswith("kwin_wayland"))
        if not wait_until(fcitx5_pid):
            raise SystemExit("fcitx5 没有恢复运行，请手动启动，Plasma Wayland 下也可以注销后重新登录")


def trigger_native_sync(rime_dir: Path):
    """触发本机 Rime 原生同步（导出本机 userdb.txt 并合入其他设备快照）。"""
    system = platform.system()
    if system == "Windows":
        root = find_weasel_root()
        if not root:
            raise SystemExit("未找到小狼毫安装目录")
        # 直接由 Win32 CreateProcess 调用 WeaselDeployer /sync，避免 MSYS 改写参数
        subprocess.run([str(root / "WeaselDeployer.exe"), "/sync"], check=True)
    elif system == "Darwin":
        subprocess.run(["/Library/Input Methods/Squirrel.app/Contents/MacOS/Squirrel", "--sync"], check=True)
    else:
        if not shutil.which("rime_dict_manager"):
            raise SystemExit("Linux 下需要 rime_dict_manager（通常随 librime-bin 提供）")
        with fcitx5_stopped():
            subprocess.run(["rime_dict_manager", "-s"], cwd=str(rime_dir), check=True)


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

        # 只提交 sync/<machine_id>/*.userdb.txt，不提交 Rime 顺带备份的整套静态 YAML
        machine_dir = repo / "sync" / machine_id
        userdb_files = sorted(p.relative_to(repo).as_posix() for p in machine_dir.glob("*.userdb.txt"))
        if not userdb_files:
            raise SystemExit(f"同步后未在 {machine_dir} 找到 *.userdb.txt，请检查 Rime 同步日志")
        status = git(repo, "status", "--porcelain", "--", *userdb_files).stdout.strip()
        if status:
            git(repo, "add", "--", *userdb_files)
            git(repo, "commit", "-m", f"sync({machine_id}): update userdb snapshot")
            print(f"已提交 {len(userdb_files)} 个快照文件（{machine_id}）")
            if not args.no_push and has_remote(repo):
                git(repo, "push")
                print("已推送到远端")
        else:
            print(f"sync/{machine_id}/*.userdb.txt 无新增变化，跳过提交")


if __name__ == "__main__":
    main()
