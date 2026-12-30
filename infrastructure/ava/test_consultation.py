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
        self.answers = []
        self.operations = []
        self.requests = []
        self.model.post = AsyncMock(side_effect=self.infer)
        self.manifest = {"tools": [{"name": name} for name in consultation.BUSINESS_TOOLS], "max_calls": 3}
        self.gateway = self.enterContext(patch.object(consultation, "gateway_request", side_effect=self.lookup))

    async def infer(self, *args, **kwargs):
        payload = kwargs["json"]
        self.requests.append(payload)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        name = payload["tools"][0]["function"]["name"]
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
        for sentence in ("Khóa Bánh Việt kéo dài bao lâu?", "Mất cỡ bao nhiêu buổi để học hết Bánh Việt?"):
            answer = await self.ask(sentence, plan("new", ["duration"], [op("duration", g.COURSE_KNOWLEDGE)],
                                                   ["knowledge"], name=PASTRY), results=[proof(duration)])
            self.assertIn("khoảng 48 buổi", answer)
            self.assertIn("chưa tính thời gian chờ", answer)
            self.end_turn()
        self.assertEqual([item[3] for item in self.operations], [
            {"course_name": PASTRY, "aspect": "thời gian học"}, {"group_code": "BBV", "aspect": "thời gian học"},
        ])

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
        self.assertIn("giới thiệu tối đa hai lựa chọn", prompt)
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
                               {**revise(), "missing": "field"}, results=[{"failure": "no_matching_data"}])
        self.assertIn("chưa có khóa phù hợp", reply)
        self.assertNotIn("lĩnh vực nào", reply)

    async def test_unique_capability_still_requires_gateway_manifest(self):
        self.manifest["tools"] = [{"name": g.ROADMAP}]
        self.call.consultation_context = self.verified(PASTRY, "BBV")
        reply = await self.ask("Học mất mấy buổi?", plan("current", ["duration"], [op("duration", g.ROADMAP)]))
        self.assertIn("chưa xác minh", reply)
        self.assertEqual(self.operations, [])

    async def test_discovery_recovery_shortens_topic_and_keeps_better_evidence(self):
        choice = [op("discovery", g.DISCOVERY)]
        for evidence in ([], catalog("về pha chế", [("Chuyên đề pha chế", "DCP")])):
            response = await self.ask("Em muốn học về pha chế", plan(facts=["discovery"], operations=choice,
                                      skills=["discovery"], field="về pha chế"),
                                      {**revise(choice, ["discovery"]), "discovery_topic": "pha chế"},
                                      results=[proof(evidence), proof(catalog("pha chế", [(BEVERAGE, "PTH"), ("Pha chế đặc biệt", "PDB")]))])
            self.assertIn(BEVERAGE, response)
            self.assertEqual([item[3] for item in self.operations[-2:]], [{"topic": "về pha chế"}, {"topic": "pha chế"}])
            self.assertEqual(self.end_turn().field, "pha chế")

    async def test_discovery_recovery_cannot_change_domain_or_repeat_arguments(self):
        choice = [op("discovery", g.DISCOVERY)]
        await self.ask("Tìm khóa về pha chế", plan(facts=["discovery"], operations=choice, skills=["discovery"],
                       field="về pha chế"), {**revise(choice, ["discovery"]), "discovery_topic": "nấu ăn"},
                       results=[proof([])])
        self.assertEqual(len(self.operations), 1)
        self.assertIn("repeated_operation", [event.kwargs.get("reason") for event in self.emit.call_args_list])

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
