import boto3
import frappe


def client_and_bucket():
    bucket = frappe.conf.get("backup_s3_bucket")
    region = frappe.conf.get("backup_aws_region")
    if not bucket or not region:
        frappe.throw(
            "Configure BACKUP_S3_BUCKET and BACKUP_AWS_REGION in Jenkins before enabling S3 archives."
        )

    return boto3.client("s3", region_name=region), bucket
