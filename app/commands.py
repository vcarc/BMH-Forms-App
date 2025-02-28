import click
import pandas as pd
import re
from flask.cli import with_appcontext
from app import db
from app.models import CVSMember, User
from datetime import datetime

@click.command('import-cvs-members')
@click.argument('file_path', type=click.Path(exists=True))
@click.option('--sheet', default="Usuários Ativos", help='Sheet name (default: Usuários Ativos)')
@with_appcontext
def import_cvs_members_command(file_path, sheet):
    """Import CVS members from a CSV or Excel file."""
    try:
        # Load the file
        if file_path.endswith('.csv'):
            df = pd.read_csv(file_path)
        elif file_path.endswith(('.xls', '.xlsx')):
            df = pd.read_excel(file_path, sheet_name=sheet)
        else:
            click.echo('Unsupported file format. Please use CSV or Excel.')
            return
        
        # These are the exact column names from your Excel file
        cpf_column = 'CPF'
        name_column = 'Nome do Profissional'
        email_column = 'E-mail Profissional'
        
        # Validate columns exist
        missing_columns = []
        for col in [cpf_column, name_column, email_column]:
            if col not in df.columns:
                missing_columns.append(col)
        
        if missing_columns:
            click.echo(f"Missing required columns: {', '.join(missing_columns)}")
            click.echo(f"Available columns: {', '.join(df.columns)}")
            return
        
        # Process the dataframe
        count = 0
        updated = 0
        skipped = 0
        
        for _, row in df.iterrows():
            # Skip rows with empty CPF
            cpf_value = row[cpf_column]
            if pd.isna(cpf_value) or not str(cpf_value).strip():
                skipped += 1
                continue
                
            # Format CPF
            cpf_str = str(cpf_value)
            cpf = ''.join(filter(str.isdigit, cpf_str))
            
            # Skip invalid CPFs
            if len(cpf) != 11:
                click.echo(f"Skipping invalid CPF: {cpf_str}")
                skipped += 1
                continue
                
            # Format CPF for storage
            formatted_cpf = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
            
            # Get name and email
            name_value = str(row[name_column]) if not pd.isna(row[name_column]) else ""
            email_value = str(row[email_column]) if not pd.isna(row[email_column]) else ""
            
            # Check if member exists
            existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
            
            if existing_member:
                # Update if data changed
                if existing_member.full_name != name_value or existing_member.email != email_value:
                    existing_member.full_name = name_value
                    existing_member.email = email_value
                    existing_member.last_updated = datetime.utcnow()
                    updated += 1
                    click.echo(f"Updated: {name_value} ({formatted_cpf})")
            else:
                # Create new member
                new_member = CVSMember(
                    cpf=formatted_cpf,
                    full_name=name_value,
                    email=email_value
                )
                db.session.add(new_member)
                count += 1
                click.echo(f"Added: {name_value} ({formatted_cpf})")
        
        db.session.commit()
        click.echo(f"Import summary:")
        click.echo(f"  Added: {count} new members")
        click.echo(f"  Updated: {updated} existing members")
        click.echo(f"  Skipped: {skipped} invalid entries")
    
    except Exception as e:
        db.session.rollback()
        click.echo(f"Error importing CVS members: {e}")

@click.command('list-cvs-members')
@click.option('--limit', default=10, help='Number of members to display')
@with_appcontext
def list_cvs_members_command(limit):
    """List CVS members in the database."""
    members = CVSMember.query.limit(limit).all()
    
    if not members:
        click.echo("No CVS members found in the database.")
        return
    
    click.echo(f"{'CPF':<15} {'Name':<30} {'Email':<30}")
    click.echo("-" * 75)
    
    for member in members:
        click.echo(f"{member.cpf:<15} {member.full_name[:30]:<30} {member.email[:30]:<30}")
    
    total = CVSMember.query.count()
    if total > limit:
        click.echo(f"\nShowing {limit} of {total} total members.")


@click.command('make-admin')
@click.argument('email')
@with_appcontext
def make_admin_command(email):
    """Make a user an admin by email."""
    user = User.query.filter_by(email=email).first()
    
    if not user:
        click.echo(f"User with email {email} not found.")
        return
        
    if user.is_admin:
        click.echo(f"User {user.full_name} ({email}) is already an admin.")
        return
    
    user.is_admin = True
    db.session.commit()
    click.echo(f"User {user.full_name} ({email}) is now an admin.")

@click.command('list-admins')
@with_appcontext
def list_admins_command():
    """List all admin users."""
    admins = User.query.filter_by(is_admin=True).all()
    
    if not admins:
        click.echo("No admin users found.")
        return
        
    click.echo(f"{'Email':<30} {'Name':<30}")
    click.echo("-" * 60)
    
    for admin in admins:
        click.echo(f"{admin.email:<30} {admin.full_name:<30}")

def register_commands(app):
    app.cli.add_command(import_cvs_members_command)
    app.cli.add_command(list_cvs_members_command)
    app.cli.add_command(make_admin_command)
    app.cli.add_command(list_admins_command)
    # Removed update_from_google_sheet_command (no longer needed)