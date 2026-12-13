import os

import psycopg


def main():
    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=int(os.environ["PGPORT"]),
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        connect_timeout=10,
    ) as connection:

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), current_user;"
            )

            database, username = cursor.fetchone()

            print("Connection successful!")
            print(f"Database: {database}")
            print(f"User: {username}")


if __name__ == "__main__":
    main()