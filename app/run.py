from app import create_app, db  # Import the db instance

if __name__ == '__main__':
    app = create_app()

    # Create the database tables if they don't exist
    with app.app_context():
        db.create_all()

    # Run the application
    app.run(debug=True, host='0.0.0.0')  # Use 0.0.0.0 to allow external access (useful for Docker)