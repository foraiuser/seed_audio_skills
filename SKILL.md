---
name: seed-audio
description: Generate finished audio with Volcengine 豆包语音 Seed Audio 1.5 from one prompt, including dialogue, narration, sound effects, ambience, and music in a single pass. Use for 配音/旁白/有声书/播客/广播剧/台词对白/音效/环境声/TTS 朗读, timeline-controlled audio, multilingual audio, preset or cloned voice references, reference-audio generation, reference-image voice generation, subtitles, and AIGC watermarks. Supports pure text, up to 3 ordered audio or speaker references, or one image reference; outputs up to 120 seconds as wav/mp3/pcm/ogg_opus. Synchronous API, no polling. Requires a Speech API key, not an Ark key.
---

# Seed Audio 1.5 音频生成

## DeepSeek Harness HTTP integration

通过本地 DSH HTTP / 飞书机器人使用时，调用模型可见的 `seed_audio` 工具；不要通过 Bash 调用脚本。工具支持文字生成音频，以及工作区内的参考音频或参考图片；输出固定保存到 `outputs/seed-audio`，并由飞书桥接作为语音或文件返回。凭据由服务端管理，不要向飞书用户索取或回显 Speech API Key。

工具不开放任意模型、端点、输出路径、远程参考 URL、TLS 开关、审计响应或凭据参数。

用火山引擎「豆包语音」的 Seed Audio 1.5（音频创作模型，默认模型 `seed-audio-1.5`，可用 `--model seed-audio-1.0` 回退）从一条 prompt 端到端生成完整声音场景：对白、音效、环境声、配乐**统一生成**，不再分轨拼接混音。**同步接口**，一次请求几秒~几十秒直接返回音频，无需轮询。纯 Python 标准库实现，无需安装 SDK。

## 适用场景

只要用户要的是"一段音频成品"，都用本 skill 直接出声，包括但不限于：

- **文本朗读 / 配音 / 旁白**：视频配音、解说旁白、纯 TTS 朗读（用 `--strict-tts` 强制逐字朗读）。
- **有声书 / 播客 / 广播剧**：多角色对白、情绪推进、氛围营造，单次约 2 分钟。
- **音效 / 环境声 / 氛围**：雨声、街道、胡同、战场、咖啡厅背景音等。
- **角色对话 / 多人互动**：直播带货、剧情对话、动漫、短剧配音。
- **参考音色生成**：用 `--speaker` 预置/复刻音色、或 `--audio` 参考音频锁定音色；用 `--image` 参考图定义音色特征。
- **多语种**：官方当前列出 18 种：中文、英文、日语、韩语、墨西哥西班牙语、
  西班牙语、德语、法语、巴西葡萄牙语、泰语、越南语、马来语、菲律宾语、意大利语、
  俄语、荷兰语、波兰语、土耳其语。

**关键特性**：自然语言时间轴控制（在 prompt 里指定总时长及台词/音效进场时机）、
单音色多角色、情绪与音色解耦。

## 只做这一件事：出声并返回

这个 skill 的职责很单一——**把用户的提示词 + 参考素材填进 API，等结果返回，直接把音频文件给用户**。

- ✅ 组织好 prompt（含角色/情绪/音效/时间线）与参考素材 → 调 `generate` → 拿到音频 → 交付给用户。
- ❌ 不要做额外的事：不写 HTML/网页、不做本地混音拼接（合成交给模型一次生成）、不做后期降噪/剪辑、不生成截图脚本、不额外产出说明性文件。
- 需要"广播剧/播客"时也是**直接让模型一次生成整段音频**，而不是分别生成再拼。
- 唯一的附带能力：`generate` 会顺手把返回的音频落地为本地文件。若用户明确要求剪辑/合成/加字幕等额外加工，可另行沟通，但默认不主动做。

## 第一步（独立 CLI 使用时必做）：配置 API Key

独立运行 Python CLI 时先确认 API Key 已配置；通过本地 DSH HTTP / 飞书服务调用时由服务端读取既有配置，不要每次向终端用户索取密钥。

检查 / 配置：
```bash
python3 scripts/seed_audio.py config --show                       # 查看是否已配置（脱敏显示）
python3 scripts/seed_audio.py config --api-key <语音技术 API Key>   # 保存
python3 scripts/seed_audio.py config --output-dir <默认输出目录>    # 可选：设置默认输出目录
```
- Key 存到 `~/.trae/state/seed-audio/config.json`（权限 600），也可用环境变量 `SEED_AUDIO_API_KEY` 或 `SPEECH_API_KEY`。
- 获取地址：https://console.volcengine.com/speech/app （火山引擎「语音技术 / 豆包语音」控制台）。
- ⚠️ **这不是方舟 Ark 的 `ARK_API_KEY`**（seedream/seedance 用的那把）。Seed Audio 走豆包语音服务，需要单独在语音技术控制台开通并拿 Key。
- **输出目录**：设了 `output_dir` 后，`generate` 不填完整路径时会自动存进该目录（可用 `--output-dir` 临时覆盖，或 `SEED_AUDIO_OUTPUT_DIR` 环境变量）。若用户提出希望统一保存目录，应主动用 `config --output-dir <目录>` 记下来。
- 若未配置就调用生成，脚本会直接报错并给出上面的提示。**不要把 Key 写进代码或提交到仓库。**

若 `config --show` 显示未配置，应先向用户索取 Key（或让其自行 `config --api-key`），再继续。

旧版控制台仍可使用双头鉴权：

```bash
python3 scripts/seed_audio.py config \
  --app-id '<旧版 App ID>' \
  --access-key '<旧版 Access Key>'
```

旧版控制台后续会下线；新接入优先使用新版 `X-Api-Key`。

## 能力查询

```bash
python3 scripts/seed_audio.py capabilities
python3 scripts/seed_audio.py capabilities --json
```

该命令本地输出模型、生成模式、语言、参考素材、输出、字幕、水印和时效限制，不调用 API。

## 方言选择：不要只写进 Prompt

`seed-audio generate` 的音频生成接口没有 `dialect` 字段。把“四川话、粤语、河南话”
只写进 prompt，尤其同时固定 `S_xxx` 复刻音色时，方言**不保证生效**。

可靠方言控制需使用豆包 TTS 2.0 的 `explicit_dialect`：

```bash
python3 scripts/seed_audio.py dialects

python3 scripts/seed_audio.py dialect \
  --dialect 四川话 \
  --text '今天天气不错，我们出去走走。' \
  --output sichuan.mp3
```

官方当前明确支持：

| 方言 | `explicit_dialect` | 必须使用的支持音色 |
|---|---|---|
| 四川话 | `sichuan` | `zh_female_vv_uranus_bigtts` |
| 陕西话 | `shaanxi` | `zh_female_vv_uranus_bigtts` |
| 东北话 | `dongbei` | `zh_female_vv_uranus_bigtts` |

重要限制：

- `explicit_dialect` 属于豆包 TTS 2.0 `/api/v3/tts/unidirectional`，不是 Seed Audio
  `/api/v3/tts/create` 的字段。
- 任意固定复刻音色 `S_xxx` 不能靠提示词可靠切换成另一个方言。
- 粤语和河南话不在当前 `explicit_dialect` 枚举中。
- 粤语需选择原生粤语音色并走对应 TTS 产品；河南话需原生河南话音色或真实方言参考音频。
- 如果用户同时要求“固定某个 S_xxx 音色”和“改成四川/粤语/河南方言”，先解释不能同时
  保证，不能继续用 prompt 假装已切换。

## 快速开始

文生音频（生成后自动落地）：
```bash
python3 scripts/seed_audio.py generate \
  --prompt "深夜便利店的广播剧：店员疲惫地说“欢迎光临”，门铃叮咚，背景有冰柜嗡嗡声和窗外小雨" \
  --format mp3 --output drama.mp3
```
不填 `--output` 时自动命名为 `seed_audio_<时间戳>.<格式>`；若已用 `config --output-dir` 设了默认目录，会存进该目录，否则存当前目录。`--output` 给完整路径时优先用它。

纯文本朗读（逐字，不续写）：
```bash
python3 scripts/seed_audio.py generate \
  --prompt "本产品支持一键生成影视级音频，欢迎体验。" \
  --strict-tts --format mp3 -o vo.mp3
```

带时间线控制（把进场时机写进 prompt）：
```bash
python3 scripts/seed_audio.py generate \
  --prompt "0.0s 一阵海浪声由远及近；1.5s 女声温柔旁白“夏天，来了”；3.0s 加入轻快的尤克里里配乐" \
  --format wav --sample-rate 44100 -o promo.wav
```

## 三种生成模式

| 模式 | 参考素材 | 说明 |
|------|----------|------|
| 文生音频 | 无 | 纯文字描述生成完整音频（可含对白/音效/环境声）|
| 参考音色 | `--speaker` / `--audio` / `--audio-url`（1~3 个）| 用音色 ID 或参考音频锁定说话人音色 |
| 参考图 | `--image` / `--image-url`（1 张）| 用图片定义音色特征；**与音频参考互斥** |

## 怎么选音色（4 种方式）

| 方式 | 命令 | 适合 |
|------|------|------|
| ① 文字描述 | 不传参考，在 prompt 里写"低沉磁性男声" | 快速试音、不挑具体人 |
| ② 预置音色 ID | `--speaker <voice_type>` | 要确定、可复现的官方音色 |
| ③ 参考音频（零样本克隆）| `--audio 文件` / `--audio-url` | 想要某个特定人的声音 |
| ④ 复刻音色 ID | `--speaker S_xxxx` | 声音复刻训练出的固定音色（需付费槽位）|

> ⚠️ **预置音色只支持「豆包语音合成模型 2.0」的音色**（`voice_type` 以 `_uranus_bigtts` 结尾），或声音复刻音色（`S_xxx`）。1.0 的 `_mars_bigtts` / `_moon_bigtts` 音色在 Seed Audio 上会报 `speaker not found`，**不可用**。（依据官方文档 https://docs.volcengine.com/docs/6561/2550782 ，并已用真实 API 逐个验证。）

**预置音色用 `voices` 命令本地搜索**（内置 29 个已验证可用的 2.0 音色）：
```bash
python3 scripts/seed_audio.py voices --gender 女声 --scene 通用      # 按性别+场景筛
python3 scripts/seed_audio.py voices --query 甜美                    # 关键词模糊搜（可多个，全部命中）
python3 scripts/seed_audio.py voices --scene 视频配音                 # 按场景
python3 scripts/seed_audio.py voices --lang 英语                     # 按语种
python3 scripts/seed_audio.py voices --json                         # JSON 输出
```
搜到的 `voice_type` 直接填进 `--speaker` 即可。完整/最新列表见 https://www.volcengine.com/docs/6561/1257544

参考素材示例：
```bash
# 用预置 2.0 音色 ID（先 voices 搜到 ID）
python3 scripts/seed_audio.py generate \
  --prompt "用 @音频1 的音色，平静地朗读这段新闻稿……" \
  --speaker zh_female_qingxinnvsheng_uranus_bigtts -o news.mp3

# 用参考音频（本地，自动转 base64；≤30s、≤10MB）
python3 scripts/seed_audio.py generate \
  --prompt "用 @音频1 的音色，讲一段睡前故事，语气温柔舒缓" \
  --audio ./ref_voice.wav -o story.mp3
```
提示：在 prompt 里用 `@音频1` / `@音频2` / `@音频3` 引用参考音频，编号按加入顺序（`--speaker` 也计入）。

混合不同来源且需要精确控制编号时，统一用 `--reference`：

```bash
python3 scripts/seed_audio.py generate \
  --prompt "让 @音频1 先说欢迎，再让 @音频2 回答" \
  --reference 'speaker:zh_female_xiaohe_uranus_bigtts' \
  --reference 'audio:./guest.wav' \
  -o dialogue.mp3
```

支持 `speaker:<ID>`、`audio:<本地路径>`、`url:<音频URL>`。它不能与
`--speaker/--audio/--audio-url` 混用。

## 生成参数（generate）

| 参数 | 默认 | 说明 |
|------|------|------|
| `--model` | seed-audio-1.5 | 模型 ID；可选 `seed-audio-1.5`（默认）或 `seed-audio-1.0` |
| `--prompt` / `--prompt-file` | 必填其一 | 提示词；音频导演式描述或待朗读文本，≤3000 字 |
| `--strict-tts` | 关 | 包裹提示词强制逐字朗读、不续写（纯 TTS 场景）|
| `--speaker` | — | 音色 ID，可重复，最多 3 个（计入音频参考数）；用 `voices` 命令搜 ID |
| `--audio` | — | 参考音频文件（本地，自动转 base64），可重复；≤30s、≤10MB |
| `--audio-url` | — | 参考音频 URL（公网可达），可重复 |
| `--reference` | — | 精确指定参考顺序，可重复；支持 speaker/audio/url 三种前缀 |
| `--image` / `--image-url` | — | 参考图（定义音色特征），最多 1 张，**与音频参考互斥** |
| `--format` | mp3 | `wav` / `mp3` / `pcm` / `ogg_opus` |
| `--sample-rate` | 服务端选择 | 显式可选 8000/16000/24000/32000/44100/48000 Hz；官方文档写默认 40000，但实测 MP3 可返回 44100 |
| `--speech-rate` | 0 | `-50..100`；-50=0.5x，100=2.0x |
| `--loudness-rate` | 0 | `-50..100`；-50=0.5x，100=2.0x |
| `--pitch-rate` | 0 | `-12..12` |
| `--enable-subtitle` | 关 | 返回字幕/时间戳，另存 `<输出名>.subtitle.json` |
| `--watermark` | 关 | 显式 AIGC 水印 |
| `--metadata` | 关 | 隐式 AIGC 元数据（配合 `--content-producer` 等）|
| `--output` / `-o` | 自动命名 | 音频落地路径或文件名；纯文件名时存进配置的输出目录 |
| `--output-dir` | config 值 | 临时覆盖默认输出目录 |
| `--dry-run` | 关 | 只打印请求体（参考素材脱敏），不真正调用 |
| `--save-response` | 关 | 另存脱敏请求、响应与 X-Tt-Logid；默认仍只交付音频 |
| `--insecure` | **默认开** | 跳过 TLS 证书校验（本机证书有问题，默认已开启）|
| `--secure` | — | 强制开启 TLS 证书校验（覆盖默认的 `--insecure`）|

## 说明与排错

- 这是同步接口：`generate` 一步返回，不需要 submit/poll。响应含 `audio`（base64）和/或 `url`（临时链接，约 2 小时），脚本会自动落地为本地文件。
- 单次输出上限约 **120 秒**；更长内容需分段生成（可基于参考音频延续以保持音色一致）。
- 参考约束：音频 1~3 个（含 `--speaker`），每个 ≤30s、≤10MB，格式 wav/mp3/pcm/ogg_opus；参考图 1 张，jpeg/png/webp、≤10MB；**图片与音频参考互斥**。
- 本地参考音频会用 `ffprobe` 预检时长；未安装时仍由服务端校验。
- Prompt 中的 `@音频N` 会和实际参考数进行校验，防止引用不存在的编号。
- Prompt 中出现方言要求且同时使用 `S_xxx` 复刻音色时，脚本会拒绝并提示正确路由。
- `ogg_opus` 自动使用 `.ogg` 作为默认本地扩展名。
- 请求默认已跳过 TLS 证书校验（`--insecure` 默认开启，本机证书有问题）；如需强制校验证书，加 `--secure`。
- 默认**不发送** `X-Api-Resource-Id`（模型由请求体 `model` 字段选择）；若接口报错要求资源 ID，用 `config --resource-id <值>` 或 `generate --resource-id <值>` 补上。
- 提示词/输出需合规；触发内容审核时弱化对特定真人/敏感内容的高相似度描述。
- 完整字段、端点、鉴权、响应结构、错误码见 `references/api.md`。
- 官方音频生成 HTTP 文档：
  https://docs.volcengine.com/docs/6561/2550782?lang=zh
