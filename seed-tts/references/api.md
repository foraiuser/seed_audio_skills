# Seed TTS 3.0 接口

- HTTP POST `https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming`
- 请求体 `model_id` 为 `doubao-seed-tts-3.0`，语音控制台 Key 放在 `X-Api-Key`。
- CLI 需要 Python 3.9+ 和支持 `--fail-with-body` 的 `curl`（7.76+）。TLS 使用系统的 curl 信任配置。Python 无需第三方依赖。
- JSONL 响应先返回 `ready`，逐行解码 `audio`，按顺序写入 MP3。要求 `final.is_final=true` 和 `TTS_STREAM_FINAL_REASON_CLOSED` 才交付文件。HTTP 200 中也可能携带顶层 `error` 事件。
- 文本请求最多 10,000 字符。长稿件使用同一随机 `session_id` 串行请求并合并 MP3。用 `--text-file` 读取最长 4 MiB 的 UTF-8 文件。
- `--subtitle` 输出 `words` 数组。每个词条含 `word`、`start`、`end`，时间单位为秒，基于最终 MP3 的时间线。使用明确支持字幕的语种。自动识别到不支持字幕的语种时服务可能拒绝请求。
- `--speed` 和 `--volume` 取值 0.5–2.0，`--pitch` 为 -12–12 的整数。多个 `--instruction` 按输入顺序传入 `voice_settings.instructions`。
- 已有 3.0 复刻音色可用 `--voice` 指定 ID。选用与稿件语言和情感相符的官方音色。音色查询中的原生语种用于选音色，最终发音语种由 `--language` 指定。
- 本地 `voices.tsv`、`languages.tsv` 来自官方 API 音色和语种文档，覆盖这些表公开列出的条目。官方目录持续更新，新增 3.0 音色可直接通过 `--voice` 指定。
- 本机 Key 回退来源依次是 `~/.media-agent-skills/credentials.json` 的 `speech_api_key`（可用 `MEDIA_AGENT_SKILLS_HOME` 指定目录）和 `~/.trae/state/seed-audio/config.json` 的 `api_key`。CLI 只读取既有配置。

| 服务错误 | 排查 |
| --- | --- |
| `invalid_parameters`，字段 `init.language_code` | 按语种列表传值，例如普通话 `zh`、英语 `en` |
| `invalid_voice_id` / `voice_access_denied` | 核对 3.0 音色 ID 和账号权限 |
| `model_access_denied` / 401 / 403 | 用已开通 Seed TTS 3.0 的语音服务 Key |
| `concurrent_limit_exceeded` / 429 | 检查语音控制台的并发和用量，按需重试 |
| TLS 证书验证失败 | 检查系统信任链和 curl 使用的 CA |

- [单向流式语音合成（HTTP）](https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-http-streaming?lang=zh)
- [语种与方言列表](https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-language-support)
- [官方音色列表](https://docs.volcengine.com/docs/doubao-voice/voice-list-3-0-1)
- [语音合成错误码](https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-errors)
