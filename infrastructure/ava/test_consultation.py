"""Offline orchestration tests. No live inference or MCP requests."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

from src import consultation, grounding, voice_agent, voice_events
from test_grounding import COURSE, roadmap, tuition


def llm_result(content=None, calls=None):
    message = {"content": content, "reasoning_content": "private inference deliberation"}
    if calls is not None:
        message["tool_calls"] = calls
    return json.dumps({"choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": message}]}).encode(), "", 200, 0.01


def invocation(number, name=grounding.ACADEMY_MATCH, args=None):
    return {"id": f"call_{number}", "type": "function", "function": {
        "name": name, "arguments": json.dumps(args or {"goal_or_interest": "làm bánh"})}}


def knowledge(text, course=COURSE):
    return {"status": "ok", "course_name": course, "aspect": "giáo trình", "spoken_content": text,
            "attribution": {"source": "KB Leaf RAG fixture", "verified": True}}


def excerpt(sentence=1):
    return llm_result(calls=[invocation(1, "aau_select_course_excerpt", {"sentence": sentence})])


def manifest(*tools):
    return {"tools": [{"name": name} for name in tools], "max_calls": 3}


TOPIC = "pha chế"
CITY = "Đà Nẵng"
FIRST = "Pha chế chuyên nghiệp"
SECOND = "Cà phê căn bản"


def discovery(topic=TOPIC, city="", available=False):
    return [{"status": "ok", "topic": topic, "city": city,
             "recommended_course": FIRST,
             "candidates": [{"course": FIRST, "group_code": "PC"}, {"course": SECOND, "group_code": "CF"}],
             "regional_feasibility": [{"status": "ok", "course": FIRST, "group_code": "PC",
                                       "declared_in_city": available, "has_local_intake": True,
                                       "classes": [{"schedule": "Lớp khai giảng ngày 7"}]}]}]


class ConsultationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.adapter = AsyncMock()
        self.call_id = "aau-test"
        self.addCleanup(voice_events.calls.pop, self.call_id, None)
        voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
        self.manifest = {"tools": [{"name": "aau_match_academy_by_goal", "description": "Public lookup", "parameters": {"type": "object"}}], "max_calls": 2}

    async def answer(self, text=f"Tôi cần tư vấn về {COURSE}."):
        return await consultation.answer(self.adapter, self.call_id, "fixture-model",
                                         [{"role": "system", "content": "old"},{"role": "user", "content": text}], text,
                                         voice_agent.parse_json, voice_agent.final_content, lambda _: False)

    def delivered(self, reason="end-of-stream"):
        call = voice_events.calls[self.call_id]
        call.expected_samples = 800
        call.started = time.monotonic()
        call.playback_turn = call.turn
        voice_events.playback_end(self.call_id, reason)
        call.turn += 1

    def assert_tool_turns(self, gateway, expected):
        self.assertEqual([request.args[3] for request in gateway.await_args_list if request.args[1] == "POST"], [
            {"call_id": self.call_id, "turn": turn, "name": name, "arguments": args}
            for turn, name, args in expected
        ])

    async def test_named_discovery_preserves_canonical_identity_for_implicit_facts(self):
        course, other = "Thiết kế Không gian", "Thiết kế Sân vườn"
        topic = "thiết kế"
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": topic})])]
        tools = manifest(grounding.DISCOVERY, grounding.TUITION, grounding.ROADMAP)
        catalog = {"status": "ok", "topic": topic, "recommended_course": other, "candidates": [
            {"course": other, "group_code": "SV"},
            {"course": course, "course_code": "KG01", "group_code": "KG"},
        ]}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": catalog}, tools, {"content": tuition(course)}, tools, {"content": roadmap(course)},
        ]) as gateway:
            found = await self.answer(f"Tôi quan tâm khóa {course}.")
            self.delivered()
            state = voice_events.calls[self.call_id].consultation_context
            self.assertEqual((state.program, state.program_code, state.group_code, state.discovery_topic),
                             (course, "KG01", "KG", topic))
            self.assertNotIn("?", found)
            await self.answer("Học phí bao nhiêu ạ?")
            self.delivered()
            await self.answer("Lộ trình thì sao?")
            self.delivered()
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": topic}),
                                         (2, grounding.TUITION, {"course_code": "KG01"}),
                                         (3, grounding.ROADMAP, {"course_name_or_code": "KG01"})])

    async def test_academy_selection_looks_up_the_chosen_program_and_checks_meaning(self):
        course, other = "Thiết kế Hình ảnh", "Nhiếp ảnh Sản phẩm"
        content = "Học viên xây dựng bảng màu và sắp xếp bố cục cho bộ nhận diện."
        self.adapter.post.side_effect = [llm_result(calls=[invocation(
            1, grounding.ACADEMY_MATCH, {"goal_or_interest": "thiết kế"})]), excerpt()]
        academy = {"status": "ok", "matched_academy": {"name": "Học viện Sáng tạo", "is_active": True},
                   "featured_programs": [{"name": other, "code": "NA"}, {"name": course, "code": "HA"}]}
        tools = manifest(grounding.ACADEMY_MATCH, grounding.COURSE_KNOWLEDGE)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": academy}, tools, {"content": knowledge(content, course)},
        ]) as gateway:
            self.assertIn(course, await self.answer("Tôi muốn học thiết kế."))
            self.delivered()
            self.assertEqual(await self.answer("Khóa thứ hai ạ"), content)
            self.delivered()
        self.assert_tool_turns(gateway, [(1, grounding.ACADEMY_MATCH, {"goal_or_interest": "thiết kế"}),
                                         (2, grounding.COURSE_KNOWLEDGE, {"course_code": "HA", "aspect": "giáo trình"})])

    async def test_missing_curriculum_tries_exact_roadmap_and_keeps_identity(self):
        course = "Kỹ thuật Vườn ươm"
        generic = "Chương trình đào tạo thực hành chuyên sâu theo tiêu chuẩn nghề nghiệp."
        topic = "vườn ươm"
        self.adapter.post.side_effect = [
            llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": topic})]),
            llm_result(calls=[invocation(1, grounding.COURSE_KNOWLEDGE, {"course_name": course, "aspect": "giáo trình"})]),
            excerpt(0),
        ]
        catalog = {"status": "ok", "topic": topic, "candidates": [{"course": course, "group_code": "VU"}]}
        stages = [{"stage_order": 1, "stage_name": "Nhân giống"}, {"stage_order": 2, "stage_name": "Chăm cây con"}]
        tools = manifest(grounding.DISCOVERY, grounding.COURSE_KNOWLEDGE, grounding.ROADMAP)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": catalog}, tools, {"content": knowledge(generic, course)},
            {"content": {**roadmap(course), "group_code": "VU", "roadmap_stages": stages}},
        ]) as gateway:
            await self.answer(f"Tôi quan tâm khóa {course}.")
            self.delivered()
            reply = await self.answer("Giáo trình gồm những gì?")
            self.delivered()
            self.assertIn("Nhân giống", reply)
            self.assertIn("chưa xác minh được giáo trình", reply)
            self.assertNotIn(generic, reply)
            self.assertNotIn("?", reply)
            self.assertNotIn("?", await self.answer("Vâng"))
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": topic}),
                                         (2, grounding.COURSE_KNOWLEDGE, {"group_code": "VU", "aspect": "giáo trình"}),
                                         (2, grounding.ROADMAP, {"course_name_or_code": "VU"})])

    async def test_explicit_program_switch_uses_only_the_new_catalog_identity(self):
        old, new = "Chế tác Gốm", "Điêu khắc Gỗ"
        topic = "thủ công"
        self.adapter.post.side_effect = [
            llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": topic})]),
            llm_result(calls=[invocation(2, grounding.ROADMAP, {"course_name_or_code": "GO01"})]),
        ]
        catalog = {"status": "ok", "topic": topic, "candidates": [
            {"course": old, "course_code": "GM01"}, {"course": new, "course_code": "GO01"}]}
        tools = manifest(grounding.DISCOVERY, grounding.TUITION, grounding.ROADMAP)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": catalog}, tools, {"content": tuition(new)}, tools, {"content": roadmap(new)},
        ]) as gateway:
            await self.answer(f"Về {topic}, tôi tìm khóa {old}.")
            self.delivered()
            await self.answer(f"Đổi sang khóa {new}, học phí bao nhiêu?")
            self.delivered()
            await self.answer("Chương trình chia ra sao?")
            self.delivered()
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": topic}),
                                         (2, grounding.TUITION, {"course_code": "GO01"}),
                                         (3, grounding.ROADMAP, {"course_name_or_code": "GO01"})])

    async def test_generic_employment_goal_does_not_select_an_academy(self):
        for text in ("Muốn học để đi làm", "Học đi làm", "Tôi muốn học để đi làm thì nên học gì?"):
            with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway:
                spoken = await self.answer(text)
                self.assertIn("lĩnh vực", spoken)
                gateway.assert_not_awaited()
        self.adapter.post.assert_not_awaited()
        state = voice_events.calls[self.call_id].consultation_context
        self.assertEqual(state.career_goal, "đi làm")
        self.assertEqual(state.topic, "")

    async def test_delivered_offer_can_be_confirmed_and_location_keeps_the_selection(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(topic=TOPIC, city=CITY, courses=(FIRST, SECOND))
        self.adapter.post.return_value = excerpt()
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery(city=CITY, available=True)},
            manifest(grounding.COURSE_KNOWLEDGE), {"content": {**knowledge("Khóa gồm kỹ thuật chiết xuất và pha chế.", FIRST),
                                                            "aspect": "giáo trình"}},
            manifest(grounding.DISCOVERY), {},
        ]) as gateway:
            await self.answer("Học ở đâu ạ?")
            self.delivered()
            self.assertEqual(call.consultation_context.offer, FIRST)
            reply = await self.answer("Có")
            self.delivered()
            self.assertIn("chiết xuất", reply)
            self.assertEqual(call.consultation_context.program, FIRST)
            await self.answer("Học ở Hồ Chí Minh")
            self.assertEqual(call.consultation_context.program, FIRST)
            self.assertEqual(call.consultation_context.city, "Hồ Chí Minh")
            self.assertEqual(gateway.await_args.args[3]["arguments"]["city"], "Hồ Chí Minh")

    async def test_duration_and_tuition_use_the_selected_program(self):
        voice_events.calls[self.call_id].consultation_context = consultation.ConsultationContext(program=COURSE)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.COURSE_KNOWLEDGE, grounding.TUITION),
            {"content": tuition()}, {"content": {**knowledge("Thời gian học: 6 tháng."), "aspect": "thời gian học"}},
        ]) as gateway:
            reply = await self.answer("Thời gian học và học phí")
        self.assertIn("6 tháng", reply)
        self.assertIn("36 triệu", reply)
        self.assertTrue(all(request.args[3]["arguments"]["course_name"] == COURSE
                            for request in gateway.await_args_list[1:]))
        self.adapter.post.assert_not_awaited()

    def test_ordinal_reference_uses_only_the_spoken_option_order(self):
        state = consultation.ConsultationContext(
            courses=(FIRST, SECOND, "Một khóa khác"), question="program",
            offered_options=(SECOND, FIRST), candidate_codes=((FIRST, "PC"), (SECOND, "CF")))
        state, selected = consultation.caller_context(state, "Khóa thứ hai ạ")
        self.assertEqual((selected, state.program_code), (FIRST, "PC"))

    async def test_selected_group_code_and_review_status_survive_followup(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(
            courses=(FIRST, SECOND), question="program", offered_options=(FIRST, SECOND),
            candidate_groups=((FIRST, "PC"),), fact_intent=(grounding.TUITION,))
        review = {**tuition(FIRST), "pricing_type": "needs_crm_review",
                  "primary_fee_spoken": "đóng theo từng chặng, chặng đầu 36 triệu đồng"}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.TUITION), {"content": review}, manifest(grounding.TUITION),
        ]) as gateway:
            first = await self.answer("Pha che chuyen nghiep")
            self.delivered()
            repeat = await self.answer("Học phí?")
        self.assertEqual(gateway.await_args_list[1].args[3]["arguments"], {"group_code": "PC"})
        self.assertEqual(call.consultation_context.program, FIRST)
        self.assertIn("đối chiếu", first)
        self.assertIn("lần tra trước", repeat)
        self.assertNotIn("36 triệu", first + repeat)
        self.assertEqual(gateway.await_count, 3)

    async def test_size_failure_is_diagnosed_and_program_is_retained(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=FIRST, program_code="PC")
        with patch.object(voice_events, "emit") as emit, patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.ROADMAP), {"failure": "response_limit"},
        ]) as gateway:
            reply = await self.answer("Lộ trình học")
        self.assertIn("quá lớn", reply)
        self.assertEqual(emit.call_args.kwargs["code"], "response_limit")
        self.assertEqual(gateway.await_args.args[3]["arguments"], {"course_name_or_code": "PC"})
        self.assertEqual(call.consultation_context.program, FIRST)

    async def test_non_thinking_passes_native_template_flag_without_changing_tool_schema(self):
        tools = [{"type": "function", "function": {"name": grounding.DISCOVERY}}]
        with patch.dict("os.environ", {"AVA_LLM_NON_THINKING": "true"}):
            await consultation.inference(self.adapter, self.call_id, "fixture", [], tools=tools, tool_choice="auto")
            await consultation.inference(self.adapter, self.call_id, "fixture", [])
        for call in self.adapter.post.await_args_list:
            self.assertEqual(call.kwargs["json"]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(self.adapter.post.await_args_list[0].kwargs["json"]["tools"], tools)

    async def test_discovery_city_and_ambiguous_follow_up_share_context_in_both_modes(self):
        for dialog in (None, object()):
            with self.subTest(barge_in=dialog is not None):
                call = voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1, dialog=dialog)
                self.adapter.reset_mock()
                self.adapter.post.side_effect = [
                    llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": TOPIC})]),
                    llm_result(calls=[invocation(2, grounding.DISCOVERY, {"topic": CITY})]),
                ]
                tools = manifest(grounding.DISCOVERY, grounding.TUITION, grounding.ROADMAP)
                with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
                    tools, {"content": discovery()}, tools, {"content": discovery(city=CITY, available=True)}, tools,
                ]) as gateway:
                    options = await self.answer(f"Tôi muốn học {TOPIC}.")
                    self.delivered()
                    location = await self.answer(f"Em ở {CITY} thì có thể học ở đâu?")
                    self.delivered()
                    follow_up = await self.answer("Học phí và lộ trình học của mình như thế nào?")
                self.assertIn(FIRST, options)
                self.assertIn(SECOND, options)
                self.assertIn(CITY, location)
                self.assertNotIn("khai giảng", location)
                self.assertEqual(gateway.await_args_list[3].args[3]["arguments"], {"topic": TOPIC, "city": CITY})
                self.assertIn(FIRST, follow_up)
                self.assertIn(SECOND, follow_up)
                self.assertEqual(call.consultation_context.program, "")
                self.assertEqual(gateway.await_args.args[1], "GET")
                self.assertEqual(self.adapter.post.await_count, 1)

    async def test_exact_identity_reused_then_superseded_by_an_explicit_program(self):
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.TUITION), {"content": tuition(FIRST)},
            manifest(grounding.TUITION, grounding.ROADMAP), {"content": roadmap(FIRST)}, {"content": tuition(FIRST)},
            manifest(grounding.TUITION), {"content": tuition(FIRST)},
        ]) as gateway:
            first = await self.answer(f"Học phí khóa {FIRST} bao nhiêu?")
            self.delivered()
            followup = await self.answer("Thế học phí và lộ trình như thế nào?")
            self.delivered()
            changed = await self.answer(f"Học phí khóa {SECOND} bao nhiêu?")
        self.assertIn(FIRST, first)
        self.assertIn(FIRST, followup)
        self.assertEqual(gateway.await_args_list[3].args[3]["arguments"], {"course_name_or_code": FIRST})
        self.assertEqual(gateway.await_args.args[3]["arguments"], {"course_name": SECOND})
        self.assertNotIn("triệu", changed)
        self.assertEqual(voice_events.calls[self.call_id].consultation_context.program, "")
        self.adapter.post.assert_not_awaited()

    def test_explicit_correction_can_name_the_old_and_new_candidates(self):
        context = consultation.ConsultationContext(topic=TOPIC, courses=(FIRST, SECOND), program=FIRST)
        state, requested = consultation.caller_context(context, f"Không phải khóa {FIRST}, ý em là khóa {SECOND}.")
        self.assertEqual(requested, SECOND)
        self.assertEqual(state.program, SECOND)

    async def test_exact_price_and_roadmap_overlap_and_both_cancel_on_hangup(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=COURSE)
        entered = asyncio.Event()
        pending = set()

        async def wait_for_call(_, method, path, payload=None):
            if method == "GET":
                return manifest(grounding.TUITION, grounding.ROADMAP)
            pending.add(payload["name"])
            if len(pending) == 2:
                entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                pending.remove(payload["name"])

        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=wait_for_call):
            task = asyncio.create_task(self.answer("Học phí và lộ trình như thế nào?"))
            await asyncio.wait_for(entered.wait(), 1)
            voice_events.end(self.call_id)
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(pending, set())
        self.assertIsNone(call.consultation_pending)

    async def test_fresh_discovery_reuse_is_bound_to_scope_and_expiry(self):
        call = voice_events.calls[self.call_id]
        future = time.time_ns() // 1_000_000 + 30_000
        fresh = consultation.DiscoverySnapshot(TOPIC, CITY, (FIRST, SECOND), (FIRST,), future)
        for scope, wanted_calls in ((CITY, 1), ("Huế", 2)):
            call.consultation_context = consultation.ConsultationContext(
                topic=TOPIC, city=CITY, courses=(FIRST, SECOND), discovery=fresh)
            with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
                manifest(grounding.DISCOVERY), {"content": discovery(city=scope, available=True)},
            ]) as gateway:
                reply = await self.answer(f"Tôi ở {scope} thì có thể học ở đâu?")
            self.assertEqual(gateway.await_count, wanted_calls)
            self.assertIn(scope, reply)
        expired = consultation.DiscoverySnapshot(TOPIC, CITY, (FIRST,), (FIRST,), future-60_000)
        call.consultation_context = consultation.ConsultationContext(
            topic=TOPIC, city=CITY, courses=(FIRST,), discovery=expired)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery(city=CITY, available=False)},
        ]) as gateway:
            reply = await self.answer("Học ở đâu ạ?")
        self.assertEqual(gateway.await_count, 2)
        self.assertIn("chưa xác minh", reply)
        self.adapter.post.assert_not_awaited()

    async def test_unverified_location_omits_class_inventory(self):
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": TOPIC})])]
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(topic=TOPIC, courses=(FIRST,))
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery(city=CITY, available=False)},
        ]):
            reply = await self.answer(f"Tôi ở {CITY} thì có thể học ở đâu?")
        self.assertIn("chưa xác minh", reply)
        self.assertIn(TOPIC, reply)
        self.assertNotIn("ngày 7", reply)

    async def test_empty_structural_result_can_lead_to_playbook_guidance(self):
        self.adapter.post.side_effect = [
            llm_result(calls=[invocation(1, grounding.STRUCTURAL_KNOWLEDGE, {"topic": "credential_framework"})]),
            llm_result(calls=[invocation(2, grounding.PLAYBOOKS, {"situation": "orientation", "query": "chứng chỉ"})]),
            llm_result("Bạn cần chứng chỉ để đi làm hay để học tiếp?"),
        ]
        # A playbook can suggest a clarification, while credential claims still need public evidence.
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.STRUCTURAL_KNOWLEDGE, grounding.PLAYBOOKS), {},
            {"content": [{"status": "ok", "playbooks": [{"content": "Hỏi người học về mục đích sử dụng chứng chỉ."}]}]},
        ]) as gateway:
            reply = await self.answer("Chứng chỉ của trường được cấp thế nào?")
        self.assertEqual(reply, "Bạn cần chứng chỉ để đi làm hay để học tiếp?")
        self.assertEqual([call.args[3]["name"] for call in gateway.await_args_list[1:]],
                         [grounding.STRUCTURAL_KNOWLEDGE, grounding.PLAYBOOKS])

    async def test_cancelled_or_undelivered_reference_cannot_publish_candidates(self):
        call = voice_events.calls[self.call_id]
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": TOPIC})])]

        async def late_gateway(_, method, path, payload=None):
            if method == "GET":
                return manifest(grounding.DISCOVERY)
            call.generation += 1
            return {"content": discovery()}

        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=late_gateway):
            with self.assertRaises(asyncio.CancelledError):
                await self.answer(f"Tôi muốn học {TOPIC}.")
        self.assertIsNone(call.consultation_pending)
        self.assertEqual(call.consultation_context.courses, ())
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": TOPIC})])]
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery()},
        ]):
            await self.answer(f"Tôi muốn học {TOPIC}.")
            self.delivered("interrupted")
        self.assertIsNone(call.consultation_pending)
        self.assertEqual(call.consultation_context.courses, ())

    async def test_general_greeting_skips_model_and_gateway(self):
        with patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway:
            self.assertEqual(await self.answer("Xin chào."), consultation.GREETING)
            gateway.assert_not_awaited()
            self.adapter.post.assert_not_awaited()

    async def test_program_correction_during_barge_in_only_queries_the_new_identity(self):
        voice_events.calls[self.call_id].interruption_turn = 1
        text = "Khoan, ý em là khóa " + COURSE + "."
        messages = [{"role": "system", "content": "policy"},
                    {"role": "user", "content": "Học phí khóa Nghiệp vụ Bếp Trưởng bao nhiêu?"},
                    {"role": "user", "content": text}]
        manifest = {"tools": [{"name": "aau_lookup_tuition"}], "max_calls": 1}
        with patch.object(consultation, "gateway_request", side_effect=[
            manifest, {"content": tuition("Nghiệp vụ Bếp Trưởng")},
        ]) as gateway, patch.object(voice_events, "emit"):
            result = await consultation.answer(self.adapter, self.call_id, "fixture-model", messages, text,
                                               voice_agent.parse_json, voice_agent.final_content, lambda _: False)
            self.assertEqual(gateway.await_args.args[3]["arguments"], {"course_name": COURSE})
            self.assertIn("thuộc khóa khác", result)

    async def test_results_match_assistant_tool_ids_and_duplicate_lookup_is_reused(self):
        args = {"topic": "credential_framework"}
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.STRUCTURAL_KNOWLEDGE, args),
                                                         invocation(2, grounding.STRUCTURAL_KNOWLEDGE, args)]),
                                         llm_result("Anh chị muốn tìm hiểu loại văn bằng nào?")]
        with patch.object(consultation, "gateway_request", side_effect=[
                manifest(grounding.STRUCTURAL_KNOWLEDGE),
                {"content": {"status": "ok", "summary": "Có các hình thức công nhận kết quả học tập."}},
        ]) as gateway, \
                patch.object(voice_events, "emit") as emit:
            text = await self.answer()
        self.assertEqual(text, "Anh chị muốn tìm hiểu loại văn bằng nào?")
        self.assertEqual(gateway.await_count, 2)
        self.assertEqual(emit.call_args.kwargs["grounding"], "reference_only")
        final_messages = self.adapter.post.await_args.kwargs["json"]["messages"]
        self.assertEqual([msg["tool_call_id"] for msg in final_messages[-2:]], ["call_1", "call_2"])
        self.assertNotIn("private inference", json.dumps(final_messages))

    async def test_tool_errors_and_privilege_expansion_use_fallback(self):
        for tool in ("aau_match_academy_by_goal", "aau_inspect_turn_debug"):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(1, tool)])]
            with patch.object(consultation, "gateway_request", side_effect=[self.manifest, {}]) as gateway, \
                    patch.object(voice_events, "emit"):
                self.assertEqual(await self.answer("Tôi muốn tìm hiểu về làm bánh."), consultation.SAFE_FALLBACK)
                self.assertEqual(gateway.await_count, 2 if tool.startswith("aau_match") else 1)

    async def test_multiple_tool_calls_are_bounded_and_json_never_spoken(self):
        with patch.object(consultation, "gateway_request", side_effect=[self.manifest]) as gateway, patch.object(voice_events, "emit"):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(n) for n in range(6)])]
            self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)
            self.assertEqual(gateway.await_count, 1)
        for unsafe in ('{"secret":"raw"}', 'Tôi đã dùng aau_lookup_tuition.'):
            with (
                patch.object(consultation, "gateway_request", side_effect=[
                    manifest(grounding.COURSE_KNOWLEDGE), {"content": knowledge("Kỹ thuật làm bánh")},
                ]),
                patch.object(voice_events, "emit"),
            ):
                self.adapter.reset_mock()
                self.adapter.post.side_effect = [llm_result(calls=[invocation(
                    1, grounding.COURSE_KNOWLEDGE, {"course_name": COURSE})]), excerpt(unsafe)]
                self.assertIn("chưa xác minh", await self.answer())
                self.assertEqual(self.adapter.post.await_count, 2)

    async def test_hangup_cancels_pending_gateway_call(self):
        started = asyncio.Event()
        async def request(_, method, *args):
            if method == "GET":
                return self.manifest
            started.set()
            await asyncio.sleep(10)

        self.adapter.post.side_effect = [llm_result(calls=[invocation(1)])]
        with patch.object(consultation, "gateway_request", side_effect=request), patch.object(voice_events, "emit"):
            task = asyncio.create_task(self.answer("Tôi muốn tìm hiểu về làm bánh."))
            await asyncio.wait_for(started.wait(), 1)
            voice_events.end(self.call_id)
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertNotIn(self.call_id, voice_events.calls)
        voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
        with patch.object(consultation, "gateway_request", return_value={}), patch.object(voice_events, "emit"):
            self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)

    async def test_parallel_calls_do_not_share_results_or_ids(self):
        other_id = "second-call"
        voice_events.calls[other_id] = voice_events.Call("1003", turn=1)
        self.addCleanup(voice_events.calls.pop, other_id, None)
        records = []

        async def gateway(_, method, path, payload=None):
            if method == "GET":
                return manifest(grounding.COURSE_KNOWLEDGE)
            records.append((payload["call_id"], payload["turn"]))
            await asyncio.sleep(0)
            return {"content": knowledge("Bánh Âu" if payload["call_id"] == self.call_id else "Bánh mì")}

        async def ask(call_id):
            provider = AsyncMock()
            provider.post.side_effect = [llm_result(calls=[invocation(
                1, grounding.COURSE_KNOWLEDGE, {"course_name": COURSE})]), excerpt()]
            answer = await consultation.answer(provider, call_id, "fixture", [{"role": "system", "content": "old"}],
                                               f"Tư vấn khóa {COURSE}", voice_agent.parse_json, voice_agent.final_content, lambda _: False)
            self.assertEqual(provider.post.await_count, 2)
            return answer

        with patch.object(consultation, "gateway_request", side_effect=gateway), patch.object(voice_events, "emit"):
            result = await asyncio.gather(ask(self.call_id), ask(other_id))
        self.assertEqual(result, ["Bánh Âu", "Bánh mì"])
        self.assertCountEqual(records, [(self.call_id, 1), (other_id, 1)])

    async def test_exact_course_bypasses_model_and_renders_both_facts(self):
        caller = f"Học phí và lộ trình của khóa {COURSE}?"
        manifest = {"tools": [{"name": "aau_lookup_tuition"}, {"name": "aau_get_program_roadmap_and_levels"}], "max_calls": 2}
        # Even if a model would reuse the right amount for a different course, it does not render these facts.
        self.adapter.post.return_value = llm_result("Khóa B có học phí 36000000 đồng.")
        with (
            patch.object(consultation, "gateway_request", side_effect=[
                manifest, {"content": roadmap()}, {"content": tuition()},
            ]) as gateway,
            patch.object(voice_events, "emit") as emit,
        ):
            spoken = await self.answer(caller)
        self.assertIn(COURSE, spoken)
        self.assertIn("36 triệu", spoken)
        self.assertIn("Bánh Âu cơ bản", spoken)
        self.assertNotIn("Khóa B", spoken)
        self.assertEqual(gateway.await_args_list[1].args[-1]["arguments"], {"course_name_or_code": COURSE})
        self.assertEqual(gateway.await_args_list[2].args[-1]["arguments"], {"course_name": COURSE})
        self.adapter.post.assert_not_awaited()
        self.assertEqual(emit.call_args.kwargs["grounding"], "structured_program_fields")

    async def test_negative_or_unassociated_tuition_remains_unverified(self):
        caller = f"Học phí của khóa {COURSE}?"
        manifest = {"tools": [{"name": "aau_lookup_tuition"}], "max_calls": 2}
        for invalid in ({"message": f"Không tìm thấy {COURSE}"}, tuition("Nghiệp vụ Bếp Trưởng"),
                        {"query": COURSE}, None):
            with (
                patch.object(consultation, "gateway_request", side_effect=[manifest, {"content": invalid}]),
                patch.object(voice_events, "emit") as emit,
            ):
                self.assertNotIn("triệu", await self.answer(caller))
                self.assertEqual(emit.call_args.kwargs["grounding"], "none")
                self.adapter.post.assert_not_awaited()

    async def test_general_reference_cannot_promote_numeric_or_tuition_claims(self):
        for proposed in ("Khóa B có học phí 5000000 đồng.", "Khóa B có phí năm triệu đồng."):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(
                1, grounding.COURSE_KNOWLEDGE, {"course_name": COURSE})]), excerpt(proposed)]
            with (
                patch.object(consultation, "gateway_request", side_effect=[
                    manifest(grounding.COURSE_KNOWLEDGE), {"content": knowledge("Kỹ thuật làm bánh")},
                ]),
                patch.object(voice_events, "emit") as emit,
            ):
                self.assertIn("chưa xác minh", await self.answer())
                self.assertEqual(emit.call_args.kwargs["grounding"], "none")

    async def test_unsupported_operational_facts_and_unassociated_admissions_skip_tools(self):
        with (
            patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway,
            patch.object(voice_events, "emit") as emit,
        ):
            for question in ("Khuyến mãi là gì?", "Học phí chi nhánh bao nhiêu?", "Còn mấy chỗ?",
                             "Khi nào khai giảng khóa này?"):
                spoken = await self.answer(question)
                self.assertRegex(spoken, "chưa")
                self.assertEqual(emit.call_args.kwargs["grounding"], "none")
            gateway.assert_not_awaited()
        self.adapter.post.assert_not_awaited()

    async def test_disabled_mode_keeps_existing_llm_behavior(self):
        adapter = voice_agent.GPUStackLLM("gpustack_llm", {})
        adapter.post = AsyncMock(return_value=llm_result("Xin chào, tôi có thể giúp gì?"))
        with (
            patch.dict("os.environ", {"AAU_MCP_ENABLED": "false", "LLM_BASE_URL": "http://fixture.invalid"}),
            patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway,
            patch.object(voice_events, "emit"),
        ):
            text = await adapter.generate(self.call_id, "Xin chào", {}, {})
            gateway.assert_not_awaited()
        self.assertEqual(text, "Xin chào, tôi có thể giúp gì?")

if __name__ == "__main__":
    unittest.main()
