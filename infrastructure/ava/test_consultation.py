"""Offline consultation regression through the production AVA entry point."""
import asyncio
from dataclasses import asdict
import json
import os
import struct
import unittest
from unittest.mock import AsyncMock, patch

from src import consultation, grounding as g, skill_snapshot, voice_agent, voice_events as events
from src.agent_context import Context, Program, Provenance, Question, now_ms
from src.agent_evidence import interpret
from src.agent_response import comparison_response, fact_coverage, synthesis_evidence
from src.agent_operations import Operation
from test_grounding import roadmap, tuition
from test_skill_snapshot import wire

CHEF = "Nghiệp vụ Bếp Trưởng"
BAKING = "Bánh kinh doanh"
BEVERAGE = "Pha chế tổng hợp"
PASTRY = "Bánh Việt"
CITY = "thành phố hồ chí minh"
SKILLS = {
    "roadmap": "program-roadmap-advisor", "tuition": "tuition-advisor", "location": "admissions-location-advisor",
    "discovery": "career-and-course-discovery", "knowledge": "program-knowledge-advisor",
}


def op(fact, tool):
    return {"fact": fact, "tool": tool}


def plan(subject="none", facts=(), operations=(), skills=(), missing="none", **fields):
    program_name = fields.pop("name", "")
    return {"subject": subject, "program_name": program_name, "field": "", "city": "",
            "facts": list(facts), "operations": list(operations), "missing": missing,
            "skill_ids": [SKILLS.get(skill, skill) for skill in skills], **fields}


def revise(operations=(), skills=(), excerpts=()):
    return {"operations": list(operations), "missing": "none", "excerpts": list(excerpts),
            "skill_ids": [SKILLS.get(skill, skill) for skill in skills]}


def proof(content, age=90_000):
    now = now_ms()
    return {"content": content, "lookup": {"retrieved_at_ms": now - 50, "fresh_until_ms": now + age}}


def catalog(topic, options, city="", listed=()):
    return {"status": "ok", "topic": topic, "city": city,
            "candidates": [{"course": name, "group_code": code} for name, code in options],
            "regional_feasibility": [{"status": "ok", "course": name, "group_code": code,
                                      "declared_in_city": True, "classes": [{"seats": 4}]}
                                     for name, code in listed]}


def standard(course, code, aspect, **fields):
    return {"status": "ok", "course": course, "canonical": {"name": course, "canonical_name_vi": course, "code": code},
            "aspects_requested": [aspect], "crm_anchor": {"group_name": course, "group_code": code}, **fields}


class ConsultationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.call_id = "offline-call"
        self.calls = self.enterContext(patch.object(events, "calls", {}))
        self.call = self.calls[self.call_id] = events.Call("1008", turn=1)
        self.emit = self.enterContext(patch.object(events, "emit"))
        self.enterContext(patch.dict(os.environ, {"AAU_MCP_ENABLED": "true", "LLM_BASE_URL": "http://fixture.invalid"}))
        self.cache = skill_snapshot.cache
        self.addCleanup(setattr, self.cache, "snapshot", self.cache.snapshot)
        self.addCleanup(setattr, self.cache, "trust_epoch", self.cache.trust_epoch)
        self.model = voice_agent.GPUStackLLM("gpustack_llm", {})
        self.model.client = object()
        self.plans = []
        self.discovery_plans = []
        self.answers = []
        self.generations = []
        self.validations = []
        self.operations = []
        self.requests = []
        self.model.post = AsyncMock(side_effect=self.infer)
        self.manifest = {"tools": [{"name": name} for name in consultation.BUSINESS_TOOLS], "max_calls": 3}
        self.gateway = self.enterContext(patch.object(consultation, "gateway_request", side_effect=self.lookup))

    async def infer(self, *args, **kwargs):
        payload = kwargs["json"]
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        name = payload["tools"][0]["function"]["name"]
        if name == "agent_discovery_scope":
            data = json.loads(payload["messages"][0]["content"].split("\nDữ liệu:\n", 1)[1])
            field = data["planned_field"]
            value = self.discovery_plans.pop(0) if self.discovery_plans else {"interests": [field] if field else [],
                                                                            "exclusions": []}
        elif name in {"agent_answer", "agent_validate"}:
            pending = self.generations if name == "agent_answer" else self.validations
            if not pending:
                return None
            value = pending.pop(0)
        else:
            self.requests.append(payload)
            self.assertIn(name, ("agent_plan", "agent_revise"))
            value = self.plans.pop(0) if self.plans else revise()
        body = {"choices": [{"finish_reason": "tool_calls", "message": {
            "reasoning_content": "private diagnostic fixture", "tool_calls": [{
                "id": "opaque", "type": "function", "function": {
                    "name": name, "arguments": json.dumps(value, ensure_ascii=False)}}],
        }}]}
        return json.dumps(body).encode(), "", 200, .01

    async def lookup(self, client, method, path, payload=None):
        if method == "GET":
            return self.manifest
        self.operations.append((payload["call_id"], payload["turn"], payload["name"], payload["arguments"]))
        value = self.answers.pop(0)
        return await value() if callable(value) else value

    async def ask(self, text, *decisions, results=(), call_id=None):
        self.plans.extend(decisions)
        self.answers.extend(results)
        response = await self.model.generate(call_id or self.call_id, text, {"prior_messages": [
            {"role": "assistant", "content": "Unpublished assistant history"},
        ]}, {})
        self.assertFalse(self.plans, "Unexpected number of model steps")
        self.assertFalse(self.answers, "Unexpected number of Gateway calls")
        self.assertNotIn("private diagnostic fixture", response)
        return response

    def end_turn(self, *, drained=True, reason="end-of-stream", call=None, call_id=None):
        call = call or self.call
        call_id = call_id or self.call_id
        call.expected_samples = 301
        call.playback_turn = call.turn
        call.playback_generation = call.generation
        owner = events.playback_owner(call_id)
        events.playback_frame(call_id, struct.pack("<h", 900) * 160, "slin", 8000, True, owner=owner)
        if drained:
            events.playback_frame(call_id, bytes(320), "slin", 8000, True, owner=owner)
        events.playback_end(call_id, reason, owner=owner, drained=drained)
        call.turn += 1
        return call.consultation_context

    def verified(self, course, code):
        now = now_ms()
        return Context(requested=course, verified=Program(course, Provenance(g.ROADMAP, now, now + 60_000), course_code=code))

    async def test_exact_asr_roadmap_then_implicit_location_then_bare_city(self):
        first = "cho tôi biết lộ trình khóa nghiệp vụ bếp trưởng"
        response = await self.ask(first, plan("new", ["roadmap"], [op("roadmap", g.ROADMAP)], ["roadmap"],
                                             name=CHEF), results=[proof({**roadmap(CHEF), "course_code": "NBT"})])
        self.assertIn("lộ trình", response)
        self.assertIsNone(self.call.consultation_context.verified)
        self.assertEqual(self.end_turn().verified.name, CHEF)
        response = await self.ask("khóa này có đào tạo ở đâu", plan("current", ["location"], skills=["location"],
                                                                   missing="city"))
        self.assertIn("thành phố nào", response)
        self.assertEqual(self.end_turn().pending, Question("city", CHEF, ("location",)))
        response = await self.ask(CITY, plan("none", operations=[op("location", g.DISCOVERY)],
                                           skills=["location"], city=CITY),
                                  results=[proof(catalog(CHEF, [(CHEF, "NBT")], CITY, [(CHEF, "NBT")]))])
        self.assertIn(CITY, response)
        self.assertNotIn("chỗ", response)
        self.assertEqual(self.operations[-1][2:], (g.DISCOVERY, {"topic": CHEF, "city": CITY}))
        self.assertEqual(self.end_turn().verified.name, CHEF)
        history = self.requests[-1]["messages"]
        self.assertTrue(any(message["content"] == first for message in history))
        self.assertFalse(any("Unpublished" in message["content"] for message in history))

    async def test_broad_career_then_beginner_interest_and_offered_selection(self):
        response = await self.ask("Bên mình có những khóa nào?", plan(facts=["discovery"], missing="field"),
                                  results=[proof([])])
        self.assertIn("lĩnh vực", response)
        self.end_turn()
        response = await self.ask("Mình muốn học một nghề để sau này xin được việc.",
                                  plan(facts=["discovery"], missing="field", goal="xin việc"))
        self.assertIn("lĩnh vực", response)
        self.end_turn()
        self.assertEqual(self.call.consultation_context.goal, "xin được việc")
        self.assertEqual(self.call.consultation_context.goal_kind, "employment")
        self.assertEqual(len(self.operations), 1)
        response = await self.ask("Mới bắt đầu, mê pha chế", plan(facts=["discovery"],
                                  operations=[op("discovery", g.DISCOVERY)], skills=["discovery"],
                                  field="pha chế", preferences=["Mới bắt đầu"]),
                                  results=[proof(catalog("pha chế", [("Pha chế đặc biệt", "PDB"), (BEVERAGE, "PTH")]))])
        self.assertIn(BEVERAGE, response)
        state = self.end_turn()
        self.assertIsNone(state.verified)
        self.assertEqual([program.name for program in state.offered], ["Pha chế đặc biệt", BEVERAGE])
        response = await self.ask("Cái thứ nhì mất bao nhiêu tiền?", plan("offered", ["tuition"],
                                  [op("tuition", g.TUITION)], ["tuition"], choice=2, selection_reference="thứ nhì"),
                                  results=[proof({**tuition(BEVERAGE), "group_code": "PTH"})])
        self.assertIn("36 triệu đồng", response)
        self.assertEqual(self.operations[-1][3], {"group_code": "PTH"})
        self.assertEqual(self.end_turn().verified.name, BEVERAGE)

    async def test_paraphrases_and_qualified_duration(self):
        duration = standard(PASTRY, "BBV", "thời gian học", quotable_facts={
            "curation_level": "advisor_approved", "duration_hint_estimated": True,
            "duration_hint": "48 buổi (trọn khóa, chưa tính thời gian chờ khai giảng giữa các cấp độ)",
        })
        for index, sentence in enumerate(("Khóa Bánh Việt kéo dài bao lâu?", "Mất cỡ bao nhiêu buổi để học hết Bánh Việt?")):
            answer = await self.ask(sentence, plan("new", ["duration"], [op("duration", g.COURSE_KNOWLEDGE)],
                                                   ["knowledge"], name=PASTRY), results=[] if index else [proof(duration)])
            self.assertIn("khoảng 48 buổi", answer)
            self.assertIn("chưa tính thời gian chờ", answer)
            self.end_turn()
        self.assertEqual([item[3] for item in self.operations], [
            {"course_name": PASTRY, "aspect": "thời gian học"},
        ])

    async def test_synthesis_rejects_invented_fee_before_publishing_correction(self):
        self.generations.extend([
            {"answer": "Học phí chuẩn là 999 triệu đồng.", "evidence_ids": ["ev-1"]},
            {"answer": f"Dạ, học phí chuẩn của {BEVERAGE} là 36 triệu đồng.", "evidence_ids": ["ev-1"]},
        ])
        self.validations.append({"approved": True, "issues": []})
        reply = await self.ask(f"Học phí {BEVERAGE}?", plan("new", ["tuition"], name=BEVERAGE),
                               results=[proof(tuition(BEVERAGE))])
        self.assertIn("36 triệu đồng", reply)
        self.assertNotIn("999", reply)
        self.assertEqual(self.end_turn().verified.name, BEVERAGE)
        self.assertIn("response_validation_rejected", [event.kwargs.get("code") for event in self.emit.call_args_list])

    async def test_bound_ordinal_selection_cannot_be_reopened_by_answer(self):
        program = self.verified("3D Animation", "TAN").verified
        self.call.consultation_context = Context(offered=(program, self.verified("Digital Art", "ART").verified))
        self.generations.append({"answer": "Em chưa biết khóa thứ nhất là khóa nào. Anh chị cho em xin tên khóa nhé?",
                                 "evidence_ids": [], "missing": "program"})
        reply = await self.ask("Khóa đầu tiên học trong bao lâu?",
                               plan("offered", ["duration"], choice=1, selection_reference="khóa đầu tiên"),
                               results=[{"failure": "no_matching_data"}])
        self.assertIn("3D Animation", reply)
        self.assertIn("chưa xác minh được thời lượng", reply)
        context = self.end_turn()
        self.assertEqual(context.verified.course_code, "TAN")
        self.assertEqual(context.unresolved, ("duration",))
        self.assertIsNone(context.pending)
        self.assertEqual(len(self.generations), 1)
        self.assertIn("resolved_selection_without_requested_evidence",
                      [event.kwargs.get("code") for event in self.emit.call_args_list])

    async def test_compound_answer_keeps_each_available_fact_without_reasking_city(self):
        self.call.consultation_context = self.verified(BEVERAGE, "PTH")
        duration = standard(BEVERAGE, "PTH", "thời gian học", quotable_facts={
            "curation_level": "advisor_approved", "duration_hint_estimated": False, "duration_hint": "15 buổi",
        })
        self.generations.extend([
            {"answer": "Học phí chuẩn là 36 triệu đồng. Anh chị muốn học thành phố nào?", "evidence_ids": ["ev-1"],
             "missing": "city"},
            {"answer": "Học phí chuẩn là 36 triệu đồng.", "evidence_ids": ["ev-1"]},
        ])
        reply = await self.ask("Học phí chuẩn và học bao nhiêu buổi?", plan("current", ["tuition", "duration"]),
                               results=[proof(tuition(BEVERAGE)), proof(duration)])
        self.assertIn("36 triệu đồng", reply)
        self.assertIn("15 buổi", reply)
        self.assertIsNone(self.end_turn().pending)
        reasons = [event.kwargs.get("reason") for event in self.emit.call_args_list]
        self.assertIn("city_outside_scope", reasons)
        self.assertIn("requested_evidence_omitted", reasons)

    async def test_partial_fee_answer_accepts_scoped_city_clarification(self):
        self.call.consultation_context = self.verified(BEVERAGE, "PTH")
        self.generations.append({"answer": "Học phí chuẩn là 36 triệu đồng. Anh chị định học ở thành phố nào?",
                                 "evidence_ids": ["ev-1"], "missing": "city"})
        self.validations.append({"approved": True, "issues": []})
        reply = await self.ask("Học phí chuẩn bao nhiêu và học ở đâu?", plan("current", ["tuition", "location"]),
                               results=[proof(tuition(BEVERAGE))])
        self.assertIn("Anh chị định học", reply)
        state = self.end_turn()
        self.assertEqual(state.pending.slot, "city")
        self.assertEqual(state.unresolved, ("location",))

    async def test_known_city_with_no_location_result_gets_scoped_limitation(self):
        self.call.consultation_context = self.verified(BEVERAGE, "PTH")
        reply = await self.ask(f"Khóa này học ở đâu tại {CITY}?", plan("current", ["location"], city=CITY),
                               results=[{"failure": "no_matching_data"}])
        self.assertIn(BEVERAGE, reply)
        self.assertIn(CITY, reply)
        self.assertNotIn("?", reply)
        self.assertIsNone(self.end_turn().pending)

    def test_related_roadmap_is_citable_but_does_not_cover_duration_or_curriculum(self):
        name = "3D Animation"
        state = self.verified(name, "TAN")
        operation = Operation("curriculum", g.ROADMAP, {"course_name_or_code": "TAN"}, "")
        content = {**roadmap(name), "course_code": "TAN", "total_sessions": 331, "total_sessions_estimated": False,
                   "roadmap_stages": [{"stage_order": 1, "stage_name": name, "sessions": 331,
                                       "sessions_basis": "crm_class"}]}
        result = interpret(operation, proof(content), state, lambda _: False)
        rows, limited = synthesis_evidence([(name, result)])
        self.assertFalse(limited)
        self.assertEqual([row["verified"] for row in rows], [False, True])
        self.assertEqual(rows[1]["fact"], "roadmap")
        self.assertTrue(rows[1]["related_only"])
        self.assertEqual(rows[1]["details"]["sessions"], 331)
        self.assertTrue(all(not row["evidence_ids"] for row in fact_coverage(("duration", "curriculum"), (name,), rows)))

    def test_comparison_fallback_asks_for_missing_city_only_for_resolved_subject(self):
        text, state, _ = comparison_response(Context(), None, ("location",), (),
                                             "Khóa ngắn hơn học ở đâu?", lambda _: False, (BEVERAGE,))
        self.assertIn(BEVERAGE, text)
        self.assertEqual(state.pending.subjects, (BEVERAGE,))
        self.assertEqual(state.pending.slot, "city")
        text, state, _ = comparison_response(Context(city=CITY), None, ("location",), (),
                                             CITY, lambda _: False, (BEVERAGE,))
        self.assertIn(BEVERAGE, text)
        self.assertNotIn("?", text)
        self.assertIsNone(state.pending)

    async def test_comparison_evidence_survives_implicit_followup(self):
        def duration(name, code, sessions):
            return proof(standard(name, code, "thời gian học", quotable_facts={
                "curation_level": "advisor_approved", "duration_hint_estimated": False,
                "duration_hint": f"{sessions} buổi",
            }))

        await self.ask(f"So sánh thời lượng {PASTRY} và {BEVERAGE}",
                       plan(facts=["duration"], comparison_programs=[PASTRY, BEVERAGE]),
                       results=[duration(PASTRY, "BBV", 30), duration(BEVERAGE, "PTH", 15)])
        first = self.end_turn()
        self.assertEqual([item.program.key for item in first.comparison], ["group:BBV", "group:PTH"])
        self.generations.append({"answer": f"Dạ, {BEVERAGE} ngắn hơn, với 15 buổi so với 30 buổi của {PASTRY}.",
                                 "evidence_ids": ["ev-1", "ev-2"]})
        self.validations.append({"approved": True, "issues": []})
        reply = await self.ask("Vậy khóa nào ngắn hơn?", plan("current", ["duration"], comparison_indices=[1, 2]))
        self.assertIn("ngắn hơn", reply)
        self.assertEqual(len(self.operations), 2)
        self.assertEqual(len(self.end_turn().comparison), 2)
        self.generations.append({"answer": "Anh chị muốn học ở thành phố nào ạ?",
                                 "evidence_ids": [], "missing": "city"})
        self.validations.append({"approved": True, "issues": []})
        await self.ask("Vậy khóa ngắn hơn học ở đâu?", plan("current", ["location"], name=BEVERAGE))
        self.assertEqual(self.end_turn().pending.subjects, (BEVERAGE,))
        self.generations.append({"answer": f"Danh mục có khóa {BEVERAGE} ở {CITY}.",
                                 "evidence_ids": ["ev-1"]})
        self.validations.append({"approved": True, "issues": []})
        followup = await self.ask(CITY, plan("current", ["location"], city=CITY, resume=True),
                                  results=[proof(catalog(BEVERAGE, [(BEVERAGE, "PTH")], CITY, [(BEVERAGE, "PTH")]))])
        self.assertIn(BEVERAGE, followup)
        self.assertEqual(self.operations[-1][3], {"topic": BEVERAGE, "city": CITY})

    async def test_compound_partial_and_review_restriction(self):
        request = plan("new", ["tuition", "roadmap"], [op("tuition", g.TUITION), op("roadmap", g.ROADMAP)],
                       ["tuition", "roadmap"], name=BAKING)
        blocked_fee = {**tuition(BAKING), "pricing_type": "needs_crm_review", "primary_fee_spoken": "3 triệu đồng"}
        reply = await self.ask("Học phí và lộ trình của Bánh kinh doanh?", request,
                               results=[proof(blocked_fee), proof({**roadmap(BAKING), "course_code": "BKD"})])
        self.assertIn("lộ trình", reply)
        self.assertNotIn("triệu", reply)
        self.assertIn("tuition", self.end_turn().unresolved)
        reply = await self.ask("Vậy giá chính xác?", plan("current", ["tuition"], [op("tuition", g.TUITION)], ["tuition"]))
        self.assertNotIn("triệu", reply)
        self.assertEqual(len(self.operations), 2)

    async def test_bounded_roadmap_recovery_after_empty_curriculum(self):
        reply = await self.ask("Nội dung học của Bánh Việt là gì?", plan("new", ["curriculum"],
                               [op("curriculum", g.COURSE_KNOWLEDGE)], ["knowledge"], name=PASTRY),
                               revise([op("curriculum", g.ROADMAP)], ["roadmap"]),
                               results=[proof([]), proof({**roadmap(PASTRY), "course_code": "BBV"})])
        self.assertIn("lộ trình", reply)
        self.assertIn("chưa xác minh được nội dung", reply)
        self.assertEqual(self.end_turn().unresolved, ("curriculum",))
        self.assertEqual([item[2] for item in self.operations], [g.COURSE_KNOWLEDGE, g.ROADMAP])
        self.assertIn("Phân biệt chặng tuần tự", self.requests[-1]["messages"][0]["content"])

    async def test_omitted_program_selector_gets_one_semantic_repair(self):
        proposed = [op("roadmap", g.ROADMAP)]
        response = await self.ask(f"Lộ trình {BEVERAGE}", plan("new", ["roadmap"], proposed, ["roadmap"], field=BEVERAGE),
                                  plan("new", ["roadmap"], proposed, ["roadmap"], name=BEVERAGE),
                                  results=[proof({**roadmap(BEVERAGE), "course_code": "PTH"})])
        self.assertIn("lộ trình", response)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.operations), 1)

    async def test_unbound_current_gets_one_semantic_repair(self):
        proposed = [op("roadmap", g.ROADMAP)]
        await self.ask(f"Lộ trình {BEVERAGE}", plan("current", ["roadmap"], proposed, ["roadmap"]),
                       plan("new", ["roadmap"], proposed, ["roadmap"], name=BEVERAGE),
                       results=[proof({**roadmap(BEVERAGE), "course_code": "PTH"})])
        self.assertEqual(len(self.requests), 2)
        self.assertIn("current_without_program", self.requests[-1]["messages"][0]["content"])
        self.assertEqual(self.requests[0]["tool_choice"]["function"]["name"], "agent_plan")

    async def test_successful_discovery_supersedes_missing_field(self):
        reply = await self.ask("Mình muốn học trang điểm", plan(facts=["discovery"],
                               operations=[op("discovery", g.DISCOVERY)], skills=["discovery"],
                               field="trang điểm", missing="field"), results=[proof(catalog("trang điểm", [
                                   ("Chuyên viên trang điểm", "STD"), ("Trang điê\u0309m cô dâu", "STC")]))])
        self.assertIn("Trang điểm cô dâu", reply)
        self.assertEqual(self.end_turn().pending.slot, "program")

    async def test_two_offers_require_an_anchored_selection_for_tuition(self):
        await self.ask("Bên mình dạy trang điểm những khóa nào?", plan(facts=["discovery"],
                       operations=[op("discovery", g.DISCOVERY)], skills=["discovery"], field="trang điểm"),
                       results=[proof(catalog("trang điểm", [("Chuyên viên trang điểm", "STD"), ("Trang điểm cô dâu", "STC")]))])
        self.end_turn()
        reply = await self.ask("Cái khóa vừa nhắc giá bao nhiêu?", plan("offered", ["tuition"],
                               [op("tuition", g.TUITION)], ["tuition"], choice=1))
        self.assertIn("khóa nào", reply)
        state = self.end_turn()
        self.assertIsNone(state.verified)
        self.assertEqual(len(state.offered), 2)
        self.assertEqual(len(self.operations), 1)

    async def test_unsupported_operational_fact_does_not_suppress_supported_fee(self):
        reply = await self.ask(f"Học phí chuẩn và số suất của {BEVERAGE}?", plan("new", ["tuition", "operational"],
                               [op("tuition", g.TUITION)], ["tuition"], name=BEVERAGE), results=[proof(tuition(BEVERAGE))])
        self.assertIn("36 triệu đồng", reply)
        self.assertIn("chưa xác nhận được thông tin lớp", reply)
        self.assertEqual(self.end_turn().unresolved, ("operational",))

    async def test_beginner_clarification_preserves_options_for_explicit_selection(self):
        await self.ask("Có khóa nào về pha chế?", plan(facts=["discovery"],
                       operations=[op("discovery", g.DISCOVERY)], skills=["discovery"], field="pha chế"),
                       results=[proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PDB")]))])
        self.end_turn()
        reply = await self.ask("Khóa nào hợp với người mới?", plan("new", ["suitability"], missing="program"))
        self.assertIn("đầu vào", reply)
        self.assertEqual(len(self.end_turn().offered), 2)
        reply = await self.ask("Em chọn khóa đầu tiên", plan("offered", choice=1, selection_reference="khóa đầu tiên",
                                                           missing="aspect"),
                               results=[proof(standard(BEVERAGE, "PTH", "điều kiện đầu vào"))])
        self.assertIn(BEVERAGE, reply)
        self.assertIn("đầu vào dành cho người mới", reply)
        self.assertEqual(self.end_turn().verified.name, BEVERAGE)

    async def test_asr_ambiguity_requires_delivered_offer_and_positive_confirmation(self):
        wrong = "nghiệp vụ bếp trường"
        unanchored = plan("new", ["curriculum"], [op("curriculum", g.COURSE_KNOWLEDGE)], ["knowledge"], name=CHEF)
        await self.ask(f"Nội dung {wrong}?", unanchored)
        self.assertEqual(self.operations, [])
        self.end_turn()
        request = plan("new", ["curriculum"], [op("curriculum", g.COURSE_KNOWLEDGE)], ["knowledge"], name=wrong)
        fixture = standard(CHEF, "NBT", "giáo trình")
        response = await self.ask(f"Nội dung {wrong}?", request, results=[proof(fixture)])
        self.assertIn("đúng không", response)
        self.assertIsNone(self.end_turn(drained=False).verified)
        response = await self.ask("Dạ đúng", plan("confirm"))
        self.assertNotIn(CHEF, response)
        self.end_turn()
        await self.ask(f"Nội dung {wrong}?", request, results=[proof(fixture)])
        state = self.end_turn()
        self.assertIsNone(state.verified)
        self.assertEqual(state.pending.candidate.name, CHEF)
        response = await self.ask("Dạ đúng", plan("confirm", ["roadmap"], [op("roadmap", g.ROADMAP)], ["roadmap"]),
                                  results=[proof({**roadmap(CHEF), "course_code": "NBT"})])
        self.assertIn("lộ trình", response)
        self.assertEqual(self.operations[-1][3], {"course_name_or_code": "NBT"})
        self.assertEqual(self.end_turn().verified.name, CHEF)

    async def test_switch_fences_immediately_when_replacement_interrupted(self):
        self.call.consultation_context = self.verified(CHEF, "NBT")
        request = plan("new", ["overview"], [op("overview", g.DISCOVERY)], ["discovery"], name=BAKING)
        response = await self.ask("Tôi đổi sang Bánh kinh doanh", request,
                                  results=[proof(catalog(BAKING, [(BAKING, "BKD")]))])
        self.assertIn(BAKING, response)
        self.assertIsNone(self.call.consultation_context.verified)
        self.end_turn(drained=False, reason="interrupted")
        response = await self.ask("Giá sao?", plan("current", ["tuition"], [op("tuition", g.TUITION)], ["tuition"]))
        self.assertIn("khóa nào", response)
        self.assertEqual(len(self.operations), 1)

    async def test_bare_city_does_not_select_previously_offered_program(self):
        prior = self.verified(BEVERAGE, "PTH")
        self.call.consultation_context = Context(requested=BEVERAGE, verified=prior.verified,
                                                  offered=(prior.verified,), pending=Question("city", BEVERAGE, ("location",)))
        await self.ask(CITY, plan("offered", operations=[op("location", g.DISCOVERY)], skills=["location"],
                                  choice=1, city=CITY),
                       results=[proof(catalog(BEVERAGE, [(BEVERAGE, "PTH")], CITY))])
        self.assertEqual(self.operations[-1][3], {"topic": BEVERAGE, "city": CITY})
        self.assertEqual(self.end_turn().verified.name, BEVERAGE)

    async def test_ambiguous_unrelated_unverified_and_expired_fees(self):
        for candidate in (proof([]), proof(tuition(CHEF)), proof({**tuition(BAKING), "ambiguous": True}),
                          proof(tuition(BAKING), age=-10),
                          proof({**tuition(BAKING), "attribution": {"verified": False}})):
            reply = await self.ask(f"Giá của {BAKING}?", plan("new", ["tuition"], [op("tuition", g.TUITION)],
                                   ["tuition"], name=BAKING), results=[candidate])
            self.assertNotIn("triệu", reply)
            self.assertIsNone(self.end_turn().verified)

    async def test_contradictory_same_turn_identity_suppresses_claims(self):
        reply = await self.ask(f"Học phí và lộ trình của {PASTRY}", plan("new", ["tuition", "roadmap"],
                               [op("tuition", g.TUITION), op("roadmap", g.ROADMAP)], ["tuition", "roadmap"], name=PASTRY),
                               results=[proof({**tuition(PASTRY), "course_code": "AA"}),
                                        proof({**roadmap(PASTRY), "course_code": "BB"})])
        self.assertNotIn("triệu", reply)
        self.assertIsNone(self.end_turn().verified)

    async def test_certificates_and_curated_academic_excerpts(self):
        knowledge = standard(BEVERAGE, "PTH", "giáo trình", blocks=[
            {"aspect": "curriculum", "source": "manual_editor", "curation_status": "advisor_curated",
             "tier": "TIER_2_PROGRAM", "excerpt": "Học viên thực hành pha chế cà phê."},
            {"aspect": "curriculum", "source": "manual_editor", "curation_status": "advisor_curated",
             "tier": "TIER_2_PROGRAM", "excerpt": "Học viên thực hành phối vị đồ uống."},
        ])
        response = await self.ask(f"{BEVERAGE} sẽ học những gì?", plan("new", ["curriculum"],
                                  [op("curriculum", g.COURSE_KNOWLEDGE)], ["knowledge"], name=BEVERAGE),
                                  revise(excerpts=[{"result": 1, "passage": 2}]), results=[proof(knowledge)])
        self.assertIn("phối vị", response)
        self.end_turn()
        certificate = standard(BEVERAGE, "PTH", "chứng chỉ", certificate={
            "status": "ok", "curation_level": "crm_verified", "is_template": False,
            "course": BEVERAGE, "certificate_leaf": {"text": "Chứng chỉ đào tạo"},
        })
        reply = await self.ask("Hoàn tất thì nhận giấy gì?", plan("current", ["certificate"],
                               [op("certificate", g.COURSE_KNOWLEDGE)], ["knowledge"]), results=[proof(certificate)])
        self.assertEqual(self.operations[-1][3]["aspect"], "chứng chỉ")
        self.assertIn("Chứng chỉ của khóa này là", reply)

    async def test_skill_selection_bounds_authority_and_records_activation(self):
        for tool in (g.TUITION, g.ADMISSIONS, "arbitrary_resource"):
            await self.ask("Học phí khóa thứ nhất?", plan("offered", ["tuition"], [op("tuition", tool)],
                                                         ["tuition"], choice=1, selection_reference="thứ nhất"))
            self.end_turn()
        self.assertEqual(self.operations, [])
        codes = [entry.kwargs.get("code") for entry in self.emit.call_args_list]
        self.assertIn("instruction_disclosed", codes)
        self.assertIn("operation_rejected", codes)
        self.assertNotIn("operation_authorized", codes)

    async def test_budget_and_duplicate_prevention(self):
        self.manifest["max_calls"] = 1
        request = plan("new", ["tuition", "roadmap"], [op("tuition", g.TUITION), op("tuition", g.TUITION),
                       op("roadmap", g.ROADMAP)], ["tuition", "roadmap"], name=PASTRY)
        await self.ask(f"Học phí và lộ trình {PASTRY}", request, results=[proof(tuition(PASTRY))])
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertIn("repeated_operation", [entry.kwargs.get("reason") for entry in self.emit.call_args_list])
        self.assertIn("turn_budget_exhausted", [entry.kwargs.get("reason") for entry in self.emit.call_args_list])

    async def test_snapshot_revocation_at_execution_and_playback(self):
        snapshot = self.cache.current()
        async def revoke():
            self.cache.revoke()
            return proof(tuition(PASTRY))
        request = plan("new", ["tuition"], [op("tuition", g.TUITION)], ["tuition"], name=PASTRY)
        reply = await self.ask(f"Học phí {PASTRY}", request, results=[revoke])
        self.assertNotIn("triệu", reply)
        self.assertIsNone(self.call.consultation_pending)
        self.cache.snapshot = snapshot
        await self.ask(f"Học phí {PASTRY}", request, results=[proof(tuition(PASTRY))])
        self.assertIsNotNone(self.call.consultation_pending)
        self.cache.revoke()
        self.assertIsNone(self.end_turn().verified)

    async def test_end_of_stream_after_partial_transport_write_does_not_publish(self):
        await self.ask(f"Học phí {PASTRY}", plan("new", ["tuition"], [op("tuition", g.TUITION)], ["tuition"], name=PASTRY),
                       results=[proof(tuition(PASTRY))])
        self.assertIsNotNone(self.call.consultation_pending)
        self.assertIsNone(self.end_turn(drained=False).verified)
        self.assertIsNone(self.call.consultation_pending)
        self.assertEqual(self.call.playback_result, "failed")

    async def test_narrowed_snapshot_blocks_manifest_operation(self):
        entries = [asdict(entry) for entry in self.cache.current().entries]
        next(entry for entry in entries if entry["id"] == SKILLS["tuition"])["operations"] = []
        self.cache.install(wire(entries))
        await self.ask(f"Học phí {PASTRY}", plan("new", ["tuition"], [op("tuition", g.TUITION)], ["tuition"], name=PASTRY))
        self.assertEqual(self.operations, [])
        self.assertEqual(len(self.requests), 1)

    async def test_initial_model_gets_pinned_skill_and_contextual_guidance(self):
        await self.ask("Em muốn tìm hiểu về pha chế", plan(facts=["discovery"], operations=[op("discovery", g.DISCOVERY)],
                       skills=["discovery"], field="pha chế"),
                       results=[proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PDB")]))])
        prompt = self.requests[0]["messages"][0]["content"]
        self.assertIn("Mục tiêu đi làm chưa xác định ngành", prompt)
        self.assertIn("Chỉ giới thiệu lựa chọn trong danh mục khi có liên hệ rõ", prompt)
        self.assertIn("Chỉ dùng mức học phí chuẩn", prompt)
        self.assertEqual(len(self.requests), 1)

    async def test_recovery_has_rejected_proposal_without_unearned_lookup(self):
        reply = await self.ask(f"Cho em tìm hiểu khóa {BEVERAGE}", plan("new", ["overview"],
                               [op("overview", g.TUITION)], ["tuition"], name=BEVERAGE),
                               revise([op("overview", g.DISCOVERY)]), results=[proof(catalog(BEVERAGE, [
                                   (BEVERAGE, "PTH")]))])
        self.assertIn(BEVERAGE, reply)
        self.assertIn('"reason": "operation_outside_scope"', self.requests[1]["messages"][0]["content"])
        self.assertEqual([(call[2], call[3]) for call in self.operations], [(g.DISCOVERY, {"topic": BEVERAGE})])
        self.assertEqual(len(self.requests), 2)

    async def test_anchored_field_compiles_topic_lookup_without_academy_selection(self):
        reply = await self.ask("Có khóa nào về pha chế?", plan(facts=["discovery"], field="pha chế"),
                               results=[proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PDB")]))])
        self.assertIn(BEVERAGE, reply)
        self.assertEqual([(call[2], call[3]) for call in self.operations], [(g.DISCOVERY, {"topic": "pha chế"})])
        self.assertEqual(len(self.requests), 1)

    async def test_exact_offered_title_does_not_require_redundant_ordinal(self):
        await self.ask("Có khóa nào về pha chế?", plan(facts=["discovery"], field="pha chế"),
                       results=[proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PDB")]))])
        self.end_turn()
        reply = await self.ask(f"Em chọn {BEVERAGE}", plan("offered", name=BEVERAGE))
        self.assertIn(BEVERAGE, reply)
        self.assertEqual(self.end_turn().verified.group_code, "PTH")

    async def test_duration_compiles_from_fact_despite_inconsistent_tool_and_skill(self):
        self.call.consultation_context = self.verified(PASTRY, "BBV")
        duration = standard(PASTRY, "BBV", "thời gian học", quotable_facts={
            "curation_level": "advisor_approved", "duration_hint_estimated": False, "duration_hint": "18 buổi",
        })
        reply = await self.ask("Học mất mấy buổi?", plan("current", ["duration"], [op("duration", g.ROADMAP)],
                               ["tuition"]), results=[proof(duration)])
        self.assertIn("18 buổi", reply)
        self.assertEqual([(call[2], call[3]) for call in self.operations], [
            (g.COURSE_KNOWLEDGE, {"course_code": "BBV", "aspect": "thời gian học"}),
        ])
        self.assertEqual(len(self.requests), 1)
        self.assertIn("operation_outside_scope", [event.kwargs.get("reason") for event in self.emit.call_args_list])

    async def test_unique_capability_works_with_semantic_fields_only(self):
        self.call.consultation_context = self.verified(PASTRY, "BBV")
        reply = await self.ask("Còn học phí thì sao?", {"subject":"current", "facts":["tuition"], "provider_metadata": "unused"},
                               results=[proof({**tuition(PASTRY), "course_code": "BBV"})])
        self.assertIn("36 triệu đồng", reply)
        self.assertEqual(self.operations[-1][3], {"course_code": "BBV"})

    async def test_structural_inventory_and_attributed_text_reach_the_response(self):
        decision = plan(facts=["structural"], structural_topic="organization_structure")
        data = {"status":"ok", "topic_requested":"organization_structure", "narrative_unavailable":True,
                "accredited_faculties":[{"name":"Học viện Bếp Bánh"},{"name":"Học viện Pha Chế"}]}
        text = await self.ask("Cho tôi biết học viện có những mảng nào", decision, results=[proof(data)])
        self.assertIn("Học viện Pha Chế", text)
        self.end_turn()
        source = {"status":"ok", "topic_requested":"credential_framework", "attribution":{"verified":True},
                  "spoken_content":"Mỗi chương trình công bố loại giấy chứng nhận riêng."}
        text = await self.ask("Chính sách chung về giấy chứng nhận thế nào?",
                              plan(facts=["structural"], structural_topic="credential_framework"),
                              revise(excerpts=[{"result":1,"passage":1}]), results=[proof(source)])
        self.assertIn(source["spoken_content"], text)

    async def test_single_identity_row_does_not_complete_roadmap_without_details(self):
        data = {**roadmap(PASTRY), "course_code":"BBV", "is_sequential_roadmap":False,
                "roadmap_stages":[{"stage_name":PASTRY,"stage_order":1,"sessions":18}]}
        decision = plan("new", ["roadmap"], name=f"Khóa {PASTRY}")
        reply = await self.ask(f"Lộ trình Khóa {PASTRY}", decision, results=[proof(data)])
        self.assertEqual(self.operations[-1][3], {"course_name_or_code":PASTRY})
        self.assertIn("chưa xác minh được lộ trình", reply)
        self.assertEqual(self.end_turn().verified.name, PASTRY)
        reply = await self.ask(f"Lộ trình Khóa {PASTRY}", decision,
                               results=[proof({**data,"total_sessions":18,"total_sessions_estimated":False})])
        self.assertIn("một học phần, gồm 18 buổi", reply)

    async def test_two_course_duration_comparison_is_scoped_and_can_be_partial(self):
        decision = plan(facts=["duration"], comparison_programs=[PASTRY,BEVERAGE])
        duration = standard(PASTRY,"BBV","thời gian học",quotable_facts={
            "duration_hint":"18 buổi","duration_hint_estimated":False,"curation_level":"advisor_approved"})
        reply = await self.ask(f"So sánh thời lượng {PASTRY} và {BEVERAGE}", decision,
                               results=[proof(duration), {"failure":"no_matching_data"}])
        self.assertIn("18 buổi", reply)
        self.assertIn("chưa đủ dữ liệu", reply)
        self.assertEqual([item[3]["course_name"] for item in self.operations], [PASTRY,BEVERAGE])
        self.assertIsNone(self.end_turn().verified)

    async def test_invalid_semantic_envelope_repair_preserves_bound_followup(self):
        self.call.consultation_context = self.verified(PASTRY, "BBV")
        reply = await self.ask("Còn học phí thì sao?", {"requested_fact":"tuition"},
                               {"subject":"current","facts":["tuition"]},
                               results=[proof({**tuition(PASTRY), "course_code": "BBV"})])
        self.assertIn("36 triệu đồng", reply)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.operations[-1][3], {"course_code": "BBV"})

    async def test_initial_none_and_missing_program_can_repair_named_title(self):
        response = await self.ask(f"Lộ trình khóa {BEVERAGE} gồm gì?", plan("none", ["roadmap"], missing="program"),
                                  plan("new", ["roadmap"], name=BEVERAGE), results=[proof(roadmap(BEVERAGE))])
        self.assertIn("lộ trình", response)
        self.assertEqual(self.operations[-1][3], {"course_name_or_code": BEVERAGE})

    async def test_bound_explicit_name_supersedes_inconsistent_subject(self):
        self.call.consultation_context = self.verified(CHEF, "NBT")
        response = await self.ask(f"Học phí chương trình {PASTRY}?", plan("none", ["tuition"], name=PASTRY,
                                  missing="program"), results=[proof(tuition(PASTRY))])
        self.assertIn(PASTRY, response)
        self.assertEqual(self.operations[-1][3], {"course_name": PASTRY})
        self.assertEqual(len(self.requests), 1)

    async def test_unmatched_topic_is_not_requested_again_after_recovery(self):
        reply = await self.ask("Có khóa về chế tác kính thiên văn?", plan(facts=["discovery"],
                               operations=[op("discovery", g.DISCOVERY)], field="chế tác kính thiên văn"),
                               {**revise(), "missing": "field"},
                               results=[{"failure": "no_matching_data"}, {"failure": "no_matching_data"}])
        self.assertIn("chưa có khóa phù hợp", reply)
        self.assertNotIn("lĩnh vực nào", reply)
        self.assertEqual([item[2:] for item in self.operations],
                         [(g.DISCOVERY, {"topic": "chế tác kính thiên văn"}),
                          (g.ACADEMY_MATCH, {"goal_or_interest": "chế tác kính thiên văn"})])

    async def test_unique_capability_still_requires_gateway_manifest(self):
        self.manifest["tools"] = [{"name": g.ROADMAP}]
        self.call.consultation_context = self.verified(PASTRY, "BBV")
        reply = await self.ask("Học mất mấy buổi?", plan("current", ["duration"], [op("duration", g.ROADMAP)]))
        self.assertIn("chưa xác minh", reply)
        self.assertEqual(self.operations, [])

    async def test_discovery_recovery_shortens_query_without_broadening_evidence(self):
        choice = [op("discovery", g.DISCOVERY)]
        self.manifest["tools"] = [{"name": g.DISCOVERY}]
        topic = "pha chế nâng cao"
        response = await self.ask(f"Em muốn học {topic}", plan(facts=["discovery"], operations=choice,
                                  skills=["discovery"], field=topic),
                                  {**revise(choice, ["discovery"]), "discovery_topic": "pha chế"},
                                  results=[proof([]), proof(catalog("pha chế", [(BEVERAGE, "PTH")]))])
        self.assertNotIn(BEVERAGE, response)
        self.assertEqual([item[3] for item in self.operations[-2:]], [{"topic": topic}, {"topic": "pha chế"}])
        self.assertEqual(self.end_turn().field, topic)

    async def test_discovery_recovery_cannot_change_domain_or_repeat_arguments(self):
        choice = [op("discovery", g.DISCOVERY)]
        await self.ask("Tìm khóa về pha chế", plan(facts=["discovery"], operations=choice, skills=["discovery"],
                       field="về pha chế"), {**revise(choice, ["discovery"]), "discovery_topic": "nấu ăn"},
                       results=[proof([]), proof([])])
        self.assertEqual([item[2:] for item in self.operations],
                         [(g.DISCOVERY, {"topic": "về pha chế"}), (g.ACADEMY_MATCH, {"goal_or_interest": "về pha chế"})])
        self.assertIn("repeated_operation", [event.kwargs.get("reason") for event in self.emit.call_args_list])

    async def test_discovery_uses_independent_academy_membership_and_withholds_ranked_mismatch(self):
        topic, academy, wrong = "thiết kế", "Học viện Thiết kế", "Digital Marketing Trực tuyến"
        self.generations.append({"answer": f"Em gợi ý {wrong}.", "evidence_ids": [], "offered_programs": []})
        response = await self.ask("Mình muốn học thiết kế.", plan(facts=["discovery"], field=topic),
            results=[proof(catalog(topic, [(wrong, "DMT")])),
                     proof({"status": "ok", "matched_academy": {"name": academy, "is_active": True}}),
                     proof({"status": "ok", "academy": academy, "programs": [
                         {"course_name": "3D Animation", "course_code": "ANI"}]})])
        self.assertIn("3D Animation", response)
        self.assertNotIn(wrong, response)
        self.assertEqual([tool for _, _, tool, _ in self.operations],
                         [g.DISCOVERY, g.ACADEMY_MATCH, g.ACADEMY_PROGRAMS])
        self.assertEqual([program.name for program in self.end_turn().offered], ["3D Animation"])

    async def test_directory_selection_uses_exact_membership_across_turns(self):
        academy = "Học viện CNTT"
        course = "Data Analyst"
        directory = {"status": "ok", "topic_requested": "organization_structure",
                     "accredited_faculties": [{"name": academy}]}
        await self.ask("Trường có những học viện nào?", plan(facts=["structural"], structural_topic="organization_structure"),
                       results=[proof(directory)])
        self.assertEqual(self.end_turn().directory[0][0], academy)
        listing = {"status": "ok", "academy": academy, "programs": [{"course_name": course, "course_code": "DATA"}]}
        answer = await self.ask(f"Liệt kê các khóa của {academy}.",
                                plan(facts=["discovery"], field=academy, program_examples=True),
                                results=[proof(listing)])
        self.assertIn(course, answer)
        self.assertEqual(self.operations[-1][2:], (g.ACADEMY_PROGRAMS, {"academy_name": academy}))
        self.assertEqual(self.end_turn().academy, academy)
        await self.ask("Cho mình xem thêm khóa của học viện đó.",
                       plan(facts=["discovery"], program_examples=True, academy_reference=academy),
                       results=[proof(listing)])
        self.assertEqual(self.operations[-1][2:], (g.ACADEMY_PROGRAMS, {"academy_name": academy}))

    async def test_zero_ranked_results_can_recover_through_aliased_academy(self):
        topic, academy, course = "nghề làm đẹp", "Học viện Chăm sóc sắc đẹp", "Chăm sóc và điều trị da"
        self.manifest["max_calls"] = 4
        answer = await self.ask(f"Cho mình xem các khóa {topic}.", plan(facts=["discovery"], field=topic),
                                {**revise([op("discovery", g.DISCOVERY)]), "discovery_topic": "làm đẹp"},
                                {**revise(), "eligible_ids": [1]},
                                results=[{"failure": "no_matching_data"},
                                         {"failure": "no_matching_data"},
                                         proof({"status": "ok", "matched_academy": {"name": academy, "is_active": True}}),
                                         proof({"status": "ok", "academy": academy, "programs": [{"course_name": course}]})])
        self.assertIn(course, answer)
        self.assertEqual([item[2] for item in self.operations],
                         [g.DISCOVERY, g.DISCOVERY, g.ACADEMY_MATCH, g.ACADEMY_PROGRAMS])

    async def test_business_match_is_a_lead_without_course_suitability(self):
        goal, academy, course = "mở quán pub", "Học viện Marketing", "Marketing cơ bản"
        self.discovery_plans.append({"interests": [], "exclusions": [], "explore": True})
        answer = await self.ask(f"Em muốn {goal}, nên học khóa nào?",
                                plan(facts=["discovery"], goal_kind="business", goal_evidence=goal),
                                results=[proof({"status": "ok", "matched_academy": {"name": academy, "is_active": True}}),
                                         proof({"status": "ok", "academy": academy, "programs": [{"course_name": course}]})])
        self.assertNotIn(course, answer)
        self.assertEqual(self.end_turn().offered, ())
        self.assertEqual([item[2:] for item in self.operations],
                         [(g.ACADEMY_MATCH, {"goal_or_interest": goal}), (g.ACADEMY_PROGRAMS, {"academy_name": academy})])

    def test_only_observed_editorial_markup_is_normalized_in_scoped_curriculum(self):
        course, aspect = "Nhiếp ảnh cơ bản", "nội dung khóa học"
        operation = Operation("curriculum", g.COURSE_KNOWLEDGE, {"course_name": course, "aspect": aspect}, "")
        block = {"aspect": "curriculum", "title": course, "tier": "TIER_2_PROGRAM",
                 "source": "manual_editor", "curation_status": "advisor_curated"}
        for text, expected in (
            ("[Khoá học] giới thiệu kỹ thuật đo sáng.", ""),
            ("[Khoá học] (tài liệu) xem thêm.", "curriculum_content_blocked"),
            ("[Khoá học] giới thiệu đo sáng. Đảm bảo có việc.", "curriculum_content_blocked"),
            ("[ẩn] giới thiệu đo sáng.", "curriculum_content_blocked"),
        ):
            with self.subTest(text=text):
                content = standard(course, "NACB", aspect, blocks=[{**block, "excerpt": text}])
                result = interpret(operation, proof(content), Context(requested=course), lambda _: False)
                self.assertEqual(result.failure, expected)
                if not expected:
                    self.assertEqual(result.text, "Khoá học giới thiệu kỹ thuật đo sáng.")
        result = interpret(operation, proof(standard(course, "NACB", aspect)), Context(requested=course), lambda _: False)
        self.assertEqual(result.failure, "course_evidence_unrelated")

    async def test_positive_interests_survive_unrelated_exclusion_and_are_independently_recovered(self):
        first, second = "thiết kế", "âm nhạc"
        academy = "Học viện Thiết kế"
        self.manifest["max_calls"] = 4
        self.discovery_plans.append({"interests": [first, second], "exclusions": ["nấu ăn"]})
        result = await self.ask(
            "Tôi thích thiết kế và âm nhạc, không học nấu ăn.",
            plan(facts=["discovery"], field=first),
            {**revise(), "eligible_ids": [1]}, revise(), {**revise(), "eligible_ids": [1]},
            results=[proof(catalog(first, [("Marketing căn bản", "MKT")])),
                     proof(catalog(second, [("Âm nhạc cơ bản", "AM1"), ("Âm nhạc và nấu ăn", "AM2")])),
                     proof({"status": "ok", "matched_academy": {"name": academy, "is_active": True}}),
                     proof({"status": "ok", "academy": academy, "programs": [
                         {"course_name": "3D Animation", "course_code": "ANI"}]})])
        self.assertIn("Âm nhạc cơ bản", result)
        self.assertIn("3D Animation", result)
        self.assertNotIn("nấu ăn", result)
        self.assertNotIn("Marketing căn bản", result)
        self.assertEqual(self.end_turn().discovery.exclusions, ("nấu ăn",))

    async def test_alternate_knowledge_query_uses_verified_code_and_same_fact(self):
        course = "Nhiếp ảnh cơ bản"
        primary = standard(course, "NACB", "giáo trình")
        alternate = standard(course, "NACB", "nội dung khóa học", blocks=[{
            "aspect": "curriculum", "title": course, "tier": "TIER_2_PROGRAM",
            "source": "manual_editor", "curation_status": "advisor_curated",
            "excerpt": "Thực hành bố cục và đo sáng.",
        }])
        self.generations.append({"answer": "Thực hành bố cục và đo sáng.", "evidence_ids": ["ev-2"]})
        self.validations.append({"approved": True, "issues": []})
        answer = await self.ask(f"Khóa {course} dạy gì?", plan("new", ["curriculum"], name=course),
                                {**revise(), "retry_facts": ["curriculum"]},
                                results=[proof(primary), proof(alternate)])
        self.assertIn("đo sáng", answer)
        self.assertEqual(self.operations[-1][3], {"group_code": "NACB", "aspect": "nội dung khóa học"})

    async def test_exclusion_routes_to_directory_and_drops_disallowed_labels(self):
        self.discovery_plans.append({"interests": [], "exclusions": ["bếp"], "explore": True})
        response = await self.ask("Có những ngành nào ngoài ngành bếp?", plan(facts=["discovery"], field="bếp"),
            {**revise(), "eligible_academies": ["Học viện Đầu Bếp", "Học viện Âm nhạc"]},
            results=[proof({"status": "ok", "topic_requested": "organization_structure", "accredited_faculties": [
                {"name": "Học viện Đầu Bếp"}, {"name": "Học viện Âm nhạc"}]})])
        self.assertIn("Học viện Âm nhạc", response)
        self.assertNotIn("Học viện Đầu Bếp", response)
        self.assertEqual(self.operations[0][2:], (g.STRUCTURAL_KNOWLEDGE, {"topic": "organization_structure"}))
        self.assertEqual(self.end_turn().discovery.exclusions, ("bếp",))

    async def test_discovery_multiple_interests_and_explicit_replacement(self):
        self.discovery_plans.append({"interests": ["pha chế", "trang điểm"], "exclusions": []})
        await self.ask("Mình quan tâm pha chế và trang điểm.", plan(facts=["discovery"], field="pha chế"),
                       results=[proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PCB")])),
                                proof(catalog("trang điểm", [("Chuyên viên trang điểm", "STD")]))])
        self.assertEqual(self.end_turn().discovery.interests, ("pha chế", "trang điểm"))
        self.discovery_plans.append({"interests": ["âm nhạc"], "exclusions": [], "update": "replace"})
        await self.ask("Mình chuyển sang âm nhạc.", plan(facts=["discovery"], field="âm nhạc"),
                       results=[proof(catalog("âm nhạc", [("Lý thuyết âm nhạc", "AM1"), ("Âm nhạc cơ bản", "AM2")]))])
        self.assertEqual(self.end_turn().discovery.interests, ("âm nhạc",))

    async def test_unanchored_exclusion_does_not_turn_into_unrestricted_discovery(self):
        self.discovery_plans.append({"interests": ["bếp"], "exclusions": ["bếp", "ẩm thực"], "explore": True})
        await self.ask("Có ngành nào ngoài bếp không?", plan(facts=["discovery"], field="bếp"))
        self.assertEqual(self.operations, [])
        state = self.end_turn()
        self.assertTrue(state.discovery.uncertain_exclusion)
        self.assertEqual(state.offered, ())

    async def test_conflicting_broad_plan_cannot_reuse_preference_as_positive_topic(self):
        self.discovery_plans.extend([{"interests": ["bếp"], "exclusions": [], "explore": True}] * 2)
        await self.ask("Có ngành nào ngoài bếp không?", plan(facts=["discovery"], field="bếp",
                                                            preferences=["bếp"]))
        self.assertEqual(self.operations, [])
        self.assertTrue(self.end_turn().discovery.uncertain_exclusion)

    async def test_playbook_informs_clarification_without_publishing_its_text(self):
        guidance = {"status": "ok", "playbooks": [{"content": "Trao đổi về mục tiêu sau khi học."}]}
        reply = await self.ask("Em muốn được định hướng học nghề", plan(facts=["guidance"],
                               operations=[op("guidance", g.PLAYBOOKS)], skills=["consultation-playbook"],
                               aspect="định hướng học nghề"), {**revise(), "missing": "goal"}, results=[proof(guidance)])
        self.assertIn("học để đi làm", reply)
        self.assertNotIn(guidance["playbooks"][0]["content"], reply)
        self.assertIn(guidance["playbooks"][0]["content"], self.requests[-1]["messages"][0]["content"])

    async def test_pending_publication_does_not_cross_session_or_generation(self):
        other_id = "another-call"
        other = self.calls[other_id] = events.Call("1007", turn=1)
        self.call.consultation_context = self.verified(BEVERAGE, "PTH")
        await self.ask("Học phí khóa đó?", plan("current", ["tuition"], [op("tuition", g.TUITION)], ["tuition"]),
                       call_id=other_id)
        self.assertEqual(self.operations, [])
        self.assertIsNone(self.end_turn(call=other, call_id=other_id).verified)
        await self.ask(f"Học phí {PASTRY}", plan("new", ["tuition"], [op("tuition", g.TUITION)], ["tuition"], name=PASTRY),
                       results=[proof(tuition(PASTRY))])
        owner = events.playback_owner(self.call_id)
        self.call.generation += 1
        self.call.playback_generation = self.call.generation
        self.call.expected_samples = 100
        self.call.playback_turn = self.call.turn
        events.playback_end(self.call_id, "end-of-stream", owner=owner, drained=True)
        self.assertEqual(self.call.expected_samples, 100)
        self.assertIsNone(self.call.consultation_context.verified)

    async def test_hangup_cancels_pending_business_execution(self):
        waiting = asyncio.Event()
        async def block():
            waiting.set()
            await asyncio.Event().wait()
        self.plans.append(plan("new", ["tuition"], [op("tuition", g.TUITION)], ["tuition"], name=PASTRY))
        self.answers.append(block)
        task = asyncio.create_task(self.model.generate(self.call_id, f"Học phí {PASTRY}", {}, {}))
        await asyncio.wait_for(waiting.wait(), 1)
        events.end(self.call_id)
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertNotIn(self.call_id, self.calls)

    async def test_fast_social_and_disabled_mode(self):
        self.assertIn("trợ lý", await self.ask("Xin chào"))
        self.assertEqual(self.requests, [])
        self.gateway.assert_not_awaited()
        with patch.dict(os.environ, {"AAU_MCP_ENABLED": "false"}):
            self.model.post.side_effect = None
            self.model.post.return_value = (b'{"choices":[{"message":{"content":"Simple reply"}}]}', "", 200, .01)
            self.assertEqual(await self.model.generate(self.call_id, "Hi", {}, {}), "Simple reply")
        self.gateway.assert_not_awaited()
