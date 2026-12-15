"""把清洗后的 part-*/keep.txt 合并成万象格式的词典（词、带调拼音、权重）。

用法：python mspy/build_dict.py <extract_udl.py 的输出目录> <输出 .dict.yaml> [--weight 100] [--merge-into PATH]
需要 pypinyin（pip install --user pypinyin）。keep.txt 里不在对应 input.txt 中的词会被丢弃并报告，
防止清洗时抄错或编造；拼音音节不在万象基础词库里的词也会丢弃并报告。
"""
import argparse
import datetime
import os
from pathlib import Path

from pypinyin import Style, pinyin


def load_syllables(jichu_path):
    syllables = set()
    with Path(jichu_path).open(encoding="utf-8") as fh:
        for line in fh:
            fields = line.rstrip("\n").split("\t")
            if len(fields) == 3:
                syllables.update(fields[1].split(" "))
    return syllables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parts_dir")
    parser.add_argument("output")
    parser.add_argument("--weight", type=int, default=100)
    parser.add_argument("--jichu", default=os.path.expandvars(r"%APPDATA%\Rime\dicts\jichu.dict.yaml"))
    args = parser.parse_args()

    words = []
    for part in sorted(Path(args.parts_dir).glob("part-*")):
        source = set((part / "input.txt").read_text(encoding="utf-8").split())
        kept = [w.strip() for w in (part / "keep.txt").read_text(encoding="utf-8").splitlines() if w.strip()]
        stray = [w for w in kept if w not in source]
        if stray:
            print(f"{part.name}: 丢弃 {len(stray)} 条不在输入里的词，例如 {stray[:5]}")
        words += [w for w in kept if w in source]
    words = list(dict.fromkeys(words))

    syllables = load_syllables(args.jichu)
    assert syllables, f"{args.jichu} 里没有读到万象音节"

    rows, odd = [], []
    for word in words:
        codes = [p[0] for p in pinyin(word, style=Style.TONE)]
        if len(codes) == len(word) and all(c in syllables for c in codes):
            rows.append(f"{word}\t{' '.join(codes)}\t{args.weight}")
        else:
            odd.append(word)
    if odd:
        print(f"丢弃 {len(odd)} 条拼音不合万象音节的词，例如 {odd[:5]}")

    name = Path(args.output).name.removesuffix(".dict.yaml")
    today = datetime.date.today().isoformat()
    header = (
        "# Rime dictionary\n# encoding: utf-8\n"
        f"# 从微软拼音自学习词库（ChsPinyinUDL.dat）导出，经筛选和人工清洗，{today}\n"
        f"---\nname: {name}\nversion: \"{today}\"\nsort: by_weight\n...\n"
    )
    Path(args.output).write_text(header + "\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    print(f"写入 {len(rows)} 条到 {args.output}")


if __name__ == "__main__":
    main()
