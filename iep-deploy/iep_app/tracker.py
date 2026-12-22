"""Parsing and scoring for the Mon-Fri IEP/BIP daily tracker workbook.

Data rules (from the workbook scoring guide):
- S = successful observed opportunities, T = total observed qualifying
  opportunities. Blank = unobserved (never converted to zero);
  0 = observed zero.
- Combined rate is weighted: sum(S) / sum(T). T = 0 or no data -> no rate.
- Elopement / non-compliance are distinct-episode counts, kept separate
  from goal success rates.
"""
from datetime import date, timedelta
from io import BytesIO
import re

from openpyxl import load_workbook

DAY_SHEETS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
GOALS = [("Behavior", "behavior_s", "behavior_t"),
         ("Adaptive", "adaptive_s", "adaptive_t"),
         ("SEL", "sel_s", "sel_t")]

# Schedule printed on the paper form (Monday layout, used for PDF pages).
PAPER_SCHEDULE = [
    ("8:00-9:13", "Classroom"), ("9:13-9:52", "Specials"),
    ("9:55-10:25", "Writing / Mr. Pandya"), ("10:30-11:10", "Classroom"),
    ("11:10-11:40", "Recess (independence)"), ("11:40-12:05", "Lunch / bathroom"),
    ("12:10-12:30", "Classroom"), ("12:30-1:10", "Class independence block"),
    ("1:30-2:00", "Math / Mr. Pandya"), ("2:00-2:35", "Classroom"),
]

FIELDS = ["record_date", "weekday", "time_label", "activity",
          "behavior_s", "behavior_t", "adaptive_s", "adaptive_t",
          "sel_s", "sel_t", "elopement", "noncompliance",
          "para_level", "stayed", "notes", "attendance", "staff",
          "source_type", "source_file", "source_page", "source_sheet",
          "source_row", "review_status"]


def coerce_count(value):
    """Return (int|None, warning|None). Blank stays None (unobserved)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, bool):
        return None, f"not a count: {value!r}"
    if isinstance(value, (int, float)):
        if float(value).is_integer() and value >= 0:
            return int(value), None
        return None, f"not a nonnegative whole number: {value!r}"
    text = str(value).strip()
    if re.fullmatch(r"\d+", text):
        return int(text), None
    if re.fullmatch(r"[|/]+", text):  # tally marks
        return len(text), None
    return None, f"could not read count: {value!r}"


def _clean_text(value):
    if value is None:
        return ""
    text = str(value).strip()
    return "" if set(text) <= {"_", " "} else text


def _header_value(text, label):
    """Pull 'Label: value' out of a header cell, ignoring blank lines."""
    if not text:
        return ""
    match = re.search(rf"{label}\s*:\s*([^|]+)", str(text), re.IGNORECASE)
    if not match:
        return ""
    value = match.group(1).strip().strip("_").strip()
    return "" if set(value) <= {"_", " "} else value


def parse_workbook(file_bytes, monday):
    """Parse a filled Mon-Fri tracker workbook.

    monday: date of that week's Monday; each sheet's date is derived.
    Returns (rows, warnings). Only rows with at least one filled data
    cell (columns C-M) are returned; fully blank schedule rows are
    unobserved and are not stored.
    """
    if isinstance(monday, str):
        monday = date.fromisoformat(monday)
    wb = load_workbook(BytesIO(file_bytes), data_only=True)
    rows, warnings = [], []
    for offset, sheet in enumerate(DAY_SHEETS):
        if sheet not in wb.sheetnames:
            warnings.append(f"Sheet '{sheet}' not found - skipped.")
            continue
        ws = wb[sheet]
        record_date = (monday + timedelta(days=offset)).isoformat()
        staff = _header_value(ws["A2"].value, "Staff")
        attendance = ""
        g2 = str(ws["G2"].value or "")
        for option in ("present", "absent", "partial"):
            # Only trust it if the other options were crossed out/removed.
            if option in g2.lower() and g2.count("/") < 2:
                attendance = option
        for r in range(6, ws.max_row + 1):
            time_label = _clean_text(ws.cell(r, 1).value)
            if time_label.upper().startswith("DAILY TOTALS"):
                break
            if not time_label:
                continue
            raw = [ws.cell(r, c).value for c in range(3, 14)]  # C..M
            if all(v is None or (isinstance(v, str) and not v.strip()) for v in raw):
                continue
            counts = []
            for label, value in zip(
                    ["Behavior S", "Behavior T", "Adaptive S", "Adaptive T",
                     "SEL S", "SEL T", "Elopement", "Non-compliance"], raw[:8]):
                number, warning = coerce_count(value)
                if warning:
                    warnings.append(f"{sheet} row {r} {label}: {warning}")
                counts.append(number)
            rows.append({
                "record_date": record_date, "weekday": sheet,
                "time_label": time_label,
                "activity": _clean_text(ws.cell(r, 2).value),
                "behavior_s": counts[0], "behavior_t": counts[1],
                "adaptive_s": counts[2], "adaptive_t": counts[3],
                "sel_s": counts[4], "sel_t": counts[5],
                "elopement": counts[6], "noncompliance": counts[7],
                "para_level": _clean_text(raw[8]),
                "stayed": _clean_text(raw[9]).upper(),
                "notes": _clean_text(raw[10]),
                "attendance": attendance, "staff": staff,
                "source_type": "Excel import", "source_file": "",
                "source_page": None, "source_sheet": sheet,
                "source_row": r, "review_status": "Imported - verify",
            })
    return rows, warnings


def validate_rows(rows):
    """Return a list of blocking errors (S/T pairs and counts)."""
    errors = []
    for row in rows:
        where = f"{row.get('record_date')} {row.get('time_label')} {row.get('activity')}"
        for goal, s_key, t_key in GOALS:
            s, t = row.get(s_key), row.get(t_key)
            if (s is None) != (t is None):
                errors.append(f"{where}: {goal} has only one of S/T filled - "
                              "fill both, or leave both blank if unobserved.")
            elif s is not None and s > t:
                errors.append(f"{where}: {goal} S ({s}) is greater than T ({t}).")
        for key in ("elopement", "noncompliance"):
            if row.get(key) is not None and row[key] < 0:
                errors.append(f"{where}: {key} is negative.")
    return errors


def weighted_rate(rows, s_key, t_key):
    """(sum S, sum T, rate|None). Blank pairs contribute nothing."""
    total_s = sum(r[s_key] for r in rows if r.get(s_key) is not None)
    total_t = sum(r[t_key] for r in rows if r.get(t_key) is not None)
    rate = (total_s / total_t) if total_t else None
    return total_s, total_t, rate
