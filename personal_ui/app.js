/* StudyAI 个人版前端：无构建步骤，原生 JS。
 * 单人本机使用，无登录；所有数据来自本地 FastAPI 服务（personal_server.py）。
 */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const KEY_COURSE = "studyai.personal.course";
const KEY_TAB = "studyai.personal.tab";

const SOURCE_LABELS = {
  teacher_ppt: "教师PPT",
  teacher_review: "复习资料",
  textbook: "教材",
  past_exam: "历年真题",
  supplement: "补充资料",
  other: "其他",
};
const TYPE_LABELS = {
  single_choice: "单选题",
  multiple_choice: "多选题",
  true_false: "判断题",
  fill_blank: "填空题",
  short_answer: "简答题",
};
const DIFF_LABELS = { easy: "简单", medium: "中等", hard: "困难" };
const TABS = [
  { id: "materials", label: "资料" },
  { id: "points", label: "知识点" },
  { id: "quiz", label: "练习" },
  { id: "qa", label: "问答" },
  { id: "summary", label: "提纲" },
];

function freshQuiz() {
  return {
    loading: false,
    submitting: false,
    questions: [],
    index: 0,
    answer: "",
    selected: [],
    result: null,
    needsSelfGrade: null,
    messages: [],
    doneCount: 0,
    correctCount: 0,
    error: "",
    config: { kp: "", topics: 1, count: 3, reuse: false },
  };
}

const state = {
  status: null,
  courses: [],
  courseName: localStorage.getItem(KEY_COURSE) || "",
  detail: null,
  tab: localStorage.getItem(KEY_TAB) || "materials",
  uploadBusy: false,
  uploadMessage: null,
  materialRedo: false,
  extractStarting: false,
  pollTimer: null,
  quiz: freshQuiz(),
  qa: { mode: "ask", input: "", loading: false, result: null, error: "" },
  summary: { kp: "", loading: false, markdown: "", error: "" },
  dialogMode: "create",
  toastTimer: null,
};

/* ------------------------------------------------------------------ 工具 */

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function enc(value) {
  return encodeURIComponent(value);
}

function currentName() {
  return state.courseName;
}

async function api(path, { method = "GET", body, formData } = {}) {
  const opts = { method, headers: {} };
  if (formData) {
    opts.body = formData;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new Error("无法连接本地服务，请确认 personal_server.py 正在运行。");
  }

  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }

  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) {
      detail = detail.map((e) => e.msg || JSON.stringify(e)).join("；");
    }
    throw new Error(detail || `请求失败（${res.status}）`);
  }
  return data;
}

function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.toggle("error", isError);
  el.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => el.classList.add("hidden"), isError ? 5000 : 3200);
}

function inlineMd(text) {
  let s = esc(text);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  return s;
}

function mdToHtml(src) {
  const lines = String(src || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let inCode = false;
  let codeBuf = [];
  let listType = null;
  let paraBuf = [];

  const closePara = () => {
    if (paraBuf.length) {
      out.push(`<p>${paraBuf.map(inlineMd).join("<br>")}</p>`);
      paraBuf = [];
    }
  };
  const closeList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };
  const openList = (type) => {
    if (listType !== type) {
      closeList();
      out.push(`<${type}>`);
      listType = type;
    }
  };

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      closePara();
      closeList();
      if (inCode) {
        out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
        codeBuf = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeBuf.push(line);
      continue;
    }
    const trimmed = line.trim();
    if (!trimmed) {
      closePara();
      closeList();
      continue;
    }
    let m;
    if ((m = trimmed.match(/^(#{1,4})\s+(.*)$/))) {
      closePara();
      closeList();
      const level = m[1].length;
      out.push(`<h${level}>${inlineMd(m[2])}</h${level}>`);
      continue;
    }
    if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
      closePara();
      closeList();
      out.push("<hr>");
      continue;
    }
    if ((m = trimmed.match(/^[-*+]\s+(.*)$/))) {
      closePara();
      openList("ul");
      out.push(`<li>${inlineMd(m[1])}</li>`);
      continue;
    }
    if ((m = trimmed.match(/^\d+[.)]\s+(.*)$/))) {
      closePara();
      openList("ol");
      out.push(`<li>${inlineMd(m[1])}</li>`);
      continue;
    }
    if ((m = trimmed.match(/^>\s?(.*)$/))) {
      closePara();
      closeList();
      out.push(`<blockquote>${inlineMd(m[1])}</blockquote>`);
      continue;
    }
    closeList();
    paraBuf.push(line);
  }
  if (inCode) out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
  closePara();
  closeList();
  return out.join("\n");
}

function loadingHtml(text) {
  return `<div class="loading"><span class="spinner"></span>${esc(text)}</div>`;
}

/* ------------------------------------------------------------------ 顶栏 / 课程 */

function renderTopbar() {
  const pill = $("#llm-status");
  if (state.status && state.status.llm_configured) {
    pill.className = "pill ok";
    pill.textContent = `API：${state.status.llm_model}`;
    pill.title = "点击测试 LLM API 连通性";
  } else {
    pill.className = "pill warn";
    pill.textContent = "API 未配置";
    pill.title = "请在 .env 中填写 LLM_API_KEY";
  }

  const select = $("#course-select");
  select.innerHTML = state.courses.length
    ? state.courses
        .map(
          (c) =>
            `<option value="${esc(c.name)}" ${c.name === state.courseName ? "selected" : ""}>${esc(c.name)}</option>`
        )
        .join("")
    : `<option value="">暂无课程</option>`;
  select.disabled = state.courses.length === 0;
}

function renderCourseHeader() {
  const d = state.detail;
  if (!d) return;
  const examParts = [];
  if (d.exam_date) {
    examParts.push(`<span>考试日期：<strong>${esc(d.exam_date)}</strong></span>`);
    if (d.days_until_exam === 0) examParts.push(`<span class="exam-countdown">今天考试 / 已到考试日</span>`);
    else if (d.days_until_exam !== null) examParts.push(`<span class="exam-countdown">还有 ${d.days_until_exam} 天</span>`);
  } else {
    examParts.push(`<span>未设置考试日期</span>`);
  }
  $("#course-header").innerHTML = `
    <div>
      <h1 class="course-title">${esc(d.name)}</h1>
      <div class="course-exam">
        ${examParts.join("")}
        <button class="btn btn-ghost btn-sm" id="btn-edit-exam" type="button">修改日期</button>
      </div>
    </div>
    <div class="stat-row">
      <span class="stat-chip">资料<b>${d.material_count}</b></span>
      <span class="stat-chip">资料段<b>${d.chunk_count}</b></span>
      <span class="stat-chip">知识点<b>${d.knowledge_point_count}</b></span>
      <span class="stat-chip">平均掌握度<b>${Number(d.avg_mastery || 0).toFixed(1)}</b></span>
      <span class="stat-chip">答题<b>${d.attempt_count}</b></span>
    </div>
  `;
  $("#btn-edit-exam").addEventListener("click", openEditDialog);
}

function renderTabs() {
  const nav = $("#tabs");
  nav.innerHTML = TABS.map(
    (t) =>
      `<button class="tab-btn ${t.id === state.tab ? "active" : ""}" data-tab="${t.id}" type="button">${t.label}</button>`
  ).join("");
  $$(".tab-btn", nav).forEach((btn) =>
    btn.addEventListener("click", () => {
      state.tab = btn.dataset.tab;
      localStorage.setItem(KEY_TAB, state.tab);
      renderTabs();
      renderTab();
    })
  );
}

function renderWorkspace() {
  const hasCourse = !!state.courseName && !!state.detail;
  $("#empty-state").classList.toggle("hidden", hasCourse);
  $("#workspace").classList.toggle("hidden", !hasCourse);
  if (!hasCourse) return;
  renderCourseHeader();
  renderTabs();
  renderTab();
}

function renderAll() {
  renderTopbar();
  renderWorkspace();
}

function renderTab() {
  const container = $("#tab-content");
  switch (state.tab) {
    case "materials":
      renderMaterials(container);
      break;
    case "points":
      renderPoints(container);
      break;
    case "quiz":
      renderQuiz(container);
      break;
    case "qa":
      renderQa(container);
      break;
    case "summary":
      renderSummary(container);
      break;
    default:
      container.innerHTML = "";
  }
}

async function loadStatus() {
  try {
    state.status = await api("/api/status");
  } catch (e) {
    toast(e.message, true);
  }
  renderTopbar();
}

async function loadCourses() {
  state.courses = await api("/api/courses");
  const names = state.courses.map((c) => c.name);
  if (!names.includes(state.courseName)) {
    state.courseName = names[0] || "";
  }
  if (state.courseName) localStorage.setItem(KEY_COURSE, state.courseName);
  renderTopbar();
}

async function loadDetail() {
  if (!state.courseName) {
    state.detail = null;
    renderWorkspace();
    return;
  }
  try {
    const detail = await api(`/api/courses/${enc(state.courseName)}`);
    state.detail = detail;
    if (detail.extract_job && detail.extract_job.running) startPolling();
    renderWorkspace();
  } catch (e) {
    toast(e.message, true);
    state.detail = null;
    renderWorkspace();
  }
}

async function selectCourse(name) {
  if (!name || name === state.courseName) return;
  stopPolling();
  state.courseName = name;
  localStorage.setItem(KEY_COURSE, name);
  state.quiz = freshQuiz();
  state.qa = { mode: "ask", input: "", loading: false, result: null, error: "" };
  state.summary = { kp: "", loading: false, markdown: "", error: "" };
  state.uploadMessage = null;
  state.materialRedo = false;
  await loadDetail();
}

/* ------------------------------------------------------------------ 资料 */

function renderMaterials(container) {
  const d = state.detail;
  const job = d.extract_job || {};
  const pending = d.pending_chunk_count || 0;
  const totalChunks = d.chunk_count || 0;
  const running = !!job.running;

  const sourceOptions = Object.entries(SOURCE_LABELS)
    .map(([value, label]) => `<option value="${value}">${label}</option>`)
    .join("");

  let extractStatus = "";
  if (running) {
    const total = job.total || 0;
    const done = job.done || 0;
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    extractStatus = `
      <div class="banner info" style="margin-top:10px">
        <div>${esc(job.message || "正在提取知识点……")}${total > 0 ? `（${done}/${total}）` : ""}</div>
        <div class="progress-track">
          ${
            total > 0
              ? `<div class="progress-fill" style="width:${pct}%"></div>`
              : `<div class="progress-fill indeterminate"></div>`
          }
        </div>
      </div>`;
  } else if (job.error) {
    extractStatus = `<div class="banner bad" style="margin-top:10px">提取中断：${esc(job.error)}（已完成的部分已保存）</div>`;
  } else if (job.result) {
    extractStatus = `<div class="banner ok" style="margin-top:10px">上次提取完成：新增 ${job.result.new_count} 个知识点，合并 ${job.result.merge_count} 次，当前共 ${job.result.total_knowledge_points} 个知识点。</div>`;
  } else if (job.message && totalChunks > 0 && pending === 0) {
    extractStatus = `<div class="banner info" style="margin-top:10px">${esc(job.message)}</div>`;
  }

  const uploadBanner = state.uploadMessage
    ? `<div class="banner ${state.uploadMessage.ok ? "ok" : "bad"}" style="margin-top:10px">${esc(state.uploadMessage.text)}</div>`
    : "";

  const materialHtml = d.materials.length
    ? `<div class="material-list">${d.materials
        .map(
          (m) => `
          <div class="material-item">
            <span class="tag">${esc(SOURCE_LABELS[m.source_type] || m.source_type)}</span>
            <span class="material-name">${esc(m.filename)}</span>
            <span class="material-meta">${m.chunk_count} 段</span>
          </div>`
        )
        .join("")}</div>`
    : `<p class="hint">还没有资料。上传 PDF / PPTX / DOCX / MD / TXT 文件开始复习。</p>`;

  const extractDisabled = running || state.extractStarting || (!state.materialRedo && pending === 0);
  const extractLabel = state.extractStarting
    ? "正在启动……"
    : running
      ? "正在提取……"
      : state.materialRedo
        ? "重新提取全部资料"
        : pending === 0 && totalChunks > 0
          ? "已全部提取"
          : `提取知识点${pending ? `（待处理 ${pending} 段）` : ""}`;

  container.innerHTML = `
    <div class="stack">
      <div class="card">
        <div class="panel-title">上传课程资料</div>
        <p class="hint" style="margin-bottom:12px">支持 PDF / PPTX / DOCX / MD / TXT；旧版 .ppt / .doc 请先另存为新格式或导出 PDF。</p>
        <div class="upload-row">
          <input id="material-files" class="file-input" type="file" multiple
            accept=".pdf,.pptx,.docx,.md,.markdown,.txt" ${state.uploadBusy ? "disabled" : ""} />
          <select id="material-type" class="select" aria-label="资料类型">${sourceOptions}</select>
          <button id="btn-upload" class="btn btn-primary" type="button" ${state.uploadBusy ? "disabled" : ""}>
            ${state.uploadBusy ? "上传解析中……" : "上传并解析"}
          </button>
        </div>
        ${uploadBanner}
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between">
          <div>
            <div class="panel-title">AI 提取知识点</div>
            <p class="hint">共 ${totalChunks} 段资料${pending ? `，其中 ${pending} 段尚未提取` : "，已全部提取"}。提取会调用 LLM，按约 3000 字分批请求。</p>
          </div>
          <button id="btn-extract" class="btn btn-primary" type="button" ${extractDisabled ? "disabled" : ""}>${esc(extractLabel)}</button>
        </div>
        <label class="checkbox-label" style="margin-top:12px">
          <input id="chk-redo" type="checkbox" ${state.materialRedo ? "checked" : ""} ${running ? "disabled" : ""} />
          重新提取全部资料（会重复调用 LLM）
        </label>
        ${extractStatus}
      </div>

      <div class="card">
        <div class="panel-title" style="margin-bottom:12px">已上传资料（${d.materials.length}）</div>
        ${materialHtml}
      </div>
    </div>
  `;

  $("#btn-upload").addEventListener("click", uploadFiles);
  $("#btn-extract").addEventListener("click", startExtract);
  $("#chk-redo").addEventListener("change", (e) => {
    state.materialRedo = e.target.checked;
    renderTab();
  });
  $("#material-files").addEventListener("change", () => {
    const input = $("#material-files");
    if (input.files && input.files.length) {
      const names = Array.from(input.files).map((f) => f.name);
      toast(`已选择 ${names.length} 个文件：${names.join("、")}`);
    }
  });
}

async function uploadFiles() {
  const input = $("#material-files");
  const files = Array.from(input.files || []);
  if (!files.length) {
    toast("请先选择要上传的文件", true);
    return;
  }
  const sourceType = $("#material-type").value;
  const course = currentName();
  state.uploadBusy = true;
  state.uploadMessage = null;
  renderTab();

  let okCount = 0;
  const errors = [];
  for (const file of files) {
    const formData = new FormData();
    formData.append("source_type", sourceType);
    formData.append("file", file, file.name);
    try {
      const res = await api(`/api/courses/${enc(course)}/materials`, {
        method: "POST",
        formData,
      });
      okCount += 1;
      state.detail = res.course;
    } catch (e) {
      errors.push(`${file.name}：${e.message}`);
    }
  }

  state.uploadBusy = false;
  if (okCount > 0) {
    state.uploadMessage = {
      ok: errors.length === 0,
      text:
        `成功上传 ${okCount} 个文件` +
        (errors.length ? `；失败：${errors.join("；")}` : "。接下来可以点击「提取知识点」。"),
    };
    await refreshDetailQuiet();
  } else {
    state.uploadMessage = { ok: false, text: errors.join("；") || "上传失败" };
  }
  renderTopbar();
  renderCourseHeader();
  renderTab();
}

/** 刷新 detail 但不重绘当前标签页（保留当前输入/状态）。 */
async function refreshDetailQuiet() {
  if (!state.courseName) return;
  try {
    state.detail = await api(`/api/courses/${enc(state.courseName)}`);
    if (state.detail.extract_job && state.detail.extract_job.running) startPolling();
  } catch {
    /* 忽略，下一次操作会重试 */
  }
}

async function startExtract() {
  const course = currentName();
  state.extractStarting = true;
  renderTab();
  try {
    const job = await api(`/api/courses/${enc(course)}/extract`, {
      method: "POST",
      body: { redo: !!state.materialRedo, limit: 0 },
    });
    state.extractStarting = false;
    if (state.detail) state.detail.extract_job = job;
    if (job.running) {
      startPolling();
      renderTab();
    } else {
      toast(job.message || "没有需要提取的内容");
      await loadDetail();
    }
  } catch (e) {
    state.extractStarting = false;
    toast(e.message, true);
    renderTab();
  }
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function startPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    if (!state.courseName) {
      stopPolling();
      return;
    }
    try {
      const job = await api(
        `/api/courses/${enc(state.courseName)}/extract/status`
      );
      if (state.detail) state.detail.extract_job = job;
      if (!job.running) {
        stopPolling();
        await loadDetail();
        if (job.error) {
          toast(`提取中断：${job.error}`, true);
        } else if (job.result) {
          toast(
            `提取完成：新增 ${job.result.new_count} 个知识点，共 ${job.result.total_knowledge_points} 个`
          );
        } else if (job.message) {
          toast(job.message);
        }
      } else if (state.tab === "materials") {
        renderTab();
      }
    } catch {
      stopPolling();
    }
  }, 1500);
}

/* ------------------------------------------------------------------ 知识点 */

function masteryClass(score) {
  if (score >= 70) return "";
  if (score >= 40) return "mid";
  return "low";
}

function renderPoints(container) {
  const d = state.detail;
  if (!d.knowledge_points.length) {
    container.innerHTML = `
      <div class="card empty">
        <h2>还没有知识点</h2>
        <p>先到「资料」页上传课程资料，再点击「提取知识点」。</p>
        <button class="btn btn-primary" id="btn-go-materials" type="button">去上传资料</button>
      </div>`;
    $("#btn-go-materials").addEventListener("click", () => {
      state.tab = "materials";
      localStorage.setItem(KEY_TAB, state.tab);
      renderTabs();
      renderTab();
    });
    return;
  }

  const items = d.knowledge_points
    .map((kp, idx) => {
      const mastery = Number(kp.mastery_score || 0);
      const priority = kp.review_priority === null || kp.review_priority === undefined ? "-" : Number(kp.review_priority).toFixed(1);
      return `
        <div class="kp-item">
          <div class="kp-top">
            <div class="kp-rank">${idx + 1}</div>
            <div class="kp-info">
              <div class="kp-name">${esc(kp.name)}</div>
              ${kp.description ? `<div class="kp-desc">${esc(kp.description)}</div>` : ""}
              <div class="kp-metrics">
                <div class="metric">
                  <div class="metric-label">复习优先级</div>
                  <div class="metric-value">${priority}</div>
                </div>
                <div class="metric">
                  <div class="metric-label">重要度</div>
                  <div class="metric-value">${Number(kp.importance_score || 0).toFixed(1)}</div>
                </div>
                <div class="metric" style="flex:1;min-width:140px">
                  <div class="metric-label">掌握度 ${mastery.toFixed(1)} · 答对 ${kp.correct_count}/${kp.answer_count}</div>
                  <div class="mastery-bar"><div class="mastery-fill ${masteryClass(mastery)}" style="width:${Math.min(100, mastery)}%"></div></div>
                </div>
                ${kp.chapter ? `<span class="tag">${esc(kp.chapter)}</span>` : ""}
              </div>
            </div>
            <button class="btn btn-soft btn-sm btn-practice" data-kp="${esc(kp.name)}" type="button">练这个</button>
          </div>
        </div>`;
    })
    .join("");

  container.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:12px">
        <div>
          <div class="panel-title">知识点与复习优先级</div>
          <p class="hint">优先级 = 重要度 × (1 − 掌握度/100) × 考试紧迫度，越靠前越建议先复习。</p>
        </div>
        <button class="btn btn-ghost btn-sm" id="btn-refresh-points" type="button">刷新</button>
      </div>
      <div class="kp-list">${items}</div>
    </div>`;

  $("#btn-refresh-points").addEventListener("click", async () => {
    await loadDetail();
  });
  $$(".btn-practice", container).forEach((btn) =>
    btn.addEventListener("click", () => {
      const quiz = freshQuiz();
      quiz.config.kp = btn.dataset.kp;
      state.quiz = quiz;
      state.tab = "quiz";
      localStorage.setItem(KEY_TAB, state.tab);
      renderTabs();
      renderTab();
    })
  );
}

/* ------------------------------------------------------------------ 练习 */

function goTab(tab) {
  state.tab = tab;
  localStorage.setItem(KEY_TAB, tab);
  renderTabs();
  renderTab();
}

function renderQuiz(container) {
  const quiz = state.quiz;
  if (quiz.loading) {
    container.innerHTML = `<div class="card">${loadingHtml("正在生成题目，可能需要几十秒，请稍候……")}</div>`;
    return;
  }
  if (quiz.questions.length && quiz.index >= quiz.questions.length) {
    renderQuizSummary(container);
    return;
  }
  if (quiz.questions.length) {
    renderQuizQuestion(container);
    return;
  }
  renderQuizConfig(container);
}

function renderQuizConfig(container) {
  const quiz = state.quiz;
  const d = state.detail;
  const kpOptions = d.knowledge_points
    .map(
      (kp) =>
        `<option value="${esc(kp.name)}" ${quiz.config.kp === kp.name ? "selected" : ""}>${esc(kp.name)}（掌握度 ${Number(kp.mastery_score || 0).toFixed(1)}）</option>`
    )
    .join("");

  const messageHtml = quiz.messages.length
    ? `<div class="banner info">${quiz.messages.map((m) => `<div>${esc(m)}</div>`).join("")}</div>`
    : "";
  const errorHtml = quiz.error ? `<div class="banner bad">${esc(quiz.error)}</div>` : "";

  container.innerHTML = `
    <div class="card">
      <div class="quiz-config">
        <div>
          <div class="panel-title">开始练习</div>
          <p class="hint">根据掌握度和重要度自动选题；选择题/判断/填空由程序判分，简答题由你对照参考答案自评。</p>
        </div>
        ${messageHtml}${errorHtml}
        <div class="form-grid">
          <label class="field">
            <span>知识点</span>
            <select id="quiz-kp" class="select">
              <option value="" ${quiz.config.kp === "" ? "selected" : ""}>自动：按复习优先级选最薄弱的</option>
              ${kpOptions}
            </select>
          </label>
          <label class="field">
            <span>自动选题数量（个知识点）</span>
            <input id="quiz-topics" class="input" type="number" min="1" max="10" value="${Number(quiz.config.topics) || 1}" ${quiz.config.kp ? "disabled" : ""} />
          </label>
          <label class="field">
            <span>每个知识点题数</span>
            <input id="quiz-count" class="input" type="number" min="1" max="10" value="${Number(quiz.config.count) || 3}" />
          </label>
        </div>
        <label class="checkbox-label">
          <input id="quiz-reuse" type="checkbox" ${quiz.config.reuse ? "checked" : ""} />
          优先复用已保存题目（不够再生成新题，省 API 费用）
        </label>
        <div class="row">
          <button id="btn-start-quiz" class="btn btn-primary" type="button">开始练习</button>
          <span class="hint">${
            state.status && state.status.llm_configured
              ? ""
              : "未配置 LLM API：若能复用已有题目仍可练习，否则生成会失败。"
          }</span>
        </div>
      </div>
    </div>`;

  $("#quiz-kp").addEventListener("change", (e) => {
    quiz.config.kp = e.target.value;
    renderTab();
  });
  $("#quiz-topics").addEventListener("change", (e) => {
    quiz.config.topics = Math.max(1, Math.min(10, Number(e.target.value) || 1));
  });
  $("#quiz-count").addEventListener("change", (e) => {
    quiz.config.count = Math.max(1, Math.min(10, Number(e.target.value) || 3));
  });
  $("#quiz-reuse").addEventListener("change", (e) => {
    quiz.config.reuse = e.target.checked;
  });
  $("#btn-start-quiz").addEventListener("click", startQuiz);
}

async function startQuiz() {
  const quiz = state.quiz;
  const cfg = quiz.config;
  quiz.loading = true;
  quiz.error = "";
  quiz.messages = [];
  renderTab();
  try {
    const res = await api(`/api/courses/${enc(currentName())}/quiz`, {
      method: "POST",
      body: {
        kp: cfg.kp || null,
        topics: Number(cfg.topics) || 1,
        count: Number(cfg.count) || 3,
        reuse: !!cfg.reuse,
      },
    });
    quiz.loading = false;
    quiz.messages = res.messages || [];
    quiz.questions = res.questions || [];
    quiz.index = 0;
    quiz.answer = "";
    quiz.selected = [];
    quiz.result = null;
    quiz.needsSelfGrade = null;
    quiz.doneCount = 0;
    quiz.correctCount = 0;
    quiz.submitting = false;
    if (!quiz.questions.length) {
      quiz.error = "没有可作答的题目，请检查 LLM API 配置或稍后重试。";
    }
    renderTab();
  } catch (e) {
    quiz.loading = false;
    quiz.error = e.message;
    renderTab();
  }
}

function renderQuizQuestion(container) {
  const quiz = state.quiz;
  const q = quiz.questions[quiz.index];
  const total = quiz.questions.length;
  const locked = !!quiz.result || !!quiz.needsSelfGrade;
  const pct = Math.round((quiz.index / total) * 100);

  let inputHtml = "";
  if (q.question_type === "single_choice") {
    inputHtml = `<div class="options">${(q.options || [])
      .map(
        (o) => `
        <button class="option-btn ${quiz.answer === o.key ? "selected" : ""}" data-key="${esc(o.key)}" type="button" ${locked ? "disabled" : ""}>
          <span class="option-key">${esc(o.key)}</span><span>${esc(o.text)}</span>
        </button>`
      )
      .join("")}</div>`;
  } else if (q.question_type === "multiple_choice") {
    inputHtml = `<div class="options">${(q.options || [])
      .map(
        (o) => `
        <button class="option-btn ${quiz.selected.includes(o.key) ? "selected" : ""}" data-key="${esc(o.key)}" type="button" ${locked ? "disabled" : ""}>
          <span class="option-key">${esc(o.key)}</span><span>${esc(o.text)}</span>
        </button>`
      )
      .join("")}</div>`;
  } else if (q.question_type === "true_false") {
    inputHtml = `<div class="option-row">${["对", "错"]
      .map(
        (v) => `
        <button class="option-btn ${quiz.answer === v ? "selected" : ""}" data-tf="${v}" type="button" ${locked ? "disabled" : ""}>
          <span>${v}</span>
        </button>`
      )
      .join("")}</div>`;
  } else if (q.question_type === "fill_blank") {
    inputHtml = `<input id="quiz-text-input" class="input" type="text" placeholder="请输入答案" value="${esc(quiz.answer)}" ${locked ? "disabled" : ""} />`;
  } else {
    inputHtml = `<textarea id="quiz-text-input" class="textarea" rows="4" placeholder="请写下你的答案" ${locked ? "disabled" : ""}>${esc(quiz.answer)}</textarea>`;
  }

  let feedbackHtml = "";
  if (quiz.needsSelfGrade) {
    const sg = quiz.needsSelfGrade;
    feedbackHtml = `
      <div class="feedback neutral">
        <div class="feedback-head">已收到你的答案，请对照参考答案自评</div>
        <p><span class="label">你的答案：</span>${esc(quiz.answer)}</p>
        <p><span class="label">参考答案：</span>${esc(sg.reference_answer)}</p>
        ${sg.explanation ? `<p><span class="label">解析：</span>${esc(sg.explanation)}</p>` : ""}
        <div class="quiz-actions">
          <button id="btn-self-true" class="btn btn-primary btn-sm" type="button" ${quiz.submitting ? "disabled" : ""}>我答对了</button>
          <button id="btn-self-false" class="btn btn-ghost btn-sm" type="button" ${quiz.submitting ? "disabled" : ""}>我答错了</button>
          <button id="btn-self-skip" class="btn btn-ghost btn-sm" type="button" ${quiz.submitting ? "disabled" : ""}>跳过不计分</button>
        </div>
      </div>`;
  } else if (quiz.result) {
    const r = quiz.result;
    feedbackHtml = `
      <div class="feedback ${r.is_correct ? "ok" : "bad"}">
        <div class="feedback-head">${r.is_correct ? "✅ 回答正确" : "❌ 回答错误"}</div>
        <p><span class="label">正确答案：</span>${esc(r.correct_answer)}</p>
        ${r.explanation ? `<p><span class="label">解析：</span>${esc(r.explanation)}</p>` : ""}
        <p><span class="label">「${esc(r.kp_name)}」当前掌握度：</span>${Number(r.mastery_score || 0).toFixed(1)}</p>
      </div>`;
  }

  const errorHtml = quiz.error ? `<div class="banner bad" style="margin-top:12px">${esc(quiz.error)}</div>` : "";

  const actionHtml = quiz.needsSelfGrade
    ? ""
    : quiz.result
      ? `<div class="quiz-actions">
           <button id="btn-next" class="btn btn-primary" type="button">${quiz.index + 1 < total ? "下一题" : "查看本次结果"}</button>
         </div>`
      : `<div class="quiz-actions">
           <button id="btn-submit-answer" class="btn btn-primary" type="button" ${quiz.submitting ? "disabled" : ""}>${quiz.submitting ? "判分中……" : "提交答案"}</button>
           <button id="btn-skip-question" class="btn btn-ghost btn-sm" type="button" ${quiz.submitting ? "disabled" : ""}>跳过此题</button>
         </div>`;

  container.innerHTML = `
    <div class="quiz-progress">
      第 ${quiz.index + 1} / ${total} 题
      <div class="progress-track" style="margin-top:6px"><div class="progress-fill" style="width:${pct}%"></div></div>
    </div>
    <div class="card quiz-card">
      <div class="quiz-meta">
        <span class="tag">${esc(TYPE_LABELS[q.question_type] || q.question_type)}</span>
        <span class="tag">${esc(DIFF_LABELS[q.difficulty] || q.difficulty)}</span>
        <span class="tag">${esc(q.kp_name)}</span>
      </div>
      <div class="quiz-stem">${esc(q.stem)}</div>
      ${inputHtml}
      ${actionHtml}
      ${feedbackHtml}
      ${errorHtml}
    </div>`;

  if (!locked) {
    $$(".option-btn[data-key]", container).forEach((btn) =>
      btn.addEventListener("click", () => {
        const key = btn.dataset.key;
        if (q.question_type === "single_choice") {
          quiz.answer = key;
        } else if (q.question_type === "multiple_choice") {
          if (quiz.selected.includes(key)) {
            quiz.selected = quiz.selected.filter((k) => k !== key);
          } else {
            quiz.selected = [...quiz.selected, key];
          }
        }
        renderTab();
      })
    );
    $$(".option-btn[data-tf]", container).forEach((btn) =>
      btn.addEventListener("click", () => {
        quiz.answer = btn.dataset.tf;
        renderTab();
      })
    );
    const textInput = $("#quiz-text-input");
    if (textInput) {
      textInput.addEventListener("input", (e) => {
        quiz.answer = e.target.value;
      });
    }
  }

  const submitBtn = $("#btn-submit-answer");
  if (submitBtn) submitBtn.addEventListener("click", () => submitQuizAnswer(null));
  const skipBtn = $("#btn-skip-question");
  if (skipBtn) skipBtn.addEventListener("click", skipCurrentQuestion);
  const nextBtn = $("#btn-next");
  if (nextBtn) nextBtn.addEventListener("click", goNextQuestion);
  const selfTrue = $("#btn-self-true");
  if (selfTrue) selfTrue.addEventListener("click", () => submitQuizAnswer("true"));
  const selfFalse = $("#btn-self-false");
  if (selfFalse) selfFalse.addEventListener("click", () => submitQuizAnswer("false"));
  const selfSkip = $("#btn-self-skip");
  if (selfSkip) selfSkip.addEventListener("click", () => submitQuizAnswer("skip"));
}

function buildCurrentAnswer(q) {
  if (q.question_type === "multiple_choice") return state.quiz.selected.join(",");
  return String(state.quiz.answer || "");
}

async function submitQuizAnswer(selfGrade) {
  const quiz = state.quiz;
  if (quiz.submitting) return;
  const q = quiz.questions[quiz.index];
  const answer = buildCurrentAnswer(q).trim();
  if (selfGrade === null && !answer) {
    toast("请先作答", true);
    return;
  }
  quiz.submitting = true;
  quiz.error = "";
  renderTab();
  try {
    const res = await api(
      `/api/courses/${enc(currentName())}/questions/${enc(q.id)}/answer`,
      { method: "POST", body: { answer, self_grade: selfGrade } }
    );
    quiz.submitting = false;
    if (res.needs_self_grade) {
      quiz.needsSelfGrade = res;
      renderTab();
      return;
    }
    if (res.skipped) {
      goNextQuestion();
      return;
    }
    quiz.result = res;
    if (res.answered) {
      quiz.doneCount += 1;
      if (res.is_correct) quiz.correctCount += 1;
    }
    renderTab();
    refreshDetailQuiet().then(() => {
      if (state.detail) renderCourseHeader();
    });
  } catch (e) {
    quiz.submitting = false;
    quiz.error = e.message;
    renderTab();
  }
}

function skipCurrentQuestion() {
  const quiz = state.quiz;
  goNextQuestion();
  quiz.error = "";
}

function goNextQuestion() {
  const quiz = state.quiz;
  quiz.index += 1;
  quiz.answer = "";
  quiz.selected = [];
  quiz.result = null;
  quiz.needsSelfGrade = null;
  quiz.submitting = false;
  quiz.error = "";
  renderTab();
}

function renderQuizSummary(container) {
  const quiz = state.quiz;
  const done = quiz.doneCount;
  const correct = quiz.correctCount;
  const rate = done ? Math.round((correct / done) * 100) : 0;
  const practicedNames = [
    ...new Set(quiz.questions.map((q) => q.kp_name).filter(Boolean)),
  ];
  const kpRows = practicedNames
    .map((name) => {
      const kp = state.detail.knowledge_points.find((k) => k.name === name);
      return kp
        ? `<div class="row" style="justify-content:center;gap:8px"><span class="tag">${esc(name)}</span><span class="hint">当前掌握度 ${Number(kp.mastery_score || 0).toFixed(1)}</span></div>`
        : "";
    })
    .filter(Boolean)
    .join("");

  container.innerHTML = `
    <div class="card quiz-summary">
      <h2>本次练习完成</h2>
      <div class="big-score">${done ? `${rate}%` : "—"}</div>
      <p class="hint">作答 ${done} 题，答对 ${correct} 题（跳过的题不计入掌握度）</p>
      <div class="stack" style="margin:16px 0">${kpRows}</div>
      <div class="row" style="justify-content:center">
        <button id="btn-quiz-again" class="btn btn-primary" type="button">再来一组</button>
        <button id="btn-quiz-points" class="btn btn-ghost" type="button">查看知识点</button>
      </div>
    </div>`;

  $("#btn-quiz-again").addEventListener("click", () => {
    const config = state.quiz.config;
    state.quiz = freshQuiz();
    state.quiz.config = config;
    renderTab();
  });
  $("#btn-quiz-points").addEventListener("click", () => goTab("points"));
}

/* ------------------------------------------------------------------ 问答 / 讲解 */

function renderQa(container) {
  const qa = state.qa;
  const isAsk = qa.mode === "ask";
  const placeholder = isAsk
    ? "输入你想基于课程资料提问的问题，例如：拉格朗日中值定理的适用条件是什么？"
    : "输入想详细讲解的知识点或题目，例如：泰勒公式怎么展开？";

  let resultHtml = "";
  if (qa.loading) {
    resultHtml = `<div class="card">${loadingHtml(isAsk ? "正在检索资料并生成回答……" : "正在生成讲解……")}</div>`;
  } else if (qa.error) {
    resultHtml = `<div class="banner bad">${esc(qa.error)}</div>`;
  } else if (qa.result) {
    const sources = (qa.result.sources || [])
      .map(
        (s) =>
          `<li>${esc(s.filename)} · 第 ${Number(s.chunk_index) + 1} 段（匹配度 ${esc(s.score)}）</li>`
      )
      .join("");
    resultHtml = `
      <div class="card answer-card">
        <div class="markdown-body">${mdToHtml(qa.result.answer)}</div>
        ${
          sources
            ? `<div class="sources">参考来源<ul>${sources}</ul></div>`
            : ""
        }
      </div>`;
  }

  container.innerHTML = `
    <div class="stack">
      <div class="card">
        <div class="row" style="justify-content:space-between;margin-bottom:12px">
          <div class="mode-switch">
            <button class="mode-btn ${isAsk ? "active" : ""}" data-mode="ask" type="button">资料问答</button>
            <button class="mode-btn ${!isAsk ? "active" : ""}" data-mode="explain" type="button">知识点讲解</button>
          </div>
          <span class="hint">${isAsk ? "只依据课程资料回答，不能回答时会明确说明" : "优先依据课程资料，未覆盖的内容会标注「补充」"}</span>
        </div>
        <textarea id="qa-input" class="textarea" rows="3" placeholder="${esc(placeholder)}" ${qa.loading ? "disabled" : ""}>${esc(qa.input)}</textarea>
        <div class="row" style="margin-top:10px;justify-content:flex-end">
          <button id="btn-qa-submit" class="btn btn-primary" type="button" ${qa.loading ? "disabled" : ""}>
            ${qa.loading ? "生成中……" : isAsk ? "提问" : "讲解"}
          </button>
        </div>
      </div>
      ${resultHtml}
    </div>`;

  $$(".mode-btn", container).forEach((btn) =>
    btn.addEventListener("click", () => {
      qa.mode = btn.dataset.mode;
      qa.result = null;
      qa.error = "";
      renderTab();
    })
  );
  $("#qa-input").addEventListener("input", (e) => {
    qa.input = e.target.value;
  });
  $("#qa-input").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      submitQa();
    }
  });
  $("#btn-qa-submit").addEventListener("click", submitQa);
}

async function submitQa() {
  const qa = state.qa;
  const text = qa.input.trim();
  if (!text) {
    toast(qa.mode === "ask" ? "请输入问题" : "请输入要讲解的内容", true);
    return;
  }
  qa.loading = true;
  qa.error = "";
  qa.result = null;
  renderTab();
  try {
    const res = await api(
      `/api/courses/${enc(currentName())}/${qa.mode === "ask" ? "ask" : "explain"}`,
      {
        method: "POST",
        body: qa.mode === "ask" ? { query: text, top_k: 5 } : { topic: text, top_k: 5 },
      }
    );
    qa.result = res;
  } catch (e) {
    qa.error = e.message;
  } finally {
    qa.loading = false;
    renderTab();
  }
}

/* ------------------------------------------------------------------ 提纲 */

function renderSummary(container) {
  const sm = state.summary;
  const d = state.detail;
  const options = d.knowledge_points
    .map(
      (kp) =>
        `<option value="${esc(kp.name)}" ${sm.kp === kp.name ? "selected" : ""}>${esc(kp.name)}</option>`
    )
    .join("");

  let resultHtml = "";
  if (sm.loading) {
    resultHtml = `<div class="card">${loadingHtml("正在生成复习内容，可能需要几十秒……")}</div>`;
  } else if (sm.error) {
    resultHtml = `<div class="banner bad">${esc(sm.error)}</div>`;
  } else if (sm.markdown) {
    resultHtml = `
      <div class="card">
        <div class="markdown-body">${mdToHtml(sm.markdown)}</div>
      </div>`;
  }

  container.innerHTML = `
    <div class="stack">
      <div class="card">
        <div class="panel-title">生成复习提纲 / 笔记</div>
        <p class="hint" style="margin-bottom:12px">不选具体知识点时，根据全部知识点生成全课复习提纲；选择知识点则生成该知识点的详细笔记。</p>
        <div class="form-grid" style="align-items:flex-end">
          <label class="field" style="flex:1 1 260px">
            <span>范围</span>
            <select id="summary-kp" class="select">
              <option value="" ${sm.kp === "" ? "selected" : ""}>全部知识点（复习提纲）</option>
              ${options}
            </select>
          </label>
          <button id="btn-summary" class="btn btn-primary" type="button" ${sm.loading ? "disabled" : ""}>
            ${sm.loading ? "生成中……" : "生成"}
          </button>
          <button id="btn-download-md" class="btn btn-ghost" type="button" ${!sm.markdown || sm.loading ? "disabled" : ""}>下载 .md</button>
        </div>
      </div>
      ${resultHtml}
    </div>`;

  $("#summary-kp").addEventListener("change", (e) => {
    sm.kp = e.target.value;
  });
  $("#btn-summary").addEventListener("click", submitSummary);
  $("#btn-download-md").addEventListener("click", downloadMarkdown);
}

async function submitSummary() {
  const sm = state.summary;
  sm.loading = true;
  sm.error = "";
  sm.markdown = "";
  renderTab();
  try {
    const res = await api(`/api/courses/${enc(currentName())}/summary`, {
      method: "POST",
      body: { kp: sm.kp || null },
    });
    sm.markdown = res.markdown || "";
  } catch (e) {
    sm.error = e.message;
  } finally {
    sm.loading = false;
    renderTab();
  }
}

function downloadMarkdown() {
  const sm = state.summary;
  if (!sm.markdown) return;
  const blob = new Blob([sm.markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${currentName()}-${sm.kp || "复习提纲"}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/* ------------------------------------------------------------------ 弹窗 / 事件 */

function openCreateDialog() {
  state.dialogMode = "create";
  $("#course-dialog-title").textContent = "新建课程";
  $("#field-name").classList.remove("hidden");
  $("#input-course-name").value = "";
  $("#input-course-name").required = true;
  $("#input-exam-date").value = "";
  $("#course-form-error").classList.add("hidden");
  $("#btn-dialog-submit").textContent = "创建";
  $("#course-dialog").showModal();
  setTimeout(() => $("#input-course-name").focus(), 30);
}

function openEditDialog() {
  if (!state.detail) return;
  state.dialogMode = "edit";
  $("#course-dialog-title").textContent = `修改「${state.detail.name}」的考试日期`;
  $("#field-name").classList.add("hidden");
  $("#input-course-name").required = false;
  $("#input-exam-date").value = state.detail.exam_date || "";
  $("#course-form-error").classList.add("hidden");
  $("#btn-dialog-submit").textContent = "保存";
  $("#course-dialog").showModal();
}

function showDialogError(message) {
  const el = $("#course-form-error");
  el.textContent = message;
  el.classList.remove("hidden");
}

async function handleCourseFormSubmit(event) {
  event.preventDefault();
  const examDate = $("#input-exam-date").value.trim();
  const errorEl = $("#course-form-error");
  errorEl.classList.add("hidden");

  try {
    if (state.dialogMode === "create") {
      const name = $("#input-course-name").value.trim();
      if (!name) {
        showDialogError("请输入课程名称");
        return;
      }
      const detail = await api("/api/courses", {
        method: "POST",
        body: { name, exam_date: examDate || null },
      });
      $("#course-dialog").close();
      state.courseName = detail.name;
      localStorage.setItem(KEY_COURSE, detail.name);
      state.quiz = freshQuiz();
      state.qa = { mode: "ask", input: "", loading: false, result: null, error: "" };
      state.summary = { kp: "", loading: false, markdown: "", error: "" };
      await loadCourses();
      await loadDetail();
      toast(`已创建课程「${detail.name}」`);
    } else {
      const detail = await api(
        `/api/courses/${enc(state.courseName)}`,
        { method: "PUT", body: { exam_date: examDate || null } }
      );
      $("#course-dialog").close();
      state.detail = detail;
      await loadCourses();
      renderAll();
      toast("考试日期已更新");
    }
  } catch (e) {
    showDialogError(e.message);
  }
}

async function testLlmConnection() {
  if (!state.status || !state.status.llm_configured) {
    toast("未配置 LLM_API_KEY：请编辑项目根目录 .env，填写后重启服务。", true);
    return;
  }
  toast("正在测试 LLM API 连通性……");
  try {
    const res = await api("/api/check", { method: "POST" });
    toast(`API 连通正常：${res.reply || "OK"}`);
  } catch (e) {
    toast(`API 调用失败：${e.message}`, true);
  }
}

function bindStaticEvents() {
  $("#course-select").addEventListener("change", (e) => selectCourse(e.target.value));
  $("#btn-new-course").addEventListener("click", openCreateDialog);
  $("#btn-empty-create").addEventListener("click", openCreateDialog);
  $("#course-form").addEventListener("submit", handleCourseFormSubmit);
  $("#btn-dialog-cancel").addEventListener("click", () => $("#course-dialog").close());
  $("#llm-status").addEventListener("click", testLlmConnection);
}

async function init() {
  bindStaticEvents();
  await loadStatus();
  try {
    await loadCourses();
  } catch (e) {
    toast(e.message, true);
  }
  if (state.courseName) {
    await loadDetail();
  } else {
    renderWorkspace();
  }
}

init();
