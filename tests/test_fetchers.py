from unittest.mock import patch

from notice_board import fetchers


def test_parse_json_resilient_handles_xssi_bom_jsonp_and_html():
    # UTF-8 BOM + anti-XSSI prefix
    assert fetchers.parse_json_resilient("\ufeff)]}',\n{\"jobs\": [1, 2]}") == {"jobs": [1, 2]}
    # while(1); prefix
    assert fetchers.parse_json_resilient("while(1);{\"ok\": true}") == {"ok": True}
    # JSONP wrapper
    assert fetchers.parse_json_resilient("cb_fn({\"jobs\": [{\"id\": 1}]});") == {"jobs": [{"id": 1}]}
    # Embedded __NEXT_DATA__
    html_next = '<html><body><script id="__NEXT_DATA__" type="application/json">{"props": {"jobs": [1]}}</script></body></html>'
    assert fetchers.parse_json_resilient(html_next) == {"props": {"jobs": [1]}}
    # Embedded JSON-LD
    html_ld = '<html><head><script type="application/ld+json">{"@type": "JobPosting", "title": "ML Engineer"}</script></head></html>'
    assert fetchers.parse_json_resilient(html_ld) == {"jsonld": [{"@type": "JobPosting", "title": "ML Engineer"}]}


def test_fetch_json_feed_normalizes_custom_keys():
    payload = {
        "data": {
            "postings": [
                {
                    "job_id": "abc-1",
                    "jobTitle": "Software Engineer",
                    "city": "Stockholm",
                    "applyUrl": "https://example.com/jobs/abc-1",
                    "summary": "&lt;p&gt;Build systems&lt;/p&gt;",
                }
            ]
        }
    }
    with patch.object(fetchers, "_get_json_resilient", return_value=payload):
        jobs = fetchers.fetch_json_feed("AcmeAB", "https://example.com/jobs.json|data.postings")

    assert len(jobs) == 1
    assert jobs[0]["id"] == "json_feed:AcmeAB:abc-1"
    assert jobs[0]["title"] == "Software Engineer"
    assert jobs[0]["location"] == "Stockholm"
    assert jobs[0]["apply_url"] == "https://example.com/jobs/abc-1"
    assert jobs[0]["description"] == "<p>Build systems</p>"
