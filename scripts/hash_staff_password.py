"""Print a password hash for STAFF_ACCOUNTS. The password is typed, never passed as an argument."""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from app.services.staff import hash_password  # noqa: E402

password = getpass.getpass("New password (12 or more characters): ")
if len(password) < 12:
    sys.exit("Too short")
if password != getpass.getpass("Type it again: "):
    sys.exit("The passwords don't match")
print(hash_password(password))
