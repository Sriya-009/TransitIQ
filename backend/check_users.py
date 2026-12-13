from app import app, db
from sqlalchemy import text

with app.app_context():
    print("Connected database:", db.engine.url.database)
    print("Database host:", db.engine.url.host)
    count = db.session.execute(
        text("SELECT COUNT(*) FROM user")
    ).scalar()
    print("Total users:", count)

    users = db.session.execute(
        text("SELECT id, email, role, active FROM user")
    ).fetchall()

    print("Existing accounts:")
    for user in users:
        print(user)
