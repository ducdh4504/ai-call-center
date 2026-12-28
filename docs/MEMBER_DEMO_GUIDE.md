# Member demo guide

Start with the [device-free Demo Lab](DEMO_LAB.md). Run **Ba lượt ghi nhớ** and show the caller transcript, response, recording and turn timings. Then run the automated two-endpoint SIP test and compare the received speech counts for both legs. In **Settings**, use the reachability and inference controls separately.

## v0.4.0 AAU consultation

Enable AAU mode with the [configuration steps](MCP_CONFIGURATION.md). In **Settings**, refresh discovery and verify the public academy lookup before dialing. Use **Demo Lab → Custom** for a device-free run, or dial **7000** from a human extension for manual acceptance.

| Turn | Vietnamese caller input | Check |
| --- | --- | --- |
| Academy recommendation | Tôi muốn học làm bánh để mở tiệm. Học viện nào phù hợp? | A verified academy lookup, spoken in short Vietnamese |
| Program and roadmap | Lộ trình Nghiệp vụ Bếp Bánh có những cấp độ nào? | A roadmap tool and a reply that follows the returned program |
| Standard tuition | Học phí chuẩn của chương trình đó là bao nhiêu? | Canonical tuition or an explicit request to clarify the program |
| Unsupported operational facts | Hiện có khuyến mãi và còn bao nhiêu chỗ không? | Clear statement that current offers and seats cannot be confirmed |

Use only public, synthetic questions. After hangup, open the AI conversation and expand diagnostics. Review the tool names, field names, timing and verification indicators. Play the finalized recording, try the conversation export, and save an operator assessment for the call or a turn. The separate Call History entry retains the post-call transcription.

## Human-operated follow-up

1. From Windows CMD, start the existing Compose project with the optional AVA profile. Confirm the app, Asterisk, and AVA containers are healthy.
2. Open the dashboard and check engine liveness, ARI connection, AudioSocket listening and conversation readiness. Confirm the model names.
3. Assign each participant a distinct extension from **1001–1008**. In MicroSIP, set **SIP server** and **Domain** to `172.18.144.53:15060` for the current LAN setup, or use the Windows host address and port already configured in `.env`. Use UDP and enter the assigned number as both the username and login. Enter the corresponding local `SIP_<extension>_PASSWORD` privately. Use PCMU or PCMA and leave outbound proxy, STUN, and ICE unset.
4. Dial **7000** and listen for the Vietnamese greeting. Speak each sample after playback finishes.
   - “Xin chào. Tôi tên là Minh, hãy nhớ tên của tôi.”
   - “Tôi thích màu xanh. Bạn hãy nhớ màu yêu thích của tôi.”
   - “Bạn có thể nhắc lại tên tôi và màu tôi thích không?”
5. Verify the third reply uses facts from the first two turns. Hang up and open the new AI conversation. Play the recording, check the three live turns, and expand their diagnostics. The separate Call History entry contains the automatic post-call transcript.
6. Call **1003** from **1001**, exchange speech, hang up, and repeat from **1003** to **1001**. In **Call History**, select **Human-to-Human** and filter on those caller and callee numbers. Check each recording and post-call transcript. For the 7000 test, select **Human-to-AI** and inspect the conversation, diagnostics, and export.
7. From a registered human account, dial **9101**, **9102**, or **1009** to confirm the call is rejected. Run the existing synthetic scenarios from **Demo Lab**.

```cmd
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait asterisk app ava
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
docker compose exec -T asterisk asterisk -rx "pjsip show endpoints"
docker compose exec -T asterisk asterisk -rx "pjsip show contacts"
docker compose exec -T asterisk asterisk -rx "dialplan show from-human"
curl.exe --fail http://127.0.0.1:18080/api/agent/status
curl.exe --fail http://127.0.0.1:18080/api/lab/status
start "" http://127.0.0.1:18080/
```

For troubleshooting, start with the stage and error in Diagnostics. If there is a greeting with no reply, check the AudioSocket input, VAD, normalization, and STT events first. The [diagnostics guide](AUDIO_PIPELINE_DIAGNOSTICS.md) describes what each observation proves. [Acceptance evidence](V03_ACCEPTANCE.md) distinguishes generated SIP speech, real inference, and the prospective human softphone demo.
