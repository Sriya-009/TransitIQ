import os
import tempfile
import pytest

_test_database_url = os.environ.get("TRANSITIQ_TEST_DATABASE_URL")
if _test_database_url:
    os.environ["DATABASE_URL"] = _test_database_url
else:
    _fd, _db_path = tempfile.mkstemp(prefix="transitiq-test-", suffix=".db")
    os.close(_fd)
    os.environ["DATABASE_URL"] = "sqlite:///" + _db_path

from app import app, db
from models import User

@pytest.fixture()
def client():
    app.config.update(TESTING=True, JWT_SECRET_KEY="test-secret")
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name="Admin", email="admin@test.local", phone="+919000000001", role="admin")
        admin.set_password("AdminPassword123")
        driver = User(name="Driver", email="driver@test.local", phone="+919000000002", role="driver")
        driver.set_password("DriverPassword123")
        customer = User(name="Customer", email="customer@test.local", phone="+919000000003", role="customer")
        customer.set_password("CustomerPassword123")
        db.session.add_all([admin, driver, customer])
        db.session.commit()
    with app.test_client() as c:
        yield c
    with app.app_context():
        db.session.remove()
        db.drop_all()
