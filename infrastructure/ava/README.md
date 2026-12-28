# Optional AVA Core

The engine image derives from the official AVA Core v7.6.3 image at commit `56f20097d013e33783a07d414a6bf7dff936a7ce` and digest `sha256:85175422fe4396b9d8b1c7b232de3ecf9d7259745b7d8bb45304ed048c91dcbe`. The upstream MIT notice is included. [AVA release](https://github.com/hkjarral/AVA-AI-Voice-Agent-for-Asterisk/releases/tag/v7.6.3), [MIT license](LICENSE).

The Dockerfile installs FFmpeg and applies hooks with exact source anchors. `voice_agent.py` implements AVA's modular STT, LLM and TTS interfaces and handles the WebRTC VAD buffer. `voice_events.py` provides bounded, authenticated delivery of stage measurements. `BARGE_IN_ENABLED` selects the interruptible GPUStack dialog in `barge_in.py`. AVA owns telephony, sessions, and paced media playback. The generic AVA barge-in detectors remain disabled in `ai-agent.yaml`.

Asterisk connects to AVA AudioSocket at `ava:8090`. AVA subscribes to `asterisk-ai-voice-agent` through the private ARI listener at `asterisk:8088`. The engine stores its local state in `ava-data`. The Compose profile publishes no AVA ports.

See the [startup and provider guide](../../docs/AI_VOICE_AGENT.md) and [member demo guide](../../docs/MEMBER_DEMO_GUIDE.md).

Return to the core profile between calls:

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava stop ava
docker compose up -d --wait asterisk app
```
