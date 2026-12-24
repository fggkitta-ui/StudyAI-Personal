"""StudyAI 个人单用户 Web 服务：免登录、本地 JSON 存储、直接调用 LLM API。

启动：
    .venv/Scripts/python.exe personal_server.py
然后打开 http://127.0.0.1:8000/

只监听本机 127.0.0.1，没有账号体系（单人使用，打开即用）。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import study
from app.core.config import settings
from app.db.enums import QuestionType
from app.services.answer_grading import AnswerValidationError

ROOT = study.ROOT
UI_DIR = ROOT / "personal_ui"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

app = FastAPI(title="StudyAI 个人版")

_LOCK = threading.RLock()
_extract_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


# --------------------------------------------------------------------------- 辅助函数


def _course_or_404(name: str) -> dict:
    if not study._course_path(name).exists():
        raise HTTPException(status_code=404, detail=f"课程「{name}」不存在")
    return study._load_course(name)


def _job_snapshot(name: str) -> dict:
    with _jobs_lock:
        job = _extract_jobs.get(name)
        if not job:
            return {
                "running": False,
                "done": 0,
                "total": 0,
                "message": "",
                "error": None,
                "result": None,
            }
        return dict(job)


def _course_summary(course: dict) -> dict:
    kps = course["knowledge_points"]
    avg_mastery = (
        round(sum(k.get("mastery_score") or 0 for k in kps) / len(kps), 1) if kps else 0.0
    )
    return {
        "name": course["name"],
        "exam_date": course.get("exam_date"),
        "days_until_exam": study._days_until_exam(course),
        "material_count": len(course["materials"]),
        "chunk_count": len(course["chunks"]),
        "pending_chunk_count": sum(1 for c in course["chunks"] if not c.get("extracted")),
        "knowledge_point_count": len(kps),
        "attempt_count": len(course["attempts"]),
        "avg_mastery": avg_mastery,
    }


def _course_detail(course: dict) -> dict:
    data = _course_summary(course)
    attempts_by_kp: dict[str, list[dict]] = {}
    for attempt in course["attempts"]:
        if attempt.get("is_correct") is not None:
            attempts_by_kp.setdefault(attempt["kp_id"], []).append(attempt)

    data["materials"] = [
        {
            "id": m["id"],
            "filename": m["filename"],
            "source_type": m.get("source_type", "other"),
            "chunk_count": m.get("chunk_count", 0),
            "added_at": m.get("added_at"),
        }
        for m in course["materials"]
    ]
    data["knowledge_points"] = [
        {
            "id": kp["id"],
            "name": kp["name"],
            "description": kp.get("description"),
            "chapter": kp.get("chapter"),
            "importance_score": kp.get("importance_score"),
            "mastery_score": kp.get("mastery_score"),
            "review_priority": kp.get("review_priority"),
            "answer_count": len(attempts_by_kp.get(kp["id"], [])),
            "correct_count": sum(
                1 for a in attempts_by_kp.get(kp["id"], []) if a.get("is_correct")
            ),
        }
        for kp in study._sorted_kps(course)
    ]
    data["extract_job"] = _job_snapshot(course["name"])
    return data


def _require_llm_http() -> None:
    if not study.llm_configured():
        raise HTTPException(
            status_code=400,
            detail="未配置 LLM_API_KEY，请先在项目根目录 .env 中填写 LLM_API_KEY / LLM_API_BASE / LLM_MODEL，然后重启本服务。",
        )


def _public_question(question: dict, course: dict) -> dict:
    kp = next(
        (k for k in course["knowledge_points"] if k["id"] == question["kp_id"]), None
    )
    return {
        "id": question["id"],
        "kp_id": question["kp_id"],
        "kp_name": kp["name"] if kp else "未知知识点",
        "question_type": question["question_type"],
        "stem": question["stem"],
        "options": question.get("options"),
        "difficulty": question["difficulty"],
    }


# --------------------------------------------------------------------------- 请求模型


class CourseCreateRequest(BaseModel):
    name: str
    exam_date: str | None = None


class CourseUpdateRequest(BaseModel):
    exam_date: str | None = None


class ExtractRequest(BaseModel):
    redo: bool = False
    limit: int = 0


class QuizRequest(BaseModel):
    kp: str | None = None
    topics: int = 1
    count: int = 3
    reuse: bool = False


class AnswerRequest(BaseModel):
    answer: str = ""
    self_grade: Literal["true", "false", "skip"] | None = None


class AskRequest(BaseModel):
    query: str
    top_k: int = 5


class TopicRequest(BaseModel):
    topic: str
    top_k: int = 5


class SummaryRequest(BaseModel):
    kp: str | None = None


# --------------------------------------------------------------------------- 状态与课程


@app.get("/api/status")
def get_status() -> dict:
    return {
        "llm_configured": study.llm_configured(),
        "llm_model": settings.llm_model,
        "llm_api_base": settings.llm_api_base,
    }


@app.post("/api/check")
def check_llm() -> dict:
    _require_llm_http()
    try:
        reply = study.chat("你是一个连通性测试助手。", "请只回复：OK")
    except study.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "reply": reply.strip()[:100]}


@app.get("/api/courses")
def list_courses() -> list[dict]:
    if not study.DATA_DIR.exists():
        return []
    courses: list[dict] = []
    for path in sorted(study.DATA_DIR.glob("*.json")):
        try:
            course = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(course, dict) or "name" not in course:
            continue
        courses.append(_course_summary(course))
    courses.sort(key=lambda c: c["name"])
    return courses


@app.post("/api/courses", status_code=201)
def create_course(payload: CourseCreateRequest) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="课程名称不能为空")
    exam_date = (payload.exam_date or "").strip() or None
    if exam_date:
        try:
            date.fromisoformat(exam_date)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="考试日期格式应为 YYYY-MM-DD"
            ) from exc

    with _LOCK:
        if study._course_path(name).exists():
            raise HTTPException(status_code=409, detail=f"课程「{name}」已存在")
        course = {
            "name": name,
            "exam_date": exam_date,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "materials": [],
            "chunks": [],
            "knowledge_points": [],
            "questions": [],
            "attempts": [],
        }
        study._save_course(course)
        return _course_detail(course)


@app.get("/api/courses/{name}")
def get_course(name: str) -> dict:
    with _LOCK:
        course = _course_or_404(name)
        return _course_detail(course)


@app.put("/api/courses/{name}")
def update_course(name: str, payload: CourseUpdateRequest) -> dict:
    exam_date = (payload.exam_date or "").strip() or None
    if exam_date:
        try:
            date.fromisoformat(exam_date)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="考试日期格式应为 YYYY-MM-DD"
            ) from exc

    with _LOCK:
        course = _course_or_404(name)
        course["exam_date"] = exam_date
        study.recompute_scores(course)
        study._save_course(course)
        return _course_detail(course)


# --------------------------------------------------------------------------- 资料与提取


@app.post("/api/courses/{name}/materials")
async def upload_material(
    name: str,
    file: UploadFile = File(...),
    source_type: str = Form("other"),
) -> dict:
    normalized_type = study.SOURCE_TYPE_ALIASES.get(source_type)
    if normalized_type is None:
        raise HTTPException(status_code=400, detail=f"不支持的资料来源类型：{source_type}")

    filename = (file.filename or "").replace("\\", "/").split("/")[-1].strip()
    if not filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="文件名无效")

    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 50MB 限制")

    suffix = Path(filename).suffix.lower()
    if suffix not in study.SUFFIX_TO_FILE_TYPE:
        raise HTTPException(
            status_code=400,
            detail=(
                f"不支持的文件类型 {suffix or '（无扩展名）'}。"
                "支持 pdf / pptx / docx / md / txt；旧版 .ppt / .doc 请先另存为 pptx / docx 或导出 PDF。"
            ),
        )

    upload_dir = study.DATA_DIR / "uploads" / study._slug(name)
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_path = upload_dir / filename
    saved_path.write_bytes(data)

    with _LOCK:
        course = _course_or_404(name)
        ok, message = study.ingest_material(
            course, saved_path, normalized_type, filename=filename
        )
        if not ok:
            raise HTTPException(status_code=400, detail=message)
        study._save_course(course)
        detail = _course_detail(course)
    return {"message": message, "course": detail}


def _run_extract_job(name: str, redo: bool, limit: int) -> None:
    def save_fn(course: dict) -> None:
        with _LOCK:
            study._save_course(course)

    def progress(done: int, total: int, message: str) -> None:
        with _jobs_lock:
            job = _extract_jobs.get(name)
            if job is not None:
                job["done"] = done
                job["total"] = total
                job["message"] = message

    try:
        with _LOCK:
            course = study._load_course(name)
        result = study.run_extraction(
            course, redo=redo, limit=limit, progress=progress, save_fn=save_fn
        )
        with _jobs_lock:
            job = _extract_jobs.get(name)
            if job is not None:
                job.update(
                    running=False,
                    done=result["total_batches"],
                    total=result["total_batches"],
                    message="提取完成" if not result["error"] else "提取中断",
                    error=result["error"],
                    result={
                        "new_count": result["new_count"],
                        "merge_count": result["merge_count"],
                        "total_knowledge_points": len(course["knowledge_points"]),
                    },
                )
    except Exception as exc:  # noqa: BLE001 - 后台任务需要把错误带回前端
        with _jobs_lock:
            job = _extract_jobs.get(name)
            if job is not None:
                job.update(running=False, error=str(exc), message="提取失败")


@app.post("/api/courses/{name}/extract")
def start_extract(name: str, payload: ExtractRequest) -> dict:
    _require_llm_http()
    with _LOCK:
        course = _course_or_404(name)
        if not course["chunks"]:
            raise HTTPException(status_code=400, detail="这门课还没有资料，请先上传资料文件")
        with _jobs_lock:
            existing = _extract_jobs.get(name)
            if existing and existing.get("running"):
                return dict(existing)
        pending = [c for c in course["chunks"] if payload.redo or not c.get("extracted")]
        if payload.limit and payload.limit > 0:
            pending = pending[: payload.limit]
        if not pending:
            return {
                "running": False,
                "done": 0,
                "total": 0,
                "message": "所有资料段落都已经提取过知识点（要重新提取请勾选「重新提取全部资料」）",
                "error": None,
                "result": None,
            }
        total_batches = len(
            list(study._batches(pending, study.EXTRACT_BATCH_CHARS))
        )
        with _jobs_lock:
            job = {
                "running": True,
                "done": 0,
                "total": total_batches,
                "message": "准备提取知识点……",
                "error": None,
                "result": None,
            }
            _extract_jobs[name] = job
            snapshot = dict(job)
    thread = threading.Thread(
        target=_run_extract_job,
        args=(name, payload.redo, payload.limit),
        daemon=True,
    )
    thread.start()
    return snapshot


@app.get("/api/courses/{name}/extract/status")
def extract_status(name: str) -> dict:
    with _LOCK:
        _course_or_404(name)
    return _job_snapshot(name)


# --------------------------------------------------------------------------- 练习


@app.post("/api/courses/{name}/quiz")
def generate_quiz(name: str, payload: QuizRequest) -> dict:
    count = max(1, min(10, payload.count))
    topics = max(1, min(10, payload.topics))

    with _LOCK:
        course = _course_or_404(name)
        if not course["knowledge_points"]:
            raise HTTPException(
                status_code=400,
                detail="还没有知识点，请先在「资料」页上传资料并提取知识点",
            )
        if payload.kp:
            try:
                selected = [study.find_kp(course, payload.kp)]
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            selected = study._sorted_kps(course, by="priority")[:topics]

        needs_generation = (not payload.reuse) or any(
            sum(1 for q in course["questions"] if q["kp_id"] == kp["id"]) < count
            for kp in selected
        )
        if needs_generation:
            _require_llm_http()

        questions, messages = study.prepare_quiz_questions(
            course, selected, count, reuse=payload.reuse
        )
        study._save_course(course)
        public_questions = [_public_question(q, course) for q in questions]
        return {"questions": public_questions, "messages": messages}


@app.post("/api/courses/{name}/questions/{question_id}/answer")
def answer_question(name: str, question_id: str, payload: AnswerRequest) -> dict:
    with _LOCK:
        course = _course_or_404(name)
        question = next(
            (q for q in course["questions"] if q["id"] == question_id), None
        )
        if question is None:
            raise HTTPException(status_code=404, detail="题目不存在")

        qtype = question["question_type"]
        raw_answer = payload.answer.strip()

        if qtype == "short_answer":
            if payload.self_grade is None:
                if not raw_answer:
                    raise HTTPException(status_code=400, detail="请先输入你的答案")
                return {
                    "needs_self_grade": True,
                    "answered": False,
                    "reference_answer": question["answer"],
                    "explanation": question.get("explanation"),
                }
            if payload.self_grade == "skip":
                return {"answered": False, "skipped": True}
            is_correct = payload.self_grade == "true"
            user_answer = raw_answer or "（未填写）"
        else:
            if not raw_answer:
                raise HTTPException(status_code=400, detail="请先选择或填写答案")
            text = raw_answer
            if qtype == "multiple_choice":
                text = study._normalize_mc_input(text, question.get("options") or [])
            elif qtype == "single_choice":
                text = text.upper()
            try:
                is_correct = study.grade_answer(
                    QuestionType(qtype), question["answer"], text
                )
            except AnswerValidationError as exc:
                raise HTTPException(
                    status_code=400, detail=f"无法识别答案：{exc}"
                ) from exc
            user_answer = text

        course["attempts"].append(
            {
                "id": uuid.uuid4().hex,
                "question_id": question["id"],
                "kp_id": question["kp_id"],
                "user_answer": user_answer,
                "is_correct": is_correct,
                "difficulty": question["difficulty"],
                "answered_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        question["times_asked"] = question.get("times_asked", 0) + 1
        if is_correct:
            question["times_correct"] = question.get("times_correct", 0) + 1
        study.recompute_scores(course)
        study._save_course(course)

        kp = next(
            (k for k in course["knowledge_points"] if k["id"] == question["kp_id"]),
            None,
        )
        return {
            "answered": True,
            "is_correct": is_correct,
            "user_answer": user_answer,
            "correct_answer": study._display_answer(question),
            "explanation": question.get("explanation"),
            "kp_name": kp["name"] if kp else "",
            "mastery_score": kp.get("mastery_score") if kp else None,
            "review_priority": kp.get("review_priority") if kp else None,
        }


# --------------------------------------------------------------------------- 问答 / 讲解 / 提纲


@app.post("/api/courses/{name}/ask")
def ask_course(name: str, payload: AskRequest) -> dict:
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="请输入问题")
    with _LOCK:
        course = _course_or_404(name)
    if not course["chunks"]:
        raise HTTPException(status_code=400, detail="这门课还没有资料，请先上传资料文件")
    try:
        return study.answer_question(
            course, query, top_k=max(1, min(10, payload.top_k))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/courses/{name}/explain")
def explain_course(name: str, payload: TopicRequest) -> dict:
    topic = payload.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="请输入要讲解的内容")
    _require_llm_http()
    with _LOCK:
        course = _course_or_404(name)
    try:
        return study.explain_topic(
            course, topic, top_k=max(1, min(10, payload.top_k))
        )
    except study.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/courses/{name}/summary")
def summary_course(name: str, payload: SummaryRequest) -> dict:
    _require_llm_http()
    with _LOCK:
        course = _course_or_404(name)
    try:
        return study.build_summary(course, (payload.kp or "").strip() or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study.LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# --------------------------------------------------------------------------- 前端静态文件


if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="前端文件不存在")
    return FileResponse(index_path)


if __name__ == "__main__":
    import webbrowser

    import uvicorn

    if os.environ.get("STUDYAI_NO_BROWSER") != "1":
        threading.Timer(
            1.2, lambda: webbrowser.open("http://127.0.0.1:8000/")
        ).start()
    uvicorn.run(app, host="127.0.0.1", port=8000)
