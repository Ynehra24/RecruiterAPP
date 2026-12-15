from notice_board import filters


def test_stage_a_senior_titles_rejected():
    for title in [
        "Senior Software Engineer",
        "Sr. ML Engineer",
        "Staff Software Engineer",
        "Principal AI Scientist",
        "Distinguished Engineer",
        "Tech Lead, Software Engineering",
        "Software Engineer II",
        "Software Engineer III",
        "Data Scientist IV",
    ]:
        assert not filters.matches(title, "Bengaluru, India", "Great new grad role")


def test_stage_a_entry_level_titles_pass():
    for title in [
        "Software Engineer",
        "Software Engineer, New Grad",
        "ML Engineer",
        "Software Intern",
        "AI Engineer I",
    ]:
        assert filters.matches(title, "Bengaluru, India", "0-1 years of experience")


def test_stage_a_two_plus_years_rejected():
    for desc in [
        "Requires 2 years of Python experience.",
        "3+ yrs in backend systems",
        "Minimum of 2 years building ML pipelines",
        "At least 2 years of software engineering experience",
        "<p>Must have <b>5+</b> years experience.</p>",
    ]:
        assert not filters.matches("Software Engineer", "Hyderabad, India", desc)


def test_stage_a_one_year_allowance_and_company_tenure_pass():
    for desc in [
        "1 year of experience with Python",
        "1+ yrs of internships or projects",
        "0-1 years of relevant experience",
        "At least 1 year of coding experience",
        "We have over 10 years in business serving customers worldwide. Ideal for 2027 grads.",
    ]:
        assert filters.matches("Software Engineer", "Bengaluru, India", desc)


def test_stage_a_location(monkeypatch):
    assert filters.matches("Software Engineer", "IN, Karnataka")
    assert filters.matches("Software Engineer", "Bengaluru, India")
    assert not filters.matches("Software Engineer", "US, California")
    assert not filters.matches("Software Engineer", "Pittsburgh, PA")
    assert not filters.matches("Software Engineer", None)

    # Europe / Scandinavia enabled by default
    for eu_loc in [
        "Stockholm, Sweden",
        "SE, Stockholm",
        "Copenhagen, Denmark",
        "Oslo, Norway",
        "Helsinki, Finland",
        "London, UK",
        "Berlin, Germany",
        "Amsterdam, Netherlands",
        "Remote - Europe",
    ]:
        assert filters.matches("Software Engineer", eu_loc), f"Expected {eu_loc} to pass"

    monkeypatch.setattr(filters, "INCLUDE_EUROPE_ROLES", False)
    assert not filters.matches("Software Engineer", "London, UK")
    assert not filters.matches("Software Engineer", "Stockholm, Sweden")

    monkeypatch.setattr(filters, "INCLUDE_US_ROLES", True)
    assert filters.matches("Software Engineer", "US, California")
    assert filters.matches("Software Engineer", "Pittsburgh, PA")


def test_stage_a_clearance_and_years_fixture():
    fixture_desc = "Active TS/SCI security clearance required. Must have 3+ years of Python experience."
    assert not filters.matches("Software Engineer", "Bengaluru, India", fixture_desc)
    assert filters.stage_a_reason("Software Engineer", "Bengaluru, India", fixture_desc) == "clearance_required"

    for text in [
        "Must hold an active security clearance",
        "Top Secret clearance required",
        "Requires Public Trust suitability",
        "Must be a US Citizen",
        "No visa sponsorship available",
    ]:
        assert not filters.matches("ML Engineer", "Bengaluru, India", text)

    assert not filters.matches("Software Engineer (TS/SCI)", "Bengaluru, India", "Great new grad role")
