"""Load SIMULATED student records for development and testing.

These are NOT real KLE Tech students: the USNs, names and academic values are invented. The
values are varied on purpose (CGPA, backlogs, fee dues) so later phases (eligibility rules,
risk scoring) have different situations to work with. A larger simulated dataset for the ML
components is built in Phase 4.

Usage (from the backend/ folder):  python -m app.db.seed_students   (safe to re-run)
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models import Student

CSE = "Computer Science and Engineering"
ECE = "Electronics and Communication Engineering"
EEE = "Electrical and Electronics Engineering"
MEC = "Mechanical Engineering"
CIV = "Civil Engineering"

# (usn, full_name, department, semester, cgpa, backlog_count, fee_status)
# Case table for the project-defined eligibility policy:
# 01FE23BCS003/01FE24BCS015 pass all four completion rules; 01FE23BCS004 and 01FE22BCS011 fail fee/backlog.
# 01FE24BEC017 is the exact CGPA 5.00 boundary; 01FE23BEC018 is 4.99 and fails the minimum.
# 01FE23BME009 has semester 7; 01FE23BCS003 has semester 8. CLEAR and DUE are both represented.
# 01FE23BCS002 and 01FE22BEE012 have one backlog; 01FE23BCS001 has zero.
SIMULATED_STUDENTS = [
    ("01FE23BCS001", "Aarav Patil", CSE, 8, "8.90", 0, "CLEAR"),
    ("01FE23BCS002", "Meera Kulkarni", CSE, 7, "7.45", 1, "CLEAR"),
    ("01FE23BCS003", "Saanvi Deshpande", CSE, 8, "9.30", 0, "CLEAR"),
    ("01FE23BCS004", "Rohan Joshi", CSE, 7, "6.10", 3, "DUE"),
    ("01FE23BEC001", "Ananya Hegde", ECE, 7, "8.05", 0, "CLEAR"),
    ("01FE23BEC002", "Nikhil Rao", ECE, 8, "7.20", 2, "CLEAR"),
    ("01FE23BEE001", "Ishita Nayak", EEE, 7, "8.60", 0, "DUE"),
    ("01FE23BEE002", "Aditya Kamath", EEE, 5, "7.80", 0, "CLEAR"),
    ("01FE23BME001", "Pooja Shetty", MEC, 8, "6.85", 1, "CLEAR"),
    ("01FE23BME002", "Vihaan Bhat", MEC, 7, "9.10", 0, "CLEAR"),
    ("01FE23BCI001", "Navya Umesh", CIV, 8, "7.05", 0, "CLEAR"),
    ("01FE23BCI002", "Arjun Hiremath", CIV, 6, "5.90", 4, "DUE"),

    ("01FE22BCS001", "Kavya Gowda", CSE, 8, "8.25", 0, "CLEAR"),
    ("01FE22BCS002", "Varun Kamat", CSE, 8, "5.00", 0, "CLEAR"),
    ("01FE22BCS003", "Sneha Pai", CSE, 8, "4.99", 1, "CLEAR"),
    ("01FE22BCS011", "Devika Prabhu", CSE, 8, "6.75", 2, "DUE"),
    ("01FE22BEC001", "Rahul Salimath", ECE, 8, "7.80", 0, "CLEAR"),
    ("01FE22BEC002", "Nandini Hebbar", ECE, 8, "5.45", 0, "DUE"),
    ("01FE22BEE001", "Karthik Murthy", EEE, 8, "8.10", 1, "CLEAR"),
    ("01FE22BEE012", "Tanvi Belur", EEE, 8, "6.40", 1, "CLEAR"),
    ("01FE22BME001", "Harsha Naik", MEC, 8, "7.65", 0, "CLEAR"),
    ("01FE22BME002", "Ritika Kulal", MEC, 8, "5.15", 3, "DUE"),
    ("01FE22BCI001", "Manoj Shastri", CIV, 8, "8.55", 0, "CLEAR"),
    ("01FE22BCI002", "Shruti Acharya", CIV, 8, "4.80", 0, "CLEAR"),
    ("01FE22BEV001", "Dhruv Shenoy", "Electronics and VLSI Engineering", 8, "7.95", 0, "CLEAR"),
    ("01FE22BEV002", "Leela Iyer", "Electronics and VLSI Engineering", 8, "6.20", 2, "DUE"),

    ("01FE23BEC017", "Yashaswini Patwardhan", ECE, 7, "5.00", 0, "CLEAR"),
    ("01FE23BEC018", "Omkar Dixit", ECE, 7, "4.99", 0, "CLEAR"),
    ("01FE24BCS015", "Samarth Kulkarni", CSE, 5, "8.40", 0, "CLEAR"),
    ("01FE24BCS016", "Aditi Koppad", CSE, 5, "6.65", 1, "DUE"),
    ("01FE24BEC012", "Pranav Joshi", ECE, 5, "7.30", 0, "CLEAR"),
    ("01FE24BEC013", "Keerthana Holla", ECE, 5, "5.50", 2, "CLEAR"),
    ("01FE24BEE014", "Siddharth Rao", EEE, 5, "7.05", 0, "CLEAR"),
    ("01FE24BEE015", "Bhavana Hirekeri", EEE, 5, "4.95", 1, "DUE"),
    ("01FE24BME008", "Abhishek Hegde", MEC, 5, "8.20", 0, "CLEAR"),
    ("01FE24BME009", "Divya Shanbhag", MEC, 5, "5.25", 0, "CLEAR"),
    ("01FE24BCI009", "Tejas Kamath", CIV, 5, "6.90", 1, "CLEAR"),
    ("01FE24BCI010", "Megha Patil", CIV, 5, "5.10", 0, "DUE"),
    ("01FE24BEV004", "Vikram Menon", "Electronics and VLSI Engineering", 5, "7.15", 0, "CLEAR"),
    ("01FE24BEV005", "Ashwin Prakash", "Electronics and VLSI Engineering", 5, "5.95", 1, "DUE"),

    ("01FE25BCS001", "Sanya Rao", CSE, 3, "8.10", 0, "CLEAR"),
    ("01FE25BCS002", "Kiran Bhat", CSE, 3, "7.25", 1, "CLEAR"),
    ("01FE25BCS003", "Prisha Kulkarni", CSE, 3, "9.05", 0, "CLEAR"),
    ("01FE25BEC001", "Tanishka Pai", ECE, 3, "8.44", 0, "CLEAR"),
    ("01FE25BEC002", "Raghav Desai", ECE, 3, "6.85", 2, "CLEAR"),
    ("01FE25BEC003", "Diya Naik", ECE, 3, "5.75", 1, "DUE"),
    ("01FE25BEE001", "Vedant Shenoy", EEE, 3, "7.65", 0, "CLEAR"),
    ("01FE25BEE002", "Aanya Gowda", EEE, 3, "8.20", 0, "DUE"),
    ("01FE25BEE003", "Srikar Joshi", EEE, 3, "6.40", 2, "CLEAR"),
    ("01FE25BME001", "Riya Patil", MEC, 3, "8.56", 0, "CLEAR"),
    ("01FE25BME002", "Arnav Hegde", MEC, 3, "7.18", 1, "CLEAR"),
    ("01FE25BME003", "Nisha Rao", MEC, 3, "4.95", 3, "DUE"),
    ("01FE25BCI001", "Ishan Acharya", CIV, 3, "7.30", 1, "CLEAR"),
    ("01FE25BCI002", "Anika Kamath", CIV, 3, "5.75", 0, "CLEAR"),
    ("01FE25BEV001", "Neil Umesh", "Electronics and VLSI Engineering", 3, "8.05", 0, "CLEAR"),
    ("01FE25BEV002", "Maya Kulal", "Electronics and VLSI Engineering", 3, "6.35", 2, "DUE"),
    ("01FE26BCS001", "Esha Menon", CSE, 1, "8.75", 0, "CLEAR"),
    ("01FE26BEC001", "Kabir Sethi", ECE, 1, "7.60", 0, "CLEAR"),
    ("01FE26BEE001", "Amaya Kulkarni", EEE, 1, "5.80", 1, "DUE"),
    ("01FE26BME001", "Rohan Patel", MEC, 1, "9.10", 0, "CLEAR"),
]

LEGACY_USNS = {
    "01FE23CSE001": "01FE23BCS001",
    "01FE23CSE002": "01FE23BCS002",
    "01FE23CSE003": "01FE23BCS003",
    "01FE23CSE004": "01FE23BCS004",
    "01FE23ECE001": "01FE23BEC001",
    "01FE23ECE002": "01FE23BEC002",
    "01FE23EEE001": "01FE23BEE001",
    "01FE23EEE002": "01FE23BEE002",
    "01FE23MEC001": "01FE23BME001",
    "01FE23MEC002": "01FE23BME002",
    "01FE23CIV001": "01FE23BCI001",
    "01FE23CIV002": "01FE23BCI002",
    "SIM23CSE001": "01FE23BCS001",
    "SIM23CSE002": "01FE23BCS002",
    "SIM23CSE003": "01FE23BCS003",
    "SIM23CSE004": "01FE23BCS004",
    "SIM23ECE001": "01FE23BEC001",
    "SIM23ECE002": "01FE23BEC002",
    "SIM23EEE001": "01FE23BEE001",
    "SIM23EEE002": "01FE23BEE002",
    "SIM23MEC001": "01FE23BME001",
    "SIM23MEC002": "01FE23BME002",
    "SIM23CIV001": "01FE23BCI001",
    "SIM23CIV002": "01FE23BCI002",
}


# Prefill data for the university forms (simulated): branch letters of the USN -> programme name.
PROGRAMS = {"BCS": "B.E Computer Science", "BEC": "B.E Electronics and Communication",
            "BEE": "B.E Electrical and Electronics", "BME": "B.E Mechanical", "BCI": "B.E Civil", "BEV": "B.E Electronics (VLSI)"}


FEMALE_NAMES = {
    "Meera", "Saanvi", "Ananya", "Ishita", "Pooja", "Navya", "Devika", "Nandini",
    "Tanvi", "Ritika", "Shruti", "Leela", "Yashaswini", "Aditi", "Keerthana",
    "Bhavana", "Divya", "Megha", "Kavya", "Sneha",
    "Sanya", "Prisha", "Tanishka", "Diya", "Aanya", "Riya", "Nisha", "Anika",
    "Maya", "Esha", "Amaya",
}


def prefill_for(usn: str, full_name: str, index: int) -> dict:
    """Simulated gender / programme / parents for a seeded student (deterministic, clearly fake)."""
    del index
    first_name, surname = full_name.split(" ", 1)
    return {
        "gender": "Female" if first_name in FEMALE_NAMES else "Male",
        "program": PROGRAMS.get(usn[6:9], "B.E"),
        "father_name": f"Ramesh {surname}",
        "mother_name": f"Lalitha {surname}",
    }


def _backfill_demo_prefills(db: Session) -> None:
    """Fill missing read-only form fields on synthetic profiles created by earlier demo builds."""
    for student in db.scalars(select(Student).where(Student.full_name.like("Demo Student (%"))):
        for column, value in (
            ("gender", "Not specified (demo)"),
            ("father_name", "Demo placeholder"),
            ("mother_name", "Demo placeholder"),
        ):
            if not getattr(student, column):
                setattr(student, column, value)


def seed_students(db: Session) -> int:
    """Insert missing students and migrate matching legacy seed IDs. Returns how many were added."""
    existing = set(db.scalars(select(Student.usn)).all())
    added = 0
    for usn, name, dept, sem, cgpa, backlogs, fee in SIMULATED_STUDENTS:
        if usn not in existing:
            legacy_usn = next((old for old, current in LEGACY_USNS.items() if current == usn and old in existing), None)
            if legacy_usn is not None:
                student = db.scalar(select(Student).where(Student.usn == legacy_usn))
                student.usn = usn
                existing.remove(legacy_usn)
            else:
                db.add(
                    Student(
                        usn=usn, full_name=name, department=dept, semester=sem,
                        cgpa=Decimal(cgpa), backlog_count=backlogs, fee_status=fee,
                    )
                )
                added += 1
            existing.add(usn)
    db.flush()
    # Backfill the prefill columns on rows that do not have them yet (existing databases, legacy rows).
    for i, (usn, name, *_rest) in enumerate(SIMULATED_STUDENTS):
        student = db.scalar(select(Student).where(Student.usn == usn))
        if student is None:
            continue
        for column, value in prefill_for(usn, name, i).items():
            if column == "full_name":
                continue
            if getattr(student, column) is None:
                setattr(student, column, value)
        if student.full_name and (
            student.full_name.startswith("Sim Student")
            or student.full_name.startswith("Simulated Student")
        ):
            student.full_name = name
        if student.father_name and student.father_name.startswith("Sim Father"):
            student.father_name = prefill_for(usn, name, i)["father_name"]
        if student.mother_name and student.mother_name.startswith("Sim Mother"):
            student.mother_name = prefill_for(usn, name, i)["mother_name"]
    _backfill_demo_prefills(db)
    db.commit()
    return added


if __name__ == "__main__":
    with SessionLocal() as session:
        added = seed_students(session)
    print(f"Simulated students: {added} added ({len(SIMULATED_STUDENTS)} defined).")
