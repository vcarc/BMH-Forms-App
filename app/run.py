"""Legacy development launcher; production runs Gunicorn instead."""

import os

from app import create_app, db


def main():
    if os.getenv("APP_ENV") != "development":
        raise RuntimeError(
            "Use APP_ENV=development for this launcher; production uses Gunicorn"
        )
    app = create_app()

    # Create the database tables if they don't exist
    with app.app_context():
        db.create_all()

    # Run the application
    app.run(debug=app.debug, host="0.0.0.0")


if __name__ == "__main__":
    main()
