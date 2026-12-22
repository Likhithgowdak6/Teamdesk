"""Hand off only the gateway bootstrap key to the Teamdesk web service."""
import os
import time
from pathlib import Path


def main():
    source = Path("/openwa-data/.api-key")
    destination = Path("/openwa-managed/bootstrap.key")
    while True:
        try:
            key = source.read_text(encoding="utf-8").strip()
            if key and not any(character.isspace() for character in key):
                if not destination.exists() or destination.read_text(encoding="utf-8").strip() != key:
                    temporary = destination.with_suffix(".tmp")
                    temporary.write_text(key, encoding="utf-8")
                    os.chmod(temporary, 0o400)
                    os.chown(temporary, 10001, 10001)
                    temporary.replace(destination)
        except FileNotFoundError:
            pass
        time.sleep(5)


if __name__ == "__main__":
    os.umask(0o077)
    main()
