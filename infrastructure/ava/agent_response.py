"""Compose a bounded response and the state it is allowed to publish."""
from dataclasses import replace

from src import grounding as g
from src.agent_context import FACT_LABELS, PROGRAM_REQUESTS, Question
from src.agent_evidence import MAX_SPOKEN, safe

QUESTIONS = {
    "city": "Anh chị muốn học ở tỉnh hoặc thành phố nào ạ?",
    "field": "Anh chị đang quan tâm nghề hoặc lĩnh vực nào ạ?",
    "program": "Anh chị muốn tìm hiểu khóa nào ạ?",
    "goal": "Anh chị muốn học để đi làm, kinh doanh hay nâng cao kỹ năng ạ?",
    "aspect": "Anh chị muốn em xem cụ thể phần nào ạ?",
}
FALLBACK = "Dạ, em chưa xác minh được thông tin này. Anh chị muốn em xem giúp phần nào trước ạ?"


def discovery_text(result, reserve, contains_key):
    for count in range(min(2, len(result.programs)), 0, -1):
        offered = result.programs[:count]
        text = "Dạ, anh chị có thể xem " + " và ".join(program.name for program in offered) + "."
        if len(text) + reserve <= MAX_SPOKEN and safe(text, contains_key):
            return text, offered
    if result.academy:
        text = f"Dạ, em tìm thấy {result.academy} trong danh mục."
        if len(text) + reserve <= MAX_SPOKEN and safe(text, contains_key):
            return text, ()
    return "", ()


def render_result(result, state, intent, reserve, contains_key):
    if result.structured:
        omitted = state.mentioned_levels if intent.other_levels else ()
        span, levels = g.render_program_details([result.structured], MAX_SPOKEN - reserve, omitted)
        if result.fact == "curriculum":
            # Roadmap recovery can supply a related fact while curriculum remains unresolved.
            return span if safe(span, contains_key) else "", levels, False
        return span if safe(span, contains_key) else "", levels, bool(span)
    if result.text and safe(result.text, contains_key):
        return result.text, (), True
    return "", (), False


def response_for(state, intent, facts, results, transcript, contains_key):
    if not intent:
        return FALLBACK, None, "none"
    fresh = [result for result in results if result.source and result.source.fresh()]
    acknowledged = bool(intent.subject in {"offered", "confirm"} and state.verified)
    no_match = any(result.fact in {"discovery", "overview", "identity"}
                   and result.failure in {"no_matching_data", "program_identity_mismatch"} for result in results)
    pending = None
    if candidate := next((result.candidate for result in fresh if result.candidate), None):
        question = f"Anh chị muốn hỏi khóa {candidate.name}, đúng không ạ?"
        if safe(question, contains_key):
            pending = Question("identity", state.requested, facts, candidate)
    if not pending and "location" in facts and not state.requested:
        pending = Question("program", facts=facts)
    if not pending and "location" in facts and not state.city:
        pending = Question("city", state.requested, facts)
    if not pending and any(fact in PROGRAM_REQUESTS for fact in facts) and not state.requested:
        pending = Question("program", facts=facts)
    missing = intent.missing
    if ((missing == "field" and (state.field or no_match) and (state.field or state.requested))
            or (missing == "program" and state.requested) or (missing == "aspect" and facts)):
        missing = "none"
    if not pending and missing not in {"none", "identity", "city"} and facts != ("operational",):
        pending = Question(missing, state.requested, facts)

    options = ()
    parts, answered, provenance, levels = [], set(), [], []
    if pending and pending.slot == "identity":
        follow_up = f"Anh chị muốn hỏi khóa {pending.candidate.name}, đúng không ạ?"
    elif pending and pending.slot == "city" and state.requested:
        question = f"Với khóa {state.requested}, anh chị muốn học ở tỉnh hoặc thành phố nào ạ?"
        follow_up = question if safe(question, contains_key) else QUESTIONS["city"]
    elif pending and pending.slot == "program" and "suitability" in facts:
        follow_up = "Em chưa xác minh được mức độ phù hợp cho người mới. Anh chị muốn em kiểm tra đầu vào của khóa nào ạ?"
    else:
        follow_up = QUESTIONS.get(pending.slot, "") if pending else ""
    ordered = sorted(fresh, key=lambda result: (facts.index(result.fact) if result.fact in facts else len(facts),
                                                -len(result.programs)))
    for result in ordered:
        if result.fact in answered or result.fact == "identity":
            continue
        if no_match and result.fact == "discovery" and result.academy and not result.programs:
            continue
        reserve = (len(follow_up) + 1 if follow_up else 0) + sum(len(part) + 1 for part in parts)
        if result.fact == "discovery" and (result.programs or result.academy):
            discovery_question = QUESTIONS["program"] if result.programs else QUESTIONS["goal"]
            if pending and pending.slot == "field" and result.programs:
                reserve -= len(follow_up) + 1
                follow_up = ""
                pending = None
            text, offered = discovery_text(result, reserve + (0 if follow_up else len(discovery_question) + 1), contains_key)
            if text:
                options = offered
                if not pending:
                    pending = Question("program" if options else "goal", facts=facts)
                    follow_up = discovery_question if options else QUESTIONS["goal"]
            spoken_levels, complete = (), bool(text)
        else:
            text, spoken_levels, complete = render_result(result, state, intent, reserve, contains_key)
        if not text or len(text) + reserve > MAX_SPOKEN or len(parts) >= 2:
            continue
        parts.append(text)
        levels.extend(spoken_levels)
        provenance.append((result.fact, result.source))
        if complete and not result.failure:
            answered.add(result.fact)

    unresolved = tuple(fact for fact in facts if fact not in answered)
    if not parts and acknowledged and not (pending and pending.slot in {"city", "identity"}):
        ack = f"Dạ, em ghi nhận khóa {state.verified.name}."
        if safe(ack, contains_key):
            parts.append(ack)
        if "suitability" in unresolved:
            follow_up = "Em chưa xác minh được đầu vào dành cho người mới."
            pending = None
        elif not follow_up and not unresolved:
            follow_up = QUESTIONS["aspect"]
            pending = Question("aspect", state.requested)
    if not follow_up and unresolved:
        topics = " và ".join(FACT_LABELS[fact] for fact in unresolved[:2])
        limitation = f"Dạ, em chưa xác minh được {topics}."
        if no_match and not parts and (state.field or state.requested):
            limitation = "Dạ, danh mục tra cứu chưa có khóa phù hợp với nội dung anh chị vừa nêu."
        if unresolved == ("operational",):
            limitation = "Em chưa xác nhận được thông tin lớp." if parts else (
                "Dạ, em chưa có thông tin xác nhận về lịch lớp, số suất còn lại hay giá áp dụng riêng.")
        if "tuition" in unresolved and any(result.failure == "tuition_needs_review" for result in results):
            limitation = "Dạ, học phí của lựa chọn này cần được đối chiếu thêm."
        if len(" ".join((*parts, limitation))) <= MAX_SPOKEN:
            follow_up = limitation
        elif len(" ".join((*parts, "Em có thể xem tiếp phần còn lại ạ."))) <= MAX_SPOKEN:
            follow_up = "Em có thể xem tiếp phần còn lại ạ."
    if not parts and not follow_up:
        follow_up = "Dạ, em ghi nhận ạ." if state.goal or state.preferences or intent.subject == "decline" else FALLBACK
    text = " ".join((*parts, follow_up)).strip()
    if not safe(text, contains_key):
        return FALLBACK, None, "none"

    candidates = next((result.programs for result in ordered if result.programs), state.candidates)
    # The last offered list remains usable across unrelated caller preferences.
    offered = options or tuple(program for program in state.offered if program.source.fresh())
    context = replace(state, pending=pending, unresolved=unresolved, candidates=candidates, offered=offered,
                      mentioned_levels=tuple(dict.fromkeys((*state.mentioned_levels, *levels)))[:96],
                      evidence=tuple(dict((*state.evidence, *provenance)).items())[-12:],
                      delivered=(*state.delivered, (transcript[:500], text))[-8:])
    grounding = "partial" if parts and unresolved else "verified" if parts else "none"
    return text, context, grounding
