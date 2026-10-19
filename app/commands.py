import click
import sys
import pandas as pd
import re
from flask.cli import with_appcontext
from app import db
from app.models import CVSMember, User, FormResult, EmailVerificationToken, PasswordResetToken, SecurityAttempt
from datetime import datetime
from sqlalchemy import text

@click.command('import-cvs-members')
@click.argument('file_path', type=click.Path(exists=True))
@click.option('--sheet', default="Usuários Ativos", help='Sheet name (default: Usuários Ativos)')
@with_appcontext
def import_cvs_members_command(file_path, sheet):
    """Import CVS members from a CSV or Excel file."""
    try:
        # Import pandas here to avoid global import
        import pandas as pd
        
        # Read the file
        if file_path.endswith('.csv'):
            df = pd.read_csv(file_path)
        else:
            df = pd.read_excel(file_path, sheet_name=sheet)
        
        # Initialize counters
        count = 0
        updated = 0
        skipped = 0
        
        # Initialize result dictionary
        result = {
            "added": 0,
            "updated": 0,
            "skipped": 0,
            "skipped_records": []
        }
        
        # Get column names
        cpf_column = None
        name_column = None
        id_dav_column = None
        
        # Try to find the correct columns
        for col in df.columns:
            col_lower = str(col).lower()
            if 'cpf' in col_lower:
                cpf_column = col
            elif 'nome' in col_lower:
                name_column = col
            elif 'id' in col_lower and 'dav' in col_lower:
                id_dav_column = col
        
        # Validate required columns
        if not cpf_column or not name_column:
            raise click.ClickException("Required columns 'CPF' and 'Nome' not found in file")
        
        for index, row in df.iterrows():
            # Skip rows with empty CPF
            cpf_value = row[cpf_column]
            if pd.isna(cpf_value) or not str(cpf_value).strip():
                record_info = f"Linha {index+2}: CPF em branco"
                result["skipped_records"].append(record_info)
                result["skipped"] += 1
                continue
                
            # Format CPF
            cpf_str = str(cpf_value)
            cpf = ''.join(filter(str.isdigit, cpf_str))
            
            # Skip invalid CPFs
            if len(cpf) != 11:
                record_info = f"Linha {index+2}: CPF inválido"
                result["skipped_records"].append(record_info)
                result["skipped"] += 1
                continue
                
            # Format CPF for storage
            formatted_cpf = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
            
            # Get values from the row
            name_value = str(row[name_column]) if not pd.isna(row[name_column]) else ""
            id_dav_value = str(row[id_dav_column]) if id_dav_column and not pd.isna(row[id_dav_column]) else ""
            
            # Check if member exists
            existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
            
            if existing_member:
                # Update if data changed
                if (existing_member.full_name != name_value or 
                    existing_member.id_dav != id_dav_value):
                    existing_member.full_name = name_value
                    existing_member.id_dav = id_dav_value
                    existing_member.last_updated = datetime.utcnow()
                    result["updated"] += 1
                    click.echo(f"Updated: {name_value} ({formatted_cpf})")
                else:
                    record_info = f"Linha {index+2}: CPF já cadastrado"
                    result["skipped_records"].append(record_info)
                    result["skipped"] += 1
            else:
                # Create new member
                new_member = CVSMember(
                    cpf=formatted_cpf,
                    full_name=name_value,
                    id_dav=id_dav_value
                )
                db.session.add(new_member)
                result["added"] += 1
                click.echo(f"Added: {name_value} ({formatted_cpf})")
        
        # Commit all changes
        db.session.commit()
        
        # Print summary
        click.echo(f"\nImport completed:")
        click.echo(f"Added: {result['added']}")
        click.echo(f"Updated: {result['updated']}")
        click.echo(f"Skipped: {result['skipped']}")
        
        if result['skipped_records']:
            click.echo(f"\nSkipped records:")
            for record in result['skipped_records']:
                click.echo(f"  - {record}")
                
    except Exception as e:
        db.session.rollback()
        raise click.ClickException(f"Error during import: {str(e)}") from None

@click.command('list-cvs-members')
@click.option('--limit', default=10, help='Number of members to display')
@with_appcontext
def list_cvs_members_command(limit):
    """List CVS members in the database."""
    members = CVSMember.query.limit(limit).all()
    
    if not members:
        click.echo("No CVS members found in the database.")
        return
    
    click.echo(f"Showing {len(members)} CVS members:")
    click.echo("-" * 80)
    
    for member in members:
        click.echo(f"ID: {member.id}")
        click.echo(f"Name: {member.full_name}")
        click.echo(f"CPF: {member.cpf}")
        if member.id_dav:
            click.echo(f"ID DAV: {member.id_dav}")
        click.echo(f"Last Updated: {member.last_updated}")
        click.echo("-" * 80)

@click.command('make-admin')
@click.argument('email')
@with_appcontext
def make_admin_command(email):
    """Make a user an admin."""
    user = User.query.filter_by(email=email).first()
    
    if not user:
        raise click.ClickException(f"User with email {email} not found.")
    
    user.is_admin = True
    db.session.commit()
    click.echo(f"User {email} is now an admin.")

@click.command('list-admins')
@with_appcontext
def list_admins_command():
    """List all admin users."""
    admins = User.query.filter_by(is_admin=True).all()
    
    if not admins:
        click.echo("No admin users found.")
        return
    
    click.echo("Admin users:")
    for admin in admins:
        click.echo(f"- {admin.email} ({admin.full_name})")

@click.command('cleanup-duplicate-forms')
@with_appcontext
def cleanup_duplicate_forms_command():
    """Clean up duplicate form results."""
    try:
        # Find duplicates based on user_identifier, form_name, and professional_id
        duplicates = db.session.execute(text("""
            SELECT user_identifier, form_name, professional_id, COUNT(*) as count
            FROM form_result
            GROUP BY user_identifier, form_name, professional_id
            HAVING COUNT(*) > 1
        """)).fetchall()
        
        if not duplicates:
            click.echo("No duplicate forms found.")
            return
        
        total_deleted = 0
        for duplicate in duplicates:
            user_identifier, form_name, professional_id, count = duplicate
            
            # Get all records for this combination
            records = FormResult.query.filter_by(
                user_identifier=user_identifier,
                form_name=form_name,
                professional_id=professional_id
            ).order_by(FormResult.created_at.desc()).all()
            
            # Keep the most recent one, delete the rest
            for record in records[1:]:
                db.session.delete(record)
                total_deleted += 1
            
            click.echo(f"Cleaned up {count-1} duplicates for {user_identifier} - {form_name}")
        
        db.session.commit()
        click.echo(f"Total duplicates removed: {total_deleted}")
        
    except Exception as e:
        db.session.rollback()
        raise click.ClickException(f'Error during cleanup: {str(e)}')

@click.command('expire-forms')
@with_appcontext
def expire_forms_command():
    """Manually expire forms that have been pending longer than configured expiration time (default: 7 days)."""
    try:
        from app.services.form_status_service import FormStatusService
        service = FormStatusService()
        success, expired_count, error = service.expire_old_forms()  # Uses FORM_LINK_EXPIRATION_HOURS from config
        if success:
            click.echo(f"Expired {expired_count} forms using FormStatusService")
        else:
            raise click.ClickException(f'Error expiring forms: {error}')
    except Exception as e:
        raise click.ClickException(f'Error: {str(e)}')

@click.command('cleanup-tokens')
@with_appcontext
def cleanup_tokens_command():
    """Clean up expired email verification and password reset tokens."""
    try:
        email_tokens = EmailVerificationToken.cleanup_expired_tokens()
        password_tokens = PasswordResetToken.cleanup_expired_tokens()
        click.echo(f"Cleaned {email_tokens} email verification tokens, {password_tokens} password reset tokens")
    except Exception as e:
        raise click.ClickException(f'Error: {str(e)}')

@click.command('cleanup-security-attempts')
@with_appcontext
def cleanup_security_attempts_command():
    """Clean up expired security attempt records (older than 1 hour)."""
    try:
        cleaned_count = SecurityAttempt.cleanup_old_attempts(hours_to_keep=1)
        click.echo(f"Cleaned {cleaned_count} expired security attempt records (older than 1 hour)")
    except Exception as e:
        raise click.ClickException(f'Error: {str(e)}')

@click.command('list-scheduler-jobs')
@with_appcontext
def list_scheduler_jobs_command():
    """List all scheduled jobs."""
    from app.extensions import scheduler
    
    jobs = scheduler.get_jobs()
    if not jobs:
        click.echo("No scheduled jobs found.")
        return
    
    click.echo("Scheduled jobs:")
    for job in jobs:
        next_run = getattr(job, 'next_run_time', 'Not scheduled')
        click.echo(f"- {job.id}: {job.func.__name__} (next run: {next_run})")

@click.command('run-scheduler-job')
@click.argument('job_id')
@with_appcontext
def run_scheduler_job_command(job_id):
    """Manually run a specific scheduled job."""
    from app.extensions import scheduler
    
    try:
        job = scheduler.get_job(job_id)
        if not job:
            raise click.ClickException(f"Job '{job_id}' not found.")
        
        click.echo(f"Running job: {job_id}")
        job.func()
        click.echo(f"Job '{job_id}' completed successfully.")
    except Exception as e:
        raise click.ClickException(f"Error running job '{job_id}': {str(e)}")

@click.command('migrate-patient-ids')
@with_appcontext
def migrate_patient_ids_command():
    """Migrate existing FormResult records to have patient_id"""
    from app.models import FormResult, Patient
    
    # Get all FormResults without patient_id
    form_results = FormResult.query.filter_by(patient_id=None).all()
    
    migrated_count = 0
    error_count = 0
    
    for form_result in form_results:
        try:
            # Find patient by email (user_identifier)
            patient = Patient.query.filter_by(email=form_result.user_identifier).first()
            
            if patient:
                form_result.patient_id = patient.id
                migrated_count += 1
            else:
                click.echo(f"Warning: No patient found for email {form_result.user_identifier}")
                error_count += 1
                
        except Exception as e:
            click.echo(f"Error migrating FormResult {form_result.id}: {e}")
            error_count += 1
    
    db.session.commit()
    click.echo(f"Migration complete: {migrated_count} migrated, {error_count} errors")
    if error_count:
        raise click.ClickException(f"Patient ID migration finished with {error_count} errors")

@click.command('create-admin')
@click.option('--email', required=True, help='Admin user email address')
@click.option('--name', required=True, help='Admin user full name')
@click.option('--cpf', required=True, help='Admin user CPF (format: 123.456.789-00)')
@click.option('--password', help='Admin user password (optional - if not provided, user will be pre-registered)')
@click.option('--password-stdin', is_flag=True, help='Read one password line from standard input')
@click.option('--cvs-member', is_flag=True, help='Mark user as CVS member')
@click.option('--skip-confirmation', is_flag=True, help='Skip email confirmation (user can login immediately)')
@with_appcontext
def create_admin_command(email, name, cpf, password, password_stdin, cvs_member, skip_confirmation):
    """Create a new admin user. If no password is provided, user will be pre-registered."""
    from app.blueprints.auth.utils import validate_cpf, validate_email_format

    if password_stdin:
        if password is not None:
            raise click.UsageError('Use either --password or --password-stdin, not both.')
        password = sys.stdin.readline().rstrip('\r\n')
        if not password:
            raise click.UsageError('Password from standard input must not be empty.')
    
    # Validate email format
    email_validation = validate_email_format(email)
    if not email_validation['valid']:
        raise click.ClickException(f"Error: {email_validation['message']}")
    
    validated_email = email_validation['email']
    
    # Validate CPF format (use admin_creation mode for flexible validation)
    cpf_validation = validate_cpf(cpf, validation_mode='admin_creation')
    if not cpf_validation['valid']:
        raise click.ClickException(f"Error: {cpf_validation['message']}")
    
    validated_cpf = cpf_validation['cpf']
    
    # Check if user already exists
    existing_user_by_email = User.query.filter_by(email=validated_email).first()
    existing_user_by_cpf = User.query.filter_by(cpf=validated_cpf).first()
    
    if existing_user_by_email:
        raise click.ClickException(f'Error: User with email {validated_email} already exists.')
    
    if existing_user_by_cpf:
        raise click.ClickException(f'Error: User with CPF {validated_cpf} already exists.')
    
    try:
        # Create new admin user
        new_user = User(
            email=validated_email,
            full_name=name,
            cpf=validated_cpf,
            is_admin=True,
            is_cvs_member=cvs_member,
            is_preregistered=not password,  # Pre-registered if no password provided
            is_confirmed=skip_confirmation or bool(password)  # Confirmed if password provided or skip_confirmation is True
        )
        
        # Set password if provided
        if password:
            new_user.set_password(password)
        
        db.session.add(new_user)
        db.session.commit()
        
        # Success message
        if password:
            click.echo(f"Admin user created successfully: {validated_email}")
            click.echo("User can login immediately (account is confirmed).")
        else:
            click.echo(f"Admin user pre-registered successfully: {validated_email}")
            click.echo("User can complete registration through the normal registration flow.")
        
        click.echo(f"User details:")
        click.echo(f"  - Name: {name}")
        click.echo(f"  - Email: {validated_email}")
        click.echo(f"  - CPF: {validated_cpf}")
        click.echo(f"  - Admin: Yes")
        click.echo(f"  - CVS Member: {'Yes' if cvs_member else 'No'}")
        click.echo(f"  - Pre-registered: {'Yes' if not password else 'No'}")
        click.echo(f"  - Confirmed: {'Yes' if (skip_confirmation or bool(password)) else 'No'}")
        
    except Exception as e:
        db.session.rollback()
        raise click.ClickException('Error creating admin user; database transaction rolled back.') from e

def register_commands(app):
    if app.config.get('APP_ENV') == 'development':
        from app.dev_seed import seed_dev_command
        app.cli.add_command(seed_dev_command)
    app.cli.add_command(import_cvs_members_command)
    app.cli.add_command(list_cvs_members_command)
    app.cli.add_command(make_admin_command)
    app.cli.add_command(create_admin_command)
    app.cli.add_command(list_admins_command)
    app.cli.add_command(cleanup_duplicate_forms_command)
    app.cli.add_command(expire_forms_command)
    app.cli.add_command(cleanup_tokens_command)
    app.cli.add_command(cleanup_security_attempts_command)
    app.cli.add_command(list_scheduler_jobs_command)
    app.cli.add_command(run_scheduler_job_command)
    app.cli.add_command(migrate_patient_ids_command)
