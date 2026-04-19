"""Run this directly on the host (not inside Docker) to verify credentials."""
import os

from dotenv import load_dotenv

load_dotenv()

key_id = os.getenv("AWS_ACCESS_KEY_ID", "")
secret = os.getenv("AWS_SECRET_ACCESS_KEY", "")
bucket = os.getenv("AWS_S3_BUCKET", "")
region = os.getenv("AWS_REGION", "")

print(f"Key ID:  {key_id}")
print(f"Secret:  {secret[:4]}...{secret[-4:]}  (len={len(secret)})")
print(f"Bucket:  {bucket}")
print(f"Region:  {region}")
print()

import boto3
from botocore.config import Config

client = boto3.client(
    "s3",
    region_name=region,
    endpoint_url=f"https://s3.{region}.amazonaws.com",
    aws_access_key_id=key_id,
    aws_secret_access_key=secret,
    config=Config(signature_version="s3v4"),
)

# Test 1: generate a presigned URL
url = client.generate_presigned_url(
    "put_object",
    Params={"Bucket": bucket, "Key": "attachments/verify.txt"},
    ExpiresIn=60,
)
print("Presigned URL generated OK")
print(f"URL: {url[:80]}...")
print()

# Test 2: upload using urllib — sends URL as-is without re-encoding query params
import urllib.request

req = urllib.request.Request(url, data=b"hello", method="PUT")
with urllib.request.urlopen(req) as resp:
    print(f"S3 PUT status: {resp.status}")
    print("SUCCESS — credentials and bucket are working correctly")

# Cleanup
client.delete_object(Bucket=bucket, Key="attachments/verify.txt")
