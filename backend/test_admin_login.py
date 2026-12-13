from getpass import getpass
from app import app
from models import User

email = "admin@transitiq.local"
password = getpass("Enter the admin password you are using: ")

with app.app_context():
    user = User.query.filter_by(email=email).first()

    if not user:
        print("RESULT: Admin not found in this backend database.")
    else:
        print("Account found:", user.email)
        print("Role:", user.role)
        print("Active:", user.active)
        print("Password matches:", user.check_password(password))
