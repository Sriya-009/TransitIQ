from getpass import getpass
from app import app, db
from models import User

email = "admin@transitiq.local"
password = getpass("Enter NEW admin password: ")
confirm = getpass("Confirm NEW admin password: ")

if len(password) < 8:
    print("Password must be at least 8 characters.")
elif password != confirm:
    print("Passwords do not match.")
else:
    with app.app_context():
        user = User.query.filter_by(email=email).first()

        if not user:
            print("Admin account not found.")
        else:
            user.set_password(password)
            user.role = "admin"
            user.active = True
            db.session.commit()

            db.session.expire_all()
            verified = User.query.filter_by(email=email).first()

            if verified.check_password(password):
                print("SUCCESS: New password verified!")
            else:
                print("ERROR: Password verification failed.")
