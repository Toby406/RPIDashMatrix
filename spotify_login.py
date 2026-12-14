#!/usr/bin/env python3
"""One-time Spotify login helper.

Run this once (and again whenever the refresh token is revoked):

    .venv/bin/python spotify_login.py

It opens the Spotify authorization page and captures the OAuth callback with a
small local web server, so there is nothing to copy/paste. Use ``--force`` to
ignore an existing token and log in again (e.g. to switch accounts).
"""

import argparse
import sys

from apis import spotify_auth


def main() -> int:
    parser = argparse.ArgumentParser(description="Authorize the dashboard with Spotify.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="ignore an existing token and start a fresh login",
    )
    args = parser.parse_args()

    from core import settings

    credentials = spotify_auth.load_credentials(settings.keys)
    if credentials is None:
        print(
            "Add your Spotify app credentials to keys.ini first "
            "(see keys.example.ini)."
        )
        return 1

    auth = spotify_auth.build_auth_manager(credentials)

    if args.force:
        spotify_auth.remove_cached_token(auth)
        print("Spotify: discarded the cached token.")
    elif spotify_auth.ensure_authorized(auth, interactive=False):
        print(
            "Spotify: already logged in. Use --force to discard the cached "
            "token and log in again."
        )
        return 0

    if spotify_auth.ensure_authorized(auth, interactive=True, allow_paste=True):
        print(
            "Start the dashboard with: .venv/bin/python Main.py"
        )
        return 0

    print("Spotify login was not completed.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
