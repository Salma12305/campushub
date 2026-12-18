"""S3 and SNS helpers.

If BUCKET / ALERTS_ARN are not set (local development), files go to ./local_storage
and emails are printed to the terminal, so the whole app works without AWS.
On EC2 with LabInstanceProfile, boto3 picks up permissions automatically: no keys in code.
"""
import json
import logging
import os
import shutil

from flask import url_for

import config

log = logging.getLogger("campushub.aws")
_clients = {}


def _client(name):
    if name not in _clients:
        import boto3
        _clients[name] = boto3.client(name, region_name=config.AWS_REGION)
    return _clients[name]


def using_s3():
    return bool(config.BUCKET)


def using_sns():
    return bool(config.ALERTS_ARN)


# ---------------- S3 ----------------

def _local_path(key):
    path = os.path.join(config.LOCAL_STORAGE, *key.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def put_file(key, fileobj, content_type=None):
    """Save an uploaded file (werkzeug FileStorage or file object) under key."""
    if using_s3():
        extra = {"ContentType": content_type} if content_type else {}
        _client("s3").upload_fileobj(fileobj, config.BUCKET, key, ExtraArgs=extra)
    else:
        with open(_local_path(key), "wb") as out:
            shutil.copyfileobj(fileobj, out)


def put_text(key, text, content_type="text/csv"):
    if using_s3():
        _client("s3").put_object(Bucket=config.BUCKET, Key=key, Body=text.encode("utf-8"), ContentType=content_type)
    else:
        with open(_local_path(key), "w", encoding="utf-8") as out:
            out.write(text)


def move(src_key, dst_key):
    """Used when a lecturer approves a student's notes: pending/... -> notes/...
    On AWS the copy into notes/ is what triggers the Lambda alert."""
    if using_s3():
        s3 = _client("s3")
        s3.copy_object(Bucket=config.BUCKET, Key=dst_key, CopySource={"Bucket": config.BUCKET, "Key": src_key})
        s3.delete_object(Bucket=config.BUCKET, Key=src_key)
    else:
        shutil.move(_local_path(src_key), _local_path(dst_key))


def delete(key):
    if not key:
        return
    if using_s3():
        _client("s3").delete_object(Bucket=config.BUCKET, Key=key)
    else:
        try:
            os.remove(_local_path(key))
        except FileNotFoundError:
            pass


def file_url(key, download_name=None, expires=300):
    """Presigned link valid for 5 minutes, so big downloads go straight from S3, not through EC2."""
    if not key:
        return None
    if using_s3():
        params = {"Bucket": config.BUCKET, "Key": key}
        if download_name:
            params["ResponseContentDisposition"] = f'attachment; filename="{download_name}"'
        return _client("s3").generate_presigned_url("get_object", Params=params, ExpiresIn=expires)
    return url_for("local_file", key=key)


# ---------------- SNS ----------------
# One topic (campushub-alerts). Each user has ONE email subscription whose filter policy is:
#   {"recipient": [their email]}                                  -> personal alerts only
#   {"$or": [{"recipient": [email]}, {"course": [followed...]}]}  -> plus new-notes alerts
# Personal messages carry the attribute "recipient"; course messages (sent by the Lambda) carry "course".

def _policy(email, courses):
    if courses:
        return {"$or": [{"recipient": [email]}, {"course": sorted(set(courses))}]}
    return {"recipient": [email]}


def subscribe_user(email):
    if not using_sns():
        print(f"[local email] would send a subscription-confirm email to {email}")
        return
    try:
        _client("sns").subscribe(TopicArn=config.ALERTS_ARN, Protocol="email", Endpoint=email,
                                 Attributes={"FilterPolicy": json.dumps(_policy(email, []))})
    except Exception as e:  # never break sign-up because of email
        log.warning("SNS subscribe failed for %s: %s", email, e)


def sync_courses(email, courses):
    """Update the user's filter policy after they follow/unfollow a course.
    Only works once they clicked the confirm link; called again at every login."""
    if not using_sns():
        return
    try:
        sns = _client("sns")
        for page in sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=config.ALERTS_ARN):
            for sub in page["Subscriptions"]:
                if sub["Endpoint"].lower() == email.lower() and sub["SubscriptionArn"].startswith("arn:"):
                    sns.set_subscription_attributes(SubscriptionArn=sub["SubscriptionArn"],
                                                    AttributeName="FilterPolicy",
                                                    AttributeValue=json.dumps(_policy(email, courses)))
                    return
    except Exception as e:
        log.warning("SNS filter update failed for %s: %s", email, e)


def notify_user(email, subject, message):
    if not using_sns():
        print(f"\n[local email] to={email}\n  subject: {subject}\n  {message}\n")
        return
    try:
        _client("sns").publish(TopicArn=config.ALERTS_ARN, Subject=subject[:99], Message=message,
                               MessageAttributes={"recipient": {"DataType": "String", "StringValue": email}})
    except Exception as e:
        log.warning("SNS publish failed for %s: %s", email, e)


def notify_course_locally(course, subject, message):
    """On AWS the Lambda sends course alerts. Locally we print them so you can see the flow."""
    if not using_s3():
        print(f"\n[local email] to=followers of {course}\n  subject: {subject}\n  {message}\n")
