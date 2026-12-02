import argparse

from .storage import DATA, SCHEMA, create_account, db


def main():
    parser = argparse.ArgumentParser(description="Cloudflare-Konto zu Lernnest hinzufügen.")
    parser.add_argument("role", choices=["parent", "child"])
    parser.add_argument("email")
    parser.add_argument("name")
    parser.add_argument("--parent", help="E-Mail des Elternkontos für ein Kinderkonto")
    args = parser.parse_args()
    # Account provisioning must not reset jobs of the running application.
    DATA.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript(SCHEMA)
    try:
        with db(write=True) as conn:
            create_account(conn, args.role, args.email, args.name, args.parent)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
