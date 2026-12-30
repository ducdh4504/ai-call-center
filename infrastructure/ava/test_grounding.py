"""Synthetic AAU voice contracts. No customer data or live calls."""
import unittest

from src import grounding

COURSE = "Nghiệp vụ Bếp Trưởng Bếp Bánh"


def tuition(course=COURSE, fee="36 triệu đồng"):
    return {"status": "ok", "course_name": course, "pricing_type": "sequential_roadmap",
            "primary_fee_spoken": fee, "attribution": {"source": "fixture", "verified": True}}


def roadmap(course=COURSE):
    return {"status": "ok", "course_name": course, "pricing_type": "sequential_roadmap",
            "is_sequential_roadmap": True, "roadmap_stages": [
                {"stage_order": 1, "stage_name": "Bánh Âu cơ bản"},
                {"stage_order": 2, "stage_name": "Nghiệp vụ Bếp chính"},
                {"stage_order": 5, "stage_name": "Bếp Trưởng Quản lý"},
            ], "attribution": {"verified": True}}


class GroundingTests(unittest.TestCase):
    def test_review_price_cannot_be_replaced_by_first_stage_or_roadmap_total(self):
        record = {**tuition(), "pricing_type": "needs_crm_review",
                  "primary_fee_spoken": "đóng theo từng chặng, chặng đầu 36 triệu đồng"}
        self.assertIsNone(grounding.extract_program(grounding.TUITION, record, COURSE))
        self.assertEqual(grounding.program_failure(grounding.TUITION, record, COURSE), "tuition_needs_review")

    def test_nonsequential_options_and_code_mismatch(self):
        record = {**roadmap(), "course_code": "TEST", "pricing_type": "single_package",
                  "is_sequential_roadmap": False, "total_tuition_spoken": "55 triệu đồng"}
        record["roadmap_stages"][1]["stage_order"] = 1
        fact = grounding.extract_program(grounding.ROADMAP, record, COURSE, "TEST")
        self.assertEqual(len(fact.levels), 3)
        spoken = grounding.render_program([fact], 175)
        self.assertIn("lựa chọn", spoken)
        self.assertNotIn("55 triệu", spoken)
        self.assertIsNone(grounding.extract_program(grounding.ROADMAP, record, COURSE, "OTHER"))

    def test_elective_distinct_codes_allow_duplicate_names_and_punctuation(self):
        record = {**roadmap(), "pricing_type": "elective_modules", "is_sequential_roadmap": False}
        record["roadmap_stages"] = [
            {"stage_order": 1, "stage_name": "Chuyên đề: Cà phê máy, Trà", "stage_code": "01"},
            {"stage_order": 1, "stage_name": "Chuyên đề: Cà phê máy, Trà", "stage_code": "02"},
            {"stage_order": 1, "stage_name": "Let's Learn", "stage_code": "03"},
        ]
        fact = grounding.extract_program(grounding.ROADMAP, record, COURSE)
        self.assertEqual(len(fact.levels), 3)
        spoken = grounding.render_program([fact], 175)
        self.assertEqual(spoken.count("Cà phê máy, Trà"), 1)
        self.assertIn("Let's Learn", spoken)

    def test_course_name_echo_cannot_ground_an_unrelated_description(self):
        course = "Thiết kế nội thất"
        record = {"status": "ok", "course_name": course, "aspect": "giáo trình",
                  "attribution": {"verified": True}, "spoken_content": "Thiết kế nội thất tập trung vào kỹ năng pha chế."}
        # A bare verified flag is insufficient provenance for a course RAG excerpt.
        self.assertEqual(grounding.course_reference(record, {"course_name": course, "aspect": "giáo trình"}),
                         ({}, "program_evidence_unverified"))
    def test_duration_requires_exact_attributed_result_and_a_single_duration(self):
        record = {"status": "ok", "course_name": COURSE, "aspect": "thời gian học",
                  "attribution": {"verified": True}, "spoken_content": "Thời lượng học: 6 tháng."}
        self.assertEqual(grounding.extract_duration([record], COURSE, "thời gian học").duration, "6 tháng")
        for invalid in ({**record, "course_name": "Chương trình khác"},
                        {**record, "attribution": {"verified": False}},
                        {**record, "spoken_content": "Bậc cơ bản học 2 tháng, bậc nâng cao học 3 tháng."}):
            self.assertIsNone(grounding.extract_duration(invalid, COURSE, "thời gian học"))
    def test_standard_duration_preserves_estimate_and_scope(self):
        aspect = "thời gian học"
        record = {
            "status": "success", "course": COURSE, "canonical": {"name": COURSE, "code": "FIX"},
            "aspects_requested": [aspect],
            "quotable_facts": {"curation_level": "advisor_approved", "duration_hint_estimated": True,
                              "duration_hint": "48 buổi (trọn khóa 2 cấp độ, chưa tính thời gian chờ khai giảng giữa các cấp độ); ví dụ"},
            "full_program": {"available": True, "program_name": COURSE, "program_code": "FIX",
                             "total_sessions": 48, "total_sessions_estimated": True, "total_hours": 144},
        }
        result = grounding.extract_duration(record, COURSE, aspect, "FIX")
        self.assertEqual(result.duration, "khoảng 48 buổi, tương đương 144 giờ, chưa tính thời gian chờ giữa các cấp độ")
        self.assertIsNone(grounding.extract_duration(record, COURSE, aspect, "OTHER"))
        record["full_program"]["total_sessions"] = 72
        self.assertIsNone(grounding.extract_duration(record, COURSE, aspect, "FIX"))

    def test_curated_leaf_needs_program_scope_and_requested_aspect(self):
        args = {"aspect": "giáo trình"}
        record = {"status": "ok", "course": COURSE, "canonical": {"name": COURSE, "code": "FIX"},
                  "aspects_requested": ["giáo trình"], "blocks": [
            {"aspect": "curriculum", "source": "manual_editor", "curation_status": "advisor_curated",
             "tier": "TIER_3_DETAIL", "excerpt": "Học phần khác có 2 bài tập."},
            {"aspect": "curriculum", "source": "manual_editor", "curation_status": "advisor_curated",
             "tier": "TIER_2_PROGRAM", "excerpt": "Học viên làm 3 bài thực hành tạo hình."},
        ]}
        reference, failure = grounding.course_reference(record, args, COURSE, "FIX")
        self.assertFalse(failure)
        self.assertEqual(reference["excerpts"], ("Học viên làm 3 bài thực hành tạo hình.",))
        self.assertFalse(grounding.course_reference(record, {"aspect": "chứng chỉ"}, COURSE, "FIX")[0])

    def test_exact_program_curriculum_list_intro_retains_qualification(self):
        aspect = "giáo trình"
        row = {"title": f"[Nội dung khóa học] {COURSE}", "aspect": "curriculum", "source": "manual_editor",
               "curation_status": "advisor_curated", "tier": "TIER_3_DETAIL",
               "excerpt": "- Nội dung khóa học: Thực hành khoảng 5 kỹ thuật tạo hình như: Cán bột; tạo khuôn"}
        record = {"status": "ok", "course": COURSE, "canonical": {"name": COURSE, "code": "FIX"},
                  "aspects_requested": [aspect], "blocks": [row]}
        reference, _ = grounding.course_reference(record, {"aspect": aspect}, COURSE, "FIX")
        self.assertEqual(reference["excerpts"], ("Thực hành khoảng 5 kỹ thuật tạo hình.",))
        row["title"] = "[Nội dung khóa học] Một chương trình khác"
        self.assertFalse(grounding.course_reference(record, {"aspect": aspect}, COURSE, "FIX")[0])

    def test_discovery_projects_ranked_candidates_without_treating_them_as_exact_facts(self):
        args = {"topic": "Pha chế", "city": "Đà Nẵng"}
        record = {"status": "ok", **args, "candidates": [
            {"course": "Pha chế Cà phê", "group_code": "CA"},
            {"course": "Pha chế Tổng hợp", "group_code": "CB", "tuition_spoken": "50 triệu đồng"},
        ], "regional_feasibility": [
            {"course": "Pha chế Cà phê", "group_code": "CA", "declared_in_city": True, "classes": [{"seats": 10}]},
            {"course": "Pha chế Tổng hợp", "group_code": "OTHER", "declared_in_city": True},
        ]}
        self.assertEqual(grounding.consultation_reference(grounding.DISCOVERY, [record], args), {
            "courses": ["Pha chế Cà phê", "Pha chế Tổng hợp"], "group_codes": {"Pha chế Cà phê": "CA", "Pha chế Tổng hợp": "CB"},
            "city": "Đà Nẵng", "listed_in_city": ["Pha chế Cà phê"],
        })
        self.assertIsNone(grounding.extract_program(grounding.TUITION, [record], "Pha chế Cà phê"))
        for invalid in (None, [], {"status": "ok", **args}, {**record, "candidates": []},
                        {**record, "candidates": [{"title": "Tiêu đề tham khảo"}]},
                        {**record, "ambiguous": True}, {**record, "topic": "Quản trị"},
                        [record, {"status": "ok"}]):
            with self.subTest(value=invalid):
                self.assertEqual(grounding.consultation_reference(grounding.DISCOVERY, invalid, args), {})

    def test_academy_match_and_catalog_project_only_names(self):
        academy = "Học viện Quản trị"
        match = {"status": "ok", "matched_academy": {"name": academy, "is_active": True},
                 "featured_programs": [{"name": "Quản trị Nhà hàng", "tuition_reference": "100 triệu đồng"}]}
        catalog = {"status": "ok", "academy": academy,
                   "programs": [{"course_name": "Quản trị Khách sạn", "tuition_spoken": "42 triệu đồng"}]}
        self.assertEqual(grounding.consultation_reference(grounding.ACADEMY_MATCH, match, {}), {
            "academy": academy, "courses": ["Quản trị Nhà hàng"],
        })
        self.assertEqual(grounding.consultation_reference(grounding.ACADEMY_PROGRAMS, [catalog], {"academy_name": academy}), {
            "academy": academy, "courses": ["Quản trị Khách sạn"],
        })
        self.assertEqual(grounding.consultation_reference(grounding.ACADEMY_PROGRAMS, catalog, {"academy_name": "Khác"}), {})
        match["matched_academy"]["is_active"] = False
        self.assertEqual(grounding.consultation_reference(grounding.ACADEMY_MATCH, match, {}), {})

    def test_course_structure_playbook_and_admissions_remain_distinct(self):
        course = "Kỹ thuật Trang điểm"
        details = {"status": "ok", "course_name": course, "aspect": "giáo trình",
                   "spoken_content": "Thực hành tạo nền và phối màu.",
                   "attribution": {"source": "KB Leaf RAG fixture", "verified": True}}
        args = {"course_name": course, "aspect": "giáo trình"}
        projection = grounding.consultation_reference(grounding.COURSE_KNOWLEDGE, details, args)
        self.assertEqual(projection, {"course": course, "aspect": "giáo trình",
                                      "excerpt": "Thực hành tạo nền và phối màu."})
        for mismatch in ({"course_name": COURSE}, {"aspect": "chứng chỉ"}):
            self.assertEqual(grounding.consultation_reference(grounding.COURSE_KNOWLEDGE, details, {**args, **mismatch}), {})
        structure = {"status": "ok", "topic_requested": "organization_structure",
                     "accredited_faculties": [{"name": "Khoa Du lịch"}], "institutional_credentials": []}
        self.assertEqual(grounding.consultation_reference(grounding.STRUCTURAL_KNOWLEDGE, structure,
                                                         {"topic": "organization_structure"}), {"faculties": ["Khoa Du lịch"]})
        self.assertEqual(grounding.consultation_reference(grounding.STRUCTURAL_KNOWLEDGE,
                                                         {**structure, "status": "empty_for_topic"}, {}), {})
        playbook = {"status": "ok", "playbooks": [{"content": "Hỏi mục tiêu và kinh nghiệm trước khi tư vấn."}]}
        self.assertEqual(grounding.consultation_reference(grounding.PLAYBOOKS, playbook, {}),
                         {"consultation_guidance": ["Hỏi mục tiêu và kinh nghiệm trước khi tư vấn."]})
        admissions = {"status": "ok", "recommended_classes": [{"branch": "Cơ sở A", "seats_status": "Còn chỗ"}],
                      "voice_summary": "Có lớp tuần sau.", "attribution": {"verified": True}}
        self.assertEqual(grounding.consultation_reference(grounding.ADMISSIONS, admissions, {"course_name": course}), {})

    def test_negative_empty_and_query_echo_are_not_program_evidence(self):
        for value in (
            {"message": f"Không tìm thấy {COURSE}"},
            {"status": "ok", "message": f"Không tìm thấy {COURSE}"},
            {**tuition(), "message": f"Không tìm thấy {COURSE}"},
            {"status": "ok", "query_params": {"course_name": COURSE}},
            {"original_query": {"input": COURSE}},
            {"status": "missing_param", "course_name": COURSE, "attribution": {"verified": True}},
            {**tuition(), "found": False},
            {**tuition(), "error": {"code": "not_found"}},
            {**tuition(), "ambiguous": True},
            {**tuition(), "attribution": {"verified": False}},
            {**tuition(), "primary_fee_spoken": "liên hệ tư vấn trực tiếp"},
            None, [], {}, ["{}"], [{"status": "ok"}], "36 triệu đồng",
        ):
            with self.subTest(value=value):
                self.assertIsNone(grounding.extract_program(grounding.TUITION, value, COURSE))

    def test_same_amount_does_not_match_a_different_course(self):
        row = tuition("Khóa A", "5000000 đồng")
        self.assertIsNone(grounding.extract_program(grounding.TUITION, row, "Khóa B"))
        evidence = grounding.extract_program(grounding.TUITION, [row], "Khóa A")
        self.assertEqual(grounding.render_program([evidence], 175), "Khóa A có học phí chuẩn là 5 triệu đồng.")

    def test_multiple_programs_and_conflicting_tuition_abstain(self):
        row_a, row_b = tuition("Khóa A", "5 triệu đồng"), tuition("Khóa B", "8 triệu đồng")
        self.assertIsNone(grounding.extract_program(grounding.TUITION, [row_a, row_b], "Khóa A"))
        self.assertIsNone(grounding.extract_program(grounding.TUITION,
                                                   {**row_a, "matches": [row_a, row_b]}, "Khóa A"))
        self.assertIsNone(grounding.extract_program(grounding.TUITION,
                                                   {**row_a, "programs": [row_a, row_b]}, "Khóa A"))
        a = grounding.extract_program(grounding.TUITION, row_a, "Khóa A")
        b = grounding.extract_program(grounding.TUITION, row_b, "Khóa B")
        conflict = grounding.extract_program(grounding.TUITION, tuition("Khóa A", "8 triệu đồng"), "Khóa A")
        self.assertEqual(grounding.render_program([a, b], 175), "")
        self.assertEqual(grounding.render_program([a, conflict], 175), "")

    def test_exact_roadmap_and_tuition_keep_only_fields_owned_by_program(self):
        path = grounding.extract_program(grounding.ROADMAP,
                                         {**roadmap(), "total_tuition_spoken": "55 triệu đồng"}, COURSE)
        price = grounding.extract_program(grounding.TUITION,
                                          {**tuition(), "stages_spoken": [{"fee_spoken": "15 triệu đồng"}]}, COURSE)
        reply = grounding.render_program([path, price], 175)
        self.assertIn("36 triệu đồng", reply)
        self.assertIn("Bánh Âu cơ bản, Nghiệp vụ Bếp chính", reply)
        self.assertNotIn("55 triệu", reply)
        self.assertNotIn("15 triệu", reply)
        wrong = roadmap("Nghiệp vụ Bếp Trưởng")
        self.assertIsNone(grounding.extract_program(grounding.ROADMAP, wrong, COURSE))
        malformed = roadmap()
        malformed["roadmap_stages"][1]["stage_order"] = True
        self.assertIsNone(grounding.extract_program(grounding.ROADMAP, malformed, COURSE))
        malformed["roadmap_stages"][1]["stage_order"] = 1
        self.assertIsNone(grounding.extract_program(grounding.ROADMAP, malformed, COURSE))

    def test_admissions_class_rows_do_not_establish_program_identity(self):
        value = {"status": "ok", "recommended_classes": [{"seats_status": "Còn 10 chỗ"}],
                 "voice_summary": f"{COURSE} khai giảng vào ngày 10", "attribution": {"verified": True}}
        self.assertIsNone(grounding.extract_program(grounding.ADMISSIONS, value, COURSE))


if __name__ == "__main__":
    unittest.main()
