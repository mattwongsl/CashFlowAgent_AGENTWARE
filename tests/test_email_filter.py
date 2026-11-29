"""Offline deterministic tests for the binary high-recall email filter."""
import unittest
from app.email_filter import build_context, filter_email


class EmailFilterTests(unittest.TestCase):
    def setUp(self):
        self.context = build_context(
            [{"email": "ap@example.ca", "email_domain": "example.ca"}], ["PO-123"]
        )

    def check(self, passed, **email):
        decision = filter_email(email, self.context)
        self.assertEqual(decision.passed_filter, passed, decision.reason)
        self.assertTrue(decision.reason)

    def test_seed_noise(self):
        cases = [
            dict(from_address="news@boxboardweekly.com", subject="BoxBoard Weekly: prices", body_text="This week in corrugated. Unsubscribe | Manage preferences", labels=["CATEGORY_PROMOTIONS"]),
            dict(from_address="events@boxconnorth.ca", subject="Early-bird pricing ends Friday – BoxCon North Toronto", body_text="Join 4,000 professionals. Register now and save 30%", labels=["CATEGORY_PROMOTIONS"]),
            dict(from_address="sales@midwestconvertingequip.com", subject="Just in: die-cutter – financing available", body_text="Lease-to-own from $2,900/month. Reply for spec sheet", has_attachment=True, attachment_names=["SpecSheet.pdf"], labels=["CATEGORY_PROMOTIONS"]),
            dict(from_address="events@grbusinessassoc.ca", subject="Webinar: Cash flow forecasting for manufacturers", body_text="Free for members. Register here.", labels=["CATEGORY_PROMOTIONS"]),
            dict(from_address="raj@northbound.test", subject="Pizza Friday", body_text="Pizza in the lunchroom Friday"),
            dict(from_address="news@prolinkhq.com", subject="You appeared in 12 searches", body_text="See who's engaging on ProLink", labels=["CATEGORY_SOCIAL"]),
            dict(from_address="noreply@boxworkserp.com", subject="Nightly backup completed", body_text="Your ERP database backup completed successfully", labels=["CATEGORY_UPDATES"]),
            dict(from_address="tracking@parcelnorth.ca", subject="Your shipment PN123CA is out for delivery", body_text="Tracking PN123CA: out for delivery today", labels=["CATEGORY_UPDATES"]),
        ]
        for email in cases:
            with self.subTest(subject=email["subject"]):
                self.check(False, **email)

    def test_keep_financial_messages(self):
        cases = [
            dict(from_address="ap@example.ca", subject="RE: payment status", body_text="We'll pay by Friday"),
            dict(from_address="unknown@new-supplier.ca", subject="Outstanding supplier invoice", body_text="Please confirm when invoice INV-200 will be settled"),
            dict(from_address="bank@examplebank.ca", subject="Important: your EFT payment was returned", body_text="Payment transfer was rejected"),
            dict(from_address="buyer@other.ca", subject="Re: PO-123", body_text="Please see the updated quantity"),
            dict(from_address="buyer@other.ca", subject="Dispute", body_text="We dispute invoice INV-432 due to damaged boxes", labels=["CATEGORY_UPDATES"]),
            dict(from_address="ap@example.ca", subject="Re: newsletter", body_text="Your invoice is overdue; please update us"),
            dict(from_address="someone@gmail.com", subject="Invoice update", body_text="We will send the EFT on Friday", gt_category="noise"),
            dict(from_address="someone@gmail.com", subject="Re: checking in", body_text="Next Friday works for us"),
            dict(from_address="someone@gmail.com", subject="Cheque coming", body_text="We'll send it Friday"),
            dict(from_address="supplier@unknown.ca", subject="Invoice overdue", body_text="Please pay. Unsubscribe or book a call"),
            dict(from_address="receipts@other.ca", subject="Your invoice", body_text="Payment received via Visa"),
            dict(from_address="someone@gmail.com", subject="Hello", body_text="Can we talk?"),
            dict(from_address="ap@secure-notice.info", subject="Invoice overdue", body_text="Please remit", attachment_names=["invoice.html"]),
        ]
        for email in cases:
            with self.subTest(subject=email["subject"]):
                self.check(True, **email)

    def test_nonfinancial_topics_and_notices(self):
        cases = [
            dict(subject="Webinar: Getting paid faster", body_text="B2B payment terms that work. Register here."),
            dict(subject="Your payment limits have been updated", body_text="Your daily EFT payment limit has been updated."),
            dict(subject="Payment received – your Premium subscription", body_text="Your next billing date is next month."),
            dict(from_address="ap@example.ca", subject="Artwork files – new carton", body_text="Please review the artwork proof."),
            dict(subject="RE: Artwork proof", body_text="Looks good.\nOn Monday wrote:\n> Invoice payment is overdue"),
        ]
        for email in cases:
            with self.subTest(email=email): self.check(False, **email)

    def test_financial_updates_override_nonfinancial_subject(self):
        for body in ("The invoice is overdue", "Payment is delayed", "We dispute the invoice"):
            with self.subTest(body=body):
                self.check(True, from_address="ap@example.ca", subject="Artwork proof", body_text=body)
        self.check(True, from_address="ap@example.ca", subject="Webinar payment", body_text="Invoice is overdue")
        self.check(True, subject="Invoice overdue", body_text="Please see attached invoice", attachment_names=["invoice.zip"])
        self.check(True, subject="Hello", body_text="Can we talk?")

    def test_ground_truth_is_not_read(self):
        self.check(True, from_address="someone@gmail.com", subject="Hello", body_text="Can we talk?", gt_category="noise")


if __name__ == "__main__":
    unittest.main()
