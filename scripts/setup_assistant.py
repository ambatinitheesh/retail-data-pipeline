"""Run with pipeline owner credentials to provision the read-only assistant role."""
import getpass
import psycopg
from psycopg import sql


def main():
    password = getpass.getpass("Assistant password (use the same value in .env): ")
    if not password or password != getpass.getpass("Confirm password: "):
        raise ValueError("Passwords must be nonempty and match")
    with psycopg.connect(connect_timeout=10) as connection:
        exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname='retail_assistant'").fetchone()
        if not exists:
            connection.execute("CREATE ROLE retail_assistant LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
        connection.execute(sql.SQL("ALTER ROLE retail_assistant PASSWORD {}").format(sql.Literal(password)))
        db = connection.execute("SELECT current_database()").fetchone()[0]
        connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO retail_assistant").format(sql.Identifier(db)))
        connection.execute("GRANT USAGE ON SCHEMA public TO retail_assistant")
        connection.execute("GRANT SELECT ON public.customer_predictions, public.customer_analytics, public.daily_sales, public.staging_orders TO retail_assistant")
        connection.execute("ALTER ROLE retail_assistant SET default_transaction_read_only=on")
        connection.execute("ALTER ROLE retail_assistant SET statement_timeout='5s'")
        connection.execute("ALTER ROLE retail_assistant SET lock_timeout='2s'")
    print("Assistant role ready. Keep its matching password in your ignored .env file.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Assistant setup failed. Check matching passwords, owner access, and that scoring tables exist.")
