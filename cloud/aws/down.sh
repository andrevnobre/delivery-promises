#!/bin/sh
# Destroys the instance (its disk goes with it), the security group and the key pair.
set -eu
cd "$(dirname "$0")" && . ./.state/instance
aws="aws --region $region"
$aws ec2 terminate-instances --instance-ids "$id" >/dev/null
$aws ec2 wait instance-terminated --instance-ids "$id"
$aws ec2 delete-security-group --group-id "$sg"
$aws ec2 delete-key-pair --key-name dp-bench
rm -f .state/instance .state/key.pem .state/known_hosts
echo "down: $id terminated, $sg and key pair deleted"
