"""Offline orchestration tests. No live inference or MCP requests."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from src import consultation, voice_agent, voice_events
from test_grounding import COURSE, roadmap, tuition


def llm_result(content=None, calls=None):
    message = {"content": content, "reasoning_content": "private inference deliberation"}
    if calls is not None:
        message["tool_calls"] = calls
    return json.dumps({"choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": message}]}).encode(), "", 200, 0.01


def invocation(number, name="aau_match_academy_by_goal"):
    return {"id": f"call_{number}", "type": "function", "function": {
        "name": name, "arguments": json.dumps({"goal_or_interest": "làm bánh"})}}


class ConsultationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.adapter = AsyncMock()
        self.call_id = "aau-test"
        self.addCleanup(voice_events.calls.pop, self.call_id, None)
        voice_events.calls[self.call_id] = voice_events.Call("1008", turn=1)
        self.manifest = {"tools": [{"name": "aau_match_academy_by_goal", "description": "Public lookup", "parameters": {"type": "object"}}], "max_calls": 2}

    async def answer(self, text="Tôi muốn học làm bánh."):
        return await consultation.answer(self.adapter, self.call_id, "fixture-model",
                                         [{"role": "system", "content": "old"},{"role": "user", "content": text}], text,
                                         voice_agent.parse_json, voice_agent.final_content, lambda _: False)

    async def test_general_greeting_skips_model_and_gateway(self):
        with patch.object(consultation, "gateway_request", new_callable=AsyncMock) as gateway:
            self.assertEqual(await self.answer("Xin chào."), consultation.GREETING)
            gateway.assert_not_awaited()
            self.adapter.post.assert_not_awaited()

    async def test_results_match_assistant_tool_ids_and_duplicate_lookup_is_reused(self):
        self.adapter.post.side_effect = [llm_result(calls=[invocation(1), invocation(2)]),
                                         llm_result("Bạn có thể tìm hiểu chương trình làm bánh.")]
        with patch.object(consultation, "gateway_request", side_effect=[self.manifest, {"content": "Chương trình làm bánh"}]) as gateway, \
                patch.object(voice_events, "emit") as emit:
            text = await self.answer()
        self.assertEqual(text, "Bạn có thể tìm hiểu chương trình làm bánh.")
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
                self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)
                self.assertEqual(gateway.await_count, 2 if tool.startswith("aau_match") else 1)

    async def test_multiple_tool_calls_are_bounded_and_json_never_spoken(self):
        with patch.object(consultation, "gateway_request", side_effect=[self.manifest]) as gateway, patch.object(voice_events, "emit"):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(n) for n in range(6)])]
            self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)
            self.assertEqual(gateway.await_count, 1)
        for unsafe in ('{"secret":"raw"}', 'Tôi đã dùng aau_lookup_tuition.'):
            with (
                patch.object(consultation, "gateway_request", side_effect=[self.manifest, {"content": "public"}]),
                patch.object(voice_events, "emit"),
            ):
                self.adapter.post.side_effect = [llm_result(calls=[invocation(1)]), llm_result(unsafe)]
                self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)

    async def test_hangup_cancels_pending_gateway_call(self):
        started = asyncio.Event()
        async def request(_, method, *args):
            if method == "GET":
                return self.manifest
            started.set()
            await asyncio.sleep(10)

        self.adapter.post.side_effect = [llm_result(calls=[invocation(1)])]
        with patch.object(consultation, "gateway_request", side_effect=request), patch.object(voice_events, "emit"):
            task = asyncio.create_task(self.answer())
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
                return self.manifest
            records.append((payload["call_id"], payload["turn"]))
            await asyncio.sleep(0)
            return {"content": "Bánh Âu" if payload["call_id"] == self.call_id else "Bánh mì"}

        async def ask(call_id, result):
            provider = AsyncMock()
            provider.post.side_effect = [llm_result(calls=[invocation(1)]), llm_result(result)]
            answer = await consultation.answer(provider, call_id, "fixture", [{"role": "system", "content": "old"}],
                                               "Tư vấn khóa bánh", voice_agent.parse_json, voice_agent.final_content, lambda _: False)
            tool_message = provider.post.await_args.kwargs["json"]["messages"][-1]
            self.assertEqual(json.loads(tool_message["content"])["external_reference"], answer)
            return answer

        with patch.object(consultation, "gateway_request", side_effect=gateway), patch.object(voice_events, "emit"):
            result = await asyncio.gather(ask(self.call_id, "Bánh Âu"), ask(other_id, "Bánh mì"))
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
                self.assertEqual(await self.answer(caller), consultation.SAFE_FALLBACK)
                self.assertEqual(emit.call_args.kwargs["grounding"], "none")
                self.adapter.post.assert_not_awaited()

    async def test_general_reference_cannot_promote_numeric_or_tuition_claims(self):
        for proposed in ("Khóa B có học phí 5000000 đồng.", "Khóa B có phí năm triệu đồng."):
            self.adapter.post.side_effect = [llm_result(calls=[invocation(1)]), llm_result(proposed)]
            with (
                patch.object(consultation, "gateway_request", side_effect=[self.manifest, {"content": tuition("Khóa A", "5 triệu đồng")}]),
                patch.object(voice_events, "emit") as emit,
            ):
                self.assertEqual(await self.answer(), consultation.SAFE_FALLBACK)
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
