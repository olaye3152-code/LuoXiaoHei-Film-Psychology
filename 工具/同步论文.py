"""检查主稿和七份分稿。加 --write 才会在本地写入，不提交或推送。"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / "01-论文"
MASTER = PAPER / "罗小黑战记-主稿.md"
STATE = Path(__file__).with_name("同步基线.json")
PARTS = {
    "front": "题目与摘要",
    "intro": "引言试写",
    "s1": "第一节试写",
    "s2": "第二节试写",
    "s3": "第三节试写",
    "s4": "第四节试写",
    "end": "结语试写",
}
ANCHOR = re.compile(r'^<a name="([^"\n]+)"></a>[ \t]*$', re.M)
NOTE = re.compile(r"\[\^([^\]\s]+)\]")
QUESTION_START = "<!-- 写作问题开始 -->"
QUESTION_END = "<!-- 写作问题结束 -->"
QUESTION_TITLE = "<summary><strong>写作问题</strong>"


def detach_questions(key, text):
    """只从分稿标题下取出完整的问题区。正文继续使用原来的同步基线。"""
    text = clean(text)
    if not any(token in text for token in (QUESTION_START, QUESTION_END, QUESTION_TITLE)):
        return text, ""
    head, start, rest = text.partition(QUESTION_START)
    inside, end, body = rest.partition(QUESTION_END)
    if (text.count(QUESTION_START) != 1 or text.count(QUESTION_END) != 1
            or not re.fullmatch(r"# [^\n]+\n\n", head)
            or not re.match(r"\n<details(?: open)?>\n" + re.escape(QUESTION_TITLE), inside)
            or not inside.endswith("\n</details>\n")
            or inside.count("</details>") != 1 or inside.count(QUESTION_TITLE) != 1
            or not body.startswith("\n")):
        raise ValueError(f"{PARTS[key]} 的写作问题区不完整，请检查标题下的起止标记。")
    return clean(head.rstrip("\n") + body), start + inside + end


def restore_questions(text, questions):
    if not questions:
        return text
    head, _, body = text.partition("\n")
    return head + "\n\n" + questions + "\n" + body


def clean(text):
    return text.strip("\n") + "\n"


def fingerprint(text):
    return hashlib.sha256(clean(text).encode("utf-8")).hexdigest()


def validate(key, text):
    if any(token in text for token in (QUESTION_START, QUESTION_END, QUESTION_TITLE)):
        raise ValueError(f"{PARTS[key]} 的写作问题只能留在分稿中，不能写入主稿。")
    if not text.startswith("# ") or ANCHOR.search(text):
        raise ValueError(f"{PARTS[key]} 的标题或分节标记有误")
    definitions = re.findall(r"^ {0,3}\[\^([^\]\s]+)\]:", text, re.M)
    refs = NOTE.findall(text)
    if (len(set(definitions)) != len(definitions) or set(refs) != set(definitions)
            or any(refs.count(label) < 2 for label in definitions)):
        raise ValueError(f"请检查 {PARTS[key]} 的脚注。每条脚注须在本节内引用并定义一次。")


def assemble(parts):
    """分稿使用独立编号，主稿给脚注加上章节前缀。"""
    blocks = []
    for key in PARTS:
        text = clean(parts[key])
        validate(key, text)
        text = NOTE.sub(lambda m: f"[^{key}-{m[1]}]", text)
        if key != "front":
            text = f'<a name="{key}"></a>\n\n#' + text
        blocks.append(text.rstrip("\n"))
    return "\n\n".join(blocks) + "\n"


def split(master):
    fields = ANCHOR.split(master)
    if fields[1::2] != list(PARTS)[1:]:
        raise ValueError("主稿的分节标记缺失或顺序有变，请先核对各节的 <a name=...> 行。")
    result = {}
    for key, block in zip(PARTS, fields[::2]):
        block = clean(block)
        if key != "front":
            if not block.startswith("## "):
                raise ValueError(f"主稿中的 {PARTS[key]} 应以二级标题开头")
            block = block[1:]
        prefix = key + "-"
        result[key] = NOTE.sub(
            lambda m: "[^" + m[1][len(prefix):] + "]" if m[1].startswith(prefix) else m[0],
            block,
        )
        validate(key, result[key])
    return result


def replace_file(path, text):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(text)
    try:
        temp.chmod(path.stat().st_mode & 0o777)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def sync(write):
    paths = {key: PAPER / f"罗小黑战记-{label}.md" for key, label in PARTS.items()}
    sources = [MASTER, STATE, *paths.values()]
    if any(path.is_symlink() for path in sources):
        raise ValueError("发现符号链接，请先核对文件路径。")
    original = {p: p.read_text(encoding="utf-8") for p in sources}
    common = json.loads(original[STATE])
    parts = split(original[MASTER])
    questions = {}
    for key, path in paths.items():
        local, questions[key] = detach_questions(key, original[path])
        if parts[key] == local:
            continue
        if fingerprint(parts[key]) == common.get(key):
            parts[key] = local
            print(f"{PARTS[key]} → 主稿")
        elif fingerprint(local) == common.get(key):
            print(f"主稿 → {PARTS[key]}")
        else:
            raise ValueError(f"{PARTS[key]} 在两边都有修改，请先人工对照这一节。")

    baseline = {key: fingerprint(text) for key, text in parts.items()}
    desired = {p: restore_questions(parts[k], questions[k]) for k, p in paths.items()}
    desired[MASTER] = assemble(parts)
    desired[STATE] = json.dumps(baseline, indent=2) + "\n"
    changes = {p: text for p, text in desired.items() if text != original[p]}
    if not changes:
        print("主稿与七份分稿的正文一致。")
        return 0
    if not write:
        print("待更新", "、".join(p.name for p in changes), "（仅检查）")
        return 1
    if any(p.read_text(encoding="utf-8") != original[p] for p in sources):
        raise ValueError("检查期间文件有变，请重新运行。")
    for path, text in changes.items():
        replace_file(path, text)
    print("已更新", "、".join(p.name for p in changes))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="按检查结果同步本地文件")
    try:
        sys.exit(sync(parser.parse_args().write))
    except (ValueError, OSError) as error:
        sys.exit(f"同步已停止。{error}")
