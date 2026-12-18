#!/bin/bash
# =====================================================================
#  CampusHub: build the whole AWS setup in one go (about 15 minutes)
#
#  Run it in AWS CloudShell (or the lab's terminal) at the start of a
#  sandbox session:
#
#     git clone https://github.com/Salma12305/campushub.git
#     bash campushub/deploy/setup_aws.sh
#
#  Creates, in us-east-1:
#    security groups alb-sg / web-sg / db-sg
#    RDS MySQL db.t3.micro (20 GB gp2, private, no Enhanced Monitoring)
#    S3 bucket campushub-<account id>
#    SNS topic campushub-alerts
#    Lambda campushub-notes-alert (role LabRole) triggered by S3 notes/
#    Launch Template (t3.micro, LabInstanceProfile, user data)
#    Target Group (+ /health check), Application Load Balancer
#    Auto Scaling group (min 2, max 4, CPU 50% target tracking)
#    CloudWatch dashboard CampusHub
#  Safe to run again: steps that already exist are skipped.
# =====================================================================
set -uo pipefail
export AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
REPO_URL="${REPO_URL:-https://github.com/Salma12305/campushub.git}"
DB_PASS="${DB_PASS:-CampusHub2026db}"
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE="$HOME/campushub_outputs.txt"

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
ok()   { printf '    \033[32m✓ %s\033[0m\n' "$*"; }
warn() { printf '    \033[33m! %s\033[0m\n' "$*"; }
die()  { printf '\n\033[31mSTOPPED: %s\033[0m\n' "$*"; exit 1; }

ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || die "AWS CLI is not signed in. Run this in CloudShell or the lab terminal."
BUCKET="campushub-$ACCOUNT"
SECRET_KEY=$(grep -s '^SECRET_KEY=' "$STATE" | cut -d= -f2-)
[ -n "$SECRET_KEY" ] || SECRET_KEY=$(openssl rand -hex 24)
ok "Account $ACCOUNT, region us-east-1"

# ---------------------------------------------------------------- network
say "1/9 Default VPC and subnets"
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
[ "$VPC" != "None" ] || die "No default VPC found."
# two subnets in different AZs (skip us-east-1e, which lacks t3 instances)
SUBNETS=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$VPC" Name=default-for-az,Values=true \
  --query 'sort_by(Subnets,&AvailabilityZone)[?AvailabilityZone!=`us-east-1e`].SubnetId' --output text | tr '\t' '\n' | head -3 | tr '\n' ' ')
SUBNET_CSV=$(echo $SUBNETS | tr ' ' ',')
ok "VPC $VPC, subnets $SUBNETS"

sg() {  # sg <name> <description>  -> prints group id (creates it if needed)
  local id
  id=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$1" Name=vpc-id,Values="$VPC" \
       --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null)
  if [ -z "$id" ] || [ "$id" = "None" ]; then
    id=$(aws ec2 create-security-group --group-name "$1" --description "$2" --vpc-id "$VPC" --query GroupId --output text)
  fi
  echo "$id"
}
rule() { aws ec2 authorize-security-group-ingress "$@" >/dev/null 2>&1 || true; }

say "2/9 Security groups"
ALB_SG=$(sg alb-sg "CampusHub load balancer: HTTP from anywhere")
WEB_SG=$(sg web-sg "CampusHub web servers: HTTP from the load balancer")
DB_SG=$(sg db-sg "CampusHub database: MySQL from web servers only")
rule --group-id "$ALB_SG" --protocol tcp --port 80 --cidr 0.0.0.0/0
rule --group-id "$WEB_SG" --protocol tcp --port 80 --source-group "$ALB_SG"
rule --group-id "$WEB_SG" --protocol tcp --port 22 --cidr 0.0.0.0/0
rule --group-id "$DB_SG"  --protocol tcp --port 3306 --source-group "$WEB_SG"
ok "alb-sg $ALB_SG  web-sg $WEB_SG  db-sg $DB_SG"

# ---------------------------------------------------------------- database
say "3/9 RDS MySQL (starts now, ready in ~10 minutes)"
if aws rds describe-db-instances --db-instance-identifier campushub-db >/dev/null 2>&1; then
  ok "campushub-db already exists"
else
  aws rds create-db-instance --db-instance-identifier campushub-db --engine mysql \
    --db-instance-class db.t3.micro --allocated-storage 20 --storage-type gp2 \
    --master-username admin --master-user-password "$DB_PASS" --db-name campushub \
    --vpc-security-group-ids "$DB_SG" --no-publicly-accessible --no-multi-az \
    --backup-retention-period 0 --monitoring-interval 0 >/dev/null \
    || die "Could not create the database (see the error above)."
  ok "campushub-db is being created"
fi

# ---------------------------------------------------------------- storage + messaging
say "4/9 S3 bucket"
if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then ok "$BUCKET exists"
else aws s3api create-bucket --bucket "$BUCKET" >/dev/null && ok "created $BUCKET" || die "Could not create the bucket."; fi

say "5/9 SNS topic"
TOPIC=$(aws sns create-topic --name campushub-alerts --query TopicArn --output text) || die "Could not create the SNS topic."
ok "$TOPIC"

say "6/9 Lambda: new file in notes/ -> email course followers"
LAMBDA_ARN="arn:aws:lambda:us-east-1:$ACCOUNT:function:campushub-notes-alert"
if aws lambda get-function --function-name campushub-notes-alert >/dev/null 2>&1; then
  ok "Lambda exists"
else
  (cd "$HERE/../lambda" && rm -f /tmp/lambda.zip && zip -q /tmp/lambda.zip lambda_function.py)
  aws lambda create-function --function-name campushub-notes-alert --runtime python3.12 \
    --role "arn:aws:iam::$ACCOUNT:role/LabRole" --handler lambda_function.lambda_handler \
    --zip-file fileb:///tmp/lambda.zip --timeout 30 \
    --environment "Variables={ALERTS_ARN=$TOPIC}" >/dev/null || die "Could not create the Lambda."
  aws lambda wait function-active-v2 --function-name campushub-notes-alert 2>/dev/null || sleep 10
  ok "Lambda created"
fi
aws lambda add-permission --function-name campushub-notes-alert --statement-id s3-notes \
  --action lambda:InvokeFunction --principal s3.amazonaws.com \
  --source-arn "arn:aws:s3:::$BUCKET" --source-account "$ACCOUNT" >/dev/null 2>&1 || true
aws s3api put-bucket-notification-configuration --bucket "$BUCKET" --notification-configuration \
  "{\"LambdaFunctionConfigurations\":[{\"LambdaFunctionArn\":\"$LAMBDA_ARN\",\"Events\":[\"s3:ObjectCreated:*\"],\"Filter\":{\"Key\":{\"FilterRules\":[{\"Name\":\"prefix\",\"Value\":\"notes/\"}]}}}]}" \
  && ok "S3 notes/ uploads now trigger the Lambda" || warn "S3 trigger failed: add it in the Lambda console (S3, prefix notes/)."

# ---------------------------------------------------------------- wait for the DB
say "7/9 Waiting for the database (go get a tea, ~5-10 min)"
aws rds wait db-instance-available --db-instance-identifier campushub-db || die "Database did not become available."
DB_HOST=$(aws rds describe-db-instances --db-instance-identifier campushub-db --query 'DBInstances[0].Endpoint.Address' --output text)
ok "Database ready: $DB_HOST"

# ---------------------------------------------------------------- servers
say "8/9 Launch Template, Load Balancer, Auto Scaling group"
AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
      --query Parameter.Value --output text 2>/dev/null)
if [ -z "$AMI" ] || [ "$AMI" = "None" ]; then
  AMI=$(aws ec2 describe-images --owners amazon --filters 'Name=name,Values=al2023-ami-2023*-kernel-*-x86_64' \
        'Name=state,Values=available' --query 'sort_by(Images,&CreationDate)[-1].ImageId' --output text)
fi
ok "Amazon Linux 2023 image $AMI"

USER_DATA=$(cat <<EOF
#!/bin/bash
dnf install -y python3-pip git
git clone $REPO_URL /opt/app
pip3 install -r /opt/app/requirements.txt
cat > /opt/app/.env <<'ENVEOF'
DB_ENGINE=mysql
DB_HOST=$DB_HOST
DB_USER=admin
DB_PASS=$DB_PASS
DB_NAME=campushub
BUCKET=$BUCKET
ALERTS_ARN=$TOPIC
AWS_DEFAULT_REGION=us-east-1
SECRET_KEY=$SECRET_KEY
ENVEOF
cd /opt/app && python3 seed.py || true
cat > /etc/systemd/system/campushub.service <<'SVCEOF'
[Unit]
Description=CampusHub
After=network-online.target
[Service]
WorkingDirectory=/opt/app
ExecStart=/usr/bin/env python3 -m gunicorn -w 3 -b 0.0.0.0:80 app:app
Restart=always
[Install]
WantedBy=multi-user.target
SVCEOF
systemctl daemon-reload
systemctl enable --now campushub
EOF
)
UD_B64=$(printf '%s' "$USER_DATA" | base64 -w0)
LT_DATA="{\"ImageId\":\"$AMI\",\"InstanceType\":\"t3.micro\",\"KeyName\":\"vockey\",\"IamInstanceProfile\":{\"Name\":\"LabInstanceProfile\"},\"SecurityGroupIds\":[\"$WEB_SG\"],\"UserData\":\"$UD_B64\",\"TagSpecifications\":[{\"ResourceType\":\"instance\",\"Tags\":[{\"Key\":\"Name\",\"Value\":\"campushub-web\"}]}]}"
if aws ec2 describe-launch-templates --launch-template-names campushub-lt >/dev/null 2>&1; then
  aws ec2 create-launch-template-version --launch-template-name campushub-lt --launch-template-data "$LT_DATA" >/dev/null
  aws ec2 modify-launch-template --launch-template-name campushub-lt --default-version '$Latest' >/dev/null
  ok "Launch Template updated"
else
  aws ec2 create-launch-template --launch-template-name campushub-lt --launch-template-data "$LT_DATA" >/dev/null \
  || { warn "Key pair vockey not found, retrying without it";
       LT_DATA=$(echo "$LT_DATA" | sed 's/"KeyName":"vockey",//');
       aws ec2 create-launch-template --launch-template-name campushub-lt --launch-template-data "$LT_DATA" >/dev/null; } \
  || die "Could not create the Launch Template."
  ok "Launch Template campushub-lt"
fi

TG=$(aws elbv2 describe-target-groups --names campushub-tg --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null)
if [ -z "$TG" ] || [ "$TG" = "None" ]; then
  TG=$(aws elbv2 create-target-group --name campushub-tg --protocol HTTP --port 80 --vpc-id "$VPC" \
       --health-check-path /health --health-check-interval-seconds 15 --healthy-threshold-count 2 \
       --target-type instance --query 'TargetGroups[0].TargetGroupArn' --output text) || die "Could not create the Target Group."
fi
ok "Target Group campushub-tg"

ALB=$(aws elbv2 describe-load-balancers --names campushub-alb --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null)
if [ -z "$ALB" ] || [ "$ALB" = "None" ]; then
  ALB=$(aws elbv2 create-load-balancer --name campushub-alb --type application --scheme internet-facing \
        --subnets $SUBNETS --security-groups "$ALB_SG" --query 'LoadBalancers[0].LoadBalancerArn' --output text) \
        || die "Could not create the Load Balancer."
  aws elbv2 create-listener --load-balancer-arn "$ALB" --protocol HTTP --port 80 \
    --default-actions "Type=forward,TargetGroupArn=$TG" >/dev/null || die "Could not create the listener."
fi
ALB_DNS=$(aws elbv2 describe-load-balancers --load-balancer-arns "$ALB" --query 'LoadBalancers[0].DNSName' --output text)
ok "Load Balancer $ALB_DNS"

if aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names campushub-asg \
     --query 'AutoScalingGroups[0].AutoScalingGroupName' --output text 2>/dev/null | grep -q campushub-asg; then
  ok "Auto Scaling group exists"
else
  aws autoscaling create-auto-scaling-group --auto-scaling-group-name campushub-asg \
    --launch-template 'LaunchTemplateName=campushub-lt,Version=$Latest' \
    --min-size 2 --max-size 4 --desired-capacity 2 --vpc-zone-identifier "$SUBNET_CSV" \
    --target-group-arns "$TG" --health-check-type ELB --health-check-grace-period 300 \
    || die "Could not create the Auto Scaling group."
  ok "Auto Scaling group campushub-asg (2 servers starting)"
fi
aws autoscaling put-scaling-policy --auto-scaling-group-name campushub-asg --policy-name cpu-50 \
  --policy-type TargetTrackingScaling --estimated-instance-warmup 120 \
  --target-tracking-configuration '{"PredefinedMetricSpecification":{"PredefinedMetricType":"ASGAverageCPUUtilization"},"TargetValue":50.0}' \
  >/dev/null && ok "Scaling policy: keep average CPU at 50%" || warn "Scaling policy failed"
aws autoscaling enable-metrics-collection --auto-scaling-group-name campushub-asg --granularity 1Minute >/dev/null 2>&1 || true

# ---------------------------------------------------------------- monitoring
say "9/9 CloudWatch dashboard"
ALB_DIM=${ALB#*loadbalancer/}
TG_DIM=${TG##*:}
aws cloudwatch put-dashboard --dashboard-name CampusHub --dashboard-body "{\"widgets\":[
 {\"type\":\"metric\",\"x\":0,\"y\":0,\"width\":12,\"height\":6,\"properties\":{\"title\":\"Servers in service\",\"region\":\"us-east-1\",\"stat\":\"Average\",\"period\":60,\"metrics\":[[\"AWS/AutoScaling\",\"GroupInServiceInstances\",\"AutoScalingGroupName\",\"campushub-asg\"]]}},
 {\"type\":\"metric\",\"x\":12,\"y\":0,\"width\":12,\"height\":6,\"properties\":{\"title\":\"Average CPU of web servers\",\"region\":\"us-east-1\",\"stat\":\"Average\",\"period\":60,\"metrics\":[[\"AWS/EC2\",\"CPUUtilization\",\"AutoScalingGroupName\",\"campushub-asg\"]]}},
 {\"type\":\"metric\",\"x\":0,\"y\":6,\"width\":12,\"height\":6,\"properties\":{\"title\":\"Requests to the load balancer\",\"region\":\"us-east-1\",\"stat\":\"Sum\",\"period\":60,\"metrics\":[[\"AWS/ApplicationELB\",\"RequestCount\",\"LoadBalancer\",\"$ALB_DIM\"]]}},
 {\"type\":\"metric\",\"x\":12,\"y\":6,\"width\":12,\"height\":6,\"properties\":{\"title\":\"Healthy servers / RDS CPU\",\"region\":\"us-east-1\",\"stat\":\"Average\",\"period\":60,\"metrics\":[[\"AWS/ApplicationELB\",\"HealthyHostCount\",\"TargetGroup\",\"$TG_DIM\",\"LoadBalancer\",\"$ALB_DIM\"],[\"AWS/RDS\",\"CPUUtilization\",\"DBInstanceIdentifier\",\"campushub-db\"]]}}
]}" >/dev/null && ok "Dashboard CampusHub" || warn "Dashboard could not be created (not required)"

cat > "$STATE" <<EOF
SITE=http://$ALB_DNS
DB_HOST=$DB_HOST
BUCKET=$BUCKET
ALERTS_ARN=$TOPIC
SECRET_KEY=$SECRET_KEY
EOF

printf '\n\033[1;32m======================================================\n'
printf ' CampusHub is deploying.\n'
printf ' Site: http://%s\n' "$ALB_DNS"
printf ' The 2 servers need ~3-4 minutes to install and start.\n'
printf ' Check progress:  bash campushub/deploy/status.sh\n'
printf ' Demo log in: admin@campushub.test / pass1234\n'
printf '======================================================\033[0m\n'
