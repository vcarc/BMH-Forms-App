#!/bin/bash

# Script to create test data for patient deletion testing in Docker

echo "🐳 Creating test data for patient deletion testing..."
echo ""

# Run the test data creation script in Docker
docker-compose exec web python create_test_data.py

echo ""
echo "✅ Test data creation completed!"
echo ""
echo "🧪 Next steps:"
echo "1. Go to your application: http://localhost:5001"
echo "2. Login as admin"
echo "3. Go to Database Manager"
echo "4. Find 'Dr. Test Professional'"
echo "5. Click 'Ver Detalhes' to see test patients"
echo "6. Test the deletion functionality"
echo ""
echo "💡 To clean up test data later, run:"
echo "   docker-compose exec web python create_test_data.py cleanup"



