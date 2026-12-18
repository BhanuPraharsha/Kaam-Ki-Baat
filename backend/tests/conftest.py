import os

# Handlers create boto3 clients at import time; give them a region and names so tests never need AWS config.
os.environ.setdefault("AWS_REGION", "ap-south-1")
os.environ.setdefault("AWS_DEFAULT_REGION", "ap-south-1")
os.environ.setdefault("TABLE_NAME", "kkb-test")
os.environ.setdefault("UPLOAD_BUCKET", "kkb-test-bucket")
