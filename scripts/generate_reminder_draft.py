"""Generate a reviewable draft for an existing proposed reminder action."""
import argparse

from app.draft_generation.provider import DeepSeekDraftProvider
from app.draft_generation.service import generate_for_action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action_id", type=int)
    args = parser.parse_args()
    generate_for_action(args.action_id, DeepSeekDraftProvider())
    print(f"Draft for action {args.action_id} is ready for review in the dashboard.")


if __name__ == "__main__":
    main()
