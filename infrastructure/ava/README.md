# Optional AVA Core

AVA Core is an optional topology and health check for v0.1. The Compose override runs the official Linux amd64 engine from [AVA v7.6.3](https://github.com/hkjarral/AVA-AI-Voice-Agent-for-Asterisk/releases/tag/v7.6.3), commit `56f20097d013e33783a07d414a6bf7dff936a7ce`, image index digest `sha256:85175422fe4396b9d8b1c7b232de3ecf9d7259745b7d8bb45304ed048c91dcbe`. The upstream [MIT license](LICENSE) is included.

From the repository root in Windows CMD:

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava logs --tail 50 ava
curl.exe --fail http://127.0.0.1:18080/api/system/status
```

Compose may recreate the core containers when applying the override. Run it between calls. AVA uses its own read-write ARI user to subscribe to `asterisk-ai-voice-agent` on `asterisk:8088`. Its AudioSocket listener uses container port 8090 and advertises `ava` to Asterisk. Asterisk has the native `chan_audiosocket` module. SIP endpoints continue to use RTP, and their extension-to-extension calls use the original dialplan. The override enables extension 7000 as an optional Stasis target for future testing. The current configuration has no conversation provider.

- **Container started** is the Compose process state.
- **Application live** is HTTP 200 from upstream `/live`, which is the Compose health check.
- **ARI and media available** are reported in the dashboard from upstream `/health`. An AudioSocket listener alone does not prove media was exchanged in a call.
- **Conversation ready** requires upstream `/ready`. The supplied configuration should report **Not ready** because it has no STT/LLM/TTS pipeline.

The engine stores its own local state in the `ava-data` volume. No Local AI server, Admin UI, updater, provider keys, or AI model downloads are required by this profile. ARI, AudioSocket, and health ports stay on the private Compose network.

Return to the core configuration:

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava stop ava
docker compose up -d --wait asterisk app
```

## Future VieGem-ASR compatibility

The pinned code registers an [OpenAI-style STT component](https://github.com/hkjarral/AVA-AI-Voice-Agent-for-Asterisk/blob/56f20097d013e33783a07d414a6bf7dff936a7ce/src/pipelines/openai.py) with configurable `stt_base_url`, model, credentials, and response format. It packages utterance PCM as WAV and uses bearer-authenticated multipart POST. Using it with GPUStack is a candidate integration. Verify the utterance sample rate, maximum chunk size, exact multipart fields, model fallback behavior, and deployment response. The pinned component can attempt a fallback model and logs previews. Check those behaviors against the configured GPUStack deployment and recording privacy requirements before connecting it. A dedicated [AVA STT component](https://github.com/hkjarral/AVA-AI-Voice-Agent-for-Asterisk/blob/56f20097d013e33783a07d414a6bf7dff936a7ce/src/pipelines/base.py) is the extension point if those behaviors need to change. Keep post-call STT in the Go app.
