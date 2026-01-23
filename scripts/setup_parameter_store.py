#!/usr/bin/env python3
"""
Script to populate AWS Systems Manager Parameter Store with production secrets
for BMH Forms App.

This script helps you set up all required parameters in Parameter Store
before deploying to production.

Usage:
    python scripts/setup_parameter_store.py

Requirements:
    - AWS CLI configured with appropriate credentials
    - IAM permissions to create/update SSM parameters
    - boto3 installed (pip install boto3)
"""

import boto3
import sys
import os
from getpass import getpass
from botocore.exceptions import ClientError

# AWS Region
AWS_REGION = 'sa-east-1'

# Parameter definitions (path, description, is_sensitive)
PARAMETERS = [
    # Critical secrets (SecureString)
    ('/bmh/prod/secret-key', 'Flask secret key for session management', True),
    ('/bmh/prod/db-password', 'MySQL database password for bmh_user', True),
    ('/bmh/prod/db-root-password', 'MySQL root password', True),
    ('/bmh/prod/redis-password', 'Redis authentication password', True),
    ('/bmh/prod/aws-access-key', 'AWS access key for SES', True),
    ('/bmh/prod/aws-secret-key', 'AWS secret key for SES', True),
    ('/bmh/prod/mail-password', 'AWS SES SMTP password', True),
    ('/bmh/prod/mail-username', 'AWS SES SMTP username', True),
    ('/bmh/prod/recaptcha-secret-key', 'Google reCAPTCHA secret key', True),
    
    # Non-sensitive config (String)
    ('/bmh/prod/db-user', 'MySQL database username', False),
    ('/bmh/prod/mail-server', 'SMTP server hostname', False),
    ('/bmh/prod/mail-sender', 'Default email sender address', False),
    ('/bmh/prod/recaptcha-site-key', 'Google reCAPTCHA site key (public)', False),
    ('/bmh/prod/domain', 'Application domain name (e.g., forms.casadosinsights.com.br)', False),
]

def create_or_update_parameter(ssm_client, name, value, description, is_secure=True):
    """
    Create or update a parameter in Parameter Store
    
    Args:
        ssm_client: boto3 SSM client
        name: Parameter name (path)
        value: Parameter value
        description: Parameter description
        is_secure: Whether to use SecureString type
    """
    parameter_type = 'SecureString' if is_secure else 'String'
    
    try:
        ssm_client.put_parameter(
            Name=name,
            Value=value,
            Description=description,
            Type=parameter_type,
            Overwrite=True,  # Allow updates
            Tier='Standard'  # Free tier, sufficient for values < 4KB
        )
        print(f"✅ Set {name}")
    except ClientError as e:
        print(f"❌ Failed to set {name}: {e}")
        return False
    
    return True

def generate_secret_key():
    """Generate a secure random secret key"""
    import secrets
    return secrets.token_hex(32)

def main():
    """Main function to set up all parameters"""
    print("=" * 70)
    print("BMH Forms App - AWS Parameter Store Setup")
    print("=" * 70)
    print()
    print("This script will help you set up all required parameters in AWS")
    print("Systems Manager Parameter Store for production deployment.")
    print()
    print(f"Region: {AWS_REGION}")
    print()
    
    # Confirm AWS credentials
    print("Checking AWS credentials...")
    try:
        ssm_client = boto3.client('ssm', region_name=AWS_REGION)
        # Test connection
        ssm_client.describe_parameters(MaxResults=1)
        print("✅ AWS credentials verified")
        print()
    except Exception as e:
        print(f"❌ Error connecting to AWS: {e}")
        print()
        print("Please configure AWS CLI first:")
        print("  aws configure")
        print()
        sys.exit(1)
    
    # Collect values for all parameters
    print("=" * 70)
    print("Please provide values for each parameter")
    print("=" * 70)
    print()
    
    parameter_values = {}
    
    for param_name, description, is_sensitive in PARAMETERS:
        print(f"Parameter: {param_name}")
        print(f"Description: {description}")
        print(f"Type: {'SecureString (encrypted)' if is_sensitive else 'String (plaintext)'}")
        
        # Special handling for certain parameters
        if param_name == '/bmh/prod/secret-key':
            print()
            print("Options:")
            print("  1. Generate a random secret key (recommended)")
            print("  2. Enter your own secret key")
            choice = input("Choice (1 or 2): ").strip()
            
            if choice == '1':
                value = generate_secret_key()
                print(f"Generated: {value[:20]}... (length: {len(value)})")
            else:
                value = getpass("Enter secret key: ") if is_sensitive else input("Enter value: ")
        
        elif param_name == '/bmh/prod/db-user':
            value = input("Enter value [bmh_user]: ").strip() or 'bmh_user'
        
        elif param_name == '/bmh/prod/mail-server':
            value = input("Enter value [email-smtp.sa-east-1.amazonaws.com]: ").strip() or 'email-smtp.sa-east-1.amazonaws.com'
        
        elif param_name == '/bmh/prod/domain':
            value = input("Enter domain (e.g., forms.casadosinsights.com.br): ").strip()
            if not value:
                print("❌ Domain is required!")
                sys.exit(1)
            # Validate it's just a domain (no protocol/slash)
            if value.startswith('http://') or value.startswith('https://'):
                print("⚠️  Warning: Domain should not include protocol. Removing it...")
                value = value.replace('https://', '').replace('http://', '').strip()
            if value.endswith('/'):
                print("⚠️  Warning: Domain should not include trailing slash. Removing it...")
                value = value.rstrip('/')
        
        else:
            # Regular input
            if is_sensitive:
                value = getpass("Enter value (hidden): ")
            else:
                value = input("Enter value: ")
        
        if not value:
            print("❌ Value cannot be empty!")
            sys.exit(1)
        
        parameter_values[param_name] = (value, description, is_sensitive)
        print()
    
    # Confirm before creating
    print("=" * 70)
    print("Ready to create/update parameters")
    print("=" * 70)
    print()
    print(f"Total parameters: {len(PARAMETERS)}")
    print(f"Region: {AWS_REGION}")
    print()
    
    confirm = input("Proceed? (yes/no): ").strip().lower()
    if confirm not in ['yes', 'y']:
        print("Aborted.")
        sys.exit(0)
    
    print()
    print("Creating/updating parameters...")
    print()
    
    # Create all parameters
    success_count = 0
    for param_name, (value, description, is_secure) in parameter_values.items():
        if create_or_update_parameter(ssm_client, param_name, value, description, is_secure):
            success_count += 1
    
    print()
    print("=" * 70)
    print(f"✅ Successfully created/updated {success_count}/{len(PARAMETERS)} parameters")
    print("=" * 70)
    print()
    
    if success_count == len(PARAMETERS):
        print("🎉 All parameters are set up!")
        print()
        print("Next steps:")
        print("  1. Verify IAM role for your EC2/Lightsail instance has SSM permissions")
        print("  2. Deploy your application with docker-compose.prod.yml")
        print("  3. The application will automatically fetch secrets from Parameter Store")
        print()
        print("To view parameters:")
        print(f"  aws ssm get-parameters-by-path --path /bmh/prod --region {AWS_REGION}")
        print()
        print("To update a parameter:")
        print(f"  aws ssm put-parameter --name /bmh/prod/secret-key --value 'new-value' --type SecureString --overwrite --region {AWS_REGION}")
    else:
        print("⚠️  Some parameters failed to set. Please check the errors above.")
        sys.exit(1)

if __name__ == '__main__':
    main()

