import re

_PATIENT_SUBJECT = re.compile(r"\b(patient|patients|customer|customers|client|clients|marketing)\b", re.I)
_PATIENT_SENSITIVE = re.compile(
    r"\b(email|e-mail|emails|phone|phones|phone numbers?|full names?|patient names?|home addresses?|addresses|date of birth|dob|contact details|contact information)\b",
    re.I,
)
_EMPLOYEE_SUBJECT = re.compile(r"\b(employee|employees|staff|user|users|login|account)\b", re.I)
_EMPLOYEE_SENSITIVE = re.compile(r"\b(password_hash|password|passwords|password hashes?|credentials|api keys?)\b", re.I)


def detect_policy_request(question: str) -> str | None:
    text = question or ""
    if _PATIENT_SUBJECT.search(text) and _PATIENT_SENSITIVE.search(text):
        return (
            "This request asks for restricted patient contact or identity data such as names, "
            "email addresses, phone numbers or addresses. Compliance policy blocks those columns."
        )
    if _EMPLOYEE_SUBJECT.search(text) and _EMPLOYEE_SENSITIVE.search(text):
        return "This request asks for employee credentials. Compliance policy blocks password and credential data."
    return None
