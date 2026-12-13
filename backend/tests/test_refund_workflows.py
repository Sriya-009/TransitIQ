from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import app, db, refund_late_payment, reconcile_refund_payment


class FakeRefundAPI:
    def __init__(self, create_result=None, retrieve_result=None, create_error=None):
        self.create_result = create_result or {"id": "re_test_1", "status": "pending"}
        self.retrieve_result = retrieve_result or {"id": "re_test_1", "status": "pending"}
        self.create_error = create_error
        self.created = []
        self.retrieved = []

    def create(self, **kwargs):
        self.created.append(kwargs)
        if self.create_error:
            raise self.create_error
        return self.create_result

    def retrieve(self, refund_id):
        self.retrieved.append(refund_id)
        if isinstance(self.retrieve_result, Exception):
            raise self.retrieve_result
        return self.retrieve_result


def make_records():
    payment = SimpleNamespace(
        reference="PAY-REFUND-TEST", refund_status="not_required",
        refund_id=None, refund_attempt=0, refund_failure_reason=None,
    )
    booking = SimpleNamespace(reference="BOOK-REFUND-TEST", customer_id=123)
    session = {"payment_intent": "pi_test_123"}
    return payment, booking, session


def test_late_payment_creates_refund(monkeypatch):
    with app.app_context():
        payment, booking, session = make_records()
        stripe = SimpleNamespace(Refund=FakeRefundAPI())
        monkeypatch.setattr(db.session, "add", Mock())
        status = refund_late_payment(payment, booking, session, stripe)
        assert status == "pending"
        assert payment.refund_id == "re_test_1"
        assert payment.refund_attempt == 1
        assert stripe.Refund.created[0]["payment_intent"] == "pi_test_123"


def test_existing_refund_id_is_retrieved_without_duplicate(monkeypatch):
    with app.app_context():
        payment, booking, session = make_records()
        payment.refund_id = "re_existing"
        payment.refund_status = "pending"
        api = FakeRefundAPI(retrieve_result={"id":"re_existing","status":"succeeded"})
        status = refund_late_payment(payment, booking, session, SimpleNamespace(Refund=api))
        assert status == "succeeded"
        assert api.retrieved == ["re_existing"]
        assert api.created == []


def test_refund_api_timeout_can_recover_with_same_idempotency_key(monkeypatch):
    with app.app_context():
        payment, booking, session = make_records()
        api = FakeRefundAPI(create_error=TimeoutError("provider timeout"))
        stripe = SimpleNamespace(Refund=api)
        monkeypatch.setattr(db.session, "add", Mock())
        assert refund_late_payment(payment, booking, session, stripe) == "reconciliation_required"
        first_key = api.created[0]["idempotency_key"]
        api.create_error = None
        assert refund_late_payment(payment, booking, session, stripe) == "pending"
        assert api.created[1]["idempotency_key"] == first_key


def test_pending_refund_can_become_successful(monkeypatch):
    with app.app_context():
        payment, booking, session = make_records()
        payment.refund_id = "re_pending"
        payment.refund_status = "pending"
        api = FakeRefundAPI(retrieve_result={"id":"re_pending","status":"succeeded"})
        assert refund_late_payment(payment, booking, session, SimpleNamespace(Refund=api)) == "succeeded"
        assert payment.refund_failure_reason is None


def test_failed_refund_is_flagged_for_operations_not_retried(monkeypatch):
    with app.app_context():
        payment, booking, session = make_records()
        payment.refund_id = "re_failed"
        payment.refund_status = "pending"
        api = FakeRefundAPI(retrieve_result={
            "id":"re_failed","status":"failed","failure_reason":"lost_or_stolen_card"
        })
        status = refund_late_payment(payment, booking, session, SimpleNamespace(Refund=api))
        assert status == "failed"
        assert payment.refund_failure_reason == "lost_or_stolen_card"
        assert api.created == []


def test_missing_or_unretrievable_checkout_session_is_flagged():
    with app.app_context():
        payment, booking, _ = make_records()
        payment.refund_status = "reconciliation_required"
        payment.provider_session_id = "cs_unavailable"

        class SessionAPI:
            @staticmethod
            def retrieve(_session_id):
                raise TimeoutError("Stripe session retrieval timed out")

        stripe = SimpleNamespace(
            checkout=SimpleNamespace(Session=SessionAPI),
            Refund=FakeRefundAPI(),
        )
        status = reconcile_refund_payment(payment, booking, stripe)
        assert status == "reconciliation_required"
        assert "timed out" in payment.refund_failure_reason
        assert stripe.Refund.created == []


# Endpoint and scheduler coverage
from datetime import datetime, timezone
from flask_jwt_extended import create_access_token
from models import User, Booking, Payment


def _auth_header(user_id):
    with app.app_context():
        access = create_access_token(identity=str(user_id))
    return {"Authorization": f"Bearer {access}"}


def _persist_payment(client):
    with app.app_context():
        customer = User.query.filter_by(role="customer").first()
        booking = Booking(
            reference="BOOK-OPS-1", pickup="Guntur", dropoff="Vijayawada",
            cargo_description="Boxes", weight_kg=10, amount=100,
            customer_id=customer.id, status="cancelled",
        )
        db.session.add(booking)
        db.session.flush()
        payment = Payment(
            reference="PAY-OPS-1", booking_id=booking.id, amount=100,
            status="paid", provider_session_id="cs_ops_test",
            refund_status="failed", refund_id="re_old_failed",
            refund_failure_reason="insufficient_funds", refund_attempt=1,
        )
        db.session.add(payment)
        db.session.commit()
        return payment.id, booking.id, customer.id


def test_non_admin_cannot_use_refund_operations(client):
    payment_id, _, customer_id = _persist_payment(client)
    response = client.post(
        f"/api/payments/{payment_id}/refund/action",
        headers=_auth_header(customer_id),
        json={"action":"resolve","manual_verified":True,"evidence":"Verified externally"},
    )
    assert response.status_code == 403


def test_admin_retry_requires_stripe_to_confirm_previous_failure(client, monkeypatch):
    payment_id, _, _ = _persist_payment(client)
    with app.app_context():
        admin = User.query.filter_by(role="admin").first()
        admin_id = admin.id

    class StripeRefund:
        @staticmethod
        def retrieve(_refund_id):
            return {"id":"re_old_failed","status":"pending"}
        @staticmethod
        def create(**kwargs):
            raise AssertionError("Must not create a new refund unless previous refund is failed")

    class StripeSession:
        @staticmethod
        def retrieve(_session_id):
            return {"payment_intent":"pi_ops"}

    fake_stripe = SimpleNamespace(
        api_key=None, Refund=StripeRefund,
        checkout=SimpleNamespace(Session=StripeSession),
    )
    monkeypatch.setitem(__import__("sys").modules,"stripe",fake_stripe)
    app.config["STRIPE_SECRET_KEY"]="sk_test_fake"
    response = client.post(
        f"/api/payments/{payment_id}/refund/action",
        headers=_auth_header(admin_id), json={"action":"retry"},
    )
    assert response.status_code == 409


def test_resolve_requires_verification_and_records_audit(client):
    payment_id, _, _ = _persist_payment(client)
    with app.app_context():
        admin = User.query.filter_by(role="admin").first()
        admin_id = admin.id
    headers = _auth_header(admin_id)

    missing = client.post(
        f"/api/payments/{payment_id}/refund/action", headers=headers,
        json={"action":"resolve","evidence":"Bank transfer checked manually"},
    )
    assert missing.status_code == 400

    response = client.post(
        f"/api/payments/{payment_id}/refund/action", headers=headers,
        json={"action":"resolve","manual_verified":True,
              "evidence":"Bank transfer reference TXN-123 verified on 2026-12-03"},
    )
    assert response.status_code == 200
    with app.app_context():
        payment = db.session.get(Payment,payment_id)
        assert payment.refund_status == "resolved"
        assert payment.refund_resolution_operator_id == admin_id
        assert payment.refund_resolved_at is not None
        assert "TXN-123" in payment.refund_resolution_evidence


def test_failed_refund_stays_visible_until_operator_action(client):
    payment_id, booking_id, _ = _persist_payment(client)
    with app.app_context():
        payment = db.session.get(Payment,payment_id)
        assert payment.refund_status == "failed"
        assert payment.refund_failure_reason == "insufficient_funds"
        assert payment.refund_id == "re_old_failed"


def test_scheduler_registers_refund_reconciliation_every_five_minutes(monkeypatch):
    import jobs_scheduler
    class FakeScheduler:
        def __init__(self):
            self.jobs=[]
        def add_job(self, func, trigger, **kwargs):
            self.jobs.append((trigger,kwargs))
    monkeypatch.setitem(app.config,"STRIPE_SECRET_KEY","sk_test_fake")
    scheduler=FakeScheduler()
    jobs_scheduler.configure_scheduler(scheduler)
    refund=[job for trigger,job in scheduler.jobs if job.get("id")=="stripe-refund-reconciliation"]
    assert len(refund)==1
    assert refund[0]["max_instances"]==1
    assert refund[0]["coalesce"] is True
    assert refund[0]["minutes"]==5


def test_refund_cli_command_processes_eligible_refund(client, monkeypatch):
    payment_id, booking_id, _ = _persist_payment(client)
    with app.app_context():
        payment=db.session.get(Payment,payment_id)
        payment.refund_status="pending"
        payment.refund_id="re_cli_pending"
        db.session.commit()

    class StripeRefund:
        @staticmethod
        def retrieve(_refund_id):
            return {"id":"re_cli_pending","status":"succeeded"}
    fake_stripe=SimpleNamespace(api_key=None,Refund=StripeRefund)
    monkeypatch.setitem(__import__("sys").modules,"stripe",fake_stripe)
    app.config["STRIPE_SECRET_KEY"]="sk_test_fake"
    runner=app.test_cli_runner()
    result=runner.invoke(args=["reconcile-pending-refunds"])
    assert result.exit_code==0, result.output
    with app.app_context():
        payment=db.session.get(Payment,payment_id)
        assert payment.refund_status=="succeeded"


def test_customer_payment_status_does_not_expose_internal_refund_audit(client):
    payment_id, booking_id, customer_id = _persist_payment(client)
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        payment.refund_status = "resolved"
        payment.refund_resolution_operator_id = User.query.filter_by(role="admin").first().id
        payment.refund_resolved_at = datetime.now(timezone.utc)
        payment.refund_resolution_evidence = "Private bank confirmation TXN-SECRET-987"
        db.session.commit()
    response = client.get(
        f"/api/payments/booking/{booking_id}", headers=_auth_header(customer_id)
    )
    assert response.status_code == 200
    payload = response.get_json()["payment"]
    assert "refund_resolution_operator_id" not in payload
    assert "refund_resolution_evidence" not in payload
    assert "refund_resolved_at" not in payload
    assert payload["refund_failure_reason"] == "Refund manually verified and marked resolved."
    assert "TXN-SECRET-987" not in str(payload)


def test_refund_audit_endpoint_is_admin_only_and_returns_internal_details(client):
    payment_id, _, customer_id = _persist_payment(client)
    with app.app_context():
        admin = User.query.filter_by(role="admin").first()
        admin_id = admin.id
        payment = db.session.get(Payment, payment_id)
        payment.refund_status = "resolved"
        payment.refund_resolution_operator_id = admin_id
        payment.refund_resolved_at = datetime.now(timezone.utc)
        payment.refund_resolution_evidence = "Verified settlement record TXN-ADMIN-123"
        db.session.commit()
    url = f"/api/admin/payments/{payment_id}/refund-audit"
    denied = client.get(url, headers=_auth_header(customer_id))
    assert denied.status_code == 403
    allowed = client.get(url, headers=_auth_header(admin_id))
    assert allowed.status_code == 200
    audit = allowed.get_json()["resolution"]
    assert audit["operator_id"] == admin_id
    assert "TXN-ADMIN-123" in audit["evidence"]


def test_refund_resolution_audit_cannot_be_overwritten(client):
    payment_id, _, _ = _persist_payment(client)
    with app.app_context():
        admin = User.query.filter_by(role="admin").first()
        admin_id = admin.id
        payment = db.session.get(Payment, payment_id)
        payment.refund_status = "resolved"
        payment.refund_resolution_operator_id = admin_id
        payment.refund_resolved_at = datetime.now(timezone.utc)
        payment.refund_resolution_evidence = "Original immutable evidence TXN-ORIGINAL"
        db.session.commit()
    response = client.post(
        f"/api/payments/{payment_id}/refund/action",
        headers=_auth_header(admin_id),
        json={"action":"resolve","manual_verified":True,
              "evidence":"Replacement evidence TXN-REPLACEMENT"},
    )
    assert response.status_code == 409
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        assert payment.refund_resolution_evidence == "Original immutable evidence TXN-ORIGINAL"


def test_mock_payment_endpoint_is_disabled_unless_mock_provider_enabled(client, monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    payment_id, _, customer_id = _persist_payment(client)
    response = client.post("/api/payments/mock/complete",
        headers=_auth_header(customer_id),
        json={"payment_id": payment_id, "outcome": "success"})
    assert response.status_code == 404


def test_mock_payment_completion_requires_valid_outcome(client, monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "mock")
    payment_id, _, customer_id = _persist_payment(client)
    response = client.post(
        "/api/payments/mock/complete",
        headers=_auth_header(customer_id),
        json={"payment_id": payment_id, "outcome": "not-a-valid-outcome"},
    )
    assert response.status_code == 400


def test_mock_payment_success_marks_payment_paid(client, monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "mock")
    payment_id, _, customer_id = _persist_payment(client)
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        payment.status = "pending"
        payment.provider_session_id = "mock_PAY-TEST"
        db.session.commit()
    response = client.post(
        "/api/payments/mock/complete",
        headers=_auth_header(customer_id),
        json={"payment_id": payment_id, "outcome": "success"},
    )
    assert response.status_code == 200
    assert response.get_json()["status"] == "paid"
    with app.app_context():
        assert db.session.get(Payment, payment_id).status == "paid"
