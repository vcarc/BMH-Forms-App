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

        required_columns = ['ID DAV', 'CPF', 'Nome do Profissional']
        if not all(col in df.columns for col in required_columns):
            raise ValueError("CSV must contain 'ID DAV', 'CPF', and 'Nome do Profissional' columns")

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
                id_dav = str(row['ID DAV']).strip() if pd.notna(row['ID DAV']) else None
                cpf = str(row['CPF']).strip()
                full_name = str(row['Nome do Profissional']).strip()

                # Check if member already exists
                member = CVSMember.query.filter_by(cpf=cpf).first()
                if member:
                    # Update existing member
                    member.full_name = full_name
                    member.cpf = cpf
                    member.id_dav = id_dav
                else:
                    # Create new member
                    member = CVSMember(
                        full_name=full_name,
                        cpf=cpf,
                        id_dav=id_dav
                    )
                    db.session.add(member)

                # If there's a User account with this CPF, update their CVS member status
                user = User.query.filter_by(cpf=cpf).first()
                if user:
                    user.is_cvs_member = True

                results['success'].append(f"Membro {full_name} ({cpf}) processado com sucesso")
                results['processed'] += 1

            except Exception as e:
                results['errors'].append(f"Erro ao processar {row.get('Nome do Profissional', 'unknown')}: {str(e)}")
                results['failed'] += 1

        db.session.commit()
        return results

    except Exception as e:
        logging.error(f"Error in update_cvs_members: {str(e)}")
        db.session.rollback()
        raise 