"""Focused unit tests for mspinyin-to-rime-sync."""
import struct
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

KIT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT_ROOT / "mspy"))
sys.path.insert(0, str(KIT_ROOT / "sync"))

import build_habits
import eval_sandbox
import extract_udl
import rime_sync


def test_read_udl_and_keep(tmp_path):
    # Construct a minimal valid ChsPinyinUDL.dat with 3 entries
    header = bytearray(0x2400)
    header[0:12] = extract_udl.MAGIC
    struct.pack_into("<i", header, 12, 3)

    def make_rec(word: str) -> bytes:
        rec = bytearray(60)
        rec[10] = len(word)
        raw = word.encode("utf-16-le")
        rec[12:12 + len(raw)] = raw
        return bytes(rec)

    udl_path = tmp_path / "ChsPinyinUDL.dat"
    udl_path.write_bytes(bytes(header) + make_rec("部署上线") + make_rec("我的") + make_rec("已有词"))
    words = list(extract_udl.read_udl(udl_path))
    assert words == ["部署上线", "我的", "已有词"]

    known = {"已有词"}
    kept = [w for w in words if extract_udl.keep(w, known)]
    assert kept == ["部署上线"]


def test_to_keys_handles_tones_and_umlaut():
    assert eval_sandbox.to_keys("bù shǔ shàng xiàn") == "bushushangxian"
    assert eval_sandbox.to_keys("lǜ sè") == "lvse"
    assert eval_sandbox.to_keys("nǚ ér") == "nver"


def test_analyze_diff_detects_fuzzy_hijack_and_same_swap():
    rows = [
        ("一斤", "yì jīn", 4, "yijin"),
        ("报错", "bào cuò", 4, "baocuo"),
    ]
    base_res = {
        "yijing": ["已经", "一经"],
        "yijin": ["一斤", "衣襟"],
        "baocuo": ["保修", "报错"],
    }
    after_res = {
        "yijing": ["一斤", "已经"],  # fuzzy hijack: exact key of 一斤 is yijin != yijing
        "yijin": ["一斤", "衣襟"],
        "baocuo": ["报错", "保修"],  # same-pinyin swap
    }
    rep = eval_sandbox.analyze_diff(rows, base_res, after_res)
    assert rep["base_hits"] == 1
    assert rep["after_hits"] == 2
    assert len(rep["fuzzy_hijacks"]) == 1
    assert rep["fuzzy_hijacks"][0][:3] == ("yijing", "已经", "一斤")
    assert len(rep["same_swaps"]) == 1
    assert rep["same_swaps"][0][:3] == ("baocuo", "保修", "报错")


def test_build_habits_convert_skips_expected_categories():
    history = {"单": 4, "低频": 1, "已有": 4, "多音": 4, "未收": 4, "正常词": 3}
    existing = {"已有"}
    codes = {
        "单": {"dān"},
        "低频": {"dī pín"},
        "已有": {"yǐ yǒu"},
        "多音": {"duō yīn", "duō yìn"},
        "正常词": {"zhèng cháng cí"},
    }
    result, skipped = build_habits.convert(history, existing, codes)
    assert result == ["正常词\tzhèng cháng cí\t3\n"]
    assert skipped == {"单字": 1, "最低等级": 1, "已有或已删除": 1, "多读音": 1, "未匹配": 1}


def test_patch_installation_yaml_preserves_other_keys(tmp_path):
    inst = tmp_path / "installation.yaml"
    inst.write_text('distribution_name: Weasel\nrime_version: 1.13.1\n', encoding="utf-8")
    sync_dir = tmp_path / "repo" / "sync"
    data = rime_sync.patch_installation_yaml(inst, "win-work", sync_dir)
    assert data["distribution_name"] == "Weasel"
    assert data["installation_id"] == "win-work"
    assert data["sync_dir"] == sync_dir.resolve().as_posix()
    assert "\\" not in data["sync_dir"]


def test_sync_static_assets_copies_lua(tmp_path):
    repo, rime = tmp_path / "repo", tmp_path / "rime"
    (repo / "lua").mkdir(parents=True)
    (repo / "lua" / "slash_direct.lua").write_text("return 1\n", encoding="utf-8")
    rime.mkdir()
    assert rime_sync.sync_static_assets(repo, rime) == ["lua/slash_direct.lua"]
    assert (rime / "lua" / "slash_direct.lua").read_text(encoding="utf-8") == "return 1\n"
    assert rime_sync.sync_static_assets(repo, rime) == []


def test_build_habits_supports_custom_schema_db_name(tmp_path):
    snap = tmp_path / "rime_ice.userdb.txt"
    snap.write_text("# Rime user dictionary\n#@/db_name\trime_ice\n#@/db_type\tuserdb\nni hao \t你好\tc=2 d=2 t=1\n", encoding="utf-8")
    assert build_habits.existing_words(snap, db_name="rime_ice") == {"你好"}


@pytest.mark.parametrize("parent", ["kwin_wayland", "systemd"])
@pytest.mark.parametrize("sync_fails", [False, True])
def test_linux_sync_stops_fcitx5_and_always_restores_it(monkeypatch, tmp_path, parent, sync_fails):
    running, calls = [True], []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        out = ""
        if cmd[0] == "pgrep":
            out = "42" if running[0] else ""
        elif cmd[0] == "ps":
            out = "7" if "ppid=" in cmd else parent
        elif cmd[0] == "kreadconfig6":
            out = "fcitx.desktop"
        elif cmd == ["fcitx5-remote", "-e"]:
            running[0] = False
        elif cmd[0] == "rime_dict_manager":
            assert not running[0]
            if sync_fails:
                raise subprocess.CalledProcessError(1, cmd)
        elif cmd == ["fcitx5", "-d"] or (cmd[0] == "kwriteconfig6" and cmd[-1]):
            running[0] = True
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(rime_sync.platform, "system", lambda: "Linux")
    monkeypatch.setattr(rime_sync.shutil, "which", lambda name: name)
    monkeypatch.setattr(rime_sync.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(rime_sync.subprocess, "run", fake_run)
    with pytest.raises(subprocess.CalledProcessError) if sync_fails else nullcontext():
        rime_sync.trigger_native_sync(tmp_path)
    assert running[0]
    written = [c[-1] for c in calls if c[0] == "kwriteconfig6"]
    assert written == (["", "fcitx.desktop"] if parent == "kwin_wayland" else [])
    assert (["fcitx5", "-d"] in calls) == (parent != "kwin_wayland")
