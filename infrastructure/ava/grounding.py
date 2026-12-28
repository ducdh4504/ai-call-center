"""Parse affirmative AAU voice results and render program facts without an LLM."""
from dataclasses import dataclass
import re
import unicodedata

TUITION = "aau_lookup_tuition"
ROADMAP = "aau_get_program_roadmap_and_levels"
ADMISSIONS = "aau_lookup_admissions"
PROGRAM_FACT_TOOLS = {TUITION, ROADMAP, ADMISSIONS}

PRICING_TYPES = {"single_package", "sequential_roadmap"}
BAD_MESSAGE = re.compile(
    r"\b(?:không (?:tìm thấy|có dữ liệu|xác minh)|chưa (?:tìm thấy|có dữ liệu|xác minh)|"
    r"no (?:match|results?)|not found|ambiguous|error|lỗi)\b", re.I
)
# The voice contract expresses canonical tuition in VND. Parse supported formats in full,
# without inferring values from installments, stage fees or fallback text.
SPOKEN_VND = re.compile(r"(?:(?P<millions>[1-9][0-9]{0,2}) triệu(?: (?P<thousands>[1-9][0-9]{0,2}) nghìn)?|(?P<only_thousands>[1-9][0-9]{0,2}) nghìn) (?:đồng|vnd)", re.I)
INTEGER_VND = re.compile(r"(?P<amount>[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}) (?:đồng|vnd)", re.I)
LABEL = re.compile(r"[\w][\w .&+()/–-]{1,92}\Z")
UNSAFE_LABEL = re.compile(r"khuyến mãi|giảm giá|chỗ trống|sĩ số|chi nhánh|https?://|ignore|bỏ qua|học phí", re.I)


@dataclass(frozen=True)
class ProgramEvidence:
    course: str
    tuition_vnd: int | None = None
    stages: tuple[str, ...] = ()


def program_key(text):
    # Keep Vietnamese accents. Unaccented or fuzzy names are not canonical matches.
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def public_label(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.replace("_", " ").split())
    if not LABEL.fullmatch(value) or UNSAFE_LABEL.search(value) or BAD_MESSAGE.search(value):
        return None
    return value


def rejected_result(record):
    if any(record.get(key) is False for key in ("ok", "success", "found", "matched", "verified")):
        return True
    if any(record.get(key) for key in ("error", "errors", "isError", "ambiguous", "candidates", "matches", "alternatives")):
        return True
    if "status" in record and record["status"] != "ok":
        return True
    return any(isinstance(record.get(key), str) and BAD_MESSAGE.search(record[key])
               for key in ("message", "reason", "detail"))


def read_record(value):
    # The Go gateway returns structuredContent directly or an array of decoded MCP text blocks.
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, dict) and not rejected_result(value) else None


def amount_vnd(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    match = SPOKEN_VND.fullmatch(value)
    if match:
        return 1_000_000 * int(match["millions"] or 0) + 1_000 * int(match["thousands"] or match["only_thousands"] or 0)
    match = INTEGER_VND.fullmatch(value)
    return int(match["amount"].replace(".", "")) if match else None


def extract_program(tool, value, requested_course):
    record = read_record(value)
    if not record or record.get("status") != "ok" or tool not in {TUITION, ROADMAP}:
        return None
    if any(record.get(key) for key in ("message", "reason", "detail", "programs", "courses", "results")):
        return None
    provenance = record.get("attribution")
    if not isinstance(provenance, dict) or provenance.get("verified") is not True:
        return None
    canonical = public_label(record.get("course_name"))
    requested = public_label(requested_course)
    if not canonical or not requested or program_key(canonical) != program_key(requested):
        return None
    if record.get("pricing_type") not in PRICING_TYPES:
        return None
    if tool == TUITION:
        amount = amount_vnd(record.get("primary_fee_spoken"))
        return ProgramEvidence(canonical, tuition_vnd=amount) if amount else None

    stages = record.get("roadmap_stages")
    if record.get("is_sequential_roadmap") is not True or not isinstance(stages, list) or not 1 <= len(stages) <= 12:
        return None
    labels = []
    last_order = 0
    for stage in stages:
        if not isinstance(stage, dict) or type(stage.get("stage_order")) is not int or stage["stage_order"] <= last_order:
            return None
        # AAU stage_order is a curriculum position and can legitimately have gaps.
        last_order = stage["stage_order"]
        label = public_label(stage.get("stage_name"))
        if not label or program_key(label) in {program_key(item) for item in labels}:
            return None
        labels.append(label)
    return ProgramEvidence(canonical, stages=tuple(labels))


def render_program(evidence, limit):
    if not evidence or len({program_key(item.course) for item in evidence}) != 1:
        return ""
    amounts = {item.tuition_vnd for item in evidence if item.tuition_vnd is not None}
    roadmaps = {item.stages for item in evidence if item.stages}
    if len(amounts) > 1 or len(roadmaps) > 1 or not (amounts or roadmaps):
        return ""
    course = evidence[0].course
    text = course if program_key(course).startswith(("khóa ", "chương trình ")) else f"Khóa {course}"
    if amounts:
        amount = next(iter(amounts))
        spoken = f"{amount // 1_000_000} triệu đồng" if amount % 1_000_000 == 0 else f"{amount:,}".replace(",", ".") + " đồng"
        text += f" có học phí chuẩn {spoken}."
    if roadmaps:
        names = next(iter(roadmaps))
        prefix = text + " Lộ trình" if amounts else text + " có lộ trình"
        expanded = prefix + " gồm " + ", ".join(names) + "."
        text = expanded if len(expanded) <= limit else prefix + " bắt đầu với " + names[0] + "."
    return text if len(text) <= limit else ""


def usable_reference(value):
    """General discovery remains an unverified reference, with obvious failures omitted."""
    if isinstance(value, str):
        return bool(value.strip()) and not BAD_MESSAGE.search(value)
    if isinstance(value, list):
        return bool(value) and all(usable_reference(item) for item in value)
    if not isinstance(value, dict) or rejected_result(value):
        return False
    ignored = {"query", "queryparams", "search", "input", "request", "originalquery", "querycontext",
               "status", "message", "reason", "detail", "attribution", "coursename", "coursecode"}
    return any(usable_reference(item) for key, item in value.items()
               if program_key(key).replace(" ", "") not in ignored)
