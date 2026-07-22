# Newproject —— 本地语音对话 Demo

端到端语音对话：浏览器录音 → 本地 STT（Qwen3-ASR）→ DeepSeek LLM → 本地 TTS（GPT-SoVITS）→ 浏览器播放。

> **设计目标**：除 Python 解释器（仅主后端需要系统 Python）外，所有项目文件 + 模型权重 + TTS 解释器 + 依赖**全部打包在内**。把 `G:\Newproject` 拷到任意目录 → `install.bat` 建 venv → `start_all.bat` 直接可用，**无需修改任何路径**。

---

## 目录结构

```
G:\Newproject\                                     整体可打包迁移（~14 GB 含 .venv）
├── start_all.bat · stop_all.bat · install.bat
├── requirements.txt
├── config.example.yaml                            拷贝为 config.yaml 后即可使用
├── .env.example                                   拷贝为 .env 后填 DEEPSEEK_API_KEY
├── README.md
│
├── app/                                           主 FastAPI 后端（系统 Python 3.12+ → .venv）
│   ├── main.py · orchestrator.py · config.py
│   ├── stt_server.py · llm_client.py · tts_client.py · audio_utils.py
│
├── tts_service/                                   GPT-SoVITS 子服务 wrapper
│   ├── server.py · cli.py · model_registry.py
│   ├── config.yaml · start.bat · tests/test_registry.py
│   ├── _shim_fast_langdetect.py                   fast-langdetect 1.x 兼容补丁
│
├── static/                                        前端静态页
│   ├── index.html · css/style.css
│   └── js/recorder.js · js/app.js
│
├── scripts/
│   ├── run_all.py                                 一键启动编排器
│   ├── resolve_paths.py                           .bat 调用，输出 KEY=VALUE
│   └── check_encoding.py                          .bat 文件 CRLF+BOM 自检
│
├── models/                                        ★ 所有模型权重与依赖
│   ├── Qwen3-ASR-0.6B/                            1.8 GB   STT 模型（safetensors）
│   └── gpt-sovits/                                ~10.5 GB TTS 子项目（过滤后）
│       ├── runtime/                               6.5 GB   portable Python 3.9 + 全部依赖
│       ├── GPT_SoVITS/                            3.4 GB   Python 包（含 BERT/Hubert/G2PW 等模型权重）
│       ├── GPT_weights_v2/                        444 MB   仅 伊薇特 e5/e10/e15
│       ├── SoVITS_weights_v2/                     324 MB   仅 伊薇特 e4/e8/e12/e16
│       ├── logs/伊薇特/                           38 MB    参考音频 + 转写 + bert/cnhubert 缓存
│       ├── tools/                                 <1 MB    my_utils.py + i18n（推理要用）
│       ├── ffmpeg.exe · ffprobe.exe               167 MB   TTS 子进程调用
│       └── weight.json · api.py · api_v2.py       父项目脚本
│
├── .venv/                                         install.bat 自动创建（~1.4 GB），首次运行后存在
└── logs/                                          运行时自动创建
    ├── tts.log / backend.log / *.pid              运行时日志
    └── history/                                  对话记忆 JSON 文件（M-D_HH-MM-SS_<rand4>.json）
```

---

## 外部依赖

| 项 | 路径 / 来源 | 在哪配置 |
| --- | --- | --- |
| 系统 Python（主后端） | Python 3.12+ | `PATH` 中 `python`（install.bat 自动检测） |
| DeepSeek API Key | `https://api.deepseek.com` | `.env` → `DEEPSEEK_API_KEY` |

其余（Qwen3-ASR 模型、GPT-SoVITS 父项目、TTS portable Python、ffmpeg）**全部已打包在 `models/` 下**，`config.yaml` 用 `${__root__}/models/...` 相对路径引用，迁移后无需修改。

---

## 对话记忆（持久化）

每个浏览器标签页可以创建/选择/删除多个对话，**记忆存本地 JSON 文件**，文件名按"第一条消息的发送时间"生成：

```
磁盘文件：M-D_HH-MM-SS_<rand4>.json  （实际存储名，Windows 文件名安全）
显示标题：M/D HH:MM                  （UI 上展示）
例：7/22/14:05:30 这个时刻发第一条消息
  → 文件 7-22_14-05-30_a3f2.json
  → 标题 7/22 14:05
```

每个对话最多保留 `llm_history_max_turns` 轮（每轮 = 1 user + 1 assistant，超过则 FIFO 裁剪）。超过 `llm_history_idle_ttl_days` 天未访问的对话会在主后端启动时被自动清理。

### API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/conversations` | 列出所有对话（按更新时间倒序） |
| GET | `/api/conversations/{id}/messages` | 读某对话的全部消息（切换对话时回放历史） |
| DELETE | `/api/conversations/{id}` | 删除对话文件 |
| POST | `/chat` | 头部 `X-Conversation-Id` 传当前对话 id；首条消息时后端懒创建 |

### 配置字段

```yaml
llm_history_enabled: true                              # 总开关
llm_history_max_turns: 10                              # 每对话最多保留 10 轮
llm_history_storage_dir: "${__root__}/logs/history"    # 文件目录
llm_history_idle_ttl_days: 30                          # 自动清理阈值
llm_history_filename_template: "{month}-{day}_{hour:02d}-{minute:02d}-{second:02d}"
llm_history_display_template:  "{month}/{day} {hour:02d}:{minute:02d}"
```

将 `llm_history_enabled` 改为 `false` 即可完全关闭记忆功能（行为退化为无状态）。

---

## 首次启动

1. **拷贝配置模板**
   ```bat
   copy config.example.yaml config.yaml
   copy .env.example .env
   notepad .env              # 填写 DEEPSEEK_API_KEY=sk-xxx
   ```
   `config.yaml` 用 `${__root__}/models/...` 相对路径，无需编辑。

2. **安装后端依赖**（首次或换机器时执行；`models/gpt-sovits/runtime/` 内的 portable Python 已自带 TTS 依赖，无需再装）
   ```bat
   install.bat
   ```
   等价于：
   ```bat
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -U pip
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **启动**
   ```bat
   start_all.bat
   ```
   脚本会自动：
   - 用 `models/gpt-sovits/runtime/python.exe`（**自带的 portable Python**）启动 TTS（端口 9881）
   - 等待 TTS `/health` 返回 ok
   - 用 `.venv\Scripts\python.exe`（**主后端 venv**）启动 FastAPI（端口 8000）

4. **访问**
   打开浏览器：`http://127.0.0.1:8000/`，点击 🎤 按住说话，再次点击结束，等待 AI 回答播放。

5. **停止**
   ```bat
   stop_all.bat
   ```
   或直接在 `start_all.bat` 所在窗口按 `Ctrl-C`。

---

## 端到端流水线

```
浏览器 (recorder.js)
  │  MediaRecorder (webm/opus)
  │  AudioContext 重采样 → 16 kHz mono 16-bit PCM WAV
  │
  ▼
POST /chat  (multipart: audio=*.wav)
  │
  ▼
app.orchestrator.process_voice(audio_bytes)
  ├─ STT:   qwen_asr.Qwen3ASRModel.transcribe(audio)         → text
  ├─ LLM:   openai.AsyncOpenAI (deepseek-chat)               → reply
  └─ TTS:   httpx POST http://127.0.0.1:9881/tts             → wav
  │
  ▼
Response: audio/wav
  Headers: X-User-Text / X-Reply-Text / X-Speaker
  │
  ▼
<audio autoplay>  播放
```

---

## API 速查

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 静态网页 |
| GET | `/static/...` | 静态资源 |
| GET | `/api/health` | 后端健康检查（含 TTS 代理状态） |
| GET | `/api/speakers` | 列出 TTS 可用说话人 |
| POST | `/asr` | `multipart/audio` → `{"language", "text"}` |
| POST | `/chat` | `multipart/audio` → `audio/wav` 响应，header 含文本 |

### `POST /chat` 完整调用示例

```bash
curl -sS -X POST http://127.0.0.1:8000/chat \
  -F "audio=@samples/hello.wav;type=audio/wav" \
  -D /tmp/headers.txt \
  -o /tmp/reply.wav
grep -i "^x-" /tmp/headers.txt
# X-User-Text: 你好
# X-Reply-Text: 你好,很高兴认识你
```

---

## 配置字段说明（`config.yaml`）

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `qwen_asr_model_path` | `${__root__}/models/Qwen3-ASR-0.6B` | Qwen3-ASR 模型目录 |
| `gpt_sovits_project_root` | `${__root__}/models/gpt-sovits` | GPT-SoVITS 子项目根（含 `GPT_SoVITS/`、`GPT_weights_v2/`、`SoVITS_weights_v2/`、`logs/`、`runtime/`） |
| `tts_python` | `${gpt_sovits_project_root}/runtime/python.exe` | TTS 子服务使用的 Python 解释器（已打包在 `models/gpt-sovits/runtime/`） |
| `backend_python` | 空 → 自动选 `.venv` 或系统 python | 主后端 Python |
| `backend_host` / `backend_port` | `127.0.0.1` / `8000` | 主后端监听 |
| `tts_host` / `tts_port` | `127.0.0.1` / `9881` | TTS 子服务监听 |
| `tts_default_speaker` | null（自动选） | 默认说话人 |
| `tts_default_gpt_epoch` | null（最高） | 默认 GPT epoch |
| `tts_text_lang` | `zh` | 文本语言 |
| `llm_model` | `deepseek-chat` | DeepSeek 模型 |
| `llm_base_url` | `https://api.deepseek.com/v1` | DeepSeek API |
| `llm_temperature` / `llm_max_tokens` | `0.7` / `2048` | 采样参数 |
| `llm_system_prompt` | 默认中文友好助手 | 系统提示词 |
| `llm_history_enabled` | `true` | 是否启用本地对话记忆 |
| `llm_history_max_turns` | `10` | 单对话保留的最大 user+assistant 轮数 |
| `llm_history_storage_dir` | `${__root__}/logs/history` | 对话文件目录 |
| `llm_history_idle_ttl_days` | `30` | 启动时清理多少天未访问的文件 |
| `llm_history_filename_template` | `{month}-{day}_...` | 文件名模板（精确到秒） |
| `llm_history_display_template` | `{month}/{day} ...` | UI 显示模板（精确到分） |
| `device` | `cuda` | 推理设备 |
| `asr_dtype` | `bfloat16` | 模型精度 |
| `asr_max_new_tokens` / `asr_max_batch_size` | `512` / `4` | 推理限制 |
| `max_audio_seconds` / `max_audio_bytes` | `60` / `20MB` | 上传限制 |

> 占位符语法：`${key}` 会向后引用本文件其他键，并支持**多级嵌套**（如 `tts_python` 引用 `gpt_sovits_project_root`，后者引用 `__root__`，由 `app\config.py` 的 `_expand_placeholders` 迭代展开至稳定）。`${__root__}` 是运行时注入的项目根绝对路径。

---

## 打包迁移步骤

把 `G:\Newproject` 整个目录拷贝到新机器（**`models/` 子目录是核心，必须完整拷贝，约 12.4 GB**）：

1. 确认新机器有 **Python 3.12+**，并加入 `PATH`（主后端 venv 要用；TTS 用项目自带的 portable Python 3.9，无需另装）
2. 拷贝后**首次运行** `install.bat`（创建 `.venv` + pip install 主后端依赖；不会触碰 `models/gpt-sovits/runtime/`）
3. 编辑 `.env`：`DEEPSEEK_API_KEY=sk-xxx`（`config.yaml` 已用 `${__root__}/models/...` 相对路径，**无需修改**）
4. 双击 `start_all.bat`

> `config.yaml` 中的 `qwen_asr_model_path` 和 `gpt_sovits_project_root` 都基于 `${__root__}` 解析，所以即使把项目放到 `D:\demo\Newproject` 也照样能用。

---

## 故障排查

- **TTS 启动失败**：检查 `logs\tts.log` 与 `config.yaml` 中 `gpt_sovits_project_root`、`tts_python` 是否存在
- **STT 报错 `qwen_asr_model_path not found`**：检查 `config.yaml` 路径与 `qwen_asr_model_path`
- **LLM 报错 `DEEPSEEK_API_KEY 未配置`**：检查 `.env`
- **浏览器没声音**：检查浏览器自动播放策略（首次点击页面后再点按钮）；查看控制台
- **CUDA OOM**：在 `config.yaml` 中减小 `asr_max_batch_size`；或改 `device: cpu`
- **CORS**：TTS 已开启 `CORSMiddleware(allow_origins=["*"])`，仅本地开发

---

## 已知约束

- 单线程串行：STT 与 TTS 共享 GPU，`orchestrator.process_voice` 用 `ORCH_LOCK` 防并发
- DeepSeek 默认 `deepseek-chat`（已确认模型名）
- 浏览器录音在网页端重新编码为 16 kHz mono WAV，避免 webm/opus 兼容问题
- TTS 服务的 `weight.json` 由 `tts_service\server.py` 启动时写本地 `_runtime/tts_infer.yaml`，**不会**影响父项目原始 `weight.json`

---

## Batch 文件编码规约

本项目所有 `.bat` 文件（`start_all.bat`、`stop_all.bat`、`install.bat`、`tts_service\start.bat`）**必须**遵循以下三条规则，缺一不可：

| 项 | 要求 | 原因 |
| --- | --- | --- |
| **行尾** | **CRLF** (`\r\n`) | `cmd.exe` 不识别 LF，行被合并后所有命令都解析失败 |
| **文件头** | **UTF-8 BOM** (`EF BB BF`) | 老版本 `cmd.exe` 自动按 UTF-8 解码；缺 BOM 时按 ANSI/GBK 解读导致乱码 |
| **文件内容** | **纯 ASCII**（不含任何 ≥0x80 字节，BOM 除外） | 即便加了 `chcp 65001`，文件字节本身被按 GBK 写入也会读出乱码；中文消息统一放 Python 脚本里 `print()` |

### 自动化检查

`scripts/check_encoding.py` 自动检查全部 `.bat` 文件：
- 缺 BOM → 报错
- 出现 LF-only → 报错
- CRLF/LF 混用 → 报错
- 出现非 ASCII 字节 → 报错（不自动修复，避免误改）

`install.bat` 末尾会自动调用此脚本，不通过则安装视为失败。修复方法：

```bash
python scripts\check_encoding.py --fix
```

`--fix` 仅对**纯 ASCII** 的文件做"加 BOM + 转 CRLF"；含非 ASCII 的文件拒绝自动修复，需手动编辑后另存为 **UTF-8 with BOM**（VS Code 右下角点编码 → Save with Encoding → UTF-8 with BOM）。

### 调试排错

- `cmd` 报错 `'X' is not recognized`（X 是某个被截断的 token）→ 多半是 LF-only 引起的行合并
- 报错 `'. was unexpected at this time.` 或 `'before' was unexpected` → 多半是**复合括号块**（如 `if (...) ( ... )`）内部的 `echo` 里写了 `(...)` 字符串，括号深度计数错乱。把 `echo` 里的 `()` 换成 `[]` 或 `-` 即可。
- 报错 `找不到指定的文件 / FileNotFoundError` 且发生在 TTS 子进程 → 99% 是 ffmpeg 不在 PATH。`run_all.py` 与 `tts_service\start.bat` 已自动把 `gpt_sovits_project_root` 加到 PATH，无需手动设置；如仍失败，确认该目录下确实有 `ffmpeg.exe` 和 `ffprobe.exe`。
- **`POST /chat` 返回 500，日志含 `TTS failed: detect() got an unexpected keyword argument 'low_memory'`** → GPT-SoVITS 自带的 portable Python 装的 `fast-langdetect 1.0.1` 与 `split-lang 2.0.6` 接口不一致。本项目已在 `tts_service\_shim_fast_langdetect.py` 安装 monkey-patch，并在 `tts_service\server.py` 顶部 `import _shim_fast_langdetect` 强制先于 GPT-SoVITS 模块加载。如果父项目 `runtime\` 被重建导致 shim 失效，回退方案：在 TTS runtime 中 `python -m pip install -U split-lang`（升到 2.0.7+ 即可适配 fast-langdetect 1.x）；同时确认 `tts_service\server.py` 顶部的 `import _shim_fast_langdetect` 未被删除。
- **`POST /chat` 返回 500，TTS 日志含 `UnicodeEncodeError: 'latin-1' codec can't encode characters` / `starlette/responses.py init_headers`** → TTS 响应 header 含中文（默认 speaker 是 `伊薇特`），`starlette.responses.Response` 把 header value 用 latin-1 编码，>0xFF 的字节直接抛错。`tts_service\server.py` 已对 `X-Speaker` 做 percent-encode（`伊薇特` → `%E4%BC%8A%E8%96%9B%E7%89%B9`），下游用 `urllib.parse.unquote` 反解码。若日后加新的非 ASCII header，沿用相同模式：先 `quote(value, safe="")` 再塞进 headers。
- **`POST /chat` 返回 500，主后端日志 `starlette/responses.py init_headers` + 后端堆栈停在 `app\main.py:113`** → `/chat` 响应头里 `X-User-Text`（STT 输出）和 `X-Reply-Text`（LLM 输出）含中文。`app\main.py` 已对所有非 ASCII header 值做 percent-encode；前端 `static\js\app.js` 通过 `decodeHeader(value)` (= `decodeURIComponent`) 还原。若日后新增含用户/AI 文本的 header，同样：`quote(value, safe="")` + 前端 `decodeURIComponent`。
- **网页 UI 显示原文 `%E4%BD%A0...` 这种 percent-encoded 字符串** → 浏览器缓存了旧的 `static\js\app.js`（还没有 `decodeHeader`）。`app\main.py` 已用 `NoCacheStaticFiles` 子类替换默认 `StaticFiles`，强制 `Cache-Control: no-store, must-revalidate`，保证每次刷新都拿最新 JS/CSS。如果改了 JS 仍未生效，最后手段：`Ctrl+Shift+R` 硬刷新，或 DevTools → Network → Disable cache 勾上。
- **`POST /chat` 返回 500，日志含 `G2PWModel_1.1.zip` / `404 Client Error` / `Downloading g2pw model...`** → TTS 子进程的 CWD 不是 GPT-SoVITS 父目录。GPT-SoVITS 代码里有 23 处把 `"GPT_SoVITS/..."` 写成相对路径硬编码（分布在 `chinese2.py` / `inference_webui.py` / `TTS.py` / `download.py` / `onnx_export.py`），假定 CWD 是父目录。`scripts\run_all.py` 启动 TTS 时已显式设 `cwd=gpt_sovits_project_root`；若你绕过 run_all 直接跑 TTS，请先 `cd /d <gpt_sovits_project_root>` 再启动。本地模型 `GPT_SoVITS\text\G2PWModel\g2pW.onnx` 已存在，根本不应走网络下载；远端 paddlespeech.bj.bcebos.com 的 URL 已 404。