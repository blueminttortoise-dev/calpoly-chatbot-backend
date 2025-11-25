import re
from typing import Optional

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# ------------------------ FastAPI app ------------------------

app = FastAPI()

# ------------------------ Config -----------------------------

CATALOG_BASE = "https://catalog.calpoly.edu/courses/"

# Use a browser-like User-Agent so the catalog doesn’t block us
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/121.0.0.0 Safari/537.36"
    )
}

# Quarter → semester mapping (extend this over time using official tables)
QUARTER_TO_SEMESTER: dict[str, str] = {
    "CSC 101": "CSC 1001",
    "CPE 101": "CSC 1001",
    # Add more if needed
}


def normalize_course_id(raw_id: str) -> tuple[str, Optional[str]]:
    """
    Normalize user input like 'cSc 101' -> 'CSC 101', and if it is an old
    quarter course code, map it to the new semester course.
    """
    cid = raw_id.replace("\u00a0", " ").strip().upper()
    if cid in QUARTER_TO_SEMESTER:
        new_id = QUARTER_TO_SEMESTER[cid]
        note = (
            f"{cid} has been replaced by {new_id} in the current semester catalog. "
            "Results are based on the semester course."
        )
        return new_id, note
    return cid, None


# ------------------------ Models -----------------------------

class CourseInfoRequest(BaseModel):
    course_id: str


class CourseInfoResponse(BaseModel):
    course_id: str
    title: Optional[str] = None
    description: Optional[str] = None
    units: Optional[float] = None
    term_typically_offered: Optional[str] = None
    ge_area: Optional[str] = None
    prerequisites: Optional[str] = None

    # Extra metadata
    requested_course_id: Optional[str] = None
    mapping_note: Optional[str] = None


class EligibilityRequest(BaseModel):
    course_id: str
    completed_courses: list[str] = []


class EligibilityResponse(BaseModel):
    course_id: str
    eligible: bool
    missing_prereqs: list[str]
    message: str
    requested_course_id: Optional[str] = None
    mapping_note: Optional[str] = None


class OfferingsRequest(BaseModel):
    course_id: str


class OfferingsResponse(BaseModel):
    course_id: str
    term_typically_offered: Optional[str]
    message: str
    requested_course_id: Optional[str] = None
    mapping_note: Optional[str] = None


class GenerateScheduleRequest(BaseModel):
    desired_courses: list[str]
    min_units: Optional[float] = None
    max_units: Optional[float] = None


class ScheduledCourse(BaseModel):
    course_id: str
    title: Optional[str] = None
    units: Optional[float] = None
    mapping_note: Optional[str] = None


class GenerateScheduleResponse(BaseModel):
    total_units: float
    courses: list[ScheduledCourse]
    message: str


class DebugCatalogResponse(BaseModel):
    subject: str
    url: str
    total_lines: int
    sample_lines: list[str]


# ------------------------ Helpers -----------------------------

def fetch_course_from_catalog(normalized_course_id: str) -> Optional[CourseInfoResponse]:
    """
    Fetch and parse course info using plain text scanning of the catalog page.
    """
    raw = normalized_course_id.replace("\u00a0", " ").strip()
    parts = raw.split()
    if len(parts) < 2:
        return None

    subject = parts[0].upper()
    number = parts[1]
    slug = subject.lower()
    url = f"{CATALOG_BASE}{slug}/"

    # Request page
    resp = requests.get(url, headers=HEADERS, timeout=10)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text("\n").replace("\u00a0", " ")

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    target_prefix = f"{subject} {number}"

    # Find the course line
    title_line_index = None
    for i, line in enumerate(lines):
        if line.startswith(target_prefix):
            title_line_index = i
            break

    if title_line_index is None:
        return None

    title_line = lines[title_line_index]

    # Units
    units_match = re.search(r"\(([\d.]+)\s+units?\)", title_line, re.IGNORECASE)
    units = float(units_match.group(1)) if units_match else None

    # Title
    title_part = title_line[len(target_prefix):].strip()
    if "(" in title_part:
        title_part = title_part.split("(")[0].strip()
    title = title_part or None

    # Scan metadata
    term_typically_offered = None
    ge_area = None
    prereq = None
    desc_parts = []

    i = title_line_index + 1
    while i < len(lines):
        line = lines[i]

        # Stop if next course starts
        if re.match(rf"^{subject}\s+\d{{4}}\b", line):
            break

        if line.startswith("Term Typically Offered:"):
            term_typically_offered = line.replace(
                "Term Typically Offered:", ""
            ).strip()
        elif line.startswith("Prerequisite:"):
            prereq = line.replace("Prerequisite:", "").strip()
        elif line.startswith("GE Area:"):
            ge_area = line.replace("GE Area:", "").strip()
        else:
            desc_parts.append(line)
        i += 1

    description = " ".join(desc_parts).strip() or None

    return CourseInfoResponse(
        course_id=normalized_course_id,
        title=title,
        description=description,
        units=units,
        term_typically_offered=term_typically_offered,
        ge_area=ge_area,
        prerequisites=prereq,
    )


COURSE_CODE_PATTERN = re.compile(r"\b[A-Z]{2,4}\s+\d{4}\b")


def extract_course_codes(text: str) -> list[str]:
    if not text:
        return []
    return list({m.group(0).upper() for m in COURSE_CODE_PATTERN.finditer(text)})


# ------------------------ Endpoints --------------------------

@app.get("/")
def read_root():
    return {"message": "Cal Poly schedule helper backend is running!"}


@app.get("/debug_catalog_page", response_model=DebugCatalogResponse)
def debug_catalog_page(subject: str, max_lines: int = 40):
    """
    View raw parsed lines for a subject for debugging future catalog changes.
    """
    subj = subject.strip().upper()
    slug = subj.lower()
    url = f"{CATALOG_BASE}{slug}/"

    resp = requests.get(url, headers=HEADERS, timeout=10)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text("\n").replace("\u00a0", " ")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    return DebugCatalogResponse(
        subject=subj,
        url=url,
        total_lines=len(lines),
        sample_lines=lines[:max_lines],
    )


@app.post("/get_course_info", response_model=CourseInfoResponse)
def get_course_info(req: CourseInfoRequest):
    """
    Get course info (supports old quarter numbers).
    """
    requested = req.course_id.strip()
    normalized_id, mapping_note = normalize_course_id(requested)

    course = fetch_course_from_catalog(normalized_id)
    if course is None:
        detail = f"Course '{normalized_id}' not found in the catalog."
        if mapping_note:
            detail += " " + mapping_note
        raise HTTPException(status_code=404, detail=detail)

    # PATCHED VERSION (fixes your error):
    # We update the existing course object instead of recreating it.
    course.requested_course_id = requested
    course.mapping_note = mapping_note

    return course


@app.post("/check_eligibility", response_model=EligibilityResponse)
def check_eligibility(req: EligibilityRequest):
    requested = req.course_id.strip()
    normalized_id, mapping_note = normalize_course_id(requested)

    course = fetch_course_from_catalog(normalized_id)
    if course is None:
        detail = f"Course '{normalized_id}' not found in the catalog."
        raise HTTPException(status_code=404, detail=detail)

    prereq_codes = extract_course_codes(course.prerequisites or "")
    completed = {c.strip().upper() for c in req.completed_courses}
    missing = [c for c in prereq_codes if c not in completed]

    if not prereq_codes:
        eligible = True
        message = "This course does not list any specific prereqs."
    elif not missing:
        eligible = True
        message = "Student meets all listed prereqs."
    else:
        eligible = False
        message = f"Missing prereqs: {', '.join(missing)}"

    return EligibilityResponse(
        course_id=normalized_id,
        eligible=eligible,
        missing_prereqs=missing,
        message=message,
        requested_course_id=requested,
        mapping_note=mapping_note,
    )


@app.post("/get_course_offerings_by_term", response_model=OfferingsResponse)
def get_course_offerings_by_term(req: OfferingsRequest):
    requested = req.course_id.strip()
    normalized_id, mapping_note = normalize_course_id(requested)

    course = fetch_course_from_catalog(normalized_id)
    if course is None:
        raise HTTPException(
            status_code=404,
            detail=f"Course '{normalized_id}' not found.",
        )

    if course.term_typically_offered:
        msg = f"Typically offered: {course.term_typically_offered}"
    else:
        msg = "Catalog does not list typical offering."

    return OfferingsResponse(
        course_id=normalized_id,
        term_typically_offered=course.term_typically_offered,
        message=msg,
        requested_course_id=requested,
        mapping_note=mapping_note,
    )


@app.post("/generate_schedule", response_model=GenerateScheduleResponse)
def generate_schedule(req: GenerateScheduleRequest):
    selected = []
    total_units = 0.0

    for raw in req.desired_courses:
        normalized_id, mapping_note = normalize_course_id(raw)
        course = fetch_course_from_catalog(normalized_id)
        if course is None:
            continue

        units = course.units or 0.0

        if req.max_units is not None and total_units + units > req.max_units:
            continue

        selected.append(
            ScheduledCourse(
                course_id=normalized_id,
                title=course.title,
                units=course.units,
                mapping_note=mapping_note,
            )
        )
        total_units += units

    message = (
        f"Generated schedule with {len(selected)} course(s), {total_units} units. "
        "NOTE: No time-conflict checking yet."
    )

    if req.min_units and total_units < req.min_units:
        message += f" Below desired minimum of {req.min_units}."

    return GenerateScheduleResponse(
        total_units=total_units,
        courses=selected,
        message=message,
    )
