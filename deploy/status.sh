#!/bin/bash
# Shows whether CampusHub is up: servers, health checks and the site address.
export AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
TG=$(aws elbv2 describe-target-groups --names campushub-tg --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null)
DNS=$(aws elbv2 describe-load-balancers --names campushub-alb --query 'LoadBalancers[0].DNSName' --output text 2>/dev/null)
echo "Servers in the Auto Scaling group:"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names campushub-asg \
  --query 'AutoScalingGroups[0].Instances[].[InstanceId,AvailabilityZone,LifecycleState,HealthStatus]' --output table
echo "Load balancer health checks (/health):"
aws elbv2 describe-target-health --target-group-arn "$TG" \
  --query 'TargetHealthDescriptions[].[Target.Id,TargetHealth.State,TargetHealth.Reason]' --output table
HEALTHY=$(aws elbv2 describe-target-health --target-group-arn "$TG" --query 'length(TargetHealthDescriptions[?TargetHealth.State==`healthy`])' --output text)
if [ "${HEALTHY:-0}" -gt 0 ]; then
  echo -e "\n\033[32mUP: open http://$DNS  ($HEALTHY healthy server(s))\033[0m"
else
  echo -e "\n\033[33mNot ready yet. Servers take ~3-4 minutes after launch. Run this again in a minute.\033[0m"
fi
