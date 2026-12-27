from types import SimpleNamespace as N

from app.templating import templates


def test_card_counts_only_accounts_that_can_publish():
    accounts = [N(username="ok", status="active"), N(username="caiu", status="expired")]
    auto = N(
        id=42, name="K.S", status="active", content_type="reel", schedule_type="interval",
        current_index=2, total_runs=280, accounts=accounts, next_run_at=None, last_run_at=None,
        start_mode="recurring", interval_minutes=120, jitter_enabled=False, stagger_enabled=False,
        caption="", videos_json=None, video_key="a.mp4", video_original_name="a.mp4",
    )
    html = templates.env.get_template("partials/automation_card.html").render(a=auto)
    assert "<dt>Contas ativas</dt>\n        <dd>1</dd>" in html
    assert "1 conta fora do ar" in html
    assert "@caiu · Expirada" in html
