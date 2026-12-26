# Member demo guide

Start with the [device-free Demo Lab](DEMO_LAB.md). Run **Ba lượt ghi nhớ** and show the caller transcript, response, recording and turn timings. Then run the automated two-endpoint SIP test and compare the received speech counts for both legs. In **Settings**, use the reachability and inference controls separately.

## Human-operated follow-up

1. From Windows CMD, start the existing Compose project with the optional AVA profile. Confirm the app, Asterisk, and AVA containers are healthy.
2. Open the dashboard and check engine liveness, ARI connection, AudioSocket listening and conversation readiness. Confirm the model names.
3. Register MicroSIP or another desktop SIP client as 1001 or 1002 at `127.0.0.1:15060` over UDP. Use the matching secret from the existing local `.env`.
4. Dial **7000** and listen for the Vietnamese greeting. Speak each sample after playback finishes.
   - “Xin chào. Tôi tên là Minh, hãy nhớ tên của tôi.”
   - “Tôi thích màu xanh. Bạn hãy nhớ màu yêu thích của tôi.”
   - “Bạn có thể nhắc lại tên tôi và màu tôi thích không?”
5. Verify the third reply uses facts from the first two turns. Hang up and open the new AI conversation. Play the recording, check the three live turns, and expand their diagnostics. The separate Call History entry contains the automatic post-call transcript.
6. Place an ordinary 1001-to-1002 call to demonstrate that the human route still works.

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
curl.exe --fail http://127.0.0.1:18080/api/agent/status
start "" http://127.0.0.1:18080/
```

For troubleshooting, start with the stage and error in Diagnostics. If there is a greeting with no reply, check the AudioSocket input, VAD, normalization, and STT events first. The [diagnostics guide](AUDIO_PIPELINE_DIAGNOSTICS.md) describes what each observation proves. [Acceptance evidence](V03_ACCEPTANCE.md) distinguishes generated SIP speech, real inference, and the prospective human softphone demo.
