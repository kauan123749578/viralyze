import re
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.main import app
from app.security import hash_password
from core.database import SessionLocal, init_db
from models.models import InstagramAccount, PublishLog, User


def test_logs_keep_filters_and_use_global_kpis_with_row_actions():
    init_db()
    trace = "poll status: (#4) Application request limit reached\ntrace=long-value"
    with SessionLocal() as db:
        user = User(username="publication_logs_user", password_hash=hash_password("pytest-pass"), plan_id="pro")
        other = User(username="publication_logs_other", password_hash="unused", plan_id="pro")
        db.add_all((user, other))
        db.flush()
        account = InstagramAccount(user_id=user.id, username="conta_teste")
        other_account = InstagramAccount(user_id=other.id, username="conta_teste")
        db.add_all((account, other_account))
        db.flush()
        account_id = account.id
        post = "https://www.instagram.com/p/test-post/"
        db.add(PublishLog(account_id=account_id, status="success", media_url=post))
        db.add(PublishLog(account_id=account_id, status="skipped"))
        db.add(PublishLog(account_id=other_account.id, status="failed", error="outro usuário"))
        db.add_all(PublishLog(account_id=account_id, status="failed", error=trace) for _ in range(6))
        db.commit()

    with TestClient(app) as client:
        login = client.get("/login")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', login.text).group(1)
        response = client.post(
            "/login",
            data={"username": "publication_logs_user", "password": "pytest-pass", "csrf_token": csrf},
            follow_redirects=False,
        )
        assert response.status_code == 303

        response = client.get("/logs", params={"q": "@conta_teste", "status": "failed", "account_id": account_id})
        assert response.status_code == 200
        assert "Mostrando 1-5 de 6 resultados" in response.text
        assert "<dd>8</dd>" in response.text
        assert "12,5% taxa" in response.text
        assert "Limite da Meta atingido" in response.text
        assert response.text.count("Copiar detalhes") == 5
        assert response.text.count("Limite de uso da Meta atingido.") == 5
        assert trace in response.text
        assert "outro usuário" not in response.text

        next_link = re.search(r'href="([^"]+)" rel="next"', response.text).group(1).replace("&amp;", "&")
        assert parse_qs(urlsplit(next_link).query) == {
            "q": ["@conta_teste"],
            "status": ["failed"],
            "account_id": [str(account_id)],
            "page": ["2"],
        }
        second = client.get(next_link)
        assert "Mostrando 6-6 de 6 resultados" in second.text
        assert second.text.count("Copiar detalhes") == 1

        success = client.get("/logs", params={"status": "success", "watch": "1"})
        assert f'href="{post}"' in success.text
        assert "Abrir post" in success.text and "Ver post" in success.text
        assert 'data-watch-after="' in success.text
