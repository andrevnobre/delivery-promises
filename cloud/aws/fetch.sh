#!/bin/sh
# Copies the results and logs back: results/ and cloud/aws/.state/logs.
set -eu
cd "$(dirname "$0")" && . ./.state/instance
RS="ssh -i .state/key.pem -o UserKnownHostsFile=.state/known_hosts"
rsync -az -e "$RS" "ubuntu@$ip:delivery-promises/results/" ../../results/
rsync -az -e "$RS" "ubuntu@$ip:logs/" .state/logs/
