from getpass import getpass
from app import app, db
from models import User

email = "admin@transitiq.local"
password = getpass("Enter admin password: ")
confirm = getpass("Confirm admin password: ")

if len(password) < 8:
    print("Password must be at least 8 characters.")
elif password != confirm:
    print("Passwords do not match.")
else:
    with app.app_context():
        print("Database:", db.engine.url.database)

        user = User.query.filter_by(email=email).first()

        if user is None:
            user = User(
                name="TransitIQ Admin",
                email=email,
                role="admin",
                active=True
            )
            db.session.add(user)

        user.role = "admin"
        user.active = True
        user.set_password(password)

        db.session.commit()
        db.session.expire_all()

        saved = User.query.filter_by(email=email).first()

        if saved and saved.role == "admin" and saved.active:
            print("SUCCESS: Admin account verified.")
            print("Email:", saved.email)
        else:
            print("Admin verification failed.")
