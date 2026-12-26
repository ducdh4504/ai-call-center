# v0.3.1 performance benchmark

## Method

The v0.3 control used the running stack before updating the containers. It replayed three previously prepared, synthetic Vietnamese utterances via SIP/RTP. The v0.3.1 runs used the dashboard's local SIP client and synthesized the same memory scenario plus two single-turn calls. Runs were sequential. The shared GPUStack deployment and AVA provider settings were retained. Cache state and the shared host's other traffic were unobserved.

For STT, both models received the same source WAVs, normalized and split independently with the production Go pipeline. A 3.8-second Vietnamese synthetic fixture was repeated to create the 20-second and 120-second inputs. The repetition gives identical timing inputs for both models. No reference transcript was available for WER. Each model was called once per chunk with `language=auto` and the default 25-second maximum. No retries, saturation tests or parallel inference were used.

## STT measurements

Latency columns are milliseconds. RTF divides local total time by source audio duration. HTTP 200 and a non-empty transcript were required for a successful chunk.

| Seconds | Model | Chunks | Normalize | Split | Inference per chunk | Total | RTF |
| ---: | --- | ---: | ---: | ---: | --- | ---: | ---: |
| 3.8 | viegem-asr | 1 | 85.0 | 7.5 | 157.8 | 250.4 | 0.0659 |
| 3.8 | quan-transcribe-1.0 | 1 | 64.8 | 5.2 | 152.2 | 222.2 | 0.0585 |
| 20 | viegem-asr | 1 | 64.5 | 6.8 | 244.1 | 315.5 | 0.0158 |
| 20 | quan-transcribe-1.0 | 1 | 67.2 | 7.2 | 207.0 | 281.4 | 0.0141 |
| 120 | viegem-asr | 5 | 78.5 | 33.5 | 239.7, 229.3, 227.0, 225.6, 206.3 | 1240.0 | 0.0103 |
| 120 | quan-transcribe-1.0 | 5 | 72.5 | 37.2 | 218.7, 260.7, 264.0, 285.9, 220.7 | 1359.6 | 0.0113 |

Both models completed 7/7 requests. The 120-second audio produced contiguous segments of 24.12, 23.92, 24.40, 25.00 and 22.56 seconds for each model. The comparison measures latency and successful responses for these fixtures.

## AI call measurements

The measured clock runs from the last voiced frame to the first non-silent AudioSocket write. This excludes handset acoustics. Percentiles use nearest rank and are preliminary at these sample sizes.

| Run | Turns | Samples (ms) | Min | Average | Max | P50 | P95 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| v0.3 control, memory scenario | 3 | 2147.9, 2016.3, 1747.6 | 1747.6 | 1970.6 | 2147.9 | 2016.3 | 2147.9 |
| v0.3.1, memory scenario | 3 | 2123.1, 2328.0, 2261.1 | 2123.1 | 2237.4 | 2328.0 | 2261.1 | 2328.0 |
| v0.3.1, memory and two single-turn runs | 5 | 2123.1, 2328.0, 2261.1, 5185.3, 2354.7 | 2123.1 | 2850.4 | 5185.3 | 2328.0 | 5185.3 |

The three v0.3.1 memory turns recalled Minh and the color xanh. The two single-turn runs and the memory run produced finalized recordings and completed automatic post-call STT. Memory scenario RTP receiver timings were 1883.1, 2088.7 and 1981.4 ms using the different clock from end of caller transmission to first speech-bearing inbound RTP.

| v0.3.1 memory turn | VAD start | VAD end | Prepare audio | STT | LLM | TTS | Playback conversion |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 39.5 | 668.7 | 0.1 | 147.0 | 804.3 | 180.2 | 55.5 |
| 2 | 39.8 | 667.1 | 0.1 | 114.2 | 1084.3 | 177.0 | 51.8 |
| 3 | 40.6 | 652.2 | 0.1 | 106.4 | 1018.2 | 178.9 | 58.9 |

The 5185.3 ms turn spent 3597.1 ms in LLM and 525.8 ms in TTS. The unchanged AVA model configuration produced valid final replies and retained memory. Support for alternate Ornith reasoning, token budget and streaming settings was unverified, so those settings were retained. The measurements provide no evidence of a live latency improvement. VAD frame size, end-silence threshold and echo guard were retained. The batch measured VAD boundaries in synthetic turns and preserved existing VAD tests. Natural pauses and false activations under varied human input remain unmeasured.

The app reuses HTTP connections, pages histories with verified SQLite indexes and polls active detail views selectively. The STT verification fixture is normalized directly from the Kokoro WAV and avoids a telephony conversion. These implementation changes were not individually benchmarked.

An explicit dashboard Kokoro test returned HTTP 200 and `audio/wav` in 49.8 ms. Validation measured 24 kHz mono PCM16 and 3.50 seconds. FFmpeg conversion to 8 kHz mono PCMU took 59.1 ms. AVA independently converts response WAVs to 8 kHz mono signed-linear for AudioSocket. No playback format change was needed.

## Local Docker snapshots

| Container | Before CPU | Before RAM | After CPU | After RAM |
| --- | ---: | ---: | ---: | ---: |
| app | 0.25% | 14.2 MiB | 0.11% | 8.88 MiB |
| Asterisk | 0.54% | 52.03 MiB | 0.57% | 52.43 MiB |
| AVA | 0.17% | 110.9 MiB | 0.00% | 106.5 MiB |

These are single snapshots from `docker stats --no-stream` before the control call and after the final app recreation. The final Docker memory limit was 7.64 GiB. Uptime and cache state differed. Peak resource use, cold inference and sustained performance were not measured.

## Reproduce

With the app running, use Windows CMD and point to WAVs created from approved non-sensitive material. At most three fixtures are accepted. The app container supplies FFmpeg and the existing inference credentials. The benchmark emits metrics, HTTP statuses and failure counts.

```cmd
setlocal
set "GOOS=linux"
set "GOARCH=amd64"
set "CGO_ENABLED=0"
go build -o .cache\stt-benchmark ./cmd/stt-benchmark
endlocal
docker cp .cache\stt-benchmark ai-call-center-app-1:/tmp/stt-benchmark
docker cp approved-short.wav ai-call-center-app-1:/tmp/approved-short.wav
docker exec ai-call-center-app-1 ffmpeg -nostdin -loglevel error -y -stream_loop -1 -i /tmp/approved-short.wav -t 20 -c:a pcm_s16le /tmp/approved-20s.wav
docker exec ai-call-center-app-1 ffmpeg -nostdin -loglevel error -y -stream_loop -1 -i /tmp/approved-short.wav -t 120 -c:a pcm_s16le /tmp/approved-120s.wav
docker exec ai-call-center-app-1 /tmp/stt-benchmark /tmp/approved-short.wav /tmp/approved-20s.wav /tmp/approved-120s.wav
```
