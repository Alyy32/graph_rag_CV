"""Create an account from the terminal; the password is typed hidden, never shown.

    python scripts/create_account.py bennajjar.ali@gmail.com
    python scripts/create_account.py ami@exemple.fr --name Sara --student

An address listed in ADMIN_EMAILS (.env) becomes admin, as on the sign-up page;
--admin makes this account admin whatever ADMIN_EMAILS says.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import auth  # noqa: E402
from backend.db import database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("email")
    parser.add_argument("--name", default="")
    parser.add_argument("--admin", action="store_true", help="admin whatever ADMIN_EMAILS says")
    parser.add_argument("--student", action="store_true", help="never admin")
    args = parser.parse_args()

    password = getpass.getpass(f"Mot de passe pour {args.email} (8 caractères au moins, invisible) : ")
    if getpass.getpass("Encore une fois : ") != password:
        print("Les deux mots de passe sont différents. Rien n'a été créé.")
        return 1
    try:
        user = auth.register(args.email, password, args.name)
    except auth.AuthError as error:
        print(f"Refusé : {error}")
        return 1
    role = "admin" if args.admin else "student" if args.student else user["role"]
    if role != user["role"]:
        database().users.update_one({"_id": user["_id"]}, {"$set": {"role": role}})
    print(f"Compte créé : {user['email']} ({role}). Connecte-toi sur http://127.0.0.1:8000/connexion")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
