"""Import new inbound local Mailpit messages into Supabase."""
from dotenv import load_dotenv
from app.email_sources.mailpit_source import MailpitEmailSource

if __name__ == "__main__":
    load_dotenv()
    print(f"Imported {MailpitEmailSource().sync()} messages")
