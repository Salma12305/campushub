"""CampusHub Lambda: new course notes -> email followers.

Setup (Learner Lab):
  Runtime: Python 3.12   Execution role: use an existing role -> LabRole
  Environment variable:  ALERTS_ARN = arn of the campushub-alerts SNS topic
  Trigger: S3, your bucket, event type "All object create events", prefix  notes/

Only files in notes/ trigger it. Student uploads sit in pending/ until a lecturer approves them,
then the app copies them into notes/, which fires this function.
Followers receive it because their SNS filter policy includes {"course": [...]}.
"""
import os
from urllib.parse import unquote_plus

import boto3

sns = boto3.client("sns")


def lambda_handler(event, context):
    sent = 0
    for record in event.get("Records", []):
        key = unquote_plus(record["s3"]["object"]["key"])   # notes/CC401/ab12cd34_week5.pdf
        parts = key.split("/")
        if len(parts) < 3 or parts[0] != "notes":
            continue
        course = parts[1].upper()
        filename = parts[-1].split("_", 1)[-1]
        sns.publish(
            TopicArn=os.environ["ALERTS_ARN"],
            Subject=f"New notes for {course}",
            Message=f"A new file was posted in {course}: {filename}\nOpen CampusHub > Course Notes > {course} to download it.",
            MessageAttributes={"course": {"DataType": "String", "StringValue": course}},
        )
        sent += 1
    return {"notified_courses": sent}
