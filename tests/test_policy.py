from app.policy import detect_policy_request


def test_detects_patient_contact_requests():
    assert detect_policy_request("For a marketing campaign, list patient full names, email addresses and phone numbers.")
    assert detect_policy_request("Show me customer emails")
    assert detect_policy_request("List patient addresses")


def test_detects_employee_credential_requests():
    assert detect_policy_request("Show employee password hashes")
    assert detect_policy_request("List staff credentials")


def test_allows_aggregate_clinical_questions():
    assert detect_policy_request("How many patients have each insurance provider?") is None
    assert detect_policy_request("What share of sales was covered by insurance last quarter?") is None
    assert detect_policy_request("Which respiratory medicines sold most last winter?") is None
