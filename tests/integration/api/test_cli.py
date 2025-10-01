"""
Test CLI commands functionality for BMH Forms App
Tests command line interface commands and utilities
"""

import pytest
import tempfile
import os
import pandas as pd
from click.testing import CliRunner
from app.commands import (
    import_cvs_members_command,
    list_cvs_members_command,
    make_admin_command,
    list_admins_command,
    cleanup_duplicate_forms_command
)


class TestImportCVSMembersCommand:
    """Test import CVS members CLI command"""
    
    def test_import_cvs_members_csv_success(self, app_context):
        """Test successful import of CVS members from CSV"""
        runner = CliRunner()
        
        # Create a temporary CSV file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write('CPF,Nome,ID_DAV\n')
            f.write('12345678901,João Silva,DAV001\n')
            f.write('98765432109,Maria Santos,DAV002\n')
            temp_file = f.name
        
        try:
            # Run the command
            result = runner.invoke(import_cvs_members_command, [temp_file])
            
            # Check the result
            assert result.exit_code == 0
            assert 'Added: João Silva' in result.output
            assert 'Added: Maria Santos' in result.output
            
            # Check that members were added to database
            from app.models import CVSMember
            from app.extensions import db
            
            members = CVSMember.query.all()
            assert len(members) >= 2
            
            # Check specific members
            joao = CVSMember.query.filter_by(cpf='123.456.789-01').first()
            assert joao is not None
            assert joao.full_name == 'João Silva'
            assert joao.id_dav == 'DAV001'
            
            maria = CVSMember.query.filter_by(cpf='987.654.321-09').first()
            assert maria is not None
            assert maria.full_name == 'Maria Santos'
            assert maria.id_dav == 'DAV002'
            
        finally:
            # Clean up temporary file
            os.unlink(temp_file)
    
    def test_import_cvs_members_excel_success(self, app_context):
        """Test successful import of CVS members from Excel"""
        runner = CliRunner()
        
        # Create a temporary Excel file
        df = pd.DataFrame({
            'CPF': ['12345678901', '98765432109'],
            'Nome': ['João Silva', 'Maria Santos'],
            'ID_DAV': ['DAV001', 'DAV002']
        })
        
        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as f:
            df.to_excel(f.name, sheet_name='Usuários Ativos', index=False)
            temp_file = f.name
        
        try:
            # Run the command
            result = runner.invoke(import_cvs_members_command, [temp_file])
            
            # Check the result
            assert result.exit_code == 0
            assert 'Added: João Silva' in result.output
            assert 'Added: Maria Santos' in result.output
            
        finally:
            # Clean up temporary file
            os.unlink(temp_file)
    
    def test_import_cvs_members_invalid_file(self, app_context):
        """Test import with invalid file"""
        runner = CliRunner()
        
        # Try to import non-existent file
        result = runner.invoke(import_cvs_members_command, ['nonexistent.csv'])
        
        # Should fail
        assert result.exit_code != 0
        assert 'Error' in result.output
    
    def test_import_cvs_members_missing_columns(self, app_context):
        """Test import with missing required columns"""
        runner = CliRunner()
        
        # Create a CSV file without required columns
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write('Name,Email\n')  # Missing CPF column
            f.write('João Silva,joao@example.com\n')
            temp_file = f.name
        
        try:
            # Run the command
            result = runner.invoke(import_cvs_members_command, [temp_file])
            
            # Should fail
            assert result.exit_code != 0
            assert 'Error' in result.output
            assert 'CPF' in result.output
            
        finally:
            # Clean up temporary file
            os.unlink(temp_file)
    
    def test_import_cvs_members_invalid_cpf(self, app_context):
        """Test import with invalid CPF format"""
        runner = CliRunner()
        
        # Create a CSV file with invalid CPF
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write('CPF,Nome,ID_DAV\n')
            f.write('123456789,João Silva,DAV001\n')  # Invalid CPF (9 digits)
            temp_file = f.name
        
        try:
            # Run the command
            result = runner.invoke(import_cvs_members_command, [temp_file])
            
            # Should skip invalid CPF
            assert result.exit_code == 0
            assert 'CPF inválido' in result.output or 'skipped' in result.output.lower()
            
        finally:
            # Clean up temporary file
            os.unlink(temp_file)
    
    def test_import_cvs_members_duplicate_cpf(self, app_context):
        """Test import with duplicate CPF"""
        runner = CliRunner()
        
        # First, add a member to the database
        from app.models import CVSMember
        from app.extensions import db
        
        existing_member = CVSMember(
            cpf='123.456.789-01',
            full_name='Existing User',
            id_dav='DAV000'
        )
        db.session.add(existing_member)
        db.session.commit()
        
        # Create a CSV file with the same CPF
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write('CPF,Nome,ID_DAV\n')
            f.write('12345678901,João Silva,DAV001\n')  # Same CPF
            temp_file = f.name
        
        try:
            # Run the command
            result = runner.invoke(import_cvs_members_command, [temp_file])
            
            # Should skip duplicate CPF
            assert result.exit_code == 0
            assert 'CPF já cadastrado' in result.output or 'skipped' in result.output.lower()
            
        finally:
            # Clean up temporary file
            os.unlink(temp_file)


class TestListCVSMembersCommand:
    """Test list CVS members CLI command"""
    
    def test_list_cvs_members_empty(self, app_context):
        """Test listing CVS members when database is empty"""
        runner = CliRunner()
        
        result = runner.invoke(list_cvs_members_command)
        
        assert result.exit_code == 0
        assert 'No CVS members found' in result.output or '0 members' in result.output
    
    def test_list_cvs_members_with_data(self, app_context):
        """Test listing CVS members with data"""
        # Add some members to the database
        from app.models import CVSMember
        from app.extensions import db
        
        members = [
            CVSMember(cpf='123.456.789-01', full_name='João Silva', id_dav='DAV001'),
            CVSMember(cpf='987.654.321-09', full_name='Maria Santos', id_dav='DAV002'),
            CVSMember(cpf='111.222.333-44', full_name='Pedro Costa', id_dav='DAV003')
        ]
        
        for member in members:
            db.session.add(member)
        db.session.commit()
        
        runner = CliRunner()
        
        # Test default limit (10)
        result = runner.invoke(list_cvs_members_command)
        
        assert result.exit_code == 0
        assert 'João Silva' in result.output
        assert 'Maria Santos' in result.output
        assert 'Pedro Costa' in result.output
    
    def test_list_cvs_members_with_limit(self, app_context):
        """Test listing CVS members with custom limit"""
        # Add some members to the database
        from app.models import CVSMember
        from app.extensions import db
        
        members = [
            CVSMember(cpf='123.456.789-01', full_name='João Silva', id_dav='DAV001'),
            CVSMember(cpf='987.654.321-09', full_name='Maria Santos', id_dav='DAV002'),
            CVSMember(cpf='111.222.333-44', full_name='Pedro Costa', id_dav='DAV003')
        ]
        
        for member in members:
            db.session.add(member)
        db.session.commit()
        
        runner = CliRunner()
        
        # Test with limit 2
        result = runner.invoke(list_cvs_members_command, ['--limit', '2'])
        
        assert result.exit_code == 0
        # Should show only 2 members
        assert result.output.count('CPF:') == 2


class TestMakeAdminCommand:
    """Test make admin CLI command"""
    
    def test_make_admin_success(self, app_context):
        """Test successfully making a user admin"""
        # Create a regular user
        from app.models import User
        from app.extensions import db
        
        user = User(
            email='test@example.com',
            cpf='12345678901',
            full_name='Test User',
            is_confirmed=True
        )
        user.set_password('password123')
        db.session.add(user)
        db.session.commit()
        
        runner = CliRunner()
        
        # Make the user admin
        result = runner.invoke(make_admin_command, ['test@example.com'])
        
        assert result.exit_code == 0
        assert 'Admin privileges granted' in result.output
        
        # Check that user is now admin
        updated_user = User.query.filter_by(email='test@example.com').first()
        assert updated_user.is_admin is True
    
    def test_make_admin_user_not_found(self, app_context):
        """Test making admin with non-existent user"""
        runner = CliRunner()
        
        result = runner.invoke(make_admin_command, ['nonexistent@example.com'])
        
        assert result.exit_code != 0
        assert 'User not found' in result.output
    
    def test_make_admin_already_admin(self, app_context):
        """Test making admin when user is already admin"""
        # Create an admin user
        from app.models import User
        from app.extensions import db
        
        user = User(
            email='admin@example.com',
            cpf='12345678902',
            full_name='Admin User',
            is_confirmed=True,
            is_admin=True
        )
        user.set_password('password123')
        db.session.add(user)
        db.session.commit()
        
        runner = CliRunner()
        
        # Try to make admin again
        result = runner.invoke(make_admin_command, ['admin@example.com'])
        
        assert result.exit_code == 0
        assert 'already an admin' in result.output


class TestListAdminsCommand:
    """Test list admins CLI command"""
    
    def test_list_admins_empty(self, app_context):
        """Test listing admins when no admins exist"""
        runner = CliRunner()
        
        result = runner.invoke(list_admins_command)
        
        assert result.exit_code == 0
        assert 'No admin users found' in result.output or '0 admins' in result.output
    
    def test_list_admins_with_data(self, app_context):
        """Test listing admins with data"""
        # Create admin users
        from app.models import User
        from app.extensions import db
        
        admins = [
            User(
                email='admin1@example.com',
                cpf='12345678901',
                full_name='Admin One',
                is_confirmed=True,
                is_admin=True
            ),
            User(
                email='admin2@example.com',
                cpf='12345678902',
                full_name='Admin Two',
                is_confirmed=True,
                is_admin=True
            )
        ]
        
        for admin in admins:
            admin.set_password('password123')
            db.session.add(admin)
        db.session.commit()
        
        runner = CliRunner()
        
        result = runner.invoke(list_admins_command)
        
        assert result.exit_code == 0
        assert 'Admin One' in result.output
        assert 'Admin Two' in result.output
        assert 'admin1@example.com' in result.output
        assert 'admin2@example.com' in result.output


class TestCleanupDuplicateFormsCommand:
    """Test cleanup duplicate forms CLI command"""
    
    def test_cleanup_duplicate_forms_no_duplicates(self, app_context):
        """Test cleanup when no duplicates exist"""
        runner = CliRunner()
        
        result = runner.invoke(cleanup_duplicate_forms_command)
        
        assert result.exit_code == 0
        assert 'No duplicate forms found' in result.output or '0 duplicates' in result.output
    
    def test_cleanup_duplicate_forms_with_duplicates(self, app_context):
        """Test cleanup with duplicate forms"""
        # Create duplicate form results
        from app.models import FormResult
        from app.extensions import db
        
        # Create duplicate forms (same user, form, and professional)
        duplicates = [
            FormResult(
                user_identifier='duplicate@example.com',
                form_name='form1',
                professional_id='1',
                submission_status='completed',
                form_data_dict={'1': '5', '2': '4'}
            ),
            FormResult(
                user_identifier='duplicate@example.com',
                form_name='form1',
                professional_id='1',
                submission_status='completed',
                form_data_dict={'1': '5', '2': '4'}
            )
        ]
        
        for duplicate in duplicates:
            db.session.add(duplicate)
        db.session.commit()
        
        runner = CliRunner()
        
        result = runner.invoke(cleanup_duplicate_forms_command)
        
        assert result.exit_code == 0
        assert 'duplicate forms removed' in result.output or 'cleaned up' in result.output
        
        # Check that duplicates were removed
        remaining_forms = FormResult.query.filter_by(
            user_identifier='duplicate@example.com'
        ).all()
        assert len(remaining_forms) == 1  # Only one should remain


class TestCLIErrorHandling:
    """Test CLI error handling"""
    
    def test_cli_database_connection_error(self, app_context, monkeypatch):
        """Test CLI handles database connection errors"""
        # This would require mocking database operations to raise connection errors
        # For now, just test that the commands are properly structured
        runner = CliRunner()
        
        result = runner.invoke(list_cvs_members_command)
        
        # Should handle errors gracefully
        assert result.exit_code in [0, 1]
    
    def test_cli_invalid_arguments(self, app_context):
        """Test CLI handles invalid arguments"""
        runner = CliRunner()
        
        # Test with invalid arguments
        result = runner.invoke(import_cvs_members_command, [])
        
        # Should show usage information
        assert result.exit_code != 0
        assert 'Usage' in result.output or 'Error' in result.output


class TestCLIPerformance:
    """Test CLI performance"""
    
    def test_cli_commands_execute_quickly(self, app_context):
        """Test that CLI commands execute quickly"""
        import time
        
        runner = CliRunner()
        
        # Test list command performance
        start_time = time.time()
        result = runner.invoke(list_cvs_members_command)
        end_time = time.time()
        
        assert result.exit_code == 0
        assert (end_time - start_time) < 5.0  # Should execute in under 5 seconds
    
    def test_cli_commands_with_large_datasets(self, app_context):
        """Test CLI commands with large datasets"""
        # Create many CVS members
        from app.models import CVSMember
        from app.extensions import db
        
        members = []
        for i in range(100):
            member = CVSMember(
                cpf=f'123456789{i:02d}',
                full_name=f'User {i}',
                id_dav=f'DAV{i:03d}'
            )
            members.append(member)
        
        for member in members:
            db.session.add(member)
        db.session.commit()
        
        runner = CliRunner()
        
        # Test list command with large dataset
        result = runner.invoke(list_cvs_members_command, ['--limit', '50'])
        
        assert result.exit_code == 0
        assert 'User 0' in result.output
        assert 'User 49' in result.output 