#!/usr/bin/env python3
"""
Simple test script to verify AWS Parameter Store connectivity and permissions.

Usage:
    python scripts/test_parameter_store.py
"""

import boto3
from botocore.exceptions import ClientError
import sys

AWS_REGION = 'sa-east-1'
TEST_PARAMETERS = [
    '/bmh/prod/secret-key',
    '/bmh/prod/db-password',
    '/bmh/prod/redis-password',
    '/bmh/prod/domain',
]

def test_parameter_store():
    """Test Parameter Store access"""
    print("=" * 70)
    print("Testing AWS Parameter Store Connectivity")
    print("=" * 70)
    print()
    
    # Test AWS credentials
    try:
        sts = boto3.client('sts')
        identity = sts.get_caller_identity()
        print(f"✅ AWS credentials configured")
        print(f"   Account: {identity['Account']}")
        print(f"   ARN: {identity['Arn']}")
        print()
    except Exception as e:
        print(f"❌ Failed to verify AWS credentials: {e}")
        print()
        print("Please configure AWS CLI:")
        print("  aws configure")
        sys.exit(1)
    
    # Test Parameter Store access
    ssm = boto3.client('ssm', region_name=AWS_REGION)
    
    print(f"Testing Parameter Store access (Region: {AWS_REGION})...")
    print()
    
    success_count = 0
    for param_name in TEST_PARAMETERS:
        try:
            response = ssm.get_parameter(
                Name=param_name,
                WithDecryption=True
            )
            value = response['Parameter']['Value']
            print(f"✅ {param_name}")
            print(f"   Type: {response['Parameter']['Type']}")
            print(f"   Version: {response['Parameter']['Version']}")
            print(f"   Value length: {len(value)} characters")
            print()
            success_count += 1
        except ClientError as e:
            error_code = e.response['Error']['Code']
            if error_code == 'ParameterNotFound':
                print(f"❌ {param_name} - NOT FOUND")
                print(f"   Create it with: aws ssm put-parameter --name {param_name} --value 'your-value' --type SecureString --region {AWS_REGION}")
            elif error_code == 'AccessDeniedException':
                print(f"❌ {param_name} - ACCESS DENIED")
                print(f"   Check IAM permissions for ssm:GetParameter")
            else:
                print(f"❌ {param_name} - ERROR: {e}")
            print()
    
    print("=" * 70)
    print(f"Results: {success_count}/{len(TEST_PARAMETERS)} parameters accessible")
    print("=" * 70)
    
    if success_count == len(TEST_PARAMETERS):
        print()
        print("🎉 All parameters are accessible!")
        print("Your application should be able to fetch secrets from Parameter Store.")
        return 0
    else:
        print()
        print("⚠️  Some parameters are not accessible.")
        print("Please run: python scripts/setup_parameter_store.py")
        return 1

if __name__ == '__main__':
    sys.exit(test_parameter_store())

