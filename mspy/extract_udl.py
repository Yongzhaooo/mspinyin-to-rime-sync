"""从微软拼音自学习词库导出候选词，去掉万象已有和明显的残句，按份切开交给人工或模型清洗。

用法：python mspy/extract_udl.py <输出目录> [--parts 4] [--udl PATH] [--dicts PATH] [--exclude-dict PATH]
默认读取 %APPDATA%\\Microsoft\\InputMethod\\Chs\\ChsPinyinUDL.dat 和 %APPDATA%\\Rime\\dicts\\*.dict.yaml。
文件格式参照深蓝词库转换 Win10MsPinyinSelfStudyImporter：12 字节魔数，偏移 12 为词条数，
词条从 0x2400 开始、每条 60 字节，+10 为字数，+12 起为 UTF-16LE 汉字。
"""
import argparse
import os
import re
import struct
from pathlib import Path

MAGIC = bytes.fromhex("55aa88810200600055aa55aa")
FUNCTION_CHARS = set("我你他她它的了吗呢啊吧呀哦嘛么就也都在是和与这那个")  # 首尾是这些字的多为半句话


def read_udl(path):
    data = Path(path).read_bytes()
    if data[:12] != MAGIC:
        raise SystemExit(f"{path} 不是微软拼音自学习词库（文件头不符）")
    count = struct.unpack_from("<i", data, 12)[0]
    for i in range(count):
        offset = 0x2400 + i * 60
        if offset + 60 > len(data):
            break
        length = data[offset + 10]
        if 0 < length <= 12:
            yield data[offset + 12:offset + 12 + 2 * length].decode("utf-16-le", "replace")


def read_dict_words(path):
    words = set()
    body = False
    for line in Path(path).open(encoding="utf-8"):
        if line.startswith("..."):
            body = True
        elif body and not line.startswith("#") and "\t" in line:
            words.add(line.split("\t", 1)[0])
    return words


def wanxiang_words(dicts_dir):
    words = set()
    for path in Path(dicts_dir).glob("*.dict.yaml"):
        words.update(read_dict_words(path))
    return words


def keep(word, known):
    return (
        word not in known
        and re.fullmatch(r"[\u4e00-\u9fff]{2,8}", word)
        and len(set(word)) > len(word) // 2
        and word[0] not in FUNCTION_CHARS
        and word[-1] not in FUNCTION_CHARS
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", help="输出目录，生成 part-1/input.txt ...")
    parser.add_argument("--parts", type=int, default=4)
    parser.add_argument("--udl", default=os.path.expandvars(r"%APPDATA%\Microsoft\InputMethod\Chs\ChsPinyinUDL.dat"))
    parser.add_argument("--dicts", default=os.path.expandvars(r"%APPDATA%\Rime\dicts"))
    parser.add_argument("--exclude-dict", action="append", default=[], help="额外排除已有词典（可多次指定）")
    args = parser.parse_args()

    known = wanxiang_words(args.dicts)
    assert known, f"{args.dicts} 里没有读到万象词库，先装好万象"
    for extra in args.exclude_dict:
        known.update(read_dict_words(extra))

    words = list(dict.fromkeys(w for w in read_udl(args.udl) if keep(w, known)))
    out = Path(args.out)
    size = max(1, -(-len(words) // args.parts))
    for i in range(args.parts):
        part = out / f"part-{i + 1}"
        part.mkdir(parents=True, exist_ok=True)
        chunk = words[i * size:(i + 1) * size]
        text = ("\n".join(chunk) + "\n") if chunk else ""
        (part / "input.txt").write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(words)} 条候选，分成 {args.parts} 份写入 {out}")


if __name__ == "__main__":
    main()
