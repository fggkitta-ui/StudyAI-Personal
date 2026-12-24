# StudyAI 单人版

面向「一个人、赶期末、只想直接调用 LLM API」复习使用的轻量版本，入口是项目根目录的 `study.py`（命令行）和 `personal_server.py`（免登录 Web 前端）。

## 特点

- **不需要** PostgreSQL / pgvector / Docker、注册登录、Embedding 服务；
- 资料文本、知识点、题目、答题记录存到本地 `personal_data/*.json`（已加入 `.gitignore`）；
- 复用仓库内 `app/` 中的文档解析、切分、LLM 调用、知识点提取、出题、复习优先级与判分逻辑；
- 课程问答用本地关键词检索（不用 Embedding），把最相关的段落交给 LLM；
- 只监听本机，适合单人本机使用。

## 1. 安装

需要 Python 3.11+。

```bash
python -m venv .venv
# Git Bash / macOS / Linux:
source .venv/Scripts/activate
# Windows cmd:        .venv\Scripts\activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -r requirements-dev.txt
```

只运行程序（不跑测试）时安装 `requirements.txt` 即可。下文的 `python` 均指虚拟环境中的解释器。

## 2. 配置 API Key

```bash
cp .env.example .env
# Windows cmd: copy .env.example .env
```

编辑项目根目录的 `.env`，至少填好：

```dotenv
LLM_API_KEY=你的密钥
LLM_API_BASE=https://api.openai.com/v1   # 换成你用的 OpenAI 兼容服务地址
LLM_MODEL=gpt-4o-mini                    # 换成对应模型名
```

常见例子（三选一）：

```dotenv
# DeepSeek
LLM_API_BASE=https://api.deepseek.com
LLM_MODEL=deepseek-chat

# 通义千问（DashScope OpenAI 兼容模式）
LLM_API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus

# 其他任意 OpenAI 兼容 /chat/completions 服务
```

`.env` 已被 `.gitignore` 忽略，不要把真实 Key 提交到仓库。

测试连通性：

```bash
python study.py check
```

## 3. 启动 Web 前端（推荐）

```bash
# 方式一：命令行启动
python personal_server.py
# 方式二：Windows 直接双击项目根目录的 start_web.bat
```

启动后会自动打开浏览器访问 <http://127.0.0.1:8000/>（不想自动打开可设置环境变量 `STUDYAI_NO_BROWSER=1`）。

- 单人本机使用，**没有登录/注册**，打开页面就直接可用；上次选的课程和标签页会记在浏览器里，下次打开自动回到原处。
- 服务只监听 `127.0.0.1`，数据和 CLI 版共用 `personal_data/`，两边可以混着用。
- 页面功能：
  - **资料**：多文件上传（PDF/PPTX/DOCX/MD/TXT）、选择资料来源类型、后台提取知识点并显示进度；
  - **知识点**：按复习优先级排序，展示重要度、掌握度进度条、答题统计，可一键「练这个」；
  - **练习**：自动按优先级选题或指定知识点，交互式答题（单选/多选/判断/填空程序判分，简答对照参考答案自评），实时更新掌握度；
  - **问答**：基于课程资料提问（RAG）和知识点讲解；
  - **提纲**：生成全课复习提纲或单个知识点笔记，可下载 `.md`。
- 顶栏的 API 状态标签会显示当前模型；未配置 Key 时点击或按提示去 `.env` 填写后重启服务即可，配置成功后可点击状态标签测试连通性。

### 前端 API（可选，直接 curl / 脚本调用）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 服务与 LLM 配置状态 |
| POST | `/api/check` | 测试 LLM API 连通性 |
| GET / POST | `/api/courses` | 课程列表 / 新建课程 `{name, exam_date}` |
| GET / PUT | `/api/courses/{name}` | 课程详情 / 修改考试日期 |
| POST | `/api/courses/{name}/materials` | 上传资料（multipart：`file`、`source_type`） |
| POST | `/api/courses/{name}/extract` | 启动知识点提取 `{redo, limit}`（后台执行） |
| GET | `/api/courses/{name}/extract/status` | 查询提取进度 |
| POST | `/api/courses/{name}/quiz` | 生成/复用题目 `{kp, topics, count, reuse}` |
| POST | `/api/courses/{name}/questions/{id}/answer` | 提交答案 `{answer, self_grade}` |
| POST | `/api/courses/{name}/ask` | 资料问答 `{query}` |
| POST | `/api/courses/{name}/explain` | 知识点讲解 `{topic}` |
| POST | `/api/courses/{name}/summary` | 复习提纲 `{kp}` |

## 4. 命令行完整复习流程

```bash
# ① 建课（写考试日期，复习优先级会按剩余天数计算）
python study.py course-add "高等数学" --exam 2027-01-10

# ② 添加资料：PDF / PPTX / DOCX / MD / TXT，可一次多个
#    --type 可选 teacher_ppt / teacher_review / textbook / past_exam / supplement / other
#    （也可以写中文：课件 / 复习资料 / 教材 / 真题 / 补充资料）
python study.py add "高等数学" "资料/老师课件.pptx" --type 课件
python study.py add "高等数学" "资料/往年真题.pdf" --type 真题

# ③ 提取知识点（会调用 LLM，按约 3000 字分批；中断后已完成部分会保存）
python study.py extract "高等数学"

# ④ 看知识点、掌握度、复习优先级
python study.py points "高等数学"

# ⑤ 按优先级最高的知识点出题并答题（交互式）
python study.py quiz "高等数学"
#    指定知识点 / 数量：
python study.py quiz "高等数学" --kp "中值定理" --count 5
#    多练几个薄弱知识点：
python study.py quiz "高等数学" --topics 3 --count 2
#    优先复用已保存题目（省 API 费用），不够再生成：
python study.py quiz "高等数学" --reuse

# ⑥ 基于资料问答 / 讲解
python study.py ask "高等数学" "拉格朗日中值定理的适用条件是什么"
python study.py explain "高等数学" "泰勒公式怎么展开"

# ⑦ 生成复习提纲 / 单个知识点笔记（可保存为 Markdown）
python study.py summary "高等数学"
python study.py summary "高等数学" --kp "中值定理" --out "复习笔记/中值定理.md"

# 查看所有课程
python study.py courses
```

## 5. 测试

```bash
python -m pytest
```

测试覆盖 LLM 客户端（使用桩响应，不访问真实外部服务）和答案判分规则，不依赖数据库或网络。

## 6. 说明

- 答题判分规则：单选/多选/判断/填空由程序确定性判分，简答题显示参考答案后由你自评 y/n。
- 掌握度 = `0.2×历史正确率 + 0.4×最近正确率×时间衰减 + 0.4×难度加权正确率`；
  复习优先级 = `重要度 × (1 - 掌握度/100) × 考试紧迫度`。
- 重要度按「来源权重 × 关联资料段数」归一化计算（权重见 `app/core/config.py` 的 `SOURCE_TYPE_WEIGHTS`）。
- 数据都在 `personal_data/`，备份或迁移直接复制这个目录即可；可用环境变量 `STUDYAI_DATA_DIR` 改到其他目录。
- 旧版 `.ppt` / `.doc` 不支持，请先另存为 `.pptx` / `.docx` 或导出 PDF；扫描版 PDF 需先 OCR。
- 如果某次 LLM 调用失败，命令会打印真实错误（常见原因：Key 错误、余额不足、模型名不对、超时）。

## 目录结构

```text
StudyAI-Personal/
├── study.py               # 命令行入口与本地 JSON 存储
├── personal_server.py     # 单人 Web 服务（FastAPI，免登录）
├── personal_ui/           # 单人 Web 前端静态文件（无构建步骤）
├── start_web.bat          # Windows 一键启动 Web 前端
├── app/                   # 从多人版拆分出的共享核心模块
│   ├── core/config.py     # 配置（从 .env 读取）
│   ├── db/enums.py        # 业务枚举
│   ├── schemas/           # 知识点 / 题目数据契约
│   └── services/          # 解析、切分、LLM、知识点提取、出题、判分、优先级
├── tests/                 # 无数据库依赖的单元测试
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```
