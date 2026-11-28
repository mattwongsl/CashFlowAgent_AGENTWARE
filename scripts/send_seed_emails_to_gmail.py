"""PLAN ONLY — send selected seeded story emails into the real demo Gmail inbox.

Goal: test the Gmail EmailSource with the exact same story as the seeded inbox.

  * Inbox under test: northboundbox@gmail.com (BUSINESS_EMAIL).
  * Create 2–3 helper Gmail test accounts that play the customers, e.g. one for "FreshMart AP",
    one for "Valley Hardware AP", one for "Gord Mitchell (Maple Leaf, personal Gmail)".
  * For each selected story email (emails.gt_story in 1..7, read via app.db.get_emails_for_scoring()),
    send it from the matching helper account with the Gmail API (`gmail.send` scope on the helper
    account) — same subject, body and attachment names (attach small dummy PDFs). Keep threads by
    replying within the same Gmail thread (set In-Reply-To / References headers).
  * Map helper addresses → customers for the demo by adding them as extra known contacts, or
    accept that the agent must match by content (like Gord's personal address).
  * Then run GmailEmailSource().sync() and compare what the pipeline extracts with the seeded
    ground truth for the same story.

Nothing is sent by this file; it is a placeholder for later.
"""

if __name__ == "__main__":
    print(__doc__)
