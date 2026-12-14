# seed_audio_skills

火山引擎豆包语音 Seed Audio 1.5 的 Agent Skill：用一段提示词生成对白、旁白、音效、环境声和音乐，输出音频文件。默认模型 `seed-audio-1.5`，可用 `--model seed-audio-1.0` 回退到上一版。

- 技能入口：`SKILL.md`
- 调用脚本：`scripts/seed_audio.py`
- 音色清单：`references/voices.tsv`
- 接口说明：`references/api.md`

## 凭据

仓库内不含任何凭据。使用前自行配置语音技术 API Key：

```bash
python3 scripts/seed_audio.py config --api-key <语音技术 API Key>
```

Key 保存在本机 `~/.trae/state/seed-audio/config.json`（权限 600），也可通过环境变量 `SEED_AUDIO_API_KEY` 或 `SPEECH_API_KEY` 提供。

注意：这是豆包语音服务的 Key，不是方舟 Ark 的 `ARK_API_KEY`。
