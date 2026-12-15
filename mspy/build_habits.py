"""把 MSPinyinIH_to_CSV.py 的输出转换为 Rime 可导入的增量文本（词<Tab>带调编码<Tab>计数）。"""
import argparse
import csv
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml


def read_history(path):
    latest = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        if not {"word", "timestamp_raw", "input_count"}.issubset(rows.fieldnames or []):
            raise ValueError("需要微软拼音 IH 解码器生成的 CSV")
        for row in rows:
            word = row["word"]
            stamp, level = int(row["timestamp_raw"]), int(row["input_count"])
            if not re.fullmatch(r"[\u4e00-\u9fff]{1,24}", word) or stamp < 0 or not 1 <= level <= 4:
                raise ValueError(f"IH 第 {rows.line_num} 行超出已验证的格式或计数范围")
            # 同一词可能有多个槽，保留最新记录，同秒取较高值。计数不能相加。
            latest[word] = max((stamp, level), latest.get(word, (0, 0)))
    if not latest:
        raise ValueError("IH 文件没有词条")
    return {word: level for word, (_, level) in latest.items()}


def existing_words(snapshot, db_name="wanxiang"):
    # 同步快照是「编码、词、元数据」，包括已删除的词。普通导出会遗漏删除记录。
    lines = Path(snapshot).read_text(encoding="utf-8-sig").splitlines()
    if f"#@/db_name\t{db_name}" not in lines or "#@/db_type\tuserdb" not in lines:
        raise ValueError(f"需要 Rime 同步生成的 {db_name}.userdb.txt 快照")
    words = set()
    for line in lines:
        if line and not line.startswith("#"):
            code, word, metadata = line.split("\t")
            if not code.strip() or not word or not metadata.startswith("c="):
                raise ValueError("userdb 快照记录格式不符")
            words.add(word)
    return words


def readings(rime, history, schema_name="wanxiang"):
    rime = Path(rime)
    schema = yaml.safe_load((rime / f"build/{schema_name}.schema.yaml").read_text(encoding="utf-8"))
    translator = schema["translator"]
    dict_name = translator["dictionary"]
    base = yaml.safe_load((rime / f"{dict_name}.dict.yaml").read_text(encoding="utf-8"))
    codes = defaultdict(set)
    for table in base.get("import_tables", []) + translator.get("packs", []):
        path = (rime / f"{table}.dict.yaml").resolve()
        if not path.is_relative_to(rime.resolve()):
            raise ValueError("词表路径超出 Rime 目录")
        with path.open(encoding="utf-8-sig") as source:
            for line in source:
                word, _, rest = line.partition("\t")
                if word in history:
                    code = rest.partition("\t")[0].strip()
                    if len(code.split()) == len(word):
                        codes[word].add(code)
    return codes


def convert(history, existing, codes):
    result = []
    skipped = Counter()
    for word, level in sorted(history.items()):
        choices = codes.get(word, set())
        if word in existing:
            skipped["已有或已删除"] += 1
        elif not choices:
            skipped["未匹配"] += 1
        elif len(choices) > 1:
            skipped["多读音"] += 1
        elif len(word) == 1:
            skipped["单字"] += 1
        elif level == 1:
            skipped["最低等级"] += 1
        else:
            result.append(f"{word}\t{next(iter(choices))}\t{level}\n")
    return result, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("snapshot", type=Path, help="现有 <user_dict>.userdb.txt 快照；全新安装可传空快照")
    parser.add_argument("output", type=Path)
    parser.add_argument("--rime", type=Path, default=Path(os.environ.get("APPDATA", ".")) / "Rime")
    parser.add_argument("--schema", default="wanxiang", help="目标 Rime 方案名（默认 wanxiang，可改为 rime_ice 等）")
    parser.add_argument("--user-dict", default=None, help="目标用户词库名（默认与 --schema 同名）")
    args = parser.parse_args()
    db_name = args.user_dict or args.schema
    history = read_history(args.csv)
    existing = existing_words(args.snapshot, db_name=db_name)
    rows, skipped = convert(history, existing, readings(args.rime, history, schema_name=args.schema))
    print(f"去重后 {len(history)} 词，待导入 {len(rows)} 词，跳过 {dict(skipped)}")
    if rows:
        with args.output.open("x", encoding="utf-8", newline="\n") as dest:
            dest.writelines(rows)


if __name__ == "__main__":
    main()
