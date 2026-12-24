"""StudyAI 个人单用户版：本地 JSON 存储 + 直接调用 LLM API。

面向一个人期末复习使用：
- 不需要 PostgreSQL、pgvector、Docker、登录注册、Embedding 服务；
- 资料文本、知识点、题目、答题记录全部存到 personal_data/ 下的 JSON 文件；
- 直接复用仓库内 app/ 中的 LLM 调用、文档解析、切分、知识点提取、出题、复习优先级服务；
- 课程资料问答用本地关键词检索（无需 Embedding），再把相关段落交给 LLM。

用法见 README.md，或运行：python study.py -h
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

# 固定在项目根目录运行，确保 .env 一定被加载到。
ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

from app.core.config import settings  # noqa: E402
from app.db.enums import FileType, QuestionType  # noqa: E402
from app.services.answer_grading import (  # noqa: E402
    AnswerValidationError,
    grade_answer,
)
from app.services.chunking import chunk_text  # noqa: E402
from app.services.knowledge_extraction import (  # noqa: E402
    KnowledgeExtractionError,
    extract_chunk,
)
from app.services.knowledge_priority import compute_priority  # noqa: E402
from app.services.llm import LLMError, chat  # noqa: E402
from app.services.question_generation import (  # noqa: E402
    QuestionGenerationError,
    generate_questions,
)
from app.services.text_extraction import (  # noqa: E402
    TextExtractionError,
    extract_text,
)

DATA_DIR = Path(os.environ.get("STUDYAI_DATA_DIR") or (ROOT / "personal_data"))

SUFFIX_TO_FILE_TYPE = {
    ".pdf": FileType.PDF,
    ".pptx": FileType.PPTX,
    ".docx": FileType.DOCX,
    ".md": FileType.MARKDOWN,
    ".markdown": FileType.MARKDOWN,
    ".txt": FileType.TEXT,
}

SOURCE_TYPE_ALIASES = {
    "teacher_ppt": "teacher_ppt",
    "教师PPT": "teacher_ppt",
    "课件": "teacher_ppt",
    "teacher_review": "teacher_review",
    "复习资料": "teacher_review",
    "老师复习资料": "teacher_review",
    "textbook": "textbook",
    "教材": "textbook",
    "past_exam": "past_exam",
    "历年试题": "past_exam",
    "往年试卷": "past_exam",
    "真题": "past_exam",
    "supplement": "supplement",
    "补充资料": "supplement",
    "other": "other",
    "其他": "other",
}

TYPE_LABELS = {
    "single_choice": "单选题",
    "multiple_choice": "多选题",
    "true_false": "判断题",
    "fill_blank": "填空题",
    "short_answer": "简答题",
}

DIFFICULTY_LABELS = {"easy": "简单", "medium": "中等", "hard": "困难"}
DIFFICULTY_WEIGHTS = {"easy": 0.6, "medium": 0.8, "hard": 1.0}

# 知识点提取时把若干段合并成一次 LLM 请求，控制调用次数和费用。
EXTRACT_BATCH_CHARS = 3000
# 问答时每次送给 LLM 的上下文上限。
CONTEXT_MAX_CHARS = 6000
CONTEXT_CHUNK_MAX_CHARS = 1200

RAG_SYSTEM_PROMPT = (
    "你是 StudyAI 的课程资料问答助手。\n"
    "你只能依据提供的课程资料回答问题。\n"
    '如果提供的资料不足以回答问题，明确告诉用户"课程资料中没有足够信息回答这个问题"，'
    "不要编造资料中不存在的事实。\n"
    "回答要清晰、简洁，适合大学生复习，优先使用课程资料中的定义和术语。"
)

SUMMARY_SYSTEM_PROMPT = (
    "你是 StudyAI 的期末复习助手。只依据提供的课程资料整理，不要编造资料里没有的内容。"
    "使用中文 Markdown 输出，条理清晰，适合考前快速复习。"
)

EXPLAIN_SYSTEM_PROMPT = (
    "你是 StudyAI 的期末复习辅导老师。请用清晰、适合大学生期末复习的方式讲解问题。"
    "优先依据提供的课程资料；资料没有覆盖的部分可以补充通用知识，但必须明确标注「补充」。"
    "使用中文 Markdown 输出。"
)


# --------------------------------------------------------------------------- 基础工具


def _norm_name(value: str) -> str:
    return re.sub(r"\s+", "", value).strip().lower()


def _slug(name: str) -> str:
    return hashlib.sha1(name.strip().lower().encode("utf-8")).hexdigest()[:12]


def _course_path(name: str) -> Path:
    return DATA_DIR / f"{_slug(name)}.json"


def _load_course(name: str) -> dict:
    path = _course_path(name)
    if not path.exists():
        _die(f"课程「{name}」不存在。先运行：python study.py course-add \"{name}\"")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _save_course(course: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = _course_path(course["name"])
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(course, fh, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _die(message: str, code: int = 1) -> None:
    print(f"[错误] {message}")
    raise SystemExit(code)


def _parse_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _exam_date(course: dict) -> date | None:
    raw = course.get("exam_date")
    return date.fromisoformat(raw) if raw else None


def _days_until_exam(course: dict) -> int | None:
    exam = _exam_date(course)
    if exam is None:
        return None
    return max(0, (exam - date.today()).days)


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _ljust(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _rjust(text: str, width: int) -> str:
    return " " * max(0, width - _width(text)) + text


def llm_configured() -> bool:
    return bool(settings.llm_api_key.strip())


def _require_llm() -> None:
    if not llm_configured():
        _die(
            "未配置 LLM_API_KEY。请编辑项目根目录的 .env 文件：\n"
            "  LLM_API_KEY=你的密钥\n"
            "  LLM_API_BASE=https://api.deepseek.com   # 或其它 OpenAI 兼容地址\n"
            "  LLM_MODEL=deepseek-chat                 # 对应服务商提供的模型名\n"
            "配置好后可用 `python study.py check` 测试连通性。"
        )


# --------------------------------------------------------------------------- 评分计算
# 与 app/services/mastery.py、knowledge_priority.py 的规则保持一致，
# 只是把数据来源从数据库换成课程 JSON。


def _mastery_for_attempts(attempts: list[dict], now: datetime) -> float:
    valid = [a for a in attempts if a.get("is_correct") is not None]
    if not valid:
        return 0.0

    valid.sort(key=lambda a: a["answered_at"], reverse=True)
    total = len(valid)
    correct = sum(1 for a in valid if a.get("is_correct"))

    history_accuracy = correct / total * 100.0

    window = valid[: settings.mastery_recent_window]
    recent_accuracy = sum(1 for a in window if a.get("is_correct")) / len(window) * 100.0

    last_dt = _parse_dt(valid[0]["answered_at"])
    days = max(0.0, (now - last_dt).total_seconds() / 86400.0)
    decay = math.exp(-settings.mastery_decay_lambda * days)
    recency_adjusted = recent_accuracy * decay

    total_weight = 0.0
    correct_weight = 0.0
    for attempt in valid:
        weight = DIFFICULTY_WEIGHTS.get(attempt.get("difficulty") or "")
        if weight is None:
            continue
        total_weight += weight
        if attempt.get("is_correct"):
            correct_weight += weight

    if total_weight > 0:
        difficulty_weighted = correct_weight / total_weight * 100.0
        mastery = (
            0.2 * history_accuracy
            + 0.4 * recency_adjusted
            + 0.4 * difficulty_weighted
        )
    else:
        mastery = (0.2 * history_accuracy + 0.4 * recency_adjusted) / 0.6

    return round(max(0.0, min(100.0, mastery)), 2)


def recompute_scores(course: dict) -> None:
    """刷新每个知识点的重要度、掌握度和复习优先级。"""
    chunk_types = {c["id"]: c.get("source_type", "other") for c in course["chunks"]}
    weights_cfg = settings.source_type_weights

    weighted_freqs: dict[str, float] = {}
    max_wf = 0.0
    for kp in course["knowledge_points"]:
        wf = sum(
            float(weights_cfg.get(chunk_types.get(cid, "other"), 0.3))
            for cid in set(kp.get("source_chunk_ids", []))
        )
        weighted_freqs[kp["id"]] = wf
        max_wf = max(max_wf, wf)

    exam = _exam_date(course)
    today = date.today()
    now = datetime.now(timezone.utc)
    attempts_by_kp: dict[str, list[dict]] = {}
    for attempt in course["attempts"]:
        attempts_by_kp.setdefault(attempt["kp_id"], []).append(attempt)

    for kp in course["knowledge_points"]:
        kp["importance_score"] = (
            round(100.0 * weighted_freqs[kp["id"]] / max_wf, 2) if max_wf > 0 else 0.0
        )
        kp["mastery_score"] = _mastery_for_attempts(
            attempts_by_kp.get(kp["id"], []), now
        )
        kp["review_priority"] = compute_priority(
            kp["importance_score"], kp["mastery_score"], exam, today
        )


def _sorted_kps(course: dict, by: str = "priority") -> list[dict]:
    kps = list(course["knowledge_points"])
    if by == "importance":
        kps.sort(key=lambda k: (-(k.get("importance_score") or 0), k["name"]))
    elif by == "mastery":
        kps.sort(key=lambda k: (k.get("mastery_score") or 0, k["name"]))
    else:

        def key(kp: dict):
            priority = kp.get("review_priority")
            return (
                -(priority if priority is not None else -1),
                -(kp.get("importance_score") or 0),
                kp["name"],
            )

        kps.sort(key=key)
    return kps


# --------------------------------------------------------------------------- 课程管理


def cmd_course_add(args: argparse.Namespace) -> None:
    exam_raw = args.exam
    if exam_raw:
        try:
            date.fromisoformat(exam_raw)
        except ValueError:
            _die("--exam 日期格式应为 YYYY-MM-DD，例如 2027-01-10")

    path = _course_path(args.course)
    if path.exists():
        course = _load_course(args.course)
        if exam_raw:
            course["exam_date"] = exam_raw
            recompute_scores(course)
            _save_course(course)
            print(f"课程「{course['name']}」已存在，考试日期更新为 {exam_raw}")
        else:
            print(f"课程「{course['name']}」已存在（考试日期：{course.get('exam_date') or '未设置'}）")
        return

    course = {
        "name": args.course.strip(),
        "exam_date": exam_raw,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "materials": [],
        "chunks": [],
        "knowledge_points": [],
        "questions": [],
        "attempts": [],
    }
    _save_course(course)
    print(f"已创建课程「{course['name']}」" + (f"，考试日期 {exam_raw}" if exam_raw else "（未设置考试日期）"))


def cmd_courses(_args: argparse.Namespace) -> None:
    if not DATA_DIR.exists():
        print("还没有课程。先运行：python study.py course-add \"课程名\" --exam 2027-01-10")
        return
    files = sorted(DATA_DIR.glob("*.json"))
    if not files:
        print("还没有课程。先运行：python study.py course-add \"课程名\" --exam 2027-01-10")
        return

    for path in files:
        try:
            course = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        days = _days_until_exam(course)
        exam = course.get("exam_date") or "未设置"
        days_text = f"（还有 {days} 天）" if days is not None else ""
        avg_mastery = (
            round(
                sum(k.get("mastery_score") or 0 for k in course["knowledge_points"])
                / len(course["knowledge_points"]),
                1,
            )
            if course["knowledge_points"]
            else 0.0
        )
        print(
            f"- {course['name']} | 考试：{exam} {days_text} | "
            f"资料 {len(course['materials'])} 份 | 知识点 {len(course['knowledge_points'])} 个 | "
            f"平均掌握度 {avg_mastery} | 答题 {len(course['attempts'])} 次"
        )


# --------------------------------------------------------------------------- 添加资料


def ingest_material(
    course: dict,
    path: Path,
    source_type: str,
    *,
    force: bool = False,
    filename: str | None = None,
) -> tuple[bool, str]:
    """把本地文件解析、切分并加入课程（不保存课程文件）。返回 (是否成功, 提示信息)。"""
    path = Path(path)
    name = filename or path.name
    suffix = Path(name).suffix.lower()
    file_type = SUFFIX_TO_FILE_TYPE.get(suffix)
    if file_type is None:
        return False, (
            f"{name}：不支持的类型 {suffix or '（无扩展名）'}。"
            "支持 pdf / pptx / docx / md / txt；旧版 .ppt / .doc 请先另存为 pptx / docx 或导出 PDF。"
        )

    existing = next((m for m in course["materials"] if m["filename"] == name), None)
    if existing and not force:
        return False, f"{name}：已添加过（要重新添加请加 --force）"
    if existing:
        course["materials"] = [m for m in course["materials"] if m["id"] != existing["id"]]
        course["chunks"] = [c for c in course["chunks"] if c["material_id"] != existing["id"]]

    try:
        text = extract_text(file_type, path)
    except TextExtractionError as exc:
        return False, f"{name}：{exc}"

    if not text.strip():
        return False, (
            f"{name}：没有解析出文字（可能是扫描版 PDF/图片）。"
            "请先做 OCR 或换成可复制文字的版本。"
        )

    pieces = chunk_text(text)
    material_id = uuid.uuid4().hex
    course["materials"].append(
        {
            "id": material_id,
            "filename": name,
            "path": str(path),
            "file_type": file_type.value,
            "source_type": source_type,
            "chunk_count": len(pieces),
            "added_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    for index, content in enumerate(pieces):
        course["chunks"].append(
            {
                "id": uuid.uuid4().hex,
                "material_id": material_id,
                "filename": name,
                "index": index,
                "content": content,
                "source_type": source_type,
                "extracted": False,
            }
        )
    return True, f"已添加 {name}：切分为 {len(pieces)} 段"


def cmd_add(args: argparse.Namespace) -> None:
    course = _load_course(args.course)
    source_type = SOURCE_TYPE_ALIASES[args.type]

    for raw_file in args.files:
        path = Path(raw_file).expanduser().resolve()
        if not path.is_file():
            print(f"[跳过] 文件不存在：{raw_file}")
            continue
        ok, message = ingest_material(course, path, source_type, force=args.force)
        print(message if ok else f"[跳过] {message}")

    _save_course(course)


# --------------------------------------------------------------------------- 知识点提取


def _batches(items: list[dict], max_chars: int):
    batch: list[dict] = []
    size = 0
    for item in items:
        content_len = len(item["content"]) + 8
        if batch and size + content_len > max_chars:
            yield batch
            batch = []
            size = 0
        batch.append(item)
        size += content_len
    if batch:
        yield batch


def _merge_kp(course: dict, candidate, source_chunk_ids: list[str]) -> bool:
    key = _norm_name(candidate.name)
    existing = next(
        (kp for kp in course["knowledge_points"] if _norm_name(kp["name"]) == key),
        None,
    )
    if existing is not None:
        merged = set(existing.get("source_chunk_ids", [])) | set(source_chunk_ids)
        existing["source_chunk_ids"] = sorted(merged)
        if len(candidate.description) > len(existing.get("description") or ""):
            existing["description"] = candidate.description
        if not existing.get("chapter") and candidate.chapter:
            existing["chapter"] = candidate.chapter
        return False

    course["knowledge_points"].append(
        {
            "id": uuid.uuid4().hex,
            "name": candidate.name,
            "description": candidate.description,
            "chapter": candidate.chapter,
            "source_chunk_ids": sorted(set(source_chunk_ids)),
            "importance_score": 0.0,
            "mastery_score": 0.0,
            "review_priority": None,
        }
    )
    return True


def run_extraction(
    course: dict,
    *,
    redo: bool = False,
    limit: int = 0,
    progress=None,
    save_fn=None,
) -> dict:
    """对课程中未提取的段落调用 LLM 提取知识点；每完成一批保存一次。

    progress(done_batches, total_batches, message) 可选；
    save_fn(course) 可选，默认 _save_course。
    """
    save_fn = save_fn or _save_course
    chunks = course["chunks"]
    pending = [c for c in chunks if redo or not c.get("extracted")]
    if limit and limit > 0:
        pending = pending[:limit]
    if not pending:
        return {
            "processed": 0,
            "total_batches": 0,
            "new_count": 0,
            "merge_count": 0,
            "error": None,
            "no_pending": True,
        }

    batches = list(_batches(pending, EXTRACT_BATCH_CHARS))
    new_count = 0
    merge_count = 0
    error = None
    for i, batch in enumerate(batches, start=1):
        if progress:
            progress(i - 1, len(batches), f"正在提取第 {i}/{len(batches)} 批（{len(batch)} 段）")
        combined = "\n\n---\n\n".join(c["content"] for c in batch)
        try:
            candidates = extract_chunk(combined)
        except KnowledgeExtractionError as exc:
            error = f"第 {i} 批：{exc}"
            break

        source_ids = [c["id"] for c in batch]
        for candidate in candidates:
            if _merge_kp(course, candidate, source_ids):
                new_count += 1
            else:
                merge_count += 1
        for c in batch:
            c["extracted"] = True
        recompute_scores(course)
        save_fn(course)

    if error is None:
        recompute_scores(course)
        save_fn(course)
    if progress:
        progress(len(batches), len(batches), "提取完成")

    return {
        "processed": len(pending),
        "total_batches": len(batches),
        "new_count": new_count,
        "merge_count": merge_count,
        "error": error,
        "no_pending": False,
    }


def cmd_extract(args: argparse.Namespace) -> None:
    _require_llm()
    course = _load_course(args.course)
    chunks = course["chunks"]
    if not chunks:
        _die("这门课还没有资料。先运行：python study.py add \"课程名\" 资料文件...")

    pending = [c for c in chunks if args.redo or not c.get("extracted")]
    if args.limit and args.limit > 0:
        pending = pending[: args.limit]
    if not pending:
        print("所有资料段落都已经提取过知识点（要重跑请加 --redo）。")
        return

    total_batches = len(list(_batches(pending, EXTRACT_BATCH_CHARS)))
    print(f"共 {len(pending)} 段资料，分 {total_batches} 次请求提取知识点……")

    def progress(done: int, total: int, message: str) -> None:
        if done < total:
            print(f"  {message}……", flush=True)

    try:
        result = run_extraction(
            course, redo=args.redo, limit=args.limit, progress=progress
        )
    except KeyboardInterrupt:
        print("\n已中断，已完成的部分已保存。")
        return

    if result["error"]:
        print(f"  [失败] {result['error']}（已完成的部分已保存）")
    recompute_scores(course)
    _save_course(course)
    print(
        f"提取完成：新增 {result['new_count']} 个知识点，合并 {result['merge_count']} 次，"
        f"当前共 {len(course['knowledge_points'])} 个知识点。"
    )


# --------------------------------------------------------------------------- 知识点列表


def cmd_points(args: argparse.Namespace) -> None:
    course = _load_course(args.course)
    kps = _sorted_kps(course)
    if not kps:
        print("还没有知识点。先运行：python study.py extract \"课程名\"")
        return

    days = _days_until_exam(course)
    exam_text = course.get("exam_date") or "未设置"
    if days is not None:
        exam_text += f"（还有 {days} 天）"
    print(f"课程：{course['name']} | 考试：{exam_text} | 知识点 {len(kps)} 个\n")

    header = (
        _ljust("优先级", 8)
        + _ljust("重要度", 8)
        + _ljust("掌握度", 8)
        + _ljust("答题", 6)
        + _ljust("知识点", 28)
        + "章节"
    )
    print(header)
    print("-" * 76)
    for kp in kps:
        priority = kp.get("review_priority")
        priority_text = f"{priority:.1f}" if priority is not None else "-"
        attempts = sum(1 for a in course["attempts"] if a["kp_id"] == kp["id"])
        print(
            _ljust(priority_text, 8)
            + _ljust(f"{kp.get('importance_score') or 0:.1f}", 8)
            + _ljust(f"{kp.get('mastery_score') or 0:.1f}", 8)
            + _ljust(str(attempts), 6)
            + _ljust(kp["name"][:24] + ("…" if len(kp["name"]) > 24 else ""), 28)
            + (kp.get("chapter") or "")
        )

    top = kps[0]
    print(f"\n建议优先复习：{top['name']}（优先级 {top.get('review_priority') or 0:.1f}）")
    print("开始练习：python study.py quiz \"%s\" --topics 1 --count 3" % course["name"])


# --------------------------------------------------------------------------- 问答 / 讲解 / 提纲


def _tokens(text: str) -> set[str]:
    lowered = text.lower()
    tokens = set(re.findall(r"[a-z0-9_]{2,}", lowered))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", lowered))
    if len(cjk) == 1:
        tokens.add(cjk)
    for i in range(len(cjk) - 1):
        tokens.add(cjk[i : i + 2])
    return tokens


def _retrieve(course: dict, query: str, top_k: int = 5) -> list[tuple[int, dict]]:
    terms = _tokens(query)
    if not terms:
        return []
    scored: list[tuple[int, dict]] = []
    for chunk in course["chunks"]:
        text = chunk["content"].lower()
        score = sum(1 for term in terms if term in text)
        if score > 0:
            scored.append((score, chunk))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["filename"], pair[1]["index"]))
    return scored[:top_k]


def _build_context(hits: list[tuple[int, dict]]) -> str:
    parts: list[str] = []
    total = 0
    for i, (_score, chunk) in enumerate(hits, start=1):
        content = chunk["content"]
        if len(content) > CONTEXT_CHUNK_MAX_CHARS:
            content = content[:CONTEXT_CHUNK_MAX_CHARS] + "…"
        part = (
            f"[资料 {i}] 文件：{chunk['filename']} 第 {chunk['index'] + 1} 段\n{content}"
        )
        if parts and total + len(part) > CONTEXT_MAX_CHARS:
            break
        parts.append(part)
        total += len(part)
    return "\n\n".join(parts)


def _source_list(hits: list[tuple[int, dict]]) -> list[dict]:
    return [
        {
            "filename": chunk["filename"],
            "chunk_index": chunk["index"],
            "score": score,
        }
        for score, chunk in hits
    ]


def _print_sources(sources: list[dict]) -> None:
    print("\n参考来源：")
    for i, source in enumerate(sources, start=1):
        print(
            f"  [{i}] {source['filename']} 第 {source['chunk_index'] + 1} 段"
            f"（匹配度 {source['score']}）"
        )


def answer_question(course: dict, query: str, top_k: int = 5) -> dict:
    """基于课程资料回答 query，返回 {"answer": str, "sources": list[dict]}。"""
    if not course["chunks"]:
        raise ValueError("这门课还没有资料。先添加资料文件。")
    hits = _retrieve(course, query, top_k=top_k)
    if not hits:
        return {
            "answer": "课程资料里没有找到和这个问题相关的内容。换个关键词再试试，或先补充资料。",
            "sources": [],
        }
    context = _build_context(hits)
    user_prompt = (
        f"以下是从课程资料中检索出的内容：\n\n{context}\n\n"
        f"请仅根据以上资料回答问题。\n\n问题：{query}"
    )
    answer = chat(RAG_SYSTEM_PROMPT, user_prompt)
    return {"answer": answer, "sources": _source_list(hits)}


def explain_topic(course: dict, topic: str, top_k: int = 5) -> dict:
    """让 LLM 讲解 topic；优先依据课程资料，返回 {"answer", "sources"}。"""
    hits = _retrieve(course, topic, top_k=top_k)
    context = _build_context(hits) if hits else "（课程资料中没有检索到直接相关的内容）"
    user_prompt = (
        f"请讲解：{topic}\n\n"
        f"以下是课程资料中可能相关的原文：\n\n{context}\n\n"
        "请按「是什么 → 为什么/怎么推导 → 典型例题/考法 → 易错点」的思路讲解。"
    )
    answer = chat(EXPLAIN_SYSTEM_PROMPT, user_prompt)
    return {"answer": answer, "sources": _source_list(hits)}


def build_summary(course: dict, kp_query: str | None = None) -> dict:
    """生成全课复习提纲或单个知识点复习笔记，返回 {"markdown": str}。"""
    if kp_query:
        kp = find_kp(course, kp_query)
        hits = _retrieve(course, f"{kp['name']} {kp.get('description') or ''}", top_k=5)
        context = _build_context(hits) if hits else "（没有检索到相关原文）"
        user_prompt = (
            f"请围绕知识点「{kp['name']}」整理一份期末复习笔记。\n"
            f"知识点描述：{kp.get('description') or '（无）'}\n\n"
            f"相关课程资料原文：\n\n{context}\n\n"
            "请包含：核心定义/概念、关键公式或方法步骤、常见易错点、典型考法或例题。"
        )
    else:
        if not course["knowledge_points"]:
            raise ValueError("还没有知识点。先提取知识点。")
        kps = _sorted_kps(course, by="importance")[:60]
        kp_lines = [
            f"- {kp['name']}：{(kp.get('description') or '')[:160]}"
            + (f"（章节：{kp['chapter']}）" if kp.get("chapter") else "")
            for kp in kps
        ]
        user_prompt = (
            "以下是这门课程已识别的知识点清单（按重要度排序）：\n"
            + "\n".join(kp_lines)
            + "\n\n请为期末考试整理一份复习提纲："
            "按主题分块，列出必须掌握的核心内容、重点公式/方法、易错点，"
            "并在最后给出考前 3 天的高效复习顺序建议。"
        )
    return {"markdown": chat(SUMMARY_SYSTEM_PROMPT, user_prompt)}


def cmd_ask(args: argparse.Namespace) -> None:
    course = _load_course(args.course)
    query = " ".join(args.question).strip()
    try:
        result = answer_question(course, query, top_k=args.top_k)
    except (ValueError, LLMError) as exc:
        _die(str(exc))
    print(result["answer"])
    if result["sources"]:
        _print_sources(result["sources"])


def cmd_explain(args: argparse.Namespace) -> None:
    _require_llm()
    course = _load_course(args.course)
    topic = " ".join(args.topic).strip()
    try:
        result = explain_topic(course, topic, top_k=args.top_k)
    except LLMError as exc:
        _die(str(exc))
    print(result["answer"])
    if result["sources"]:
        _print_sources(result["sources"])


def cmd_summary(args: argparse.Namespace) -> None:
    _require_llm()
    course = _load_course(args.course)
    try:
        result = build_summary(course, args.kp)
    except (ValueError, LLMError) as exc:
        _die(str(exc))
    print(result["markdown"])
    if args.out:
        out_path = Path(args.out).expanduser().resolve()
        out_path.write_text(result["markdown"], encoding="utf-8")
        print(f"\n已保存到：{out_path}")


# --------------------------------------------------------------------------- 练习答题


def find_kp(course: dict, query: str) -> dict:
    """按名称精确或片段匹配知识点；找不到/匹配多个时抛 ValueError。"""
    kps = course["knowledge_points"]
    if not kps:
        raise ValueError("还没有知识点。先提取知识点。")
    q = _norm_name(query)
    exact = [kp for kp in kps if _norm_name(kp["name"]) == q]
    if len(exact) == 1:
        return exact[0]
    matches = [kp for kp in kps if q in _norm_name(kp["name"])]
    if not matches:
        raise ValueError(f"没有找到匹配「{query}」的知识点。")
    if len(matches) > 1:
        names = "、".join(kp["name"] for kp in matches[:10])
        raise ValueError(f"「{query}」匹配到多个知识点：{names}。请写得更具体一些。")
    return matches[0]


def _find_kp(course: dict, query: str) -> dict:
    try:
        return find_kp(course, query)
    except ValueError as exc:
        _die(str(exc))


def _select_kps(course: dict, args: argparse.Namespace) -> list[dict]:
    if args.kp:
        return [_find_kp(course, args.kp)]
    ordered = _sorted_kps(course, by="priority")
    count = max(1, args.topics)
    return ordered[:count]


def _question_payload(candidate, kp_id: str) -> dict:
    answer = candidate.answer
    if isinstance(answer, list):
        answer_str = ",".join(sorted(answer))
    else:
        answer_str = answer
    options = [opt.model_dump() for opt in candidate.options] if candidate.options else None
    return {
        "id": uuid.uuid4().hex,
        "kp_id": kp_id,
        "question_type": candidate.question_type.value,
        "stem": candidate.stem,
        "options": options,
        "answer": answer_str,
        "explanation": candidate.explanation,
        "difficulty": candidate.difficulty.value,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "times_asked": 0,
        "times_correct": 0,
    }


def _display_answer(question: dict) -> str:
    answer = question["answer"]
    options = question.get("options") or []
    option_map = {o["key"]: o["text"] for o in options}
    if question["question_type"] == "single_choice" and options:
        return f"{answer}. {option_map.get(answer, '')}"
    if question["question_type"] == "multiple_choice" and options:
        keys = [k.strip() for k in answer.split(",") if k.strip()]
        return "、".join(f"{k}. {option_map.get(k, '')}" for k in keys)
    return answer


def _normalize_mc_input(raw: str, options: list[dict]) -> str:
    text = raw.strip().upper()
    for sep in ("，", "、", ";", "；", " "):
        text = text.replace(sep, ",")
    parts = [p for p in text.split(",") if p]
    if len(parts) == 1 and len(parts[0]) > 1:
        keys = {o["key"].upper() for o in options}
        if all(ch in keys for ch in parts[0]):
            parts = list(parts[0])
    return ",".join(parts)


def _input_or_quit(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError:
        print()
        return None
    except KeyboardInterrupt:
        print("\n已中断练习，已记录的答题已保存。")
        return None


def _run_quiz(course: dict, questions: list[dict]) -> None:
    total = len(questions)
    answered = 0
    correct = 0
    kp_by_id = {kp["id"]: kp for kp in course["knowledge_points"]}
    stop = False

    for i, question in enumerate(questions, start=1):
        if stop:
            break
        kp = kp_by_id.get(question["kp_id"], {"name": "未知知识点"})
        qtype = question["question_type"]
        print(
            f"\n[{i}/{total}] {TYPE_LABELS.get(qtype, qtype)} · "
            f"{DIFFICULTY_LABELS.get(question['difficulty'], question['difficulty'])} · "
            f"知识点：{kp['name']}"
        )
        print(question["stem"])
        for option in question.get("options") or []:
            print(f"  {option['key']}. {option['text']}")

        user_answer = ""
        is_correct: bool | None = None

        if qtype == "short_answer":
            raw = _input_or_quit("  你的答案（直接回车跳过）：")
            if raw is None:
                break
            if not raw.strip():
                print("  已跳过（不计入掌握度）")
                continue
            user_answer = raw.strip()
            print(f"  参考答案：{question['answer']}")
            if question.get("explanation"):
                print(f"  解析：{question['explanation']}")
            while True:
                grade_raw = _input_or_quit("  你答对了吗？[y=对 / n=错 / s=跳过]：")
                if grade_raw is None:
                    stop = True
                    break
                grade = grade_raw.strip().lower()
                if grade in {"y", "yes", "1", "对", "正确", "是"}:
                    is_correct = True
                    break
                if grade in {"n", "no", "0", "错", "错误", "否"}:
                    is_correct = False
                    break
                if grade in {"s", "", "跳过"}:
                    is_correct = None
                    break
                print("  请输入 y / n / s")
            if stop:
                break
            if is_correct is None:
                print("  已跳过（不计入掌握度）")
                continue
        else:
            hints = {
                "single_choice": "如 A",
                "multiple_choice": "如 A,C",
                "true_false": "对 / 错",
                "fill_blank": "填写答案文字",
            }
            while True:
                raw = _input_or_quit(f"  你的答案（{hints.get(qtype, '')}，直接回车跳过）：")
                if raw is None:
                    stop = True
                    break
                text = raw.strip()
                if not text:
                    break
                if qtype == "multiple_choice":
                    text = _normalize_mc_input(text, question.get("options") or [])
                elif qtype == "single_choice":
                    text = text.upper()
                try:
                    is_correct = grade_answer(
                        QuestionType(qtype), question["answer"], text
                    )
                    user_answer = text
                    break
                except AnswerValidationError as exc:
                    print(f"  无法识别：{exc}，请重新输入（直接回车跳过）")
            if stop:
                break
            if not user_answer:
                print("  已跳过（不计入掌握度）")
                continue

        # 记录答题结果
        now_iso = datetime.now(timezone.utc).isoformat()
        course["attempts"].append(
            {
                "id": uuid.uuid4().hex,
                "question_id": question["id"],
                "kp_id": question["kp_id"],
                "user_answer": user_answer,
                "is_correct": is_correct,
                "difficulty": question["difficulty"],
                "answered_at": now_iso,
            }
        )
        question["times_asked"] = question.get("times_asked", 0) + 1
        if is_correct:
            question["times_correct"] = question.get("times_correct", 0) + 1
        recompute_scores(course)
        _save_course(course)

        answered += 1
        if is_correct:
            correct += 1
            print("  ✅ 回答正确")
        else:
            print("  ❌ 回答错误")
        if qtype != "short_answer":
            print(f"  正确答案：{_display_answer(question)}")
            if question.get("explanation"):
                print(f"  解析：{question['explanation']}")

    if answered:
        print(
            f"\n本次练习：作答 {answered} 题，正确 {correct} 题，正确率 {correct / answered * 100:.0f}%。"
        )
        for kp_id in sorted({q["kp_id"] for q in questions}):
            kp = kp_by_id.get(kp_id)
            if kp:
                print(f"  「{kp['name']}」当前掌握度：{kp.get('mastery_score') or 0:.1f}")
    else:
        print("\n本次没有记录有效作答。")
    _save_course(course)


def prepare_quiz_questions(
    course: dict,
    selected_kps: list[dict],
    count: int,
    reuse: bool = False,
) -> tuple[list[dict], list[str]]:
    """为指定知识点准备题目：复用旧题（可选）+ 生成新题，追加到 course["questions"]（不保存）。

    返回 (题目列表, 提示信息列表)。
    """
    messages: list[str] = []
    result_questions: list[dict] = []
    for kp in selected_kps:
        reused: list[dict] = []
        if reuse:
            candidates = [q for q in course["questions"] if q["kp_id"] == kp["id"]]
            candidates.sort(
                key=lambda q: (q.get("times_asked", 0), q.get("created_at", ""))
            )
            reused = candidates[:count]

        need = count - len(reused)
        generated: list[dict] = []
        if need > 0:
            messages.append(f"正在为「{kp['name']}」生成 {need} 道题……")
            try:
                candidates, rejected = generate_questions(
                    kp["name"], kp.get("description"), need
                )
            except QuestionGenerationError as exc:
                messages.append(f"生成「{kp['name']}」题目失败：{exc}")
                candidates, rejected = [], []
            for reason in rejected:
                messages.append(f"「{kp['name']}」{reason}")
            existing_stems = {q["stem"] for q in course["questions"]}
            for candidate in candidates:
                payload = _question_payload(candidate, kp["id"])
                if payload["stem"] in existing_stems:
                    continue
                existing_stems.add(payload["stem"])
                course["questions"].append(payload)
                generated.append(payload)

        batch = reused + generated
        if not batch:
            messages.append(f"「{kp['name']}」本次没有可用题目。")
        result_questions.extend(batch)
    return result_questions, messages


def cmd_quiz(args: argparse.Namespace) -> None:
    course = _load_course(args.course)
    selected_kps = _select_kps(course, args)
    if not selected_kps:
        _die("还没有知识点。先运行：python study.py extract \"课程名\"")

    count = max(1, args.count)
    needs_generation = (not args.reuse) or any(
        sum(1 for q in course["questions"] if q["kp_id"] == kp["id"]) < count
        for kp in selected_kps
    )
    if needs_generation:
        _require_llm()

    questions, messages = prepare_quiz_questions(
        course, selected_kps, count, reuse=args.reuse
    )
    for message in messages:
        print(f"  {message}", flush=True)

    _save_course(course)
    if not questions:
        _die("没有可作答的题目，请检查 LLM 配置或稍后重试。")
    _run_quiz(course, questions)


# --------------------------------------------------------------------------- 连通性检查


def cmd_check(_args: argparse.Namespace) -> None:
    key_state = "已配置" if settings.llm_api_key.strip() else "未配置"
    print(f"LLM_API_BASE = {settings.llm_api_base}")
    print(f"LLM_MODEL    = {settings.llm_model}")
    print(f"LLM_API_KEY  = {key_state}")
    if not settings.llm_api_key.strip():
        _die("请先在 .env 中填写 LLM_API_KEY。")
    print("正在测试调用……", flush=True)
    try:
        reply = chat("你是一个连通性测试助手。", "请只回复：OK")
    except LLMError as exc:
        _die(f"{exc}")
    print(f"调用成功，模型回复：{reply.strip()[:100]}")


# --------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="study.py",
        description="StudyAI 个人单用户版：无需数据库和登录，直接用 LLM API 做期末复习。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("course-add", help="新建课程或修改考试日期")
    p.add_argument("course", help="课程名称，例如 高等数学")
    p.add_argument("--exam", help="考试日期 YYYY-MM-DD")
    p.set_defaults(func=cmd_course_add)

    p = sub.add_parser("courses", help="列出所有课程")
    p.set_defaults(func=cmd_courses)

    p = sub.add_parser("add", help="添加课程资料（PDF/PPTX/DOCX/MD/TXT）")
    p.add_argument("course", help="课程名称")
    p.add_argument("files", nargs="+", help="资料文件路径（可多个，路径含空格时加引号）")
    p.add_argument(
        "--type",
        default="other",
        choices=list(SOURCE_TYPE_ALIASES.keys()),
        help="资料来源类型，影响重要度权重（默认 other；也可用 课件/教材/真题 等中文）",
    )
    p.add_argument("--force", action="store_true", help="同名资料已存在时也重新添加")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("extract", help="用 LLM 从资料中提取知识点")
    p.add_argument("course", help="课程名称")
    p.add_argument("--redo", action="store_true", help="重新提取已经提取过的段落")
    p.add_argument("--limit", type=int, default=0, help="本次最多处理多少段资料（0 表示不限）")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser(
        "points",
        aliases=["review"],
        help="查看知识点、重要度、掌握度与复习优先级",
    )
    p.add_argument("course", help="课程名称")
    p.set_defaults(func=cmd_points)

    p = sub.add_parser("quiz", help="按复习优先级出题并交互式答题")
    p.add_argument("course", help="课程名称")
    p.add_argument("--kp", help="只练指定知识点（支持名称片段）")
    p.add_argument("--topics", type=int, default=1, help="按优先级选前几个知识点（默认 1）")
    p.add_argument("--count", type=int, default=3, help="每个知识点出几道题（默认 3）")
    p.add_argument("--reuse", action="store_true", help="优先复用已保存题目，不够再生成")
    p.set_defaults(func=cmd_quiz)

    p = sub.add_parser("ask", help="基于课程资料问答")
    p.add_argument("course", help="课程名称")
    p.add_argument("question", nargs="+", help="问题（含空格时加引号）")
    p.add_argument("--top-k", type=int, default=5, help="检索段落数（默认 5）")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("explain", help="让 AI 讲解某个知识点/问题")
    p.add_argument("course", help="课程名称")
    p.add_argument("topic", nargs="+", help="要讲解的内容（含空格时加引号）")
    p.add_argument("--top-k", type=int, default=5, help="检索段落数（默认 5）")
    p.set_defaults(func=cmd_explain)

    p = sub.add_parser("summary", help="生成期末复习提纲/单个知识点复习笔记")
    p.add_argument("course", help="课程名称")
    p.add_argument("--kp", help="围绕指定知识点生成复习笔记（不传则生成全课提纲）")
    p.add_argument("--out", help="把结果保存到指定 Markdown 文件")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("check", help="检查 LLM API 配置是否可用")
    p.set_defaults(func=cmd_check)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\n已中断。")
        raise SystemExit(130)


if __name__ == "__main__":
    main()
