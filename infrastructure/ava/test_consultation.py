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


def legacy_passages(text, course=COURSE):
    return knowledge(f"{text} Học viên thực hành chuyên sâu.", course)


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
            tools, {"content": academy}, tools, {"content": legacy_passages(content, course)},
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
        for text in ("Muốn học để đi làm", "Học đi làm", "Tôi muốn học để đi làm thì nên học gì?",
                     "Tôi muốn học một nghề để đi làm.", "Tôi muốn học một cái nghề.",
                     "Tôi muốn học nghề nào dễ xin việc.", "Tôi muốn học để kiếm sống.",
                     "Tôi chưa biết nên học nghề gì.", "Tôi muốn học để mở tiệm.", "Tôi muốn học để kinh doanh."):
            voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
            with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway:
                spoken = await self.answer(text)
                self.assertIn("lĩnh vực", spoken)
                gateway.assert_not_awaited()
                state = voice_events.calls[self.call_id].consultation_context
                self.assertFalse(state.topic)
                if "đi làm" in text:
                    self.assertEqual(state.career_goal, "đi làm")
        self.adapter.post.assert_not_awaited()

    async def test_generic_goal_then_concrete_domain_after_broad_discovery_question(self):
        cooking = {"status": "ok", "topic": "nấu ăn", "candidates": [{"course": "Nghiệp vụ Bếp Trưởng"}]}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": cooking},
        ]) as gateway:
            self.assertIn("lĩnh vực", await self.answer("Bên mình hiện có những khóa học nào?"))
            self.delivered()
            self.assertIn("lĩnh vực", await self.answer("Tôi muốn học một nghề để đi làm."))
            self.delivered()
            reply = await self.answer("Tôi thích lĩnh vực nấu ăn, bên mình có khóa nào phù hợp không?")
        self.assertIn("Nghiệp vụ Bếp Trưởng", reply)
        self.assert_tool_turns(gateway, [(3, grounding.DISCOVERY, {"topic": "nấu ăn"})])
        self.adapter.post.assert_not_awaited()

    async def test_unnamed_program_change_cannot_query_the_old_program(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=FIRST, requested_program=FIRST,
                                                                    program_code="PC", group_code="PCA")
        self.adapter.post.return_value = llm_result(calls=[
            invocation(1, grounding.TUITION, {"course_code": "PC"}),
        ])
        with patch.object(voice_events, "emit"), patch.object(
                consultation, "gateway_request", return_value=manifest(grounding.TUITION, grounding.DISCOVERY)) as gateway:
            await self.answer("Thế còn khóa khác?")
            self.delivered()
        self.assert_tool_turns(gateway, [])
        self.assertFalse(call.consultation_context.program or call.consultation_context.requested_program)
        self.assertFalse(call.consultation_context.program_code or call.consultation_context.group_code)

    async def test_current_turn_scope_cannot_inherit_a_verified_code_for_a_new_subject(self):
        old = "Nghiệp vụ Bếp Trưởng"
        cases = (
            ("Học phí Nghiệp vụ Bartender chuyên nghiệp bao nhiêu?", grounding.TUITION, "unresolved"),
            ("Bartender chuyên nghiệp học bao lâu?", grounding.COURSE_KNOWLEDGE, "unresolved"),
            ("Còn Bánh kinh doanh thì học phí thế nào?", grounding.TUITION, "unresolved"),
            ("Bartender học những gì?", None, "unresolved"),
            ("Học phí Nghề phục chế đồng hồ bao nhiêu?", grounding.TUITION, "unresolved"),
            ("Học phí của khóa khác thì sao?", grounding.TUITION, "ambiguous"),
            ("So sánh học phí hai chương trình.", grounding.TUITION, "comparison"),
            ("Không phải khóa này, tôi hỏi khóa khác.", None, "ambiguous"),
            ("Nghiệp vụ Bếp Trưởng Bếp Á học phí?", grounding.TUITION, "unresolved"),
        )
        for text, fact, status in cases:
            with self.subTest(text=text):
                remembered = consultation.ConsultationContext(program=old, requested_program=old, program_code="NBT")
                call = voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1, consultation_context=remembered)
                scope = consultation.resolve_turn(remembered, text)
                self.assertEqual((scope.status, scope.course, scope.remembered), (status, "", False))
                self.assertEqual(scope.facts, {fact} if fact else set())
                self.adapter.reset_mock()
                self.adapter.post.return_value = llm_result(calls=[
                    invocation(1, grounding.COURSE_KNOWLEDGE, {"course_name": old, "aspect": "giáo trình"}),
                    invocation(2, grounding.TUITION, {"course_code": "NBT"}),
                ])
                with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request",
                        return_value=manifest(grounding.COURSE_KNOWLEDGE, grounding.TUITION)) as gateway:
                    self.assertIn("?", await self.answer(text))
                    self.assert_tool_turns(gateway, [])
                self.assertEqual(self.adapter.post.await_count, int(status == "unresolved"))
                self.assertIsNotNone(call.consultation_pending)
                self.delivered()
                if status == "unresolved":
                    self.assertFalse(call.consultation_context.requested_program)
                self.assertFalse(call.consultation_context.program_code)

    async def test_failed_subject_switch_cannot_reactivate_old_code_on_the_next_turn(self):
        chef = "Nghiệp vụ Bếp Trưởng"
        level = "Học phần Quản lý"
        tools = manifest(grounding.DISCOVERY, grounding.COURSE_KNOWLEDGE, grounding.TUITION, grounding.ROADMAP)
        cases = (
            ("Bánh kinh doanh.", TimeoutError(), "Học phí bao nhiêu?", "end-of-stream"),
            ("Bánh kinh doanh.", llm_result(), "Lộ trình thế nào?", "end-of-stream"),
            (FIRST + ".", llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": FIRST})]),
             "Học bao lâu?", "end-of-stream"),
            ("Bánh kinh doanh.", None, "Học phí bao nhiêu?", "interrupted"),
        )
        for subject, result, followup, playback in cases:
            with self.subTest(subject=subject, followup=followup, playback=playback):
                prior = consultation.ConsultationContext(program=chef, requested_program=chef, program_code="NBT",
                                                        level=level, city=CITY)
                call = voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1, consultation_context=prior)
                self.adapter.reset_mock()
                self.adapter.post.side_effect = [result]

                async def gateway(_, method, path, payload=None):
                    if method == "GET":
                        return tools
                    if payload["name"] == grounding.TUITION:
                        return {"content": {**tuition(chef), "course_code": "NBT", "level_name": level}}
                    return {"failure": "no_matching_data"}

                with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request",
                                                                     side_effect=gateway) as request:
                    await self.answer(subject)
                    self.assertEqual(call.consultation_context.city, CITY)
                    self.assertFalse(call.consultation_context.program_code or call.consultation_context.level)
                    self.delivered(playback)
                    self.assertFalse(call.consultation_context.program or call.consultation_context.requested_program)
                    self.assertIn("khóa nào", await self.answer(followup))
                    self.delivered()
                    expected = [(1, grounding.DISCOVERY, {"topic": FIRST})] if subject.startswith(FIRST) else []
                    self.assert_tool_turns(request, expected)
                    self.assertEqual(self.adapter.post.await_count, 1)
                    self.assertFalse(call.consultation_context.program_code or call.consultation_context.level)

    async def test_bare_verified_switch_and_explicit_correction_require_their_own_evidence(self):
        chef = "Nghiệp vụ Bếp Trưởng"
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=chef, program_code="NBT",
                                                                    level="Học phần Quản lý")
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.DISCOVERY, {"topic": FIRST})])]
        tools = manifest(grounding.DISCOVERY, grounding.TUITION)
        catalog = {"status": "ok", "topic": FIRST, "candidates": [{"course": FIRST, "course_code": "PC"}]}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": catalog}, tools, {"content": {**tuition(FIRST), "course_code": "PC"}},
            tools, {"content": {**tuition(chef), "course_code": "NBT"}},
        ]) as gateway:
            self.assertIn(FIRST, await self.answer(FIRST + "."))
            self.assertFalse(call.consultation_context.program_code)
            self.assertEqual(call.consultation_pending[2].program_code, "PC")
            self.delivered()
            self.assertEqual((call.consultation_context.program, call.consultation_context.level), (FIRST, ""))
            await self.answer("Học phí bao nhiêu?")
            self.delivered()
            await self.answer(f"Học phí khóa {chef} bao nhiêu?")
            self.assertFalse(call.consultation_context.program_code)
            self.delivered()
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": FIRST}),
                                        (2, grounding.TUITION, {"course_code": "PC"}),
                                        (3, grounding.TUITION, {"course_name": chef})])
        self.assertEqual((call.consultation_context.program, call.consultation_context.program_code,
                          call.consultation_context.level), (chef, "NBT", ""))
        self.assertEqual(self.adapter.post.await_count, 1)

    async def test_generic_employment_nouns_do_not_become_discovery_topics(self):
        for text in ("Tôi muốn học một công việc ổn định.", "Tôi muốn học nghề khác.",
                     "Tôi muốn học nghề nào đó.", "Tôi muốn học nghề có thu nhập tốt.",
                     "Tôi muốn học để mở công ty.", "Tôi muốn học để có thu nhập ổn định."):
            with self.subTest(text=text), patch.object(voice_events, "emit"), patch.object(
                    consultation, "gateway_request", new_callable=AsyncMock) as gateway:
                voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
                self.assertIn("lĩnh vực", await self.answer(text))
                self.delivered()
                state = voice_events.calls[self.call_id].consultation_context
                self.assertEqual((state.topic, state.question, state.program), ("", "field", ""))
                gateway.assert_not_awaited()
        self.adapter.post.assert_not_awaited()
        for field in ("nấu ăn", "làm bánh", "pha chế", "marketing", "quản trị doanh nghiệp"):
            scope = consultation.resolve_turn(consultation.ConsultationContext(), f"Tôi muốn học {field}.")
            self.assertEqual((scope.status, scope.topic), ("field", field))

    async def test_named_location_and_delivered_city_answer(self):
        chef = "Nghiệp vụ Bếp Trưởng"
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=chef, program_code="NBT")
        tools = manifest(grounding.DISCOVERY)
        catalog = {"status": "ok", "topic": chef, "city": CITY,
                   "candidates": [{"course": chef, "course_code": "NBT"}],
                   "regional_feasibility": [{"status": "ok", "course": chef, "course_code": "NBT",
                                             "declared_in_city": True}]}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": catalog}, tools, {"content": catalog},
        ]) as gateway:
            self.assertIn("thành phố", await self.answer(f"Khóa {chef} ở đâu?"))
            self.delivered()
            self.assertEqual(call.consultation_context.question, "city")
            self.assertIn(CITY, await self.answer(f"Ở {CITY}."))
            self.delivered()
            self.assertIn(CITY, await self.answer(f"Khóa {chef} học tại đâu?"))
            self.delivered()
        self.assert_tool_turns(gateway, [(2, grounding.DISCOVERY, {"topic": chef, "city": CITY}),
                                        (3, grounding.DISCOVERY, {"topic": chef, "city": CITY})])
        self.assertEqual((call.consultation_context.program, call.consultation_context.program_code,
                          call.consultation_context.level), (chef, "NBT", ""))
        self.assertEqual(consultation.resolve_turn(consultation.ConsultationContext(),
                         "Khóa Tin học ở những đâu?").course, "Tin học")
        self.adapter.post.assert_not_awaited()

    async def test_preference_and_acknowledgement_leave_exact_continuation_eligible(self):
        chef = "Nghiệp vụ Bếp Trưởng"
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=chef, program_code="NBT")
        duration = {**knowledge("72 buổi.", chef), "aspect": "thời gian học", "course_code": "NBT"}
        cert = {"status": "ok", "course": chef, "canonical": {"name": chef, "code": "NBT"},
                "aspects_requested": ["chứng chỉ"], "certificate": {
                    "status": "ok", "course": chef, "curation_level": "crm_verified", "is_template": False,
                    "certificate_leaf": {"text": "Chứng chỉ thực hành nghề bếp"},
                }}
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.TUITION), {"content": {**tuition(chef), "course_code": "NBT"}},
            manifest(grounding.COURSE_KNOWLEDGE), {"content": duration},
            manifest(grounding.COURSE_KNOWLEDGE), {"content": cert},
        ]) as gateway:
            for text in ("Vâng ạ.", "Tôi muốn học online."):
                await self.answer(text)
                self.delivered()
                self.assertEqual(call.consultation_context.program_code, "NBT")
            for text, expected in (("Học phí bao nhiêu?", "triệu"), ("Thời gian học bao lâu?", "72 buổi"),
                                   ("Sau khi hoàn thành thì được cấp chứng chỉ gì?", "Chứng chỉ thực hành nghề bếp")):
                self.assertIn(expected, await self.answer(text))
                self.delivered()
        self.assert_tool_turns(gateway, [(3, grounding.TUITION, {"course_code": "NBT"}),
                                        (4, grounding.COURSE_KNOWLEDGE, {"course_code": "NBT", "aspect": "thời gian học"}),
                                        (5, grounding.COURSE_KNOWLEDGE, {"course_code": "NBT", "aspect": "chứng chỉ"})])
        self.assertEqual((call.consultation_context.program, call.consultation_context.program_code,
                          call.consultation_context.level), (chef, "NBT", ""))
        self.adapter.post.assert_not_awaited()

    async def test_cross_domain_resolution_uses_only_caller_named_program(self):
        prior = consultation.ConsultationContext(program=FIRST, requested_program=FIRST, program_code="PC")
        call = voice_events.calls[self.call_id]
        call.consultation_context = prior
        course = "Nghiệp vụ Bếp Trưởng"
        text = f"Học phí {course} bao nhiêu?"
        self.adapter.post.return_value = llm_result(calls=[
            invocation(1, grounding.COURSE_KNOWLEDGE, {"course_name": course}),
        ])
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.COURSE_KNOWLEDGE, grounding.TUITION), {"content": {**tuition(course), "course_code": "NBT"}},
        ]) as gateway:
            self.assertIn(course, await self.answer(text))
            self.assert_tool_turns(gateway, [(1, grounding.TUITION, {"course_name": course})])
        self.assertFalse(call.consultation_context.program)
        self.assertEqual(call.consultation_pending[2].program_code, "NBT")
        self.delivered()
        self.assertEqual(call.consultation_context.program, course)
        self.assertEqual(self.adapter.post.await_count, 1)

    async def test_discovery_for_a_new_field_does_not_authorize_the_previous_program_next_turn(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=COURSE, program_code="OLD", topic="làm bánh")
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery()}, manifest(grounding.TUITION),
        ]) as gateway:
            self.assertIn(FIRST, await self.answer("Có những khóa học nào về pha chế?"))
            self.assertFalse(call.consultation_context.program_code)
            self.delivered()
            self.assertIn(FIRST, await self.answer("Học phí bao nhiêu?"))
            self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": TOPIC})])
        self.adapter.post.assert_not_awaited()

    async def test_non_field_motivation_and_unknown_field_take_distinct_routes(self):
        for text in ("Tôi muốn học nghề nào đó để đi làm.", "Tôi muốn học một nghề ổn định để đi làm.",
                     "Tôi muốn học một nghề để nuôi sống bản thân.", "Tôi muốn học nghề có thu nhập tốt.",
                     "Tôi định học một ngành hợp với mình.", "Tôi muốn học để có thêm thu nhập."):
            with self.subTest(text=text):
                call = voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
                self.assertEqual(consultation.resolve_turn(consultation.ConsultationContext(), text).status, "generic")
                with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request",
                        new_callable=AsyncMock) as gateway:
                    self.assertIn("lĩnh vực", await self.answer(text))
                    gateway.assert_not_awaited()
                self.delivered()
                self.assertEqual((call.consultation_context.question, call.consultation_context.topic), ("field", ""))
        text = "Tôi muốn học phục chế đồng hồ."
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY, grounding.ACADEMY_MATCH), {"failure": "no_matching_data"},
        ]) as gateway:
            self.assertIn("chưa xác minh", await self.answer(text))
            self.assert_tool_turns(gateway, [(2, grounding.DISCOVERY, {"topic": "phục chế đồng hồ"})])
        self.delivered()
        self.assertFalse(voice_events.calls[self.call_id].consultation_context.academy)
        self.adapter.post.assert_not_awaited()

    def test_current_program_and_level_resolution_accepts_natural_continuations(self):
        course = "Nghiệp vụ Bếp Trưởng"
        level = "Bếp Việt cơ bản"
        context = consultation.ConsultationContext(program=course, program_code="NBT", level=level, levels=((level, "BVB"),))
        for text, fact, level_scope in (
            ("Học phí khóa này bao nhiêu?", grounding.TUITION, level),
            ("hoc phi khoa nay?", grounding.TUITION, level),
            ("Còn thời gian học thì sao?", grounding.COURSE_KNOWLEDGE, level),
            ("Lộ trình của chương trình này gồm những học phần nào?", grounding.ROADMAP, level),
            ("Còn các cấp độ khác trong lộ trình?", grounding.ROADMAP, level),
            ("Còn những học phần nào khác?", grounding.ROADMAP, level),
            ("Sau khi hoàn thành thì được cấp chứng chỉ gì?", None, level),
            ("Học phí trọn khóa?", grounding.TUITION, ""),
            (f"Học phí {course} bao nhiêu?", grounding.TUITION, ""),
            (f"Học phí {level} bao nhiêu?", grounding.TUITION, level),
        ):
            with self.subTest(text=text):
                scope = consultation.resolve_turn(context, text)
                self.assertEqual((scope.course, scope.remembered, scope.state.level), (course, True, level_scope))
                self.assertEqual(scope.facts, {fact} if fact else set())
        duplicate_label = consultation.ConsultationContext(program=course, group_code="NBT", courses=(course.lower(),))
        scope = consultation.resolve_turn(duplicate_label, f"Còn về khóa {course} thì học những gì?")
        self.assertTrue(scope.remembered)
        self.assertEqual(scope.state.group_code, "NBT")

    async def test_single_legacy_curriculum_passage_does_not_trigger_an_extra_model_call(self):
        voice_events.calls[self.call_id].consultation_context = consultation.ConsultationContext(program=COURSE)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.COURSE_KNOWLEDGE), {"content": knowledge("Đào tạo thực hành chuyên sâu.")},
        ]) as gateway:
            self.assertIn("chưa xác minh", await self.answer("Học những gì?"))
            self.assert_tool_turns(gateway, [(1, grounding.COURSE_KNOWLEDGE, {"course_name": COURSE, "aspect": "giáo trình"})])
        self.adapter.post.assert_not_awaited()

    async def test_provider_timeout_does_not_retry_or_reuse_the_previous_subject(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=FIRST, program_code="PC")
        self.adapter.post.side_effect = TimeoutError
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request",
                return_value=manifest(grounding.COURSE_KNOWLEDGE, grounding.TUITION)) as gateway:
            reply = await self.answer("Học phí nghề phục chế đồng hồ bao nhiêu?")
        self.assertIn("chưa xác minh", reply)
        self.assert_tool_turns(gateway, [])
        self.assertEqual(self.adapter.post.await_count, 1)
        self.assertFalse(call.consultation_pending[2].program_code)
        self.delivered("interrupted")
        self.assertIsNone(call.consultation_pending)
        self.assertFalse(call.consultation_context.program_code)

    async def test_natural_curriculum_inquiry_publishes_identity_for_roadmap_and_certificate(self):
        course = "Nghiệp vụ Bếp Trưởng"
        code = "NBT"
        roadmap_reply = {**roadmap(course), "course_code": code}
        curriculum = {"status": "ok", "course_name": course, "spoken_content": "", "aspect": "giáo trình"}
        certificate = {
            "status": "ok", "course": course, "canonical": {"name": course, "code": code},
            "aspects_requested": ["chứng chỉ"], "certificate": {
                "status": "ok", "course": course, "curation_level": "crm_verified", "is_template": False,
                "certificate_leaf": {"text": "Chứng chỉ thực hành nghề bếp"},
            },
        }
        plan = llm_result(calls=[invocation(1, grounding.COURSE_KNOWLEDGE,
                                            {"course_name": course, "aspect": "giáo trình"})])
        tools = manifest(grounding.COURSE_KNOWLEDGE, grounding.ROADMAP, grounding.STRUCTURAL_KNOWLEDGE)
        self.adapter.post.side_effect = [plan, plan]
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {"content": curriculum}, {"content": roadmap_reply},
            tools, {"content": curriculum}, {"content": roadmap_reply},
            tools, {"content": roadmap_reply}, tools, {"content": certificate},
        ]) as gateway:
            question = "Cho tôi hỏi Nghiệp vụ Bếp Trưởng học những gì?"
            self.assertIn("Bánh Âu cơ bản", await self.answer(question))
            self.delivered("interrupted")
            call = voice_events.calls[self.call_id]
            self.assertFalse(call.consultation_context.program)
            self.assertIn("chưa xác minh được giáo trình", await self.answer(question))
            self.assertFalse(call.consultation_context.program)
            self.delivered()
            self.assertEqual((call.consultation_context.program, call.consultation_context.program_code), (course, code))
            self.assertIn("Bánh Âu cơ bản", await self.answer("Lộ trình của chương trình này gồm những học phần nào?"))
            self.delivered()
            self.assertIn("Chứng chỉ thực hành nghề bếp", await self.answer("Sau khi hoàn thành thì tôi được cấp chứng chỉ gì?"))
            self.delivered()
        self.assertEqual(self.adapter.post.await_count, 2)
        self.assert_tool_turns(gateway, [
            (1, grounding.COURSE_KNOWLEDGE, {"course_name": course, "aspect": "giáo trình"}),
            (1, grounding.ROADMAP, {"course_name_or_code": course}),
            (2, grounding.COURSE_KNOWLEDGE, {"course_name": course, "aspect": "giáo trình"}),
            (2, grounding.ROADMAP, {"course_name_or_code": course}),
            (3, grounding.ROADMAP, {"course_name_or_code": code}),
            (4, grounding.COURSE_KNOWLEDGE, {"course_code": code, "aspect": "chứng chỉ"}),
        ])

    async def test_delivered_offer_can_be_confirmed_and_location_keeps_the_selection(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(topic=TOPIC, city=CITY, courses=(FIRST, SECOND))
        self.adapter.post.return_value = excerpt()
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery(city=CITY, available=True)},
            manifest(grounding.COURSE_KNOWLEDGE), {"content": {**legacy_passages("Khóa gồm kỹ thuật chiết xuất và pha chế.", FIRST),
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
            await self.answer("Học ở Hồ Chí Minh được không?")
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
        scope = consultation.resolve_turn(state, "Khóa thứ hai ạ")
        self.assertEqual((scope.course, scope.state.program_code), (FIRST, "PC"))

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
                self.assertEqual(self.adapter.post.await_count, 0)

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
        scope = consultation.resolve_turn(context, f"Không phải khóa {FIRST}, ý em là khóa {SECOND}.")
        self.assertEqual(scope.course, SECOND)
        self.assertEqual(scope.state.program, SECOND)

    async def test_broad_course_question_remains_discovery(self):
        topic = "đầu bếp"
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY), {"content": discovery(topic)},
        ]) as gateway:
            reply = await self.answer("Có những khóa học nào để trở thành đầu bếp?")
            self.delivered()
        state = voice_events.calls[self.call_id].consultation_context
        self.assertFalse(state.requested_program or state.program)
        self.assertIn(FIRST, reply)
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": topic})])

    async def test_goal_tool_cannot_drop_the_callers_explicit_field(self):
        self.adapter.post.return_value = llm_result(calls=[invocation(
            1, grounding.ACADEMY_MATCH, {"goal_or_interest": "mở quán nước"})])
        tools = manifest(grounding.ACADEMY_MATCH)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[tools, {}]) as gateway:
            await self.answer("Em tính học pha chế để mở quán nước, nên bắt đầu hướng nào?")
        self.assert_tool_turns(gateway, [(1, grounding.ACADEMY_MATCH, {"goal_or_interest": "pha chế mở quán nước"})])

    async def test_rejected_tool_batch_clarifies_without_another_model_round(self):
        self.adapter.post.side_effect = [llm_result(calls=[invocation(
            1, grounding.DISCOVERY, {"topic": "thiết kế nội thất"})])]
        tools = manifest(grounding.DISCOVERY, grounding.ACADEMY_MATCH, grounding.ACADEMY_PROGRAMS)
        with patch.object(voice_events, "emit") as emit, patch.object(
                consultation, "gateway_request", return_value=tools) as gateway:
            reply = await self.answer("Tôi muốn biết nên bắt đầu học pha chế từ đâu.")
        self.assertEqual(reply, consultation.CLARIFY)
        self.assert_tool_turns(gateway, [])
        self.assertEqual(self.adapter.post.await_count, 1)
        self.assertEqual(emit.call_args.kwargs["code"], "unanchored_tool_arguments")

    async def test_gateway_argument_rejection_does_not_retry_inference(self):
        self.adapter.post.side_effect = [llm_result(calls=[invocation(
            1, grounding.DISCOVERY, {"topic": "pha chế"})])]
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.DISCOVERY, grounding.ACADEMY_MATCH), {"failure": "invalid_arguments"},
        ]) as gateway:
            reply = await self.answer("Tôi muốn biết nên bắt đầu học pha chế từ đâu.")
        self.assertEqual(reply, consultation.CLARIFY)
        self.assert_tool_turns(gateway, [(1, grounding.DISCOVERY, {"topic": "pha chế"})])
        self.assertEqual(self.adapter.post.await_count, 1)

    async def test_new_detail_supersedes_pending_tuition_and_reuses_program(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(
            courses=(FIRST,), candidate_groups=((FIRST, "PC"),), question="program", fact_intent=(grounding.TUITION,))
        tools = manifest(grounding.TUITION, grounding.COURSE_KNOWLEDGE)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            tools, {}, tools, {}, tools, {},
        ]) as gateway:
            await self.answer(f"Em chọn khóa {FIRST}, học những gì?")
            self.delivered()
            await self.answer("Chương trình này có chứng chỉ gì?")
            self.delivered()
            await self.answer("Còn thời lượng thế nào?")
            self.delivered()
        self.assertEqual((call.consultation_context.program, call.consultation_context.group_code), (FIRST, "PC"))
        self.assert_tool_turns(gateway, [
            (1, grounding.COURSE_KNOWLEDGE, {"group_code": "PC", "aspect": "giáo trình"}),
            (2, grounding.COURSE_KNOWLEDGE, {"group_code": "PC", "aspect": "chứng chỉ"}),
            (3, grounding.COURSE_KNOWLEDGE, {"group_code": "PC", "aspect": "thời gian học"}),
        ])

    async def test_exact_facts_keep_each_success_when_a_sibling_fails(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=COURSE)
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.ROADMAP, grounding.TUITION), {"failure": "upstream_tool_failure"}, {"content": tuition()},
            manifest(grounding.ROADMAP, grounding.COURSE_KNOWLEDGE), {"content": roadmap()}, {},
        ]):
            fee = await self.answer("Học phí và lộ trình?")
            self.delivered()
            detail = await self.answer("Lộ trình và học những gì?")
        self.assertIn("36 triệu", fee)
        self.assertIn("chưa xác minh được lộ trình", fee)
        self.assertIn("Bánh Âu cơ bản", detail)
        self.assertIn("chưa xác minh được giáo trình", detail)

    async def test_other_options_advance_only_after_delivery(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=COURSE)
        record = {**roadmap(), "pricing_type": "elective_modules", "is_sequential_roadmap": False}
        responses = [manifest(grounding.ROADMAP), {"content": record}] * 3
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=responses):
            first = await self.answer("Cho em xem lộ trình.")
            self.delivered("interrupted")
            repeated = await self.answer("Có lựa chọn nào khác không?")
            self.delivered()
            later = await self.answer("Có lựa chọn nào khác không?")
        self.assertIn("Bánh Âu cơ bản", first)
        self.assertIn("Bánh Âu cơ bản", repeated)
        self.assertIn("Bếp Trưởng Quản lý", later)
        self.assertNotIn("Bánh Âu cơ bản", later)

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

    async def test_structural_and_playbook_references_share_one_batch(self):
        self.adapter.post.side_effect = [
            llm_result(calls=[invocation(1, grounding.STRUCTURAL_KNOWLEDGE, {"topic": "credential_framework"}),
                              invocation(2, grounding.PLAYBOOKS, {"situation": "orientation", "query": "chứng chỉ"})]),
        ]
        # A playbook can suggest a clarification, while credential claims still need public evidence.
        with patch.object(voice_events, "emit"), patch.object(consultation, "gateway_request", side_effect=[
            manifest(grounding.STRUCTURAL_KNOWLEDGE, grounding.PLAYBOOKS), {},
            {"content": [{"status": "ok", "playbooks": [{"content": "Hỏi người học về mục đích sử dụng chứng chỉ."}]}]},
        ]) as gateway:
            reply = await self.answer("Chứng chỉ của trường được cấp thế nào?")
        self.assertEqual(reply, "Anh chị muốn tìm hiểu loại văn bằng nào ạ?")
        self.assertEqual(self.adapter.post.await_count, 1)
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
        text = "Khoan, học phí khóa " + COURSE + " bao nhiêu?"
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

    async def test_duplicate_native_lookup_executes_once_without_a_second_prompt(self):
        args = {"topic": "credential_framework"}
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1, grounding.STRUCTURAL_KNOWLEDGE, args),
                                                         invocation(2, grounding.STRUCTURAL_KNOWLEDGE, args)])]
        with patch.object(consultation, "gateway_request", side_effect=[
                manifest(grounding.STRUCTURAL_KNOWLEDGE),
                {"content": {"status": "ok", "summary": "Có các hình thức công nhận kết quả học tập."}},
        ]) as gateway, \
                patch.object(voice_events, "emit") as emit:
            text = await self.answer()
        self.assertEqual(text, "Anh chị muốn tìm hiểu loại văn bằng nào ạ?")
        self.assertEqual(gateway.await_count, 2)
        self.assertEqual(emit.call_args.kwargs["grounding"], "reference_only")
        self.assertEqual(self.adapter.post.await_count, 1)
        self.assertNotIn("private inference", json.dumps(self.adapter.post.await_args.kwargs))

    async def test_tool_errors_and_privilege_expansion_use_fallback(self):
        for tool in ("aau_match_academy_by_goal", "aau_inspect_turn_debug"):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(1, tool)])]
            with patch.object(consultation, "gateway_request", side_effect=[self.manifest, {}]) as gateway, \
                    patch.object(voice_events, "emit"):
                text = await self.answer("Tôi muốn tìm hiểu về làm bánh.")
                self.assertEqual(text, consultation.SAFE_FALLBACK if tool.startswith("aau_match") else consultation.CLARIFY)
                self.assertEqual(gateway.await_count, 2 if tool.startswith("aau_match") else 1)

    async def test_multiple_tool_calls_are_bounded_and_json_never_spoken(self):
        with patch.object(consultation, "gateway_request", side_effect=[self.manifest]) as gateway, patch.object(voice_events, "emit"):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(n) for n in range(6)])]
            self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)
            self.assertEqual(gateway.await_count, 1)
        for unsafe in ('{"secret":"raw"}', 'Tôi đã dùng aau_lookup_tuition.'):
            with (
                patch.object(consultation, "gateway_request", side_effect=[
                    manifest(grounding.COURSE_KNOWLEDGE), {"content": legacy_passages("Kỹ thuật làm bánh.")},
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
            return {"content": legacy_passages("Bánh Âu." if payload["call_id"] == self.call_id else "Bánh mì.")}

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
        self.assertEqual(result, ["Bánh Âu.", "Bánh mì."])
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
                    manifest(grounding.COURSE_KNOWLEDGE), {"content": legacy_passages("Kỹ thuật làm bánh.")},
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

    async def test_holdout_identity_offer_requires_matching_delivery_and_confirmation(self):
        name, misheard, code = "Phục chế Đồng hồ Cơ", "phục chế đồng hồ cờ", "PCDH"
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(program=FIRST, program_code="PC")
        evidence = {
            "status": "ok", "course": name, "aspects_requested": ["giáo trình"],
            "canonical": {"name": name, "canonical_name_vi": name, "code": code},
            "crm_anchor": {"group_name": name, "group_code": code},
        }
        plan = llm_result(calls=[invocation(1, grounding.COURSE_KNOWLEDGE, {"course_name": misheard})])
        self.adapter.post.side_effect = [plan, plan]
        tools = manifest(grounding.COURSE_KNOWLEDGE, grounding.TUITION)
        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", side_effect=[
                  tools, {"content": evidence}, tools, tools, {"content": evidence},
                  tools, {"content": {**tuition(name), "course_code": code}},
              ]) as gateway):
            utterance = f"Cho tôi hỏi {misheard} học những gì?"
            self.assertIn(name, await self.answer(utterance))
            self.assertFalse(call.consultation_context.program_code)
            self.delivered("interrupted")
            self.assertFalse(call.consultation_context.identity_offer)
            self.assertNotIn(name, await self.answer("Học phí bao nhiêu?"))
            self.delivered()
            self.assertIn(name, await self.answer(utterance))
            self.delivered()
            self.assertFalse(call.consultation_context.program_code)
            self.assertIn(name, await self.answer("Học phí khóa này bao nhiêu?"))
            self.delivered()
            self.assertFalse(call.consultation_context.program_code)
            self.assertIn(name, await self.answer("Đúng rồi ạ"))
            self.assertFalse(call.consultation_context.program_code)
            self.delivered()
            self.assertFalse(call.consultation_context.program_code)
            self.assertEqual(call.consultation_context.group_code, code)
            self.assertIn(name, await self.answer("Học phí khóa đó thế nào?"))
        self.assert_tool_turns(gateway, [
            (1, grounding.COURSE_KNOWLEDGE, {"course_name": misheard, "aspect": "giáo trình"}),
            (3, grounding.COURSE_KNOWLEDGE, {"course_name": misheard, "aspect": "giáo trình"}),
            (6, grounding.TUITION, {"group_code": code}),
        ])
        self.assertEqual(self.adapter.post.await_count, 2)

    async def test_holdout_pending_city_unknown_bare_title_revokes_old_scope(self):
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(
            program=FIRST, program_code="PC", question="city")
        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", return_value=manifest(grounding.TUITION)) as gateway):
            self.assertIn("tỉnh", await self.answer("Sửa xe điện"))
            self.assertFalse(call.consultation_context.city or call.consultation_context.program_code)
            self.delivered("interrupted")
            await self.answer("Học phí khóa đó thế nào?")
        self.assert_tool_turns(gateway, [])
        self.adapter.post.assert_not_awaited()

    async def test_holdout_bare_title_extension_is_a_switch_not_the_old_title(self):
        call = voice_events.calls[self.call_id]
        old = "Sửa Xe Điện"
        call.consultation_context = consultation.ConsultationContext(program=old, program_code="SX")
        self.adapter.post.return_value = llm_result(calls=[invocation(
            1, grounding.COURSE_KNOWLEDGE, {"course_name": old})])
        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", return_value=manifest(
                  grounding.COURSE_KNOWLEDGE, grounding.TUITION)) as gateway):
            await self.answer("Sửa xe điện nâng cao")
            self.assertFalse(call.consultation_context.program_code)
            self.delivered("interrupted")
            await self.answer("Học phí khóa đó thế nào?")
        self.assert_tool_turns(gateway, [])

    async def test_holdout_catalog_and_cold_snapshot_skip_business_tools(self):
        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway,
              patch.object(consultation.skill_cache, "current", return_value=None)):
            self.assertIn("lĩnh vực", await self.answer("Ở đây có đào tạo nghề nào vậy?"))
            self.delivered()
            self.assertIn("chưa xác minh", await self.answer("Mình mê phục chế đồng hồ, muốn thử xem sao."))
            gateway.assert_not_awaited()
        self.adapter.post.assert_not_awaited()

    async def test_holdout_current_turn_pins_snapshot(self):
        from dataclasses import replace

        initial = consultation.skill_cache.current()
        replacement = replace(initial, revision="different", entries=tuple(
            replace(entry, body="replacement body") for entry in initial.entries))
        current = initial

        async def switch_on_manifest(*_):
            nonlocal current
            current = replacement
            return manifest(grounding.COURSE_KNOWLEDGE)

        with (patch.object(voice_events, "emit"),
              patch.object(consultation.skill_cache, "current", side_effect=lambda: current) as get_snapshot,
              patch.object(consultation, "gateway_request", side_effect=switch_on_manifest)):
            self.adapter.post.return_value = llm_result()
            await self.answer("Học phí nghề phục chế đồng hồ bao nhiêu?")
            get_snapshot.assert_called_once()
        prompt = self.adapter.post.await_args.kwargs["json"]["messages"][0]["content"]
        self.assertNotIn("replacement body", prompt)
        self.assertIn("Hướng Nghiệp Á Âu", prompt)

    async def test_arch03_revocation_at_async_and_playback_boundaries(self):
        cache = consultation.skill_cache
        snapshot, epoch = cache.snapshot, cache.trust_epoch
        self.addCleanup(setattr, cache, "trust_epoch", epoch)
        self.addCleanup(setattr, cache, "snapshot", snapshot)
        call = voice_events.calls[self.call_id]
        for phase in ("manifest", "model", "operation", "playback"):
            with self.subTest(phase=phase):
                cache.snapshot = snapshot
                call.consultation_context = consultation.ConsultationContext(
                    program=FIRST if phase != "model" else "", program_code="PC" if phase != "model" else "")

                async def gateway(_, method, path, payload=None):
                    if phase == "manifest" and method == "GET" or phase == "operation" and method == "POST":
                        cache.revoke()
                    return (manifest(grounding.TUITION, grounding.COURSE_KNOWLEDGE) if method == "GET"
                            else {"content": tuition(FIRST)})

                async def model(*args, **kwargs):
                    cache.revoke()
                    return llm_result(calls=[invocation(1, grounding.COURSE_KNOWLEDGE,
                                                        {"course_name": "sửa đàn cổ"})])

                question = "Học phí nghề sửa đàn cổ bao nhiêu?" if phase == "model" else "Học phí khóa này bao nhiêu?"
                with (patch.object(voice_events, "emit"),
                      patch.object(consultation, "gateway_request", side_effect=gateway) as transport,
                      patch.object(self.adapter, "post", side_effect=model)):
                    text = await self.answer(question)
                    posts = [item for item in transport.await_args_list if item.args[1] == "POST"]
                    self.assertEqual(len(posts), int(phase in {"operation", "playback"}))
                    if phase == "playback":
                        self.assertIn("học phí chuẩn", text)
                        self.assertIsNotNone(call.consultation_pending)
                        cache.revoke()
                        # A valid ordinary refresh after denial cannot revive an old pin.
                        cache.snapshot = snapshot
                        before = call.consultation_context
                        self.delivered()
                        self.assertIs(call.consultation_context, before)
                    else:
                        self.assertEqual(text, consultation.SAFE_FALLBACK)
                        self.assertIsNone(call.consultation_pending)
                        call.turn += 1

    async def test_arch03_narrowed_tuition_skill_blocks_deterministic_lookup(self):
        from dataclasses import replace

        snapshot = consultation.skill_cache.current()
        restricted = replace(snapshot, entries=tuple(replace(entry, operations=())
                             if entry.id == "tuition-advisor" else entry for entry in snapshot.entries))
        voice_events.calls[self.call_id].consultation_context = consultation.ConsultationContext(
            program=FIRST, program_code="PC")
        with (patch.object(voice_events, "emit"),
              patch.object(consultation.skill_cache, "current", return_value=restricted),
              patch.object(consultation, "gateway_request", return_value=manifest(grounding.TUITION)) as transport):
            self.assertNotIn("triệu đồng", await self.answer("Học phí khóa này bao nhiêu?"))
            self.assert_tool_turns(transport, [])
        self.adapter.post.assert_not_awaited()

    async def test_arch03_pending_city_uses_fresh_evidence_after_unknown_collision(self):
        place, program = "Quy Nhơn", "Sửa Đàn Cổ"
        expires = time.time_ns() // 1_000_000 + 60_000
        call = voice_events.calls[self.call_id]
        call.consultation_context = consultation.ConsultationContext(
            program=program, program_code="SD", question="city", location_subject=program,
            discovery=consultation.DiscoverySnapshot("mộc", place, ("Nghề Mộc",), ("Nghề Mộc",), expires))
        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", side_effect=[
                  manifest(grounding.TUITION, grounding.DISCOVERY),
                  manifest(grounding.TUITION, grounding.DISCOVERY),
                  {"failure": "no_matching_data"},
              ]) as transport):
            self.assertIn("tỉnh", await self.answer("Khảm trai"))
            self.delivered()
            self.assertFalse(call.consultation_context.program_code)
            self.assertEqual(call.consultation_context.location_subject, program)
            # A bare tuition turn does not use the location-only subject.
            await self.answer("Học phí bao nhiêu?")
            self.assert_tool_turns(transport, [])
            # Restore the last delivered location clarification to exercise a bare reply.
            call.consultation_context = consultation.ConsultationContext(
                question="city", location_subject=program,
                discovery=consultation.DiscoverySnapshot("mộc", place, ("Nghề Mộc",), ("Nghề Mộc",), expires))
            call.turn += 1
            reply = await self.answer(place)
            self.assertIn("chưa xác minh", reply)
            self.assertNotIn("danh mục có", reply.lower())
            self.assert_tool_turns(transport, [(3, grounding.DISCOVERY, {"topic": program, "city": place})])

    async def test_arch03_mixed_location_and_tuition_keep_partial_grounded_fee(self):
        voice_events.calls[self.call_id].consultation_context = consultation.ConsultationContext(
            program=FIRST, program_code="PC", city=CITY)

        async def gateway(_, method, path, payload=None):
            if method == "GET":
                return manifest(grounding.TUITION, grounding.DISCOVERY)
            return {"content": tuition(FIRST)} if payload["name"] == grounding.TUITION else {"failure": "no_matching_data"}

        with (patch.object(voice_events, "emit"),
              patch.object(consultation, "gateway_request", side_effect=gateway) as transport):
            reply = await self.answer("Học phí bao nhiêu và học ở đâu?")
            self.assertIn("học phí chuẩn", reply)
            self.assertIn("nơi học", reply)
        self.assert_tool_turns(transport, [(1, grounding.TUITION, {"course_code": "PC"}),
                                          (1, grounding.DISCOVERY, {"topic": FIRST, "city": CITY})])
        self.adapter.post.assert_not_awaited()

    def test_arch03_typed_program_candidate_and_expiry(self):
        from dataclasses import replace

        name = "Phục chế Đồ Gỗ"
        record = {"status": "ok", "canonical": {"canonical_name_vi": name, "code": "GD01"},
                  "crm_anchor": {"group_name": name, "group_code": "GD"},
                  "aspects_requested": ["giáo trình"], "full_program": {
                      "available": True, "program_name": name, "program_code": "GD01"}}
        candidate = consultation.confirmation_candidate(record, "phục chế đồ cổ", "giáo trình", None)
        self.assertEqual((candidate.course_code, candidate.group_code), ("GD01", ""))
        state = consultation.ConsultationContext(question="identity", identity_offer=candidate)
        resolved = consultation.resolve_turn(state, "Đúng rồi").state
        self.assertEqual(consultation.exact_arguments(grounding.TUITION, name, resolved), {"course_code": "GD01"})
        expired = replace(state, identity_offer=replace(candidate, expires_ms=1))
        self.assertFalse(consultation.resolve_turn(expired, "Đúng rồi").state.program_code)

if __name__ == "__main__":
    unittest.main()
