---
name: seed-tts
description: Synthesize a script into speech with Volcengine Doubao Seed TTS 3.0 using HTTP streaming. Use for 文字转语音、念稿、配音、旁白、有声书、指定音色、粤语或其他方言、多语种朗读、情感标签朗读、字词级字幕. Search official voice and language catalogs locally, or synthesize long UTF-8 scripts into one MP3. For requests that combine dialogue with music, ambience, or sound effects, use seed-audio.
---

# 豆包 Seed TTS 3.0

从用户的工作区运行脚本。用技能目录下的 `scripts/seed_tts.py`，并将输出路径写成相对于工作区的新文件路径。

```bash
python3 /path/to/seed-tts/scripts/seed_tts.py config --show
python3 /path/to/seed-tts/scripts/seed_tts.py voices --query 女声 有声阅读
python3 /path/to/seed-tts/scripts/seed_tts.py languages --query 粤语
python3 /path/to/seed-tts/scripts/seed_tts.py generate \
  --text '你好，欢迎收听。' --language zh --output outputs/intro.mp3
```

1. 从用户稿件取原文，或在用户要求时创作稿件。用 `--text-file` 传入工作区内的 UTF-8 稿件。按用户指定的音色选取 3.0 `voice_id`，否则使用团子 3.0。
2. 用 `--language` 指定语种或方言代码。普通话用 `zh`，粤语用 `yue`，四川话用 `zh-CN-x-sichuan`。用户未指定语种时可用自动识别。用户提供情感标签时保留它们，例如 `[happy]` 或 `[laughs]`。用 `--instruction` 添加表达指令，用 `--no-inline-tags` 关闭标签解析。
3. 用 `generate --dry-run` 核对模型、语种、音色和分段长度。真实生成需语音服务 API Key。确认 `config --show` 返回 `true` 后执行生成。服务失败时依据错误码排查，避免自动重复提交。
4. 交付 MP3。要字词级字幕时选支持时间戳的语种并加 `--subtitle`，同时交付生成的 `.subtitle.json`。大于单次上限 10,000 字符的稿件按段落或句子分段，使用 `ffmpeg` 合成一个 MP3。长文本带字幕还需 `ffprobe` 计算分段时间偏移。

凭据优先取 `SEED_TTS_API_KEY`、`SPEECH_API_KEY`、`SEED_AUDIO_API_KEY`、`MEDIA_SPEECH_TOKEN`，也可复用本机媒体技能或 Seed Audio 的既有语音凭据。引导用户在终端环境设置 Key。只报告配置状态，凭据值保留在用户环境。

查阅 [API 和音色选择](references/api.md) 获取端点、参数、字幕约束及排错信息。
