from fastapi.testclient import TestClient

from jobhunt.main import app


def test_health_on_fresh_migrated_db():
    r = TestClient(app).get("/health")
    assert r.status_code == 200
    body = r.json()
    assert (
        body["status"] == "ok"
        and isinstance(body["companies"], int)
        and isinstance(body["jobs"], int)
    )


def test_seed_loads_csv(tmp_path):
    from jobhunt.seed import seed_companies

    csv_path = tmp_path / "c.csv"
    csv_path.write_text(
        "﻿company_name,sector,ats_platform,careers_url\n"
        "Acme,Fintech,Greenhouse,https://acme.example/careers\n"
        "Acme Two,,Unknown,\n"
    )
    assert seed_companies(csv_path) == (2, 0)
    assert seed_companies(csv_path) == (0, 2)  # idempotent
