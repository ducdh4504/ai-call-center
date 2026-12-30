FROM ghcr.io/hkjarral/asterisk-ai-voice-agent-ai-engine:v7.6.3@sha256:85175422fe4396b9d8b1c7b232de3ecf9d7259745b7d8bb45304ed048c91dcbe
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY voice_agent.py voice_events.py consultation.py grounding.py barge_in.py skill_snapshot.py /app/src/
COPY agent_orchestrator.py agent_context.py agent_operations.py agent_evidence.py agent_response.py /app/src/
COPY apply_hooks.py /tmp/apply_hooks.py
RUN python /tmp/apply_hooks.py && python -m compileall -q /app/src && rm /tmp/apply_hooks.py
USER appuser
