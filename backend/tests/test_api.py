from fastapi.testclient import TestClient

from hisab import api


def test_demo_and_reports(conn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", conn.info.dsn)
    monkeypatch.setenv("HISAB_LLM", "off")
    with TestClient(api.app) as client:
        org = client.post("/api/demo").json()
        o = org["id"]
        assert client.get(f"/api/orgs/{o}/trial-balance").json()["balanced"]
        assert client.get(f"/api/orgs/{o}/balance-sheet").json()["balanced"]
        q = client.get(f"/api/orgs/{o}/drafts").json()
        assert {d["status"] for d in q} == {"needs_clarification", "ready_for_review"}
        pending = next(d for d in q if d["status"] == "needs_clarification")
        r = client.post(f"/api/orgs/{o}/drafts/{pending['id']}/answer", json={"field": "payment_method", "value": "cash"})
        assert r.json()["status"] == "ready_for_review"
        r = client.post(f"/api/orgs/{o}/drafts/approve-batch", json={"ids": [d["id"] for d in q]})
        assert len(r.json()["posted"]) == 2
        bad = client.post(f"/api/orgs/{o}/drafts/{pending['id']}/approve")
        assert bad.status_code == 409    # already posted
        dash = client.get(f"/api/orgs/{o}/dashboard").json()
        assert dash["pending_review"] == 0 and dash["sales_month"] > 0
