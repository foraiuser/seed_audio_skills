# Seed Audio 1.5 音频生成 — API 参考

火山引擎「豆包语音」音频创作接口。`scripts/seed_audio.py` 已封装以下调用，通常无需手写。

## 目录
- [认证与配置](#认证与配置)
- [端点](#端点)
- [模型](#模型)
- [请求头](#请求头)
- [请求体字段](#请求体字段)
- [参考素材传入方式](#参考素材传入方式)
- [响应结构](#响应结构)
- [常见错误](#常见错误)

## 认证与配置
- 认证方式（新版控制台，推荐）：`X-Api-Key: <语音技术 API Key>`（Header）。
- API Key 获取：https://console.volcengine.com/speech/new/setting/apikeys?projectName=default
  （新版「语音技术 / 豆包语音」控制台，需先开通音频生成服务）。
- ⚠️ 与方舟 Ark 的 `ARK_API_KEY` **不是同一套**。seedream/seedance 用 Ark Key，本 skill 用语音技术 Key。
- Key 存储：`~/.trae/state/seed-audio/config.json`（权限 600），或环境变量 `SEED_AUDIO_API_KEY` / `SPEECH_API_KEY`。
- 输出目录：可选，用 `config --output-dir <目录>` 存入 `output_dir`，或环境变量 `SEED_AUDIO_OUTPUT_DIR`；`generate` 未给完整路径时落地到该目录。
- Base URL（国内）：`https://openspeech.bytedance.com`
- 旧版控制台鉴权（备选）：用 `X-Api-App-Id`（App ID）+
  `X-Api-Access-Key`（Access Key）配对；本 skill 默认走新版 `X-Api-Key`。
- 旧版控制台后续会下线，新接入优先新版 API Key。

## 端点
| 操作 | 方法 | 路径 | 说明 |
|------|------|------|------|
| 生成音频 | POST | `/api/v3/tts/create` | **同步**接口，直接返回音频（base64 和/或临时 URL），无需轮询 |
| 可控方言 TTS | POST | `/api/v3/tts/unidirectional` | HTTP Chunked/NDJSON；通过 `explicit_dialect` 控制四川/陕西/东北方言 |

完整 URL：`POST https://openspeech.bytedance.com/api/v3/tts/create`

### 可控方言 TTS

Seed Audio `/tts/create` 没有方言参数。可靠方言控制需使用豆包 TTS 2.0：

```json
{
  "req_params": {
    "text": "今天天气不错。",
    "speaker": "zh_female_vv_uranus_bigtts",
    "audio_params": {
      "format": "mp3",
      "sample_rate": 24000,
      "speech_rate": 0,
      "loudness_rate": 0
    },
    "additions": "{\"explicit_language\":\"zh-cn\",\"explicit_dialect\":\"sichuan\"}"
  }
}
```

请求 Header：

- `X-Api-Key`
- `X-Api-Request-Id`
- `X-Api-Resource-Id: seed-tts-2.0`

支持的 `explicit_dialect`：

- `dongbei`：东北话
- `shaanxi`：陕西话
- `sichuan`：四川话

必须使用支持方言的 Vivi 2.0：`zh_female_vv_uranus_bigtts`。任意复刻音色 `S_xxx`
不能通过提示词或 `explicit_dialect` 可靠变成另一个方言。粤语和河南话不在当前枚举中。

## 模型
| 模型 ID（请求体 `model`）| 说明 |
|---------|------|
| `seed-audio-1.5` | 豆包音频生成模型 1.5（Seed Audio 1.5，本 skill 默认）|
| `seed-audio-1.0` | 豆包音频生成模型 1.0（上一版，仍可用）|

能力：一条 prompt 端到端生成对白/音效/环境声/配乐；文本、参考音频（1~3）、
参考图多模态输入；18 种官方列明语言；自然语言时间轴控制；单次输出 ≤120 秒。

## 请求头
| Header | 必选 | 说明 |
|--------|------|------|
| `X-Api-Key` | 是 | 语音技术 API Key |
| `X-Api-App-Id` | 旧版必选 | 旧版控制台 App ID；与 `X-Api-Access-Key` 同时使用 |
| `X-Api-Access-Key` | 旧版必选 | 旧版控制台 Access Key |
| `X-Api-Request-Id` | 建议 | 客户端生成的随机 UUID，便于排查 |
| `Content-Type` | 是 | `application/json` |
| `X-Api-Resource-Id` | 否 | **默认不发送**。模型由请求体 `model` 选择；仅当接口明确要求资源 ID 时才设置（用 `config/generate --resource-id`）|

## 请求体字段
```json
{
  "model": "seed-audio-1.5",
  "text_prompt": "深夜便利店的广播剧：@音频1 用疲惫的语气说“欢迎光临”，门铃叮咚，背景有冰柜嗡嗡声",
  "references": [
    { "speaker": "zh_female_qingxinnvsheng_uranus_bigtts" }
  ],
  "audio_config": {
    "format": "mp3",
    "sample_rate": 24000,
    "speech_rate": 0,
    "loudness_rate": 0,
    "pitch_rate": 0,
    "enable_subtitle": false
  },
  "watermark": {
    "aigc_watermark": true,
    "aigc_metadata": { "enable": true }
  }
}
```

| 字段 | 类型 | 必选 | 说明 |
|------|------|------|------|
| `model` | string | 是 | 模型 ID，`seed-audio-1.5`（默认）或 `seed-audio-1.0` |
| `text_prompt` | string | 是 | 提示词/待朗读文本，≤3000 字。用 `@音频1`/`@音频2`/`@音频3` 引用参考音频（按 `references` 中音频类元素的加入顺序编号）|
| `references` | array | 否 | 参考素材数组，元素见下节；不传即纯文生音频 |
| `audio_config` | object | 否 | 输出配置，见下 |
| `audio_config.format` | string | 否 | `wav`（默认）/ `mp3` / `pcm` / `ogg_opus` |
| `audio_config.sample_rate` | int | 否 | 不传时由服务端选择；官方文档写默认 40000，本次 MP3 实测返回 44100；显式可选 8000/16000/24000/32000/44100/48000 Hz |
| `audio_config.speech_rate` | int | 否 | `-50..100`；-50=0.5x，100=2.0x，0 为默认 |
| `audio_config.loudness_rate` | int | 否 | `-50..100`；-50=0.5x，100=2.0x，0 为默认 |
| `audio_config.pitch_rate` | int | 否 | `-12..12`，0 为默认 |
| `audio_config.enable_subtitle` | bool | 否 | true 时响应含 `subtitle`（句/词时间戳，毫秒）|
| `watermark.aigc_watermark` | bool | 否 | 显式 AIGC 水印（节奏标记）|
| `watermark.aigc_metadata` | object | 否 | 隐式 AIGC 元数据：`enable` 及可选 `content_producer`/`produce_id`/`content_propagator`/`propagate_id` |

## 参考素材传入方式
`references` 数组每个元素是以下之一（`scripts/seed_audio.py` 自动组装）：

| 元素 | 含义 | 对应 CLI 参数 |
|------|------|--------------|
| `{"speaker": "<voice_type ID>"}` | 豆包语音合成模型 2.0 预置音色或声音复刻音色 ID | `--speaker`（可重复）|
| `{"audio_url": "<https URL>"}` | 参考音频 URL | `--audio-url`（可重复）|
| `{"audio_data": "<base64>"}` | 参考音频内联 base64 | `--audio`（本地文件自动转 base64）|
| `{"image_url": "<https URL>"}` | 参考图 URL | `--image-url` |
| `{"image_data": "<base64>"}` | 参考图内联 base64 | `--image`（本地文件自动转 base64）|

约束：
- 音频/音色参考（`speaker` + `audio_url` + `audio_data`）合计 **最多 3 个**；每段音频 ≤30s、≤10MB；格式 wav/mp3/pcm/ogg_opus。
- 参考图 **最多 1 张**；格式 jpeg/png/webp；≤10MB。
- **图片参考与音频/音色参考互斥**，不能混用。
- 三种模式：文生音频（无 references）/ 参考音色（1~3 音频类）/ 参考图（1 张）。
- `speaker`、`audio_data`、`audio_url` 是单个参考元素内部的互斥字段。
- CLI 的 `--reference speaker:<ID>|audio:<PATH>|url:<URL>` 可按命令行出现顺序精确
  对应 `@音频1`、`@音频2`、`@音频3`。
- 本地参考音频安装 `ffprobe` 时会预检 30 秒上限。

### 预置音色 `voice_type`
- `--speaker` 用的 `voice_type` ID 内置在 `references/voices.tsv`（29 个已用真实 API 验证可用的 2.0 音色），用 `seed_audio.py voices [--query ...] [--gender ...] [--scene ...] [--lang ...]` 本地搜索。
- 官方「音频生成HTTP」文档说明：`speaker` 可使用「豆包语音合成模型 2.0」音色或声音复刻音色，且与 `audio_data` / `audio_url` 三者仅需填写其一。文档地址：https://docs.volcengine.com/docs/6561/2550782?lang=zh
- 因此预置音色必须是 2.0 `voice_type`，即以 `_uranus_bigtts` 结尾，如 `zh_female_qingxinnvsheng_uranus_bigtts`。1.0 的 `_mars_bigtts` / `_moon_bigtts` 音色已实测会报 `speaker not found`，不要用于 Seed Audio。
- 该列表为时效信息，可能更新；完整/权威音色列表见 https://www.volcengine.com/docs/6561/1257544 。复刻音色 ID（`S_xxx`）同样填在 `speaker`。

## 响应结构
非流式响应（同步返回）：
```json
{
  "code": 0,
  "message": "...",
  "audio": "<base64 音频字节>",
  "url": "https://...（约 2 小时有效）",
  "duration": 45.2,
  "original_duration": 45.2,
  "subtitle": { "...": "enable_subtitle=true 时才有，句/词时间戳(ms)" }
}
```
- `audio`：base64 音频（主输出），脚本用它落地。
- `url`：临时下载链接（约 2 小时），`audio` 缺失时脚本回退用它下载。
- `original_duration`：模型输出时长（秒），**计费按此字段**。
- `duration`：处理时长（秒）。
- `code` / `message`：状态；成功时可能为 0 或省略。
- `subtitle`：仅当 `audio_config.enable_subtitle=true` 时返回。
- 响应 Header `X-Tt-Logid`：服务端追踪 ID，报障时应提供。
- CLI 默认只交付音频和可选字幕；加 `--save-response` 时另存脱敏请求、响应和
  `X-Tt-Logid` 到 `<音频路径>.json`。

## 常见错误
| 现象 | 原因 | 处理 |
|------|------|------|
| HTTP 401 / 鉴权失败 | Key 缺失/错误，或用错了 Ark Key | 用语音技术控制台的 Key 重新 `config --api-key`；确认不是 `ARK_API_KEY` |
| 提示缺少资源 ID / resource 相关报错 | 接口要求 `X-Api-Resource-Id` | 用 `config --resource-id <值>` 或 `generate --resource-id <值>` 补上（值以控制台/文档为准，如 `seed-audio-1.0`）|
| `CERTIFICATE_VERIFY_FAILED` | 本机 TLS 证书问题 | 脚本已默认跳过证书校验（`--insecure` 默认开启）；若加了 `--secure` 遇此错，去掉即可 |
| 参考素材报"互斥/超限" | 图片与音频参考混用，或音频 >3 / 图片 >1 | 按约束调整：音频类 ≤3、图片 ≤1、二者不混用 |
| 参考音频报"超过 30 秒/10MB" | 素材超限 | 裁剪到 ≤30s、≤10MB；本地文件优先由 ffprobe 预检 |
| Prompt 引用不存在的 `@音频N` | 参考数量不足或顺序错误 | 用 `--reference` 精确排列并修正 N |
| Prompt 写了方言但输出仍是普通话 | `/tts/create` 没有 dialect 字段，或固定复刻音色不支持切方言 | 四川/陕西/东北改用 `dialect` 命令；粤语/河南话需原生方言音色或方言参考音频 |
| `speech_rate` / `loudness_rate` / `pitch_rate` 参数错误 | 超出官方范围 | 分别使用 `-50..100` / `-50..100` / `-12..12` |
| 内容审核 / 合规拦截 | 提示词或输出触发合规策略 | 调整提示词，弱化对特定真人/敏感内容的高相似度描述 |
| 未开通服务 | 语音技术控制台未开通「音频创作 / Seed Audio」| 在 https://console.volcengine.com/speech/app 开通对应服务 |

## 官方资料与能力边界

- 音频生成 HTTP：
  https://docs.volcengine.com/docs/6561/2550782?lang=zh
- 豆包语音合成模型 2.0 音色：
  https://docs.volcengine.com/docs/6561/1257544?lang=zh
- 旧版控制台鉴权：
  https://docs.volcengine.com/docs/6561/2534847?lang=zh

官方导航中“音频生成”产品目录当前只有 `2550782` 这一条非流式 HTTP 接口。同步流式
TTS、异步长文本 TTS、声音复刻训练、音色设计和音色管理属于豆包语音的其他独立产品
能力，不应误称为 Seed Audio 音频生成接口。

方言是例外路由：为避免提示词伪控制，本 skill 额外封装豆包 TTS 2.0 文档
`2528925` 的 `explicit_dialect`，命令为 `dialect`。

`X-Api-Resource-Id` 并非 `2550782` 文档的必选 Header；CLI 默认不发送，只保留兼容配置。
