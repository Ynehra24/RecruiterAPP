import filters


def test_stage_a_senior_titles_rejected():
    for title in [
        "Senior Software Engineer",
        "Sr. ML Engineer",
        "Staff Software Engineer",
        "Principal AI Scientist",
        "Distinguished Engineer",
        "Tech Lead, Software Engineering",
        "Software Engineer III",
        "Data Scientist IV",
    ]:
        assert not filters.matches(title, "Seattle, WA", "Great new grad role")


def test_stage_a_entry_level_titles_pass():
    for title in [
        "Software Engineer",
        "Software Engineer, New Grad",
        "ML Engineer",
        "Software Intern",
        "AI Engineer I",
    ]:
        assert filters.matches(title, "US, Remote", "0-1 years of experience")


def test_stage_a_two_plus_years_rejected():
    for desc in [
        "Requires 2 years of Python experience.",
        "3+ yrs in backend systems",
        "Minimum of 2 years building ML pipelines",
        "At least 2 years of software engineering experience",
        "<p>Must have <b>5+</b> years experience.</p>",
    ]:
        assert not filters.matches("Software Engineer", "San Francisco, CA", desc)


def test_stage_a_one_year_allowance_and_company_tenure_pass():
    for desc in [
        "1 year of experience with Python",
        "1+ yrs of internships or projects",
        "0-1 years of relevant experience",
        "At least 1 year of coding experience",
        "We have over 10 years in business serving customers worldwide. Ideal for 2027 grads.",
    ]:
        assert filters.matches("Software Engineer", "Bengaluru, India", desc)


def test_stage_a_location():
    assert filters.matches("Software Engineer", "US, California")
    assert filters.matches("Software Engineer", "IN, Karnataka")
    assert filters.matches("Software Engineer", "Pittsburgh, PA")
    assert not filters.matches("Software Engineer", "London, UK")
    assert not filters.matches("Software Engineer", None)
