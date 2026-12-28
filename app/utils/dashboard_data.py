from sqlalchemy import or_

from models.models import InstagramAccount, PublishLog


def dashboard_real_account():
    return InstagramAccount.provider.is_distinct_from("demo")


def dashboard_real_publication():
    return or_(
        PublishLog.media_id.is_(None),
        ~PublishLog.media_id.startswith("demo_", autoescape=True),
    )
