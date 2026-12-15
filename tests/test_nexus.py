from notice_board import nexus


RESUME = "2027 CS grad. Skills: Python, PyTorch, LLM, RAG, NLP, SQL, FastAPI backend."


def test_nexus_scores_core_higher_than_distant_and_disconnected():
    dist = nexus.compute_nexus_distances(RESUME)

    core_job = {
        "title": "ML Engineer - LLM & RAG",
        "description": "Build generative AI pipelines with Python, PyTorch, and RAG.",
    }
    adjacent_job = {
        "title": "Cloud Data Engineer",
        "description": "Build Spark and Kafka ETL data pipelines on AWS and Kubernetes.",
    }
    unrelated_job = {
        "title": "Software Engineer - SAP & Salesforce",
        "description": "Develop SAP and Salesforce CRM integrations and iOS Swift mobile apps.",
    }

    s_core, _ = nexus.score_job(core_job, dist)
    s_adj, _ = nexus.score_job(adjacent_job, dist)
    s_unrel, _ = nexus.score_job(unrelated_job, dist)

    assert s_core >= 85
    assert s_core > s_adj > s_unrel
    assert s_unrel < 35
