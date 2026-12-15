#!/bin/sh
# Creates the measurement instance (protocol amendment 4): an m7g.4xlarge with Ubuntu 24.04
# arm64, SSH open only to this machine's address. State goes in cloud/aws/.state.
set -eu
cd "$(dirname "$0")"
REGION=${REGION:-eu-west-1} TYPE=${TYPE:-m7g.4xlarge} NAME=dp-bench
aws="aws --region $REGION"
mkdir -p .state
[ ! -f .state/instance ] || { echo "already up: $(cat .state/instance)"; exit 1; }
ami=$($aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id --query Parameter.Value --output text)
if [ ! -f .state/key.pem ]; then
  $aws ec2 create-key-pair --key-name $NAME --key-type ed25519 --query KeyMaterial --output text > .state/key.pem
  chmod 600 .state/key.pem
fi
myip=$(curl -s https://checkip.amazonaws.com)
sg=$($aws ec2 create-security-group --group-name $NAME --description "delivery-promises benchmark, SSH only" --query GroupId --output text)
$aws ec2 authorize-security-group-ingress --group-id "$sg" --protocol tcp --port 22 --cidr "$myip/32" >/dev/null
id=$($aws ec2 run-instances --image-id "$ami" --instance-type "$TYPE" --key-name $NAME --security-group-ids "$sg" \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=150,VolumeType=gp3,DeleteOnTermination=true}' \
  --metadata-options HttpTokens=required \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME}]" \
  --query 'Instances[0].InstanceId' --output text)
echo "id=$id sg=$sg region=$REGION" > .state/instance
$aws ec2 wait instance-running --instance-ids "$id"
ip=$($aws ec2 describe-instances --instance-ids "$id" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
echo "id=$id sg=$sg region=$REGION ip=$ip" > .state/instance
echo "up: $TYPE $id at $ip ($ami)"
