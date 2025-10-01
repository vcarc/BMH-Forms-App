import pandas as pd
from app import db
from app.models import User, CVSMember
import logging

def update_cvs_members(file_path=None, df=None):
    """Update CVS members from a CSV file or DataFrame."""
    try:
        if file_path:
            df = pd.read_csv(file_path)
        elif df is None:
            raise ValueError("Either file_path or df must be provided")

        required_columns = ['nome', 'email', 'cpf']
        if not all(col in df.columns for col in required_columns):
            raise ValueError("CSV must contain 'nome', 'email', and 'cpf' columns")

        # Process each row
        results = {
            'success': [],
            'errors': [],
            'total': len(df),
            'processed': 0,
            'failed': 0
        }

        for _, row in df.iterrows():
            try:
                # Clean and validate data
                name = row['nome'].strip()
                email = row['email'].strip().lower()
                cpf = str(row['cpf']).strip()

                # Check if member already exists
                member = CVSMember.query.filter_by(email=email).first()
                if member:
                    # Update existing member
                    member.name = name
                    member.cpf = cpf
                else:
                    # Create new member
                    member = CVSMember(
                        name=name,
                        email=email,
                        cpf=cpf
                    )
                    db.session.add(member)

                # If there's a User account, update their CVS member status
                user = User.query.filter_by(email=email).first()
                if user:
                    user.is_cvs_member = True

                results['success'].append(f"Membro {name} ({email}) processado com sucesso")
                results['processed'] += 1

            except Exception as e:
                results['errors'].append(f"Erro ao processar {row.get('email', 'unknown')}: {str(e)}")
                results['failed'] += 1

        db.session.commit()
        return results

    except Exception as e:
        logging.error(f"Error in update_cvs_members: {str(e)}")
        db.session.rollback()
        raise 