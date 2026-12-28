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
        self.assertEqual(grounding.render_program([evidence], 175), "Khóa A có học phí chuẩn 5 triệu đồng.")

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
