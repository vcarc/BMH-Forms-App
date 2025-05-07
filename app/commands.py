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
            click.echo("Error: Required columns 'CPF' and 'Nome' not found in file")
            return
        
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
        
        db.session.commit()
        
        # Print summary
        click.echo(f"\nImport summary:")
        click.echo(f"Added: {result['added']}")
        click.echo(f"Updated: {result['updated']}")
        click.echo(f"Skipped: {result['skipped']}")
        
        if result["skipped_records"]:
            click.echo("\nSkipped records:")
            for record in result["skipped_records"]:
                click.echo(record)
        
        return result
    except Exception as e:
        click.echo(f"Error: {str(e)}")
        return None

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